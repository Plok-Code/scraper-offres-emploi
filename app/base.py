"""Base SQLite locale : une table d'offres et un journal des collectes."""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from app.config import RACINE, Config
from app.lieux import Lieu
from app.sources.commun import Offre
from app.texte import normaliser, racines
from app.tri import Verdict, juger

STATUTS = ("Intéressante", "Postulé", "Relancé", "Entretien", "Acceptée", "Refusée", "Pas intéressante")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS offres (
    id INTEGER PRIMARY KEY,
    cle TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    titre TEXT NOT NULL,
    entreprise TEXT, ville TEXT, departement TEXT, latitude REAL, longitude REAL, distance_km REAL,
    contrat TEXT, duree TEXT, salaire TEXT, description TEXT,
    publiee_le TEXT,
    premiere_vue TEXT NOT NULL,
    derniere_vue TEXT NOT NULL,
    complete INTEGER NOT NULL DEFAULT 1,
    gardee INTEGER NOT NULL, raison TEXT, intitule TEXT,
    doublon_de INTEGER REFERENCES offres(id),
    retiree_le TEXT,
    statut TEXT, date_candidature TEXT, date_relance TEXT, notes TEXT, modifiee_le TEXT
);
CREATE INDEX IF NOT EXISTS offres_affichage ON offres (gardee, retiree_le, doublon_de);
CREATE TABLE IF NOT EXISTS collectes (
    id INTEGER PRIMARY KEY,
    debut TEXT NOT NULL, source TEXT NOT NULL,
    lues INTEGER NOT NULL, gardees INTEGER NOT NULL, nouvelles INTEGER NOT NULL,
    erreur TEXT
);
CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL);
"""

# Une offre visible : gardée, encore en ligne et sans double. Une offre suivie
# (statut ou notes) reste visible quoi qu'il arrive.
VISIBLE = "(doublon_de IS NULL AND gardee = 1 AND retiree_le IS NULL OR statut IS NOT NULL OR notes IS NOT NULL)"


def maintenant() -> str:
    return datetime.now().isoformat(timespec="seconds")


def chemin() -> Path:
    return Path(os.environ.get("SCRAPER_DONNEES", RACINE / "data")) / "offres.db"


@contextmanager
def connexion() -> Iterator[sqlite3.Connection]:
    fichier = chemin()
    fichier.parent.mkdir(parents=True, exist_ok=True)
    base = sqlite3.connect(fichier, timeout=15)
    base.row_factory = sqlite3.Row
    try:
        base.execute("PRAGMA foreign_keys = ON")
        base.execute("PRAGMA journal_mode = WAL")
        with base:
            yield base
    finally:
        base.close()


def initialiser() -> None:
    with connexion() as base:
        base.executescript(_SCHEMA)


def _juger(config: Config, offre: Offre) -> Verdict:
    return juger(config, titre=offre.titre, entreprise=offre.entreprise,
                 description=offre.description, contrat=offre.contrat, lieu=offre.lieu)


def _valeurs(config: Config, offre: Offre) -> dict:
    verdict, distance = _juger(config, offre), config.zone.distance(offre.lieu)
    return {
        "cle": offre.cle, "source": offre.source, "url": offre.url, "titre": offre.titre,
        "entreprise": offre.entreprise, "ville": offre.lieu.ville,
        "departement": offre.lieu.departement, "latitude": offre.lieu.latitude,
        "longitude": offre.lieu.longitude,
        "distance_km": None if distance is None else round(distance, 1),
        "contrat": offre.contrat, "duree": offre.duree, "salaire": offre.salaire,
        "description": offre.description, "publiee_le": offre.publiee_le,
        "complete": int(offre.complete),
        "gardee": int(verdict.gardee), "raison": verdict.raison, "intitule": verdict.intitule,
    }


def en_offre(ligne: sqlite3.Row) -> Offre:
    return Offre(
        cle=ligne["cle"], source=ligne["source"], titre=ligne["titre"], url=ligne["url"],
        entreprise=ligne["entreprise"],
        lieu=Lieu(ligne["ville"], ligne["departement"], ligne["latitude"], ligne["longitude"]),
        contrat=ligne["contrat"], duree=ligne["duree"], salaire=ligne["salaire"],
        description=ligne["description"], publiee_le=ligne["publiee_le"],
        complete=bool(ligne["complete"]))


def enregistrer(base: sqlite3.Connection, config: Config, offre: Offre) -> tuple[bool, bool]:
    """Ajoute ou actualise une offre. Renvoie (gardée, nouvelle)."""
    connue = base.execute("SELECT * FROM offres WHERE cle = ?", (offre.cle,)).fetchone()
    if connue and connue["complete"] and not offre.complete:
        # La page de détail a déjà été lue : garder ce qu'elle a apporté.
        ancienne = en_offre(connue)
        offre.lieu, offre.contrat, offre.duree = ancienne.lieu, ancienne.contrat, ancienne.duree
        offre.salaire, offre.complete = ancienne.salaire, True
    valeurs = _valeurs(config, offre) | {"derniere_vue": maintenant(), "retiree_le": None}
    if connue:
        base.execute(f"UPDATE offres SET {', '.join(f'{c} = :{c}' for c in valeurs)} WHERE cle = :cle", valeurs)
    else:
        valeurs["premiere_vue"] = valeurs["derniere_vue"]
        base.execute(f"INSERT INTO offres ({', '.join(valeurs)}) "
                     f"VALUES ({', '.join(f':{c}' for c in valeurs)})", valeurs)
    return bool(valeurs["gardee"]), connue is None


def retrier(config: Config, forcer: bool = False) -> bool:
    """Refait le tri de toutes les offres si config.toml a changé depuis la dernière fois."""
    with connexion() as base:
        ancienne = base.execute("SELECT valeur FROM reglages WHERE cle = 'config'").fetchone()
        if ancienne and ancienne["valeur"] == config.empreinte and not forcer:
            return False
        for ligne in base.execute("SELECT * FROM offres").fetchall():
            valeurs = _valeurs(config, en_offre(ligne)) | {"id": ligne["id"]}
            base.execute(f"UPDATE offres SET {', '.join(f'{c} = :{c}' for c in valeurs)} WHERE id = :id", valeurs)
        base.execute("INSERT OR REPLACE INTO reglages VALUES ('config', ?)", (config.empreinte,))
        marquer_doublons(base)
        return ancienne is not None


def _meme_annonce(a: tuple[frozenset[str], str], b: tuple[frozenset[str], str]) -> bool:
    """Même texte à quelques mots près, ou même employeur si une description manque."""
    petite, grande = sorted((a[0], b[0]), key=len)
    if len(petite) < 15:
        return bool(a[1]) and a[1] == b[1]
    return len(petite & grande) / len(petite) >= 0.85


def marquer_doublons(base: sqlite3.Connection) -> None:
    """Repère les annonces publiées plusieurs fois : même titre, même lieu, même texte.

    On garde celle que vous suivez, sinon la mieux renseignée, sinon la plus ancienne.
    """
    base.execute("UPDATE offres SET doublon_de = NULL WHERE doublon_de IS NOT NULL")
    groupes: dict[tuple, list[sqlite3.Row]] = {}
    for ligne in base.execute(
            "SELECT id, titre, ville, departement, entreprise, description FROM offres "
            "WHERE gardee = 1 AND retiree_le IS NULL "
            "ORDER BY statut IS NULL, notes IS NULL, complete DESC, entreprise IS NULL, premiere_vue, id"):
        cle = (racines(ligne["titre"]), normaliser(ligne["ville"]) or ligne["departement"])
        groupes.setdefault(cle, []).append(ligne)
    for lignes in groupes.values():
        if len(lignes) == 1:
            continue
        gardees: list[tuple[int, tuple[frozenset[str], str]]] = []
        for ligne in lignes:
            signature = (racines(ligne["description"]), normaliser(ligne["entreprise"]))
            original = next((i for i, autre in gardees if _meme_annonce(signature, autre)), None)
            if original is None:
                gardees.append((ligne["id"], signature))
            else:
                base.execute("UPDATE offres SET doublon_de = ? WHERE id = ?", (original, ligne["id"]))


# ─── Lecture pour l'interface ─────────────────────────────────────────────

TRIS = {
    "recentes": ("Plus récentes", "publiee_le DESC, id DESC"),
    "proches": ("Plus proches", "distance_km IS NULL, distance_km, publiee_le DESC"),
    "entreprise": ("Entreprise (A à Z)", "entreprise IS NULL, entreprise COLLATE NOCASE, publiee_le DESC"),
}
TRI_PAR_DEFAUT = "recentes"


def _conditions(*, texte: str = "", suivi: str = "a_traiter", contrat: str = "",
                departement: str = "", distance_max: float | None = None) -> tuple[str, dict]:
    clauses, valeurs = [VISIBLE], {}
    if suivi == "a_traiter":
        clauses.append("(statut IS NULL OR statut = 'Intéressante')")
    elif suivi == "candidatures":
        clauses.append("statut IN ('Postulé', 'Relancé', 'Entretien', 'Acceptée', 'Refusée')")
    elif suivi == "nouvelles":
        clauses.append("statut IS NULL AND premiere_vue >= :depuis")
        valeurs["depuis"] = derniere_collecte() or ""
    elif suivi in STATUTS:
        clauses.append("statut = :statut")
        valeurs["statut"] = suivi
    if texte.strip():
        clauses.append("(titre LIKE :texte ESCAPE '\\' OR entreprise LIKE :texte ESCAPE '\\' "
                       "OR ville LIKE :texte ESCAPE '\\' OR description LIKE :texte ESCAPE '\\')")
        propre = texte.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        valeurs["texte"] = f"%{propre}%"
    if contrat:
        clauses.append("contrat = :contrat")
        valeurs["contrat"] = contrat
    if departement:
        clauses.append("departement = :departement")
        valeurs["departement"] = departement
    if distance_max is not None:
        clauses.append("distance_km <= :distance_max")
        valeurs["distance_max"] = distance_max
    return " AND ".join(clauses), valeurs


def lister(*, tri: str = TRI_PAR_DEFAUT, limite: int = 50, debut: int = 0, **filtres) -> tuple[list[sqlite3.Row], int]:
    conditions, valeurs = _conditions(**filtres)
    ordre = TRIS.get(tri, TRIS[TRI_PAR_DEFAUT])[1]
    with connexion() as base:
        total = base.execute(f"SELECT COUNT(*) FROM offres WHERE {conditions}", valeurs).fetchone()[0]
        lignes = base.execute(f"SELECT * FROM offres WHERE {conditions} ORDER BY {ordre} LIMIT :limite OFFSET :debut",
                              valeurs | {"limite": limite, "debut": debut}).fetchall()
    return lignes, total


def lire(identifiant: int) -> sqlite3.Row | None:
    with connexion() as base:
        return base.execute("SELECT * FROM offres WHERE id = ?", (identifiant,)).fetchone()


def suivre(identifiant: int, **champs: str | None) -> bool:
    """Enregistre le suivi d'une candidature (statut, dates, notes)."""
    autorises = {"statut", "date_candidature", "date_relance", "notes"}
    if not champs or set(champs) - autorises:
        raise ValueError("champ inconnu")
    valeurs = {c: (v or "").strip() or None for c, v in champs.items()}
    if valeurs.get("statut") and valeurs["statut"] not in STATUTS:
        raise ValueError(f"statut inconnu : {valeurs['statut']}")
    for c in ("date_candidature", "date_relance"):
        if valeurs.get(c):
            date.fromisoformat(valeurs[c])
    if valeurs.get("statut") == "Postulé" and not valeurs.get("date_candidature"):
        ligne = lire(identifiant)
        if ligne and not ligne["date_candidature"]:
            valeurs["date_candidature"] = date.today().isoformat()
        else:
            valeurs.pop("date_candidature", None)
    valeurs["modifiee_le"] = maintenant()
    with connexion() as base:
        return base.execute(f"UPDATE offres SET {', '.join(f'{c} = :{c}' for c in valeurs)} WHERE id = :id",
                            valeurs | {"id": identifiant}).rowcount == 1


def compteurs() -> dict[str, int]:
    with connexion() as base:
        ligne = base.execute(f"""
            SELECT SUM(statut IS NULL OR statut = 'Intéressante') AS a_traiter,
                   SUM(statut IS NULL AND premiere_vue >= :depuis) AS nouvelles,
                   SUM(statut = 'Intéressante') AS interessantes,
                   SUM(statut IN ('Postulé', 'Relancé', 'Entretien', 'Acceptée', 'Refusée')) AS candidatures
            FROM offres WHERE {VISIBLE}""", {"depuis": derniere_collecte() or "9"}).fetchone()
    return {c: v or 0 for c, v in dict(ligne).items()}


def valeurs_presentes(colonne: str) -> list[str]:
    if colonne not in ("contrat", "departement"):
        raise ValueError(colonne)
    with connexion() as base:
        return [l[0] for l in base.execute(
            f"SELECT DISTINCT {colonne} FROM offres WHERE {VISIBLE} AND {colonne} IS NOT NULL ORDER BY 1")]


def ecartees(raison: str = "", limite: int = 300) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """Offres écartées par le tri et décompte par raison, pour ajuster config.toml."""
    groupe = "CASE WHEN raison LIKE 'hors zone%' THEN 'hors zone' ELSE raison END"
    with connexion() as base:
        raisons = base.execute(f"SELECT {groupe} AS raison, COUNT(*) AS nombre FROM offres "
                               "WHERE gardee = 0 AND retiree_le IS NULL GROUP BY 1 ORDER BY 2 DESC").fetchall()
        lignes = base.execute(f"SELECT * FROM offres WHERE gardee = 0 AND retiree_le IS NULL "
                              f"AND (:raison = '' OR {groupe} = :raison) ORDER BY publiee_le DESC LIMIT :limite",
                              {"raison": raison, "limite": limite}).fetchall()
    return lignes, raisons


def derniere_collecte() -> str | None:
    """Date de la dernière collecte où au moins une source a répondu."""
    with connexion() as base:
        return base.execute("SELECT MAX(debut) FROM collectes WHERE erreur IS NULL").fetchone()[0]


def dernier_bilan() -> list[sqlite3.Row]:
    with connexion() as base:
        return base.execute("SELECT * FROM collectes WHERE debut = (SELECT MAX(debut) FROM collectes) "
                            "ORDER BY id").fetchall()

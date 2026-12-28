"""Lecture et contrôle de config.toml, avec des messages d'erreur compréhensibles."""
from __future__ import annotations

import difflib
import hashlib
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.lieux import Zone, cle_ville, communes, departements, trouver_commune
from app.texte import mots_importants

RACINE = Path(__file__).resolve().parent.parent
FICHIER = RACINE / "config.toml"

CONTRATS = ("CDI", "CDD", "Intérim", "Saisonnier", "Alternance", "Stage", "Indépendant")
PLATEFORMES = ("smartrecruiters", "lever", "greenhouse", "workable")

_CLES: dict[str, dict[str, type | tuple[type, ...]]] = {
    "metiers": {"intitules": list, "exclure_du_titre": list, "secteur": list},
    "zone": {"ville": str, "rayon_km": (int, float), "departement_de_la_ville": str,
             "departements": list, "au_dela_du_rayon": str},
    "contrats": {"acceptes": list},
    "sources": {"eures": bool, "wttj": bool, "francetravail_api": bool},
    "application": {"titre": str, "actualiser_apres_heures": (int, float), "port": int},
}
_NOMS_TYPES = {list: "une liste entre crochets", str: "un texte entre guillemets",
               bool: "true ou false", int: "un nombre entier", (int, float): "un nombre"}


class ErreurConfig(ValueError):
    """Problème dans config.toml, avec tous les messages à corriger."""

    def __init__(self, messages: list[str]):
        self.messages = messages
        super().__init__("\n".join(f"- {m}" for m in messages))


@dataclass(frozen=True)
class Entreprise:
    nom: str
    plateforme: str
    identifiant: str


@dataclass(frozen=True)
class Config:
    intitules: list[str]
    zone: Zone
    exclure_du_titre: list[str] = field(default_factory=list)
    secteur: list[str] = field(default_factory=list)
    contrats: list[str] = field(default_factory=list)
    eures: bool = True
    wttj: bool = True
    francetravail_api: bool = False
    entreprises: list[Entreprise] = field(default_factory=list)
    titre: str = "Mes offres d'emploi"
    actualiser_apres_heures: float = 12
    port: int = 8000
    empreinte: str = ""


def _proche(valeur: str, possibles) -> str:
    trouve = difflib.get_close_matches(valeur, list(possibles), n=1)
    return f" Vouliez-vous dire « {trouve[0]} » ?" if trouve else ""


def _verifier_structure(brut: dict[str, Any]) -> list[str]:
    erreurs = []
    for section, contenu in brut.items():
        if section == "entreprises":
            if not isinstance(contenu, list) or not all(isinstance(e, dict) for e in contenu):
                erreurs.append("« entreprises » : écrivez [[entreprises]] avec deux crochets.")
            continue
        if section not in _CLES:
            erreurs.append(f"[{section}] : section inconnue.{_proche(section, _CLES)}")
            continue
        if not isinstance(contenu, dict):
            erreurs.append(f"« {section} » doit être une section, écrite [{section}].")
            continue
        for cle, valeur in contenu.items():
            attendu = _CLES[section].get(cle)
            if attendu is None:
                erreurs.append(f"[{section}] {cle} : réglage inconnu.{_proche(cle, _CLES[section])}")
            elif not isinstance(valeur, attendu) or (isinstance(valeur, bool) and attendu is not bool):
                erreurs.append(f"[{section}] {cle} : il faut {_NOMS_TYPES[attendu]}.")
            elif attendu is list and not all(isinstance(v, str) for v in valeur):
                erreurs.append(f"[{section}] {cle} : chaque élément doit être entre guillemets.")
    return erreurs


def _lire_zone(z: dict[str, Any], erreurs: list[str]) -> Zone | None:
    codes = [c.strip().upper().zfill(2) for c in z.get("departements", []) if c.strip()]
    inconnus = [c for c in codes if c not in departements()]
    if inconnus:
        erreurs.append(f"[zone] departements : numéro inconnu {', '.join(inconnus)}.")
    rayon = float(z.get("rayon_km", 0))
    if rayon < 0:
        erreurs.append("[zone] rayon_km : la distance ne peut pas être négative.")
    au_dela = z.get("au_dela_du_rayon", "ecarter")
    if au_dela not in ("ecarter", "signaler"):
        erreurs.append('[zone] au_dela_du_rayon : écrivez "ecarter" ou "signaler".')

    nom = z.get("ville", "").strip()
    departement = z.get("departement_de_la_ville", "").strip().upper()
    ville = None
    if nom:
        ville = trouver_commune(nom, departement.zfill(2) if departement else None)
        if ville is None:
            noms = {cle_ville(c.nom): c.nom for c in communes()}
            proches = difflib.get_close_matches(cle_ville(nom), list(noms), n=1)
            suggestion = f" Vouliez-vous dire « {noms[proches[0]]} » ?" if proches else ""
            erreurs.append(f"[zone] ville : « {nom} » est introuvable en France.{suggestion}")
    elif rayon > 0:
        erreurs.append("[zone] rayon_km : indiquez aussi une ville, ou mettez rayon_km = 0.")
    if erreurs:
        return None
    return Zone.creer(ville, rayon or None, codes, au_dela == "signaler")


def analyser(contenu: str) -> Config:
    """Transforme le texte de config.toml en réglages, ou lève ErreurConfig."""
    try:
        brut = tomllib.loads(contenu)
    except tomllib.TOMLDecodeError as e:
        raise ErreurConfig([
            f"Le fichier contient une faute de frappe ({e}). "
            "Vérifiez les guillemets, les virgules et les crochets autour de cette ligne."
        ]) from e

    erreurs = _verifier_structure(brut)
    if erreurs:
        raise ErreurConfig(erreurs)

    m, contrats = brut.get("metiers", {}), brut.get("contrats", {})
    intitules = [i.strip() for i in m.get("intitules", []) if i.strip()]
    if not intitules:
        erreurs.append("[metiers] intitules : indiquez au moins un intitulé de poste.")
    for intitule in intitules:
        if not mots_importants(intitule):
            erreurs.append(f"[metiers] intitules : « {intitule} » ne contient aucun mot utile.")

    acceptes = contrats.get("acceptes", [])
    for contrat in acceptes:
        if contrat not in CONTRATS:
            erreurs.append(f"[contrats] acceptes : « {contrat} » inconnu.{_proche(contrat, CONTRATS)}")

    entreprises = []
    for n, e in enumerate(brut.get("entreprises", []), 1):
        nom, plateforme, identifiant = (str(e.get(c, "")).strip()
                                        for c in ("nom", "plateforme", "identifiant"))
        if plateforme not in PLATEFORMES:
            erreurs.append(f"[[entreprises]] n° {n} : plateforme « {plateforme} » inconnue, "
                           f"choisissez parmi {', '.join(PLATEFORMES)}.")
        if not identifiant or not identifiant.replace("-", "").replace("_", "").isalnum():
            erreurs.append(f"[[entreprises]] n° {n} : identifiant manquant ou incorrect.")
        entreprises.append(Entreprise(nom or identifiant, plateforme, identifiant))

    a = brut.get("application", {})
    port = a.get("port", 8000)
    if not 1024 <= port <= 65535:
        erreurs.append("[application] port : choisissez un nombre entre 1024 et 65535.")

    zone = _lire_zone(brut.get("zone", {}), erreurs)
    if erreurs or zone is None:
        raise ErreurConfig(erreurs)

    s = brut.get("sources", {})
    config = Config(
        intitules=intitules,
        zone=zone,
        exclure_du_titre=[e for e in m.get("exclure_du_titre", []) if e.strip()],
        secteur=[e for e in m.get("secteur", []) if e.strip()],
        contrats=list(acceptes),
        eures=s.get("eures", True),
        wttj=s.get("wttj", True),
        francetravail_api=s.get("francetravail_api", False),
        entreprises=entreprises,
        titre=a.get("titre", "Mes offres d'emploi"),
        actualiser_apres_heures=float(a.get("actualiser_apres_heures", 12)),
        port=port,
        empreinte=hashlib.sha256(contenu.encode()).hexdigest()[:16],
    )
    if not (config.eures or config.wttj or config.francetravail_api or config.entreprises):
        raise ErreurConfig(["[sources] : activez au moins une source."])
    return config


def charger(fichier: Path | None = None) -> Config:
    fichier = fichier or Path(os.environ.get("SCRAPER_CONFIG", FICHIER))
    if not fichier.exists():
        raise ErreurConfig([f"Fichier introuvable : {fichier}"])
    return analyser(fichier.read_text(encoding="utf-8-sig"))

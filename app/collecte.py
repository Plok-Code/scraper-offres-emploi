"""Déroulé d'une collecte : lire les sources, trier, compléter, repérer les offres retirées."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

from app import base
from app.config import Config
from app.sources import SourceIndisponible, sources_actives
from app.sources.commun import client_http, demander
from app.sources.eures import completer
from app.tri import a_un_rapport

journal = logging.getLogger("scraper")

PAUSE_PAGES = 0.6
VERIFICATIONS_MAX = 150


@dataclass
class Etat:
    """Avancement affiché dans l'interface."""

    en_cours: bool = False
    etape: str = ""
    nouvelles: int = 0
    erreurs: list[str] = field(default_factory=list)


ETAT = Etat()
_VERROU = threading.Lock()


def _lire_source(config: Config, source, debut: str) -> tuple[set[str], int]:
    """Lit une source en entier. Les offres déjà reçues sont gardées même si elle s'arrête."""
    vues: set[str] = set()
    bilan = {"lues": 0, "gardees": 0, "nouvelles": 0}
    erreur = None

    def suivre(message: str) -> None:
        ETAT.etape = f"{source.nom} : {message}"

    lot = []

    def vider() -> None:
        with base.connexion() as b:
            for offre in lot:
                gardee, nouvelle = base.enregistrer(b, config, offre)
                bilan["gardees"] += gardee
                bilan["nouvelles"] += gardee and nouvelle
        lot.clear()

    suivre("connexion")
    try:
        for offre in source.chercher(config, suivre):
            if offre.cle in vues:
                continue
            vues.add(offre.cle)
            # Sans rapport avec les métiers ou la zone : inutile même dans la page des offres écartées.
            if offre.lieu.departement and offre.lieu.departement not in config.zone.departements:
                continue
            if not a_un_rapport(offre.titre, config.intitules):
                continue
            bilan["lues"] += 1
            lot.append(offre)
            if len(lot) >= 50:
                vider()
    except SourceIndisponible as e:
        erreur = str(e)
    except Exception as e:  # une source cassée ne doit pas empêcher les autres
        journal.exception("Erreur inattendue dans %s", source.nom)
        erreur = f"{source.nom} : erreur inattendue ({type(e).__name__}), détails dans data/journal.log."
    vider()
    if erreur:
        journal.warning(erreur)
        ETAT.erreurs.append(erreur)
    with base.connexion() as b:
        b.execute("INSERT INTO collectes (debut, source, lues, gardees, nouvelles, erreur) VALUES (?,?,?,?,?,?)",
                  (debut, source.nom, bilan["lues"], bilan["gardees"], bilan["nouvelles"], erreur))
    return vues, bilan["nouvelles"]


def _completer(config: Config) -> None:
    """Lit la page des offres gardées dont la commune est encore inconnue."""
    with base.connexion() as b:
        lignes = b.execute("SELECT * FROM offres WHERE gardee = 1 AND complete = 0 AND retiree_le IS NULL "
                           "ORDER BY publiee_le DESC").fetchall()
    with client_http() as client:
        for n, ligne in enumerate(lignes, 1):
            ETAT.etape = f"Détail des offres : {n}/{len(lignes)}"
            offre = base.en_offre(ligne)
            en_ligne = completer(client, offre)
            with base.connexion() as b:
                if en_ligne:
                    base.enregistrer(b, config, offre)
                else:
                    b.execute("UPDATE offres SET retiree_le = ? WHERE id = ?", (base.maintenant(), ligne["id"]))
            time.sleep(PAUSE_PAGES)


def _verifier_disparues(debut: str) -> None:
    """Une offre qui n'apparaît plus dans les résultats est vérifiée sur sa page."""
    with base.connexion() as b:
        lignes = b.execute("SELECT id, titre, url FROM offres WHERE gardee = 1 AND retiree_le IS NULL "
                           "AND derniere_vue < ? ORDER BY derniere_vue LIMIT ?",
                           (debut, VERIFICATIONS_MAX)).fetchall()
    with client_http() as client:
        for n, ligne in enumerate(lignes, 1):
            ETAT.etape = f"Offres toujours en ligne ? {n}/{len(lignes)}"
            reponse = demander(client, "GET", ligne["url"], nom="La page d'une offre",
                               acceptes=(200, 403, 404, 410))
            if reponse.status_code in (404, 410):
                with base.connexion() as b:
                    b.execute("UPDATE offres SET retiree_le = ? WHERE id = ?", (base.maintenant(), ligne["id"]))
            time.sleep(PAUSE_PAGES)


def collecter(config: Config) -> Etat:
    """Fait une collecte complète. Une seule à la fois ; sans effet si une autre tourne."""
    if not _VERROU.acquire(blocking=False):
        return ETAT
    try:
        ETAT.en_cours, ETAT.nouvelles, ETAT.erreurs = True, 0, []
        debut = base.maintenant()
        for source in sources_actives(config):
            _lire_source(config, source, debut)
        for etape in (lambda: _completer(config), lambda: _verifier_disparues(debut)):
            try:
                etape()
            except SourceIndisponible as e:
                ETAT.erreurs.append(str(e))
        ETAT.etape = "rangement"
        with base.connexion() as b:
            base.marquer_doublons(b)
            ETAT.nouvelles = b.execute(
                f"SELECT COUNT(*) FROM offres WHERE {base.VISIBLE} AND premiere_vue >= ?", (debut,)).fetchone()[0]
        journal.info("Collecte terminée : %d nouvelles offres, %d problème(s)", ETAT.nouvelles, len(ETAT.erreurs))
        return ETAT
    except Exception as e:
        journal.exception("Collecte interrompue")
        ETAT.erreurs.append(f"Collecte interrompue ({type(e).__name__}), détails dans data/journal.log.")
        return ETAT
    finally:
        ETAT.en_cours, ETAT.etape = False, ""
        _VERROU.release()


def lancer_en_fond(config: Config) -> bool:
    if ETAT.en_cours:
        return False
    ETAT.en_cours, ETAT.etape = True, "démarrage"
    threading.Thread(target=collecter, args=(config,), daemon=True, name="collecte").start()
    return True

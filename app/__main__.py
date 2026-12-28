"""Commandes :

    python -m app                    ouvre l'application dans le navigateur
    python -m app verifier           contrôle config.toml
    python -m app collecter          fait une collecte sans ouvrir l'application
    python -m app exporter f.csv     enregistre les offres dans un fichier pour Excel
"""
from __future__ import annotations

import argparse
import logging
import socket
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app import base, collecte
from app.config import Config, ErreurConfig, charger


def preparer_journal() -> None:
    dossier = base.chemin().parent
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = RotatingFileHandler(dossier / "journal.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    fichier.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    journal = logging.getLogger("scraper")
    journal.setLevel(logging.INFO)
    journal.addHandler(fichier)


def resumer(config: Config) -> str:
    zone = config.zone
    if zone.centre and zone.rayon_km:
        lieu = f"{zone.rayon_km:.0f} km autour de {zone.centre.nom} ({zone.centre.departement})"
    else:
        lieu = "tout le département" if len(zone.departements) == 1 else "tous les départements choisis"
    noms = sorted(zone.departements)
    liste = ", ".join(noms) if len(noms) <= 20 else f"{len(noms)} départements"
    return "\n".join((
        f"Métiers       : {', '.join(config.intitules)}",
        f"Zone          : {lieu}",
        f"Départements  : {liste}",
        f"Contrats      : {', '.join(config.contrats) or 'tous'}",
        f"Secteur       : {', '.join(config.secteur) or 'tous'}",
    ))


def ouvrir(config: Config) -> int:
    import uvicorn

    from app.web import creer_app

    adresse = f"http://127.0.0.1:{config.port}"
    with socket.socket() as essai:
        essai.settimeout(1)
        if essai.connect_ex(("127.0.0.1", config.port)) == 0:
            print(f"Le port {config.port} est déjà utilisé : l'application est sans doute déjà ouverte.\n"
                  f"J'ouvre {adresse}. Si ce n'est pas elle, changez « port » dans config.toml.")
            webbrowser.open(adresse)
            return 0

    def navigateur() -> None:
        for _ in range(60):
            with socket.socket() as essai:
                essai.settimeout(0.5)
                if essai.connect_ex(("127.0.0.1", config.port)) == 0:
                    webbrowser.open(adresse)
                    return
            time.sleep(0.25)

    threading.Thread(target=navigateur, daemon=True).start()
    print(f"\n  {config.titre}\n  {adresse}\n\n  Laissez cette fenêtre ouverte. Pour arrêter : fermez-la, ou Ctrl+C.\n")
    uvicorn.run(creer_app(config), host="127.0.0.1", port=config.port, log_level="warning")
    return 0


def collecter(config: Config) -> int:
    base.initialiser()
    base.retrier(config)
    fil = threading.Thread(target=collecte.collecter, args=(config,), daemon=True)
    fil.start()
    affichee = ""
    while fil.is_alive():
        if collecte.ETAT.etape != affichee and collecte.ETAT.etape:
            affichee = collecte.ETAT.etape
            print("  " + affichee, flush=True)
        fil.join(0.3)
    print()
    for ligne in base.dernier_bilan():
        print(f"{ligne['source']} : {ligne['lues']} lues, {ligne['gardees']} gardées, {ligne['nouvelles']} nouvelles")
    print(f"\n{base.lister(suivi='toutes')[1]} offres à l'écran, dont {collecte.ETAT.nouvelles} nouvelles.")
    for erreur in collecte.ETAT.erreurs:
        print(f"Problème : {erreur}")
    return 1 if collecte.ETAT.erreurs else 0


def main(arguments: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    analyseur = argparse.ArgumentParser(prog="python -m app", description="Scraper d'offres d'emploi")
    analyseur.add_argument("commande", nargs="?", default="ouvrir",
                           choices=("ouvrir", "verifier", "collecter", "exporter"))
    analyseur.add_argument("fichier", nargs="?", default="offres.csv", help="pour « exporter »")
    options = analyseur.parse_args(arguments)

    try:
        config = charger()
    except ErreurConfig as e:
        print(f"\nconfig.toml est à corriger :\n{e}\n", file=sys.stderr)
        return 2
    if options.commande == "verifier":
        print(f"config.toml est correct.\n\n{resumer(config)}")
        return 0

    preparer_journal()
    if options.commande == "collecter":
        return collecter(config)
    if options.commande == "exporter":
        from app.web import en_csv

        base.initialiser()
        base.retrier(config)
        offres, total = base.lister(suivi="toutes", limite=100_000)
        Path(options.fichier).write_bytes(en_csv(offres))
        print(f"{total} offres enregistrées dans {options.fichier}")
        return 0
    return ouvrir(config)


if __name__ == "__main__":
    sys.exit(main())

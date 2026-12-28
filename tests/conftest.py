from __future__ import annotations

import socket

import pytest

from app import base, collecte
from app.config import Config, analyser

REGLAGES = """
[metiers]
intitules = ["assistante travaux", "assistante administrative", "coordinatrice de projet"]
exclure_du_titre = ["médicale"]
secteur = ["bâtiment", "travaux publics", "chantier"]
[zone]
ville = "Laon"
rayon_km = 130
departements = ["02", "51", "60", "80", "77"]
[contrats]
acceptes = ["CDI", "CDD", "Intérim"]
"""


@pytest.fixture
def config() -> Config:
    return analyser(REGLAGES)


@pytest.fixture(autouse=True)
def isolement(tmp_path, monkeypatch):
    """Chaque test a sa base vide, et aucun ne peut toucher internet."""
    monkeypatch.setenv("SCRAPER_DONNEES", str(tmp_path / "data"))
    monkeypatch.setattr("time.sleep", lambda _s: None)
    base.initialiser()
    vraie = socket.socket.connect

    def bloquer(prise, adresse):
        if isinstance(adresse, tuple) and adresse[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"appel réseau interdit pendant les tests : {adresse}")
        return vraie(prise, adresse)

    monkeypatch.setattr(socket.socket, "connect", bloquer)
    collecte.ETAT.en_cours, collecte.ETAT.etape, collecte.ETAT.erreurs = False, "", []

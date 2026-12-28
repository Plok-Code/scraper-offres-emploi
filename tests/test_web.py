import csv
import dataclasses
import io
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from test_base_et_collecte import ajouter, ligne, offre

from app import collecte
from app.__main__ import main
from app.lieux import Lieu
from app.web import creer_app, date_courte, lien_sur, titre_propre


@pytest.fixture
def client(config):
    with TestClient(creer_app(dataclasses.replace(config, actualiser_apres_heures=0))) as c:
        yield c


def test_accueil_vide(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Aucune offre pour l&#39;instant" in page.text or "Aucune offre pour l'instant" in page.text


def test_liste_et_detail(client, config):
    ajouter(config, offre(titre="Assistante travaux <script>alert(1)</script> H/F"), offre("ft:2", lieu=Lieu(departement="60")))
    page = client.get("/").text
    assert "<script>alert(1)" not in page
    assert "Laon (02)" in page
    assert "commune non précisée" in page
    detail = client.get(f"/offre/{ligne()['id']}")
    assert "https://exemple.fr/ft:1" in detail.text
    assert client.get("/offre/999").status_code == 404


@pytest.mark.parametrize("adresse", ["/?tri=x&suivi=x&distance=x", "/?page=-3", "/?page=999", "/?texte=%25&contrat=CDI",
                                     "/?suivi=nouvelles", "/ecartees", "/ecartees?raison=hors+zone", "/collecte"])
def test_pages_robustes(client, config, adresse):
    ajouter(config, offre(), offre("ft:2", titre="Assistante commerciale"))
    assert client.get(adresse).status_code == 200


def test_suivi_depuis_la_liste_et_le_detail(client, config):
    ajouter(config, offre())
    identifiant = ligne()["id"]
    assert "Postulé" in client.post(f"/offre/{identifiant}/statut", data={"statut": "Postulé"}).text
    assert ligne()["date_candidature"] == date.today().isoformat()
    reponse = client.post(f"/offre/{identifiant}", data={
        "statut": "Entretien", "date_candidature": "2026-12-01", "date_relance": "2026-12-20", "notes": "RDV"})
    assert "Suivi enregistré" in reponse.text
    assert ligne()["date_candidature"] == "2026-12-01"
    assert client.post(f"/offre/{identifiant}/statut", data={"statut": "x"}).status_code == 422
    assert client.post(f"/offre/{identifiant}", data={"date_relance": "x"}).status_code == 422
    assert client.post("/offre/999/statut", data={"statut": "Postulé"}).status_code == 404


def test_protection_contre_les_autres_sites(client, config):
    ajouter(config, offre())
    adresse = f"/offre/{ligne()['id']}/statut"
    assert client.post(adresse, data={"statut": "Postulé"}, headers={"Origin": "https://pirate.fr"}).status_code == 403
    assert client.post(adresse, data={"statut": "Postulé"}, headers={"Origin": "http://testserver"}).status_code == 200
    assert client.get("/", headers={"Host": "pirate.fr"}).status_code == 400


def test_export(client, config):
    ajouter(config, offre(entreprise="=cmd()"))
    contenu = client.get("/export.csv").content
    assert contenu.startswith(b"\xef\xbb\xbf")
    lignes = list(csv.DictReader(io.StringIO(contenu.decode("utf-8-sig")), delimiter=";"))
    assert (lignes[0]["Entreprise"], lignes[0]["Distance (km)"]) == ("'=cmd()", "0,0")


def test_bouton_actualiser(client, monkeypatch):
    lancees = []
    monkeypatch.setattr(collecte, "lancer_en_fond", lambda c: lancees.append(c) or True)
    assert client.post("/collecte").status_code == 200
    assert len(lancees) == 1


def test_collecte_automatique_a_l_ouverture(config, monkeypatch):
    lancees = []
    monkeypatch.setattr(collecte, "lancer_en_fond", lambda c: lancees.append(c) or True)
    with TestClient(creer_app(config)):
        pass
    assert len(lancees) == 1


def test_affichages():
    aujourd_hui = date.today()
    assert date_courte(aujourd_hui.isoformat()) == "aujourd'hui"
    assert date_courte((aujourd_hui - timedelta(1)).isoformat()) == "hier"
    assert date_courte((aujourd_hui - timedelta(5)).isoformat()) == "il y a 5 jours"
    assert date_courte("2020-03-01") == "1 mars 2020"
    assert date_courte(None) == "date inconnue"
    assert lien_sur("javascript:alert(1)") == "#"
    assert titre_propre("Assistant administratif H/F (H/F)") == "Assistant administratif"
    assert titre_propre("H/F") == "H/F"


def test_commandes(tmp_path, monkeypatch, capsys):
    assert main(["verifier"]) == 0
    assert "config.toml est correct" in capsys.readouterr().out
    assert main(["exporter", str(tmp_path / "f.csv")]) == 0
    assert (tmp_path / "f.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    (tmp_path / "faux.toml").write_text("[metiers]\nintitules = []\n")
    monkeypatch.setenv("SCRAPER_CONFIG", str(tmp_path / "faux.toml"))
    assert main(["verifier"]) == 2
    assert "à corriger" in capsys.readouterr().err

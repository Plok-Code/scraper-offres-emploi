import pytest

from app.config import ErreurConfig, analyser, charger
from app.lieux import departement_par_nuts, departements, situer, trouver_commune

MINIMUM = '[metiers]\nintitules = ["comptable"]\n'


def test_le_fichier_livre_est_valide():
    config = charger()
    assert config.intitules
    assert config.zone.departements


def test_minimum_couvre_la_france():
    config = analyser(MINIMUM)
    assert len(config.zone.departements) == len(departements())
    assert config.zone.cercle() is None
    assert config.eures


def test_rayon_seul_trouve_les_departements():
    config = analyser(MINIMUM + '[zone]\nville = "Lyon"\nrayon_km = 30\n')
    assert {"69", "01", "38"} <= config.zone.departements
    assert "75" not in config.zone.departements


@pytest.mark.parametrize(("contenu", "message"), [
    ("[metiers]\nintitules = [", "faute de frappe"),
    ("[metiers]\nintitules = []\n", "au moins un intitulé"),
    ('[metiers]\nintitules = ["de la"]\n', "aucun mot utile"),
    ('[metiers]\nintitule = ["comptable"]\n', "« intitules »"),
    ('[metiers]\nintitules = "comptable"\n', "liste entre crochets"),
    ("[metiers]\nintitules = [3]\n", "entre guillemets"),
    (MINIMUM + "[zonne]\n", "« zone »"),
    (MINIMUM + '[zone]\nville = "Lyonn"\nrayon_km = 30\n', "« Lyon »"),
    (MINIMUM + "[zone]\nrayon_km = 30\n", "indiquez aussi une ville"),
    (MINIMUM + '[zone]\nrayon_km = "30"\n', "un nombre"),
    (MINIMUM + "[zone]\nrayon_km = true\n", "un nombre"),
    (MINIMUM + '[zone]\ndepartements = ["99"]\n', "numéro inconnu 99"),
    (MINIMUM + '[zone]\nau_dela_du_rayon = "garder"\n', "signaler"),
    (MINIMUM + '[contrats]\nacceptes = ["Interim"]\n', "« Intérim »"),
    (MINIMUM + "[application]\nport = 80\n", "1024"),
    (MINIMUM + "[sources]\neures = false\nwttj = false\n", "au moins une source"),
    (MINIMUM + '[[entreprises]]\nplateforme = "taleo"\nidentifiant = "X"\n', "plateforme « taleo » inconnue"),
    (MINIMUM + '[[entreprises]]\nplateforme = "lever"\nidentifiant = "a/../b"\n', "identifiant"),
])
def test_erreurs_expliquees(contenu, message):
    with pytest.raises(ErreurConfig) as erreur:
        analyser(contenu)
    assert message in str(erreur.value)


def test_departements_a_un_chiffre_acceptes():
    assert analyser(MINIMUM + '[zone]\ndepartements = ["2"]\n').zone.departements == {"02"}


@pytest.mark.parametrize(("nom", "departement", "attendu"), [
    ("ST QUENTIN", "02", "Saint-Quentin"), ("Reims Cedex 2", "51", "Reims"),
    ("Paris 8e Arrondissement", "75", "Paris"), ("PARIS 08", "75", "Paris"),
    ("Tronche", "38", "La Tronche"), ("Fère", "02", "La Fère"), ("CHATEAU THIERRY", "02", "Château-Thierry"),
])
def test_orthographes_des_communes(nom, departement, attendu):
    assert trouver_commune(nom, departement).nom == attendu


def test_departement_empeche_les_homonymes():
    assert trouver_commune("Saint-Quentin", "33") is None or trouver_commune("Saint-Quentin", "33").departement == "33"


def test_codes_europeens():
    codes = departement_par_nuts()
    assert (codes["FRE21"], codes["FRF23"], codes["FRE22"], codes["FRE23"], codes["FR102"]) \
        == ("02", "51", "60", "80", "77")


def test_situer_par_code_postal_ou_coordonnees():
    assert situer(None, None, "02000").departement == "02"
    assert situer("Site du Nord", latitude=49.56, longitude=3.62).departement == "02"
    assert situer("Bruxelles").departement is None

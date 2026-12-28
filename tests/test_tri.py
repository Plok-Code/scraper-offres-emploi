import pytest

from app.config import analyser
from app.lieux import Lieu, situer
from app.texte import formes, racines
from app.tri import a_un_rapport, contrat_normalise, intitule_reconnu, juger


@pytest.mark.parametrize(("titre", "intitule"), [
    ("Assistant(e) administratif(ve) travaux H/F", "assistante travaux"),
    ("ASSISTANT TRAVAUX (F/H)", "assistante de travaux"),
    ("Coordinateur·trice de projets", "coordinatrice de projet"),
    ("Coordinateur(-trice) de maintenance", "coordinatrice maintenance"),
    ("Chargé.e d'affaires", "chargée d'affaires"),
    ("Assistant / Assistante de chantier", "assistante chantier"),
    ("Assistant.e.s d'études", "assistante étude"),
    ("Conducteur(rice) de travaux", "conductrice de travaux"),
    ("Assistant(e) d’exploitation", "assistante d'exploitation"),
    ("Adjoint(e) au Responsable d'affaires", "adjointe responsable d'affaires"),
    ("Infirmière de nuit", "infirmier"),
])
def test_reconnait_genre_accents_et_pluriel(titre, intitule):
    assert intitule_reconnu(titre, [intitule]) == intitule


@pytest.mark.parametrize(("titre", "intitule"), [
    ("Assistant commercial", "assistante travaux"),
    ("Travaux de bureau", "assistante travaux"),
    ("Comptable", "assistante comptable"),
])
def test_ne_reconnait_pas_un_autre_poste(titre, intitule):
    assert intitule_reconnu(titre, [intitule]) is None


def test_intitule_le_plus_precis_gagne():
    assert intitule_reconnu("Assistante de gestion travaux", ["assistante", "assistante de gestion"]) \
        == "assistante de gestion"


def test_formes_pour_la_recherche():
    assert {"coordinateur", "coordinatrice"} <= set(formes("coordinatrice"))
    assert {"études", "etudes"} <= set(formes("études"))


def test_mots_vides():
    assert racines("Assistant Administratif (H/F/X)") == racines("assistante administrative")


def test_a_un_rapport():
    assert a_un_rapport("Assistant commercial", ["assistante travaux"])
    assert not a_un_rapport("Infirmier de nuit", ["assistante travaux"])


@pytest.mark.parametrize(("libelle", "titre", "attendu"), [
    ("CDI", "", "CDI"), ("CDD - 6 Mois", "", "CDD"), ("Intérim - 59 Jour(s)", "", "Intérim"),
    ("CDD", "Assistant travaux en alternance", "Alternance"), (None, "Stage - Assistant travaux", "Stage"),
    ("permanent", "", "CDI"), ("contract", "", "CDD"), ("intern", "", "Stage"),
    ("Contrat travail saisonnier", "", "Saisonnier"), ("Profession libérale", "", "Indépendant"),
    (None, "Assistant travaux", None), ("n'importe quoi", "", None),
])
def test_contrat_normalise(libelle, titre, attendu):
    assert contrat_normalise(libelle, titre) == attendu


def _juger(config, **champs):
    defaut = {"titre": "Assistante travaux", "entreprise": "Bâti Nord", "description": "Entreprise du bâtiment.",
              "contrat": "CDI", "lieu": situer("Reims", "51")}
    return juger(config, **(defaut | champs))


def test_offre_gardee(config):
    verdict = _juger(config)
    assert verdict.gardee
    assert verdict.raison is None
    assert verdict.intitule == "assistante travaux"


@pytest.mark.parametrize(("champs", "raison"), [
    ({"titre": "Menuisier"}, "intitulé différent"),
    ({"titre": "Assistante administrative médicale"}, "titre exclu (médicale)"),
    ({"description": "Cabinet comptable.", "entreprise": "Chiffres", "titre": "Assistant administratif"},
     "autre secteur"),
    ({"contrat": "Alternance"}, "contrat Alternance"),
    ({"lieu": situer("Lyon", "69")}, "hors zone (département 69)"),
    ({"lieu": situer("Fontainebleau", "77")}, "hors zone (145 km de Laon)"),
])
def test_offre_ecartee_avec_sa_raison(config, champs, raison):
    verdict = _juger(config, **champs)
    assert not verdict.gardee
    assert verdict.raison == raison


def test_information_manquante_ne_fait_pas_perdre_une_offre(config):
    assert _juger(config, contrat=None).gardee
    assert _juger(config, lieu=Lieu()).gardee
    assert _juger(config, lieu=Lieu(departement="77")).gardee


def test_signaler_garde_au_dela_du_rayon():
    config = analyser("""
[metiers]
intitules = ["assistante travaux"]
[zone]
ville = "Laon"
rayon_km = 130
departements = ["77"]
au_dela_du_rayon = "signaler"
""")
    assert _juger(config, lieu=situer("Fontainebleau", "77")).gardee
    assert not _juger(config, lieu=situer("Lyon", "69")).gardee

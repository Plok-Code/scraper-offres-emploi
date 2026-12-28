import httpx
import pytest

from app.config import Entreprise, analyser
from app.sources import eures, sources_actives
from app.sources.commun import Offre, SourceIndisponible, client_http, demander, html_en_texte
from app.sources.entreprises import SiteEntreprise
from app.sources.eures import Eures, lire_page, salaire_lisible
from app.sources.francetravail_api import lire_identifiants
from app.sources.francetravail_api import lire_offre as lire_offre_api
from app.sources.wttj import Wttj

OFFRE_EURES = {
    "id": "MjE3UERLVCA5", "title": "Assistant(e) travaux (H/F)", "creationDate": 1798243200000,
    "description": "Entreprise du bâtiment.", "locationMap": {"FR": ["FRE22"]},
    "positionOfferingCode": "directhire", "employer": {"name": "Non renseigné"},
}
PAGE = """<html><head><title>Offre d'emploi Assistant travaux (H/F) - 60 - Nogent-sur-Oise - 217PDKT | France Travail</title>
<meta content="Offre publi&eacute;e aujourd'hui - Int&eacute;rim - 6 Mois - 35H/semaine
Travail en journ&eacute;e - Salaire : Mensuel de 2300.0 Euros &agrave; 2500.0 Euros sur 12 mois - 60 - Nogent-sur-Oise - 217PDKT" name="description" />
</head></html>"""


@pytest.fixture
def reseau(monkeypatch):
    """Remplace internet par une fonction requête → réponse."""
    def installer(repondre):
        transport = httpx.MockTransport(repondre)
        for module in ("eures", "wttj", "entreprises", "francetravail_api"):
            monkeypatch.setattr(f"app.sources.{module}.client_http",
                                lambda **o: client_http(transport=transport, **o))
    return installer


def test_eures_regroupe_les_intitules(config):
    listes = eures.recherches(config)
    assert len(listes) == 2  # assistante…, coordinatrice…
    premiers, suites = listes[0]
    assert premiers == {"keyword": "assistante", "specificSearchCode": "TITLE"}
    assert {"travaux", "administratif", "administrative"} <= set(suites["keyword"].split())
    assert eures.critere_secteur(config) == [{"keyword": "batiment bâtiment travaux chantier chantière",
                                              "specificSearchCode": "EVERYWHERE"}]


def test_eures_ne_demande_le_secteur_que_si_les_resultats_sont_trop_nombreux(config, reseau):
    demandes = []

    def repondre(requete):
        criteres = eures_corps(requete)["keywords"]
        demandes.append(len(criteres))
        return httpx.Response(200, json={"numberRecords": 6000 if len(criteres) == 2 else 1, "jvs": [OFFRE_EURES]})

    reseau(repondre)
    assert len(list(Eures().chercher(config, lambda _m: None))) == 2
    assert demandes == [2, 3, 2, 3]


def test_eures_intitule_d_un_seul_mot_n_est_pas_restreint():
    config = analyser('[metiers]\nintitules = ["comptable", "comptable fournisseurs"]\n')
    assert len(eures.recherches(config)[0]) == 1


def test_eures_lit_une_offre():
    offre = eures.lire_offre(OFFRE_EURES)
    assert (offre.cle, offre.source, offre.contrat) == ("ft:217PDKT", "France Travail", "CDI")
    assert offre.url.endswith("/detail/217PDKT")
    assert offre.lieu.departement == "60"
    assert offre.entreprise is None
    assert offre.publiee_le == "2026-12-26"
    assert not offre.complete


@pytest.mark.parametrize("brut", [{}, {"id": "x"}, {"title": "Assistante"}, {"id": "???", "title": "A", "locationMap": None}])
def test_eures_supporte_les_donnees_manquantes(brut):
    offre = eures.lire_offre(brut)
    assert offre is None or offre.source == "EURES"


def test_eures_parcourt_les_pages_et_reessaie(config, reseau):
    appels = []

    def repondre(requete):
        corps = eures_corps(requete)
        appels.append(corps["page"])
        if len(appels) == 1:
            return httpx.Response(400, json={"errorType": "RESOURCE_UNAVAILABLE"})
        offre = OFFRE_EURES | {"id": eures_id(f"REF{len(appels):04d}")}
        return httpx.Response(200, json={"numberRecords": 60, "jvs": [offre]})

    reseau(repondre)
    offres = list(Eures().chercher(config, lambda _m: None))
    assert appels == [1, 1, 2, 1, 2]
    assert len(offres) == 4


def test_eures_garde_les_autres_recherches_si_une_echoue(config, reseau):
    def repondre(requete):
        if "coordinat" in eures_corps(requete)["keywords"][0]["keyword"]:
            return httpx.Response(400, json={"errorType": "AUTRE"})
        return httpx.Response(200, json={"numberRecords": 1, "jvs": [OFFRE_EURES]})

    reseau(repondre)
    recues = []
    with pytest.raises(SourceIndisponible, match="peut manquer"):
        for offre in Eures().chercher(config, lambda _m: None):
            recues.append(offre)
    assert len(recues) == 1


def test_eures_signale_un_changement_de_format(config, reseau):
    reseau(lambda _r: httpx.Response(200, json={"autre": 1}))
    with pytest.raises(SourceIndisponible, match="format"):
        list(Eures().chercher(config, lambda _m: None))


def test_page_france_travail():
    offre = lire_page(eures.lire_offre(OFFRE_EURES), PAGE)
    assert (offre.lieu.ville, offre.lieu.departement) == ("Nogent-sur-Oise", "60")
    assert (offre.contrat, offre.duree) == ("Intérim", "6 mois")
    assert offre.salaire == "2 300 à 2 500 € par mois sur 12 mois"
    assert offre.complete


def test_page_sans_commune():
    page = PAGE.replace("60 - Nogent-sur-Oise", "60 - Oise")
    offre = lire_page(eures.lire_offre(OFFRE_EURES), page)
    assert (offre.lieu.ville, offre.lieu.departement) == (None, "60")


def test_page_meconnaissable_ne_perd_rien():
    offre = lire_page(eures.lire_offre(OFFRE_EURES), "<html></html>")
    assert (offre.lieu.departement, offre.contrat) == ("60", "CDI")


@pytest.mark.parametrize(("brut", "attendu"), [
    ("Annuel de 25000.0 Euros à 30000.0 Euros", "25 000 à 30 000 € par an"),
    ("Horaire de 12.82 Euros à 12.9 Euros", "12,82 à 12,90 € de l'heure"),
    ("Mensuel de 1897.0 Euros à 1897.0 Euros", "1 897 € par mois"),
    ("Selon profil", None), ("35-40k selon profil", "35-40k selon profil"),
])
def test_salaire(brut, attendu):
    assert salaire_lisible(brut) == attendu


def test_wttj(config, reseau):
    offre = {"objectID": "abc", "name": "Assistant travaux F/H", "slug": "assistant-travaux",
             "organization": {"name": "Bâti", "slug": "bati"}, "contract_type": "full_time",
             "offices": [{"country_code": "FR", "city": "Paris", "district": "Paris"},
                         {"country_code": "FR", "city": "Reims", "district": "Marne"}],
             "published_at": "2026-12-10T08:00:00Z", "salary_minimum": 26000, "salary_maximum": 26000,
             "salary_period": "yearly", "key_missions": ["Suivre le chantier"]}
    reseau(lambda _r: httpx.Response(200, json={"hits": [offre], "nbPages": 1}))
    lue = next(iter(Wttj().chercher(config, lambda _m: None)))
    assert (lue.lieu.ville, lue.contrat, lue.salaire) == ("Reims", "CDI", "26 000 € par an")
    assert lue.url == "https://www.welcometothejungle.com/fr/companies/bati/jobs/assistant-travaux"


def test_plateformes_d_entreprises(config, reseau):
    def repondre(requete):
        chemin = str(requete.url)
        if "smartrecruiters" in chemin and chemin.endswith("/postings/1"):
            return httpx.Response(200, json={"jobAd": {"sections": {"a": {"title": "Poste", "text": "<p>Chantier</p>"}}}})
        if "smartrecruiters" in chemin:
            return httpx.Response(200, json={"totalFound": 1, "content": [{
                "id": "1", "name": "Assistante travaux", "releasedDate": "2026-12-01T00:00:00Z",
                "location": {"city": "Laon", "postalCode": "02000"}, "typeOfEmployment": {"id": "permanent"}}]})
        if "lever" in chemin:
            return httpx.Response(200, json=[{"id": "2", "text": "Assistante travaux", "country": "FR",
                "categories": {"location": "Reims", "commitment": "CDI"}, "hostedUrl": "https://jobs.lever.co/x/2",
                "descriptionPlain": "Chantier", "createdAt": 1798243200000}])
        if "greenhouse" in chemin:
            return httpx.Response(200, json={"jobs": [
                {"id": 3, "title": "Assistante travaux", "location": {"name": "Amiens, France"},
                 "absolute_url": "https://x/3", "content": "&lt;p&gt;Chantier&lt;/p&gt;", "updated_at": "2026-12-01"},
                {"id": 4, "title": "Assistant", "location": {"name": "London"}, "absolute_url": "https://x/4"}]})
        return httpx.Response(200, json={"jobs": [
            {"shortcode": "5", "title": "Assistante travaux", "country": "France", "city": "Beauvais",
             "url": "https://x/5", "description": "<p>Chantier</p>", "published_on": "2026-12-01"}]})

    reseau(repondre)
    for plateforme, ville in (("smartrecruiters", "Laon"), ("lever", "Reims"), ("greenhouse", "Amiens"),
                              ("workable", "Beauvais")):
        site = SiteEntreprise(Entreprise("Bâti", plateforme, "Bati"))
        offres = list(site.chercher(config, lambda _m: None))
        assert [o.lieu.ville for o in offres] == [ville], plateforme
        assert "Chantier" in offres[0].description
        assert offres[0].entreprise == "Bâti"


def test_api_france_travail_lit_une_offre():
    offre = lire_offre_api({
        "id": "217PDKT", "intitule": "Assistant travaux", "typeContrat": "MIS", "typeContratLibelle": "Mission intérimaire - 6 Mois",
        "lieuTravail": {"libelle": "02 - LAON", "latitude": 49.56, "longitude": 3.62, "codePostal": "02000"},
        "entreprise": {"nom": "Bâti"}, "salaire": {"libelle": "Mensuel de 2000.0 Euros"},
        "dateCreation": "2026-12-20T10:00:00.000Z"})
    assert (offre.cle, offre.lieu.ville, offre.contrat, offre.salaire) \
        == ("ft:217PDKT", "Laon", "Intérim", "2 000 € par mois")


def test_api_france_travail_sans_identifiants(tmp_path, monkeypatch):
    monkeypatch.delenv("FRANCETRAVAIL_CLIENT_ID", raising=False)
    monkeypatch.delenv("FRANCETRAVAIL_CLIENT_SECRET", raising=False)
    with pytest.raises(SourceIndisponible, match="identifiants"):
        lire_identifiants(tmp_path / ".env")
    (tmp_path / ".env").write_text("# commentaire\nFRANCETRAVAIL_CLIENT_ID='a'\nFRANCETRAVAIL_CLIENT_SECRET=b\n")
    assert lire_identifiants(tmp_path / ".env") == ("a", "b")


@pytest.mark.parametrize(("codes", "appels"), [([503, 429, 200], 3), ([403], 1), ([500] * 9, 5)])
def test_nouveaux_essais(codes, appels):
    recus = []

    def repondre(_requete):
        recus.append(1)
        return httpx.Response(codes[len(recus) - 1])

    with client_http(transport=httpx.MockTransport(repondre)) as client:
        if codes[-1] == 200:
            assert demander(client, "GET", "https://x", nom="Site").status_code == 200
        else:
            with pytest.raises(SourceIndisponible, match="Site a répondu par une erreur"):
                demander(client, "GET", "https://x", nom="Site")
    assert len(recus) == appels


def test_html_en_texte():
    assert html_en_texte("<p>Missions :</p><ul><li>Un</li><li>Deux</li></ul>") == "Missions :\n• Un\n• Deux"
    assert html_en_texte("") is None


def test_sources_actives():
    config = analyser('[metiers]\nintitules = ["comptable"]\n[sources]\nwttj = false\n'
                      '[[entreprises]]\nnom = "Bâti"\nplateforme = "lever"\nidentifiant = "bati"\n')
    assert [s.nom for s in sources_actives(config)] == ["France Travail (EURES)", "Bâti"]


def eures_corps(requete):
    import json
    return json.loads(requete.content)


def eures_id(reference: str) -> str:
    import base64
    return base64.b64encode(f"{reference} 9".encode()).decode().rstrip("=")


def test_offre_par_defaut_est_complete():
    assert Offre("a", "b", "c", "d").complete

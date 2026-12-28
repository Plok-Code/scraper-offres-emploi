import dataclasses

import httpx
import pytest

from app import base, collecte
from app.lieux import Lieu, situer
from app.sources import Offre, SourceIndisponible
from app.sources.commun import client_http

TEXTE = ("Au sein de notre entreprise du bâtiment vous assurez le suivi administratif des chantiers, la facturation, "
         "les commandes, le classement, l'accueil téléphonique, les plannings, les déclarations de sous-traitance")


def offre(cle="ft:1", **champs) -> Offre:
    defaut = {"source": "France Travail", "titre": "Assistante travaux", "entreprise": None, "description": TEXTE,
              "url": f"https://exemple.fr/{cle}", "lieu": situer("Laon", "02"), "contrat": "CDI",
              "publiee_le": "2026-12-20"}
    return Offre(cle=cle, **(defaut | champs))


def ajouter(config, *offres):
    with base.connexion() as b:
        resultats = [base.enregistrer(b, config, o) for o in offres]
        base.marquer_doublons(b)
    return resultats


def ligne(cle="ft:1"):
    with base.connexion() as b:
        return b.execute("SELECT * FROM offres WHERE cle = ?", (cle,)).fetchone()


class FausseSource:
    nom = "Source"

    def __init__(self, *offres, erreur=None):
        self.offres, self.erreur = offres, erreur

    def chercher(self, _config, _suivre):
        yield from self.offres
        if self.erreur:
            raise self.erreur


@pytest.fixture
def sources(monkeypatch):
    def installer(*liste, page=404):
        monkeypatch.setattr(collecte, "sources_actives", lambda _c: liste)
        transport = httpx.MockTransport(lambda _r: httpx.Response(page, text="<html></html>"))
        monkeypatch.setattr(collecte, "client_http", lambda **o: client_http(transport=transport, **o))
    return installer


def test_le_suivi_survit_aux_mises_a_jour(config):
    assert ajouter(config, offre()) == [(True, True)]
    base.suivre(ligne()["id"], statut="Postulé", notes="Appelé lundi")
    assert ajouter(config, offre(titre="Assistante travaux H/F", salaire="2 000 €")) == [(True, False)]
    apres = ligne()
    assert (apres["statut"], apres["notes"], apres["salaire"]) == ("Postulé", "Appelé lundi", "2 000 €")
    assert apres["date_candidature"]


def test_une_offre_suivie_reste_visible_meme_ecartee_ou_retiree(config):
    ajouter(config, offre())
    base.suivre(ligne()["id"], statut="Entretien")
    base.retrier(dataclasses.replace(config, intitules=["comptable"], empreinte="autre"))
    assert not ligne()["gardee"]
    assert base.lister(suivi="candidatures")[1] == 1


def test_changer_les_reglages_refait_le_tri(config):
    ajouter(config, offre(), offre("ft:2", titre="Comptable", entreprise="Autre"))
    base.retrier(config)
    assert base.lister(suivi="toutes")[1] == 1
    assert base.retrier(dataclasses.replace(config, intitules=["comptable"], empreinte="autre"))
    assert [o["titre"] for o in base.lister(suivi="toutes")[0]] == ["Comptable"]
    assert not base.retrier(dataclasses.replace(config, intitules=["comptable"], empreinte="autre"))


def test_les_details_deja_lus_ne_sont_pas_perdus(config):
    ajouter(config, offre(salaire="2 000 €", duree="6 mois"))
    ajouter(config, offre(lieu=Lieu(departement="02"), complete=False))
    apres = ligne()
    assert (apres["ville"], apres["salaire"], apres["complete"]) == ("Laon", "2 000 €", 1)


def test_doublons(config):
    autre = "Cabinet d'architecture : " + " ".join(f"mission{chr(97 + i)}" for i in range(20)) + " chantier"
    ajouter(config, offre("ft:1"), offre("ft:2", titre="ASSISTANT TRAVAUX (H/F)", description=TEXTE + " en équipe"),
            offre("ft:3", description=autre), offre("ft:4", lieu=situer("Reims", "51")))
    assert ligne("ft:2")["doublon_de"] == ligne("ft:1")["id"]
    assert ligne("ft:3")["doublon_de"] is None
    assert ligne("ft:4")["doublon_de"] is None
    assert base.lister()[1] == 3


def test_le_double_deja_suivi_est_celui_qui_reste(config):
    ajouter(config, offre("ft:1"), offre("ft:2", lieu=situer("Reims", "51")))
    base.suivre(ligne("ft:2")["id"], statut="Postulé")
    ajouter(config, offre("ft:2"))
    assert ligne("ft:1")["doublon_de"] == ligne("ft:2")["id"]


def test_filtres_et_tri(config):
    ajouter(config, offre("ft:1", contrat="CDD"), offre("ft:2", lieu=situer("Reims", "51"), entreprise="100 % Bâti"),
            offre("ft:3", lieu=Lieu(departement="60")))
    assert [o["cle"] for o in base.lister(tri="proches")[0]] == ["ft:1", "ft:2", "ft:3"]
    assert base.lister(contrat="CDD")[1] == 1
    assert base.lister(departement="51")[1] == 1
    assert base.lister(distance_max=10)[1] == 1
    assert base.lister(texte="100 %")[1] == 1
    assert base.lister(texte="_")[1] == 0
    assert base.lister(limite=2, debut=2)[1] == 3


def test_suivi_refuse_les_valeurs_inconnues(config):
    ajouter(config, offre())
    with pytest.raises(ValueError, match="statut"):
        base.suivre(ligne()["id"], statut="N'importe")
    with pytest.raises(ValueError, match="isoformat"):
        base.suivre(ligne()["id"], date_relance="demain")
    with pytest.raises(ValueError, match="champ"):
        base.suivre(ligne()["id"], titre="x")


def test_collecte_complete(config, sources):
    sources(FausseSource(offre("a"), offre("a"), offre("b", titre="Assistante commerciale"),
                         offre("c", titre="Infirmier"), offre("d", lieu=situer("Lyon", "69"))))
    etat = collecte.collecter(config)
    assert (etat.nouvelles, etat.erreurs, etat.en_cours) == (1, [], False)
    assert ligne("a")["gardee"] == 1
    assert ligne("b")["raison"] == "intitulé différent"
    assert ligne("c") is None  # sans rapport
    assert ligne("d") is None  # autre département
    assert base.derniere_collecte()


def test_une_source_en_panne_n_arrete_pas_les_autres(config, sources):
    sources(FausseSource(offre("a"), erreur=SourceIndisponible("Site en panne.")),
            FausseSource(erreur=KeyError("x")), FausseSource(offre("b", lieu=situer("Reims", "51"))))
    etat = collecte.collecter(config)
    assert etat.nouvelles == 2
    assert etat.erreurs[0] == "Site en panne."
    assert "erreur inattendue (KeyError)" in etat.erreurs[1]
    assert [bool(l["erreur"]) for l in base.dernier_bilan()] == [True, True, False]


@pytest.mark.parametrize(("code", "retiree"), [(404, True), (410, True), (200, False), (403, False)])
def test_offre_disparue_verifiee_sur_sa_page(config, sources, code, retiree):
    ajouter(config, offre())
    with base.connexion() as b:
        b.execute("UPDATE offres SET derniere_vue = '2026-01-01T00:00:00'")
    sources(FausseSource(), page=code)
    collecte.collecter(config)
    assert bool(ligne()["retiree_le"]) is retiree


def test_offre_incomplete_retiree_si_sa_page_n_existe_plus(config, sources):
    sources(FausseSource(offre("a", lieu=Lieu(departement="02"), complete=False)), page=404)
    assert collecte.collecter(config).nouvelles == 0
    assert ligne("a")["retiree_le"]


def test_offre_revenue_est_de_nouveau_visible(config):
    ajouter(config, offre())
    with base.connexion() as b:
        b.execute("UPDATE offres SET retiree_le = '2026-12-01'")
    ajouter(config, offre())
    assert base.lister()[1] == 1

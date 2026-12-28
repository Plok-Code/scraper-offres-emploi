"""Sites de recrutement d'entreprises, via le flux public de leur plateforme."""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator

import httpx

from app.config import Config, Entreprise
from app.lieux import situer
from app.sources.commun import Offre, client_http, date_iso, demander, html_en_texte, lire_json
from app.tri import contrat_normalise, intitule_reconnu


def _smartrecruiters(client: httpx.Client, e: Entreprise, config: Config) -> Iterator[Offre]:
    base = f"https://api.smartrecruiters.com/v1/companies/{e.identifiant}/postings"
    debut, total = 0, 1
    while debut < total:
        donnees = lire_json(demander(client, "GET", base, nom=e.nom,
                                     params={"country": "fr", "limit": 100, "offset": debut}), e.nom)
        total = donnees.get("totalFound") or 0
        for brut in donnees.get("content") or []:
            titre, lieu = (brut.get("name") or "").strip(), brut.get("location") or {}
            if not titre:
                continue
            offre = Offre(
                cle=f"smartrecruiters:{brut['id']}", source=e.nom, titre=titre, entreprise=e.nom,
                url=f"https://jobs.smartrecruiters.com/{e.identifiant}/{brut['id']}",
                lieu=situer(lieu.get("city"), None, lieu.get("postalCode"),
                            _nombre(lieu.get("latitude")), _nombre(lieu.get("longitude"))),
                contrat=contrat_normalise((brut.get("typeOfEmployment") or {}).get("id"), titre),
                publiee_le=date_iso(brut.get("releasedDate")),
            )
            # La description demande un appel de plus : seulement si l'offre peut convenir.
            if intitule_reconnu(titre, config.intitules) and config.zone.refuse(offre.lieu) is None:
                detail = lire_json(demander(client, "GET", f"{base}/{brut['id']}", nom=e.nom), e.nom)
                sections = ((detail.get("jobAd") or {}).get("sections") or {}).values()
                offre.description = html_en_texte(
                    "".join(f"<h3>{s.get('title') or ''}</h3>{s.get('text') or ''}" for s in sections))
                time.sleep(0.2)
            yield offre
        debut += 100


def _lever(client: httpx.Client, e: Entreprise, config: Config) -> Iterator[Offre]:
    url = f"https://api.lever.co/v0/postings/{e.identifiant}"
    for brut in lire_json(demander(client, "GET", url, nom=e.nom, params={"mode": "json"}), e.nom):
        titre, categories = (brut.get("text") or "").strip(), brut.get("categories") or {}
        if titre and (brut.get("country") or "FR") == "FR":
            yield Offre(
                cle=f"lever:{brut['id']}", source=e.nom, titre=titre, entreprise=e.nom,
                url=brut["hostedUrl"], lieu=situer((categories.get("location") or "").split(",")[0]),
                contrat=contrat_normalise(categories.get("commitment"), titre),
                description=html_en_texte(brut.get("descriptionPlain")),
                publiee_le=date_iso(brut.get("createdAt")))


def _greenhouse(client: httpx.Client, e: Entreprise, config: Config) -> Iterator[Offre]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{e.identifiant}/jobs"
    donnees = lire_json(demander(client, "GET", url, nom=e.nom, params={"content": "true"}), e.nom)
    for brut in donnees.get("jobs") or []:
        titre = (brut.get("title") or "").strip()
        lieu = situer(((brut.get("location") or {}).get("name") or "").split(",")[0])
        if titre and lieu.departement:  # sans commune française reconnue : poste à l'étranger
            yield Offre(
                cle=f"greenhouse:{brut['id']}", source=e.nom, titre=titre, entreprise=e.nom,
                url=brut["absolute_url"], lieu=lieu, contrat=contrat_normalise(None, titre),
                description=html_en_texte(brut.get("content")),
                publiee_le=date_iso(brut.get("first_published") or brut.get("updated_at")))


def _workable(client: httpx.Client, e: Entreprise, config: Config) -> Iterator[Offre]:
    url = f"https://apply.workable.com/api/v1/widget/accounts/{e.identifiant}"
    donnees = lire_json(demander(client, "GET", url, nom=e.nom, params={"details": "true"}), e.nom)
    for brut in donnees.get("jobs") or []:
        titre = (brut.get("title") or "").strip()
        if titre and brut.get("country") == "France":
            yield Offre(
                cle=f"workable:{brut['shortcode']}", source=e.nom, titre=titre, entreprise=e.nom,
                url=brut["url"], lieu=situer(brut.get("city")),
                contrat=contrat_normalise(brut.get("employment_type"), titre),
                description=html_en_texte(brut.get("description")),
                publiee_le=date_iso(brut.get("published_on")))


_LECTEURS = {"smartrecruiters": _smartrecruiters, "lever": _lever,
             "greenhouse": _greenhouse, "workable": _workable}


def _nombre(valeur) -> float | None:
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return None


class SiteEntreprise:
    def __init__(self, entreprise: Entreprise):
        self.entreprise = entreprise
        self.nom = entreprise.nom

    def chercher(self, config: Config, suivre: Callable[[str], None]) -> Iterator[Offre]:
        suivre("lecture des offres")
        with client_http(headers={"Accept": "application/json"}) as client:
            yield from _LECTEURS[self.entreprise.plateforme](client, self.entreprise, config)

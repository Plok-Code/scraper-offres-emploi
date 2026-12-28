"""Welcome to the Jungle, via son moteur de recherche public (Algolia).

La clé ci-dessous est celle que le site envoie à tous les navigateurs : elle ne donne
accès qu'à la recherche. Si le site la change, la source affiche une erreur claire.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator

from app.config import Config
from app.lieux import Lieu, departements, situer
from app.sources.commun import Offre, client_http, date_iso, demander, html_en_texte, lire_json, nom_entreprise
from app.texte import decouper, formes, sans_accents
from app.tri import contrat_normalise

SITE = "https://www.welcometothejungle.com"
RECHERCHE = "https://csekhvms53-dsn.algolia.net/1/indexes/wttj_jobs_production_fr/query"
ENTETES = {
    "x-algolia-application-id": "CSEKHVMS53",
    "x-algolia-api-key": "4bd8f6215d0cc52b26430765769e65a0",
    "Referer": f"{SITE}/", "Origin": SITE,
}
CONTRATS = {"full_time": "CDI", "part_time": "CDI", "temporary": "CDD", "internship": "Stage",
            "apprenticeship": "Alternance", "professional_training": "Alternance",
            "freelance": "Indépendant", "vie": "CDD"}
PAR_PAGE = 100
PAGES_MAX = 10


def _code_departement(nom: str | None) -> str | None:
    cle = sans_accents(nom or "").lower()
    return next((d.code for d in departements().values() if sans_accents(d.nom).lower() == cle), None)


def lire_offre(brut: dict, config: Config) -> Offre | None:
    titre, slug = (brut.get("name") or "").strip(), brut.get("slug")
    organisation = brut.get("organization") or {}
    if not titre or not slug or not brut.get("objectID") or not organisation.get("slug"):
        return None
    # Une offre peut avoir plusieurs bureaux : on garde le premier situé dans la zone.
    lieux = [situer(b.get("city"), _code_departement(b.get("district")))
             for b in brut.get("offices") or [] if b.get("country_code") == "FR"]
    lieu = next((x for x in lieux if config.zone.refuse(x) is None), lieux[0] if lieux else Lieu())
    description = "\n\n".join(filter(None, (
        brut.get("summary"),
        "\n".join(f"• {m}" for m in brut.get("key_missions") or [] if isinstance(m, str)),
        html_en_texte(brut.get("profile")))))
    bas, haut = brut.get("salary_minimum"), brut.get("salary_maximum")
    salaire = None
    if bas == haut:
        haut = None
    if bas or haut:
        periode = {"yearly": "par an", "monthly": "par mois", "daily": "par jour",
                   "hourly": "de l'heure"}.get(brut.get("salary_period") or "", "")
        montants = " à ".join(f"{m:,.0f}".replace(",", " ") for m in (bas, haut) if m)
        salaire = f"{montants} € {periode}".strip()
    return Offre(
        cle=f"wttj:{brut['objectID']}",
        source="Welcome to the Jungle",
        titre=titre,
        url=f"{SITE}/fr/companies/{organisation['slug']}/jobs/{slug}",
        entreprise=nom_entreprise(organisation.get("name")),
        lieu=lieu,
        contrat=contrat_normalise(CONTRATS.get(brut.get("contract_type") or ""), titre),
        salaire=salaire,
        description=description or None,
        publiee_le=date_iso(brut.get("published_at")),
    )


def recherches(intitules: list[str]) -> list[str]:
    """Chaque intitulé au masculin et au féminin : le moteur ne rapproche pas les deux."""
    resultat: dict[str, None] = {}
    for intitule in intitules:
        premier, *suite = decouper(intitule)
        for forme in formes(premier):
            resultat[sans_accents(" ".join([forme, *suite])).lower()] = None
    return list(resultat)


class Wttj:
    nom = "Welcome to the Jungle"

    def chercher(self, config: Config, suivre: Callable[[str], None]) -> Iterator[Offre]:
        cercle = config.zone.cercle()
        with client_http(headers=ENTETES) as client:
            questions = recherches(config.intitules)
            for numero, question in enumerate(questions, 1):
                suivre(f"recherche {numero}/{len(questions)}")
                for page in range(PAGES_MAX):
                    corps = {"query": question, "hitsPerPage": PAR_PAGE, "page": page,
                             "filters": "offices.country_code:FR"}
                    if cercle:
                        corps["aroundLatLng"] = f"{cercle[0]},{cercle[1]}"
                        corps["aroundRadius"] = max(int(cercle[2] * 1000), 1000)
                    donnees = lire_json(demander(client, "POST", RECHERCHE, nom=self.nom, json=corps), self.nom)
                    for brut in donnees.get("hits") or []:
                        offre = lire_offre(brut, config)
                        if offre:
                            yield offre
                    time.sleep(0.3)
                    if page + 1 >= (donnees.get("nbPages") or 0):
                        break

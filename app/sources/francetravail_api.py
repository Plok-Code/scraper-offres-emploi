"""API officielle « Offres d'emploi v2 » de France Travail (facultative).

L'accès est réservé aux organismes autorisés :
https://www.data.gouv.fr/dataservices/api-recherche-doffres-demploi
EURES donne les mêmes offres sans clé ; cette source évite seulement de lire une page
par offre. Identifiants : fichier .env (voir .env.exemple) ou variables d'environnement.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from app.config import RACINE, Config
from app.lieux import departements, situer
from app.sources.commun import (
    Offre,
    SourceIndisponible,
    client_http,
    date_iso,
    demander,
    lire_json,
    nom_entreprise,
)
from app.sources.eures import PAGE_OFFRE, salaire_lisible
from app.texte import aerer
from app.tri import contrat_normalise

JETON = "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
RECHERCHE = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
PAR_PAGE = 150
PLAFOND = 1150  # limite de l'API par recherche


def lire_identifiants(fichier: Path = RACINE / ".env") -> tuple[str, str]:
    valeurs: dict[str, str] = {}
    if fichier.exists():
        for ligne in fichier.read_text(encoding="utf-8-sig").splitlines():
            if "=" in ligne and not ligne.lstrip().startswith("#"):
                cle, valeur = ligne.split("=", 1)
                valeurs[cle.strip()] = valeur.strip().strip("\"'")
    identifiant, secret = (os.environ.get(c) or valeurs.get(c, "") for c in
                           ("FRANCETRAVAIL_CLIENT_ID", "FRANCETRAVAIL_CLIENT_SECRET"))
    if not identifiant or not secret:
        raise SourceIndisponible("API France Travail : identifiants absents du fichier .env.")
    return identifiant, secret


def lire_offre(brut: dict) -> Offre | None:
    reference, titre = brut.get("id"), (brut.get("intitule") or "").strip()
    if not reference or not titre:
        return None
    lieu = brut.get("lieuTravail") or {}
    code, _, ville = (lieu.get("libelle") or "").partition(" - ")
    departement = code.strip() if code.strip() in departements() else None
    return Offre(
        cle=f"ft:{reference}",
        source="France Travail",
        titre=titre,
        url=PAGE_OFFRE + reference,
        entreprise=nom_entreprise((brut.get("entreprise") or {}).get("nom")),
        lieu=situer(ville or None, departement, lieu.get("codePostal"),
                    lieu.get("latitude"), lieu.get("longitude")),
        contrat=contrat_normalise(brut.get("typeContratLibelle") or brut.get("typeContrat"),
                                  f"{titre} {brut.get('natureContrat') or ''}"),
        salaire=salaire_lisible((brut.get("salaire") or {}).get("libelle") or ""),
        description=aerer(brut.get("description")) or None,
        publiee_le=date_iso(brut.get("dateCreation")),
    )


class FranceTravailApi:
    nom = "France Travail (API)"

    def chercher(self, config: Config, suivre: Callable[[str], None]) -> Iterator[Offre]:
        identifiant, secret = lire_identifiants()
        toutes = len(config.zone.departements) == len(departements())
        # L'API accepte cinq départements au plus par recherche.
        codes = sorted(config.zone.departements)
        zones = [None] if toutes else [",".join(codes[i:i + 5]) for i in range(0, len(codes), 5)]
        total = len(config.intitules) * len(zones)
        with client_http(headers={"Accept": "application/json"}) as client:
            reponse = demander(client, "POST", JETON, nom=self.nom, params={"realm": "/partenaire"}, data={
                "grant_type": "client_credentials", "client_id": identifiant,
                "client_secret": secret, "scope": "api_offresdemploiv2 o2dsoffre"})
            client.headers["Authorization"] = f"Bearer {lire_json(reponse, self.nom)['access_token']}"
            numero = 0
            for intitule in config.intitules:
                for zone in zones:
                    numero += 1
                    suivre(f"recherche {numero}/{total}")
                    for debut in range(0, PLAFOND, PAR_PAGE):
                        parametres = {"motsCles": intitule,
                                      "range": f"{debut}-{min(debut + PAR_PAGE, PLAFOND) - 1}"}
                        if zone:
                            parametres["departement"] = zone
                        reponse = demander(client, "GET", RECHERCHE, nom=self.nom,
                                           acceptes=(200, 204, 206), params=parametres)
                        brutes = lire_json(reponse, self.nom).get("resultats", []) if reponse.content else []
                        yield from filter(None, map(lire_offre, brutes))
                        time.sleep(0.15)
                        if len(brutes) < PAR_PAGE:
                            break

"""Ce que partagent toutes les sources : le format d'une offre et les appels réseau."""
from __future__ import annotations

import html
import logging
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from bs4 import BeautifulSoup

from app.config import Config
from app.lieux import Lieu
from app.texte import aerer

journal = logging.getLogger("scraper")

AGENT = "scraper-offres-emploi/1.0 (recherche d'emploi personnelle)"
ESSAIS = 5
ATTENTE_MAX = 30.0


class SourceIndisponible(Exception):
    """La source n'a pas répondu correctement. Le message est affiché tel quel."""

    numero = 0  # recherche concernée, pour les sources qui en font plusieurs


@dataclass
class Offre:
    cle: str                    # identifiant stable, ex. "ft:217PDKT"
    source: str
    titre: str
    url: str
    entreprise: str | None = None
    lieu: Lieu = field(default_factory=Lieu)
    contrat: str | None = None  # valeur de config.CONTRATS
    duree: str | None = None
    salaire: str | None = None
    description: str | None = None
    publiee_le: str | None = None  # AAAA-MM-JJ
    complete: bool = True       # False : la page de détail peut encore apporter la commune


class Source(Protocol):
    nom: str

    def chercher(self, config: Config, suivre: Callable[[str], None]) -> Iterator[Offre]:
        """Produit les offres une à une. Lève SourceIndisponible si la lecture est incomplète."""
        ...


def client_http(**options: Any) -> httpx.Client:
    entetes = {"User-Agent": AGENT, "Accept-Language": "fr-FR,fr;q=0.9"} | options.pop("headers", {})
    return httpx.Client(headers=entetes, timeout=httpx.Timeout(45.0, connect=10.0),
                        follow_redirects=True, **options)


def _attente(reponse: httpx.Response | None, essai: int) -> float:
    if reponse is not None:
        demandee = reponse.headers.get("retry-after", "")
        if demandee.isdigit():
            return min(float(demandee), ATTENTE_MAX)
    return min(2.0 ** (essai + 1), ATTENTE_MAX)


def demander(client: httpx.Client, methode: str, url: str, *, nom: str,
             acceptes: tuple[int, ...] = (200,),
             passagere: Callable[[httpx.Response], bool] = lambda reponse: False,
             **options: Any) -> httpx.Response:
    """Appel réseau patient : réessaie si le site est surchargé, explique s'il refuse.

    `passagere` reconnaît une erreur temporaire que le site signale avec un code définitif.
    """
    probleme = "ne répond pas"
    for essai in range(ESSAIS):
        reponse = None
        try:
            reponse = client.request(methode, url, **options)
        except httpx.TransportError as e:
            probleme = "ne répond pas (vérifiez la connexion internet)"
            journal.info("%s : %s, essai %d", nom, type(e).__name__, essai + 1)
        else:
            if reponse.status_code in acceptes:
                return reponse
            probleme = f"a répondu par une erreur (code {reponse.status_code})"
            journal.info("%s : code %d, essai %d", nom, reponse.status_code, essai + 1)
            if reponse.status_code != 429 and reponse.status_code < 500 and not passagere(reponse):
                break
        if essai < ESSAIS - 1:
            time.sleep(_attente(reponse, essai))
    raise SourceIndisponible(f"{nom} {probleme}.")


def lire_json(reponse: httpx.Response, nom: str) -> Any:
    try:
        return reponse.json()
    except ValueError as e:
        raise SourceIndisponible(f"{nom} a renvoyé une réponse illisible.") from e


def html_en_texte(contenu: str | None) -> str | None:
    if not contenu:
        return None
    if "&lt;" in contenu and "<" not in contenu:
        contenu = html.unescape(contenu)
    if "<" not in contenu:
        return aerer(html.unescape(contenu)) or None
    soupe = BeautifulSoup(contenu, "html.parser")
    for element in soupe.find_all("li"):
        element.insert_before("\n• ")
    for element in soupe.find_all(["p", "br", "div", "ul", "ol", "h1", "h2", "h3", "h4"]):
        element.insert_after("\n")
    texte = re.sub(r"\n\s*•\s*\n+\s*", "\n• ", soupe.get_text())
    return re.sub(r"\n+(?=• )", "\n", aerer(texte)) or None


def date_iso(valeur: Any) -> str | None:
    """Date AAAA-MM-JJ depuis un horodatage en millisecondes ou un texte ISO."""
    if isinstance(valeur, (int, float)) and valeur > 0:
        return datetime.fromtimestamp(valeur / 1000, tz=UTC).date().isoformat()
    if isinstance(valeur, str) and re.match(r"\d{4}-\d{2}-\d{2}", valeur):
        return valeur[:10]
    return None


def nom_entreprise(nom: str | None) -> str | None:
    nom = (nom or "").strip()
    return None if not nom or nom.lower() in ("non renseigné", "non renseigne", "confidentiel") else nom

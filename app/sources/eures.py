"""EURES, le portail emploi européen : offres de France Travail et de ses partenaires.

Fonctionnement de la recherche (constaté le 28/12/2026) :
- les objets de `keywords` se cumulent (ET), les mots d'un même objet s'additionnent (OU) ;
- `TITLE` limite la recherche au titre ;
- la zone se donne par région européenne ; chaque offre porte le code de son département ;
- 50 offres au plus par page.

La commune n'y figure pas : elle est lue ensuite sur la page publique France Travail,
uniquement pour les offres gardées.
"""
from __future__ import annotations

import base64
import binascii
import html
import re
import time
import uuid
from collections.abc import Callable, Iterator

import httpx

from app.config import Config
from app.lieux import Lieu, departement_par_nuts, departements, situer
from app.sources.commun import (
    Offre,
    SourceIndisponible,
    client_http,
    date_iso,
    demander,
    lire_json,
    nom_entreprise,
)
from app.texte import aerer, decouper, formes, racine, racines, sans_accents
from app.tri import contrat_normalise

RECHERCHE = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"
PAGE_OFFRE = "https://candidat.francetravail.fr/offres/recherche/detail/"
PAR_PAGE = 50
PAGES_MAX = 100
PAUSE = 1.0
CONTRATS = {"directhire": "CDI", "temporary": "CDD", "apprenticeship": "Alternance",
            "seasonal": "Saisonnier", "selfemployed": "Indépendant", "internship": "Stage",
            "traineeship": "Stage"}


def _mot_cle(mots: list[str], champ: str) -> dict[str, str]:
    toutes = dict.fromkeys(forme for mot in mots for forme in formes(mot))
    return {"keyword": " ".join(toutes), "specificSearchCode": champ}


def recherches(config: Config) -> list[list[dict[str, str]]]:
    """Regroupe les intitulés par premier mot, pour envoyer peu de recherches.

    « assistante travaux » + « assistante chantier » deviennent :
    titre contient assistante ET (travaux OU chantier). Le tri fin est fait ensuite,
    secteur compris : le demander à EURES rend chaque page bien plus lente.
    """
    groupes: dict[str, dict] = {}
    for intitule in config.intitules:
        mots = decouper(intitule)
        groupe = groupes.setdefault(racine(sans_accents(mots[0]).lower()),
                                    {"premiers": [], "suites": [], "seul": False})
        groupe["premiers"].append(mots[0])
        groupe["suites"].extend(mots[1:])
        groupe["seul"] = groupe["seul"] or len(racines(intitule)) == 1

    resultat = []
    for groupe in groupes.values():
        criteres = [_mot_cle(groupe["premiers"], "TITLE")]
        if groupe["suites"] and not groupe["seul"]:
            criteres.append(_mot_cle(groupe["suites"], "TITLE"))
        resultat.append(criteres)
    return resultat


def critere_secteur(config: Config) -> list[dict[str, str]]:
    """Un mot par expression suffit à la trouver : « génie civil » → « génie »."""
    mots = [max(decouper(expression) or [expression], key=len) for expression in config.secteur]
    return [_mot_cle(mots, "EVERYWHERE")] if mots else []


def _corps(criteres: list[dict[str, str]], regions: list[str], page: int) -> dict:
    return {
        "resultsPerPage": PAR_PAGE, "page": page, "sortSearch": "MOST_RECENT",
        "keywords": criteres, "publicationPeriod": None, "occupationUris": [], "skillUris": [],
        "requiredExperienceCodes": [], "positionScheduleCodes": [], "sectorCodes": [],
        "educationAndQualificationLevelCodes": [], "positionOfferingCodes": [],
        "locationCodes": regions, "euresFlagCodes": [], "otherBenefitsCodes": [],
        "requiredLanguages": [], "minNumberPost": None, "sessionId": uuid.uuid4().hex,
        "requestLanguage": "fr",
    }


def reference_france_travail(identifiant: str) -> str | None:
    """L'identifiant EURES contient la référence d'origine : « MjE3UERLVCA5 » → « 217PDKT »."""
    try:
        clair = base64.b64decode(identifiant + "=" * (-len(identifiant) % 4)).decode("ascii")
    except (binascii.Error, UnicodeDecodeError):
        return None
    trouve = re.fullmatch(r"([0-9A-Z]{5,12}) 9", clair)  # 9 = France Travail
    return trouve.group(1) if trouve else None


def lire_offre(brut: dict) -> Offre | None:
    titre = (brut.get("title") or "").strip()
    identifiant = brut.get("id") or ""
    if not titre or not identifiant:
        return None
    reference = reference_france_travail(identifiant)
    codes = (brut.get("locationMap") or {}).get("FR") or []
    departement = next((departement_par_nuts()[c.upper()] for c in codes
                        if c and c.upper() in departement_par_nuts()), None)
    return Offre(
        cle=f"ft:{reference}" if reference else f"eures:{identifiant}",
        source="France Travail" if reference else "EURES",
        titre=titre,
        url=PAGE_OFFRE + reference if reference
        else f"https://europa.eu/eures/portal/jv-se/jv-details/{identifiant}?lang=fr",
        entreprise=nom_entreprise((brut.get("employer") or {}).get("name")),
        lieu=Lieu(departement=departement),
        contrat=contrat_normalise(CONTRATS.get(brut.get("positionOfferingCode") or ""), titre),
        description=aerer(html.unescape(brut.get("description") or "")) or None,
        publiee_le=date_iso(brut.get("creationDate")),
        complete=reference is None,
    )


def _surcharge(reponse: httpx.Response) -> bool:
    """EURES répond « 400 RESOURCE_UNAVAILABLE » quand il est momentanément surchargé."""
    return reponse.status_code == 400 and "RESOURCE_UNAVAILABLE" in reponse.text


class Eures:
    nom = "France Travail (EURES)"

    def chercher(self, config: Config, suivre: Callable[[str], None]) -> Iterator[Offre]:
        toutes = len(config.zone.departements) == len(departements())
        regions = ["fr"] if toutes else config.zone.regions_nuts
        listes, secteur = recherches(config), critere_secteur(config)
        echecs: list[SourceIndisponible] = []
        with client_http(headers={"Accept": "application/json"}) as client:
            for numero, criteres in enumerate(listes, 1):
                try:
                    yield from self._une_recherche(client, criteres, secteur, regions,
                                                   lambda m, n=numero: suivre(f"recherche {n}/{len(listes)}, {m}"))
                except SourceIndisponible as e:
                    # Une recherche ratée n'empêche pas les autres ; deux de suite, le site est en panne.
                    if echecs and echecs[-1].numero == numero - 1:
                        raise
                    e.numero = numero
                    echecs.append(e)
                time.sleep(PAUSE)
        if echecs:
            raise SourceIndisponible(f"{echecs[0]} Une partie des offres peut manquer.")

    def _une_recherche(self, client: httpx.Client, criteres: list[dict[str, str]],
                       secteur: list[dict[str, str]], regions: list[str],
                       suivre: Callable[[str], None]) -> Iterator[Offre]:
        page = pages = 1
        while page <= pages:
            if page > PAGES_MAX:
                raise SourceIndisponible(f"EURES : plus de {PAGES_MAX * PAR_PAGE} résultats, trop pour tout "
                                         "lire. Précisez les intitulés ou réduisez la zone dans config.toml.")
            suivre(f"page {page}" + (f"/{pages}" if pages > 1 else ""))
            reponse = demander(client, "POST", RECHERCHE, nom="EURES", passagere=_surcharge,
                               json=_corps(criteres, regions, page))
            donnees = lire_json(reponse, "EURES")
            brutes, total = donnees.get("jvs"), donnees.get("numberRecords")
            if brutes is None or total is None:
                raise SourceIndisponible("EURES a changé de format : la source est à mettre à jour.")
            if page == 1 and total > PAGES_MAX * PAR_PAGE and secteur:  # trop pour tout lire : préciser
                criteres, secteur = criteres + secteur, []
                continue
            pages = -(-total // PAR_PAGE)
            yield from filter(None, map(lire_offre, brutes))
            page += 1
            time.sleep(PAUSE)


# ─── Page publique France Travail : commune, contrat exact, salaire ───────

_LIEU_TITRE = re.compile(r" - (\d{2,3}|2[AB]) - (.+?) - [0-9A-Z]{5,12} \| France Travail\s*$")
_LIEU_DESCRIPTION = re.compile(r"\s-\s(?:(?:\d{2,3}|2[AB]) - )?[^-]+(?:-[^-]+)* - [0-9A-Z]{5,12}\s*$")


def salaire_lisible(texte: str) -> str | None:
    """« Mensuel de 2300.0 Euros à 2500.0 Euros » → « 2 300 à 2 500 € par mois »."""
    if not re.search(r"\d", texte):
        return None  # « Selon profil », « Primes »… n'apprennent rien

    def montant(valeur: str) -> str:
        nombre = float(valeur)
        ecrit = f"{nombre:,.0f}" if nombre == int(nombre) else f"{nombre:,.2f}"
        return ecrit.replace(",", " ").replace(".", ",")

    trouve = re.match(r"(Annuel|Mensuel|Horaire) de ([\d.]+) Euros(?: à ([\d.]+) Euros)?", texte)
    if not trouve:
        return texte
    periode = {"Annuel": "par an", "Mensuel": "par mois", "Horaire": "de l'heure"}[trouve.group(1)]
    montants = dict.fromkeys(montant(v) for v in trouve.groups()[1:] if v)
    reste = texte[trouve.end():].strip(" ,;-")
    return f"{' à '.join(montants)} € {periode}" + (f" {reste}" if reste else "")


def lire_page(offre: Offre, page: str) -> Offre:
    """Complète une offre avec le titre et le résumé de sa page France Travail."""
    trouve = re.search(r"<title>(.*?)</title>", page, re.S)
    titre = html.unescape(trouve.group(1)) if trouve else ""
    trouve = re.search(r'<meta content="([^"]*)" name="description"', page)
    resume = html.unescape(trouve.group(1)) if trouve else ""

    lieu = _LIEU_TITRE.search(titre)
    if lieu:
        nom = lieu.group(2)
        # « 02 - Aisne » : l'annonce ne précise que le département
        departement = departements().get(lieu.group(1))
        precis = not departement or sans_accents(nom).lower() != sans_accents(departement.nom).lower()
        offre.lieu = situer(nom if precis else None, lieu.group(1))

    # « Offre publiée hier - CDD - 6 Mois - Salaire : 2 000 € - 60 - Creil - 217PDKT »
    morceaux = [m.strip() for m in re.split(r" - |\n", resume)]
    if len(morceaux) > 1:
        contrat = contrat_normalise(morceaux[1], offre.titre)
        if contrat:
            offre.contrat = contrat
        if len(morceaux) > 2 and re.fullmatch(r"\d+ (?:Mois|Jour\(s\)|Semaine\(s\)|An\(s\))", morceaux[2], re.I):
            offre.duree = morceaux[2].replace("(s)", "s").lower()
    trouve = re.search(r"Salaire : (.+)", resume, re.S)
    if trouve:
        salaire = _LIEU_DESCRIPTION.sub("", " " + trouve.group(1).strip())
        offre.salaire = salaire_lisible(re.sub(r"\s+", " ", salaire).strip(" -"))
    offre.complete = True
    return offre


def completer(client: httpx.Client, offre: Offre) -> bool:
    """Lit la page de l'offre. Renvoie False si l'offre n'est plus en ligne."""
    reponse = demander(client, "GET", offre.url, nom="France Travail", acceptes=(200, 404, 410))
    if reponse.status_code != 200:
        return False
    lire_page(offre, reponse.text)
    return True

"""Communes, départements et distances. Tout est local : aucun appel réseau."""
from __future__ import annotations

import csv
import gzip
import io
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.texte import normaliser

DONNEES = Path(__file__).resolve().parent / "donnees"


@dataclass(frozen=True)
class Commune:
    nom: str
    departement: str
    latitude: float
    longitude: float
    population: int


@dataclass(frozen=True)
class Departement:
    code: str
    nom: str
    nuts: str  # code européen, ex. FRE21 pour l'Aisne

    @property
    def region_nuts(self) -> str:
        return self.nuts[:4].lower()


@dataclass(frozen=True)
class Lieu:
    ville: str | None = None
    departement: str | None = None
    latitude: float | None = None
    longitude: float | None = None


@lru_cache(maxsize=1)
def departements() -> dict[str, Departement]:
    with (DONNEES / "departements.csv").open(encoding="utf-8", newline="") as f:
        return {l["code"]: Departement(l["code"], l["nom"], l["nuts"]) for l in csv.DictReader(f)}


@lru_cache(maxsize=1)
def departement_par_nuts() -> dict[str, str]:
    return {d.nuts.upper(): d.code for d in departements().values()}


@lru_cache(maxsize=1)
def communes() -> list[Commune]:
    texte = gzip.decompress((DONNEES / "communes.csv.gz").read_bytes()).decode("utf-8")
    return [
        Commune(l["nom"], l["departement"], float(l["latitude"]), float(l["longitude"]),
                int(l["population"]))
        for l in csv.DictReader(io.StringIO(texte))
    ]


def cle_ville(nom: str | None) -> str:
    """« ST DENIS CEDEX 2 », « Saint-Denis » → même clé ; les arrondissements sont ignorés."""
    cle = normaliser(nom)
    cle = re.sub(r"\bcedex\b.*$", "", cle)
    cle = re.sub(r"\b\d+\s*(?:e|er|eme)?\s*(?:arrondissement)?\s*$", "", cle)
    cle = re.sub(r"\bst\b", "saint", cle)
    cle = re.sub(r"\bste\b", "sainte", cle)
    return re.sub(r"\s+", " ", cle).strip()


@lru_cache(maxsize=1)
def _index_communes() -> dict[str, list[Commune]]:
    index: dict[str, list[Commune]] = {}
    for commune in communes():
        index.setdefault(cle_ville(commune.nom), []).append(commune)
    for homonymes in index.values():
        homonymes.sort(key=lambda c: -c.population)
    return index


def _sans_article(cle: str) -> str:
    return re.sub(r"^(?:le|la|les|l) ", "", cle)


@lru_cache(maxsize=1)
def _index_sans_article() -> dict[tuple[str, str], Commune]:
    index: dict[tuple[str, str], Commune] = {}
    for commune in sorted(communes(), key=lambda c: c.population):
        index[_sans_article(cle_ville(commune.nom)), commune.departement] = commune
    return index


def trouver_commune(nom: str | None, departement: str | None = None) -> Commune | None:
    """Commune par son nom ; sans département, la plus peuplée des homonymes."""
    if not nom:
        return None
    cle = cle_ville(nom)
    homonymes = _index_communes().get(cle, [])
    if not departement:
        return homonymes[0] if homonymes else None
    exacte = next((c for c in homonymes if c.departement == departement), None)
    # France Travail écrit « Tronche » pour La Tronche, « Chapelle-Villars » pour La Chapelle-Villars.
    return exacte or _index_sans_article().get((_sans_article(cle), departement))


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance à vol d'oiseau."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0 * math.asin(math.sqrt(a))


@dataclass(frozen=True)
class Zone:
    """Zone de recherche : des départements, un rayon autour d'une ville, ou les deux."""

    departements: frozenset[str]
    centre: Commune | None = None
    rayon_km: float | None = None
    garder_au_dela: bool = False

    @classmethod
    def creer(cls, ville: Commune | None, rayon_km: float | None,
              codes: list[str], garder_au_dela: bool) -> Zone:
        if codes:
            retenus = frozenset(codes)
        elif ville and rayon_km:
            retenus = frozenset(
                c.departement for c in communes()
                if distance_km(ville.latitude, ville.longitude, c.latitude, c.longitude) <= rayon_km
            )
        else:
            retenus = frozenset(departements())
        return cls(retenus, ville, rayon_km, garder_au_dela)

    @property
    def regions_nuts(self) -> list[str]:
        return sorted({departements()[code].region_nuts for code in self.departements})

    def distance(self, lieu: Lieu) -> float | None:
        if self.centre is None or lieu.latitude is None or lieu.longitude is None:
            return None
        return distance_km(self.centre.latitude, self.centre.longitude, lieu.latitude, lieu.longitude)

    def cercle(self) -> tuple[float, float, float] | None:
        """Cercle (latitude, longitude, rayon en km) couvrant toute la zone, ou None (France)."""
        if len(self.departements) == len(departements()):
            return None
        points = [c for c in communes() if c.departement in self.departements]
        if self.centre:
            lat, lon = self.centre.latitude, self.centre.longitude
            if self.rayon_km and not self.garder_au_dela:
                return lat, lon, self.rayon_km
        else:
            lat = sum(c.latitude for c in points) / len(points)
            lon = sum(c.longitude for c in points) / len(points)
        return lat, lon, max(distance_km(lat, lon, c.latitude, c.longitude) for c in points)

    def refuse(self, lieu: Lieu) -> str | None:
        """Raison du refus, ou None si le lieu convient (ou n'est pas connu précisément)."""
        if lieu.departement and lieu.departement not in self.departements:
            return f"hors zone (département {lieu.departement})"
        distance = self.distance(lieu)
        if self.rayon_km and distance is not None and distance > self.rayon_km and not self.garder_au_dela:
            return f"hors zone ({distance:.0f} km de {self.centre.nom})"
        return None


def situer(ville: str | None, departement: str | None = None, code_postal: str | None = None,
           latitude: float | None = None, longitude: float | None = None) -> Lieu:
    """Complète un lieu à partir de ce que donne la source."""
    if not departement and code_postal and re.fullmatch(r"\d{5}", code_postal.strip()):
        cp = code_postal.strip()
        departement = cp[:3] if cp.startswith("97") else cp[:2]
        if departement == "20":
            departement = None  # Corse : 2A ou 2B, tranché par le nom de la commune
    commune = trouver_commune(ville, departement)
    if commune:
        return Lieu(commune.nom, commune.departement,
                    latitude if latitude is not None else commune.latitude,
                    longitude if longitude is not None else commune.longitude)
    if not departement and latitude is not None and longitude is not None:
        proche = min(communes(), key=lambda c: distance_km(latitude, longitude, c.latitude, c.longitude))
        if distance_km(latitude, longitude, proche.latitude, proche.longitude) <= 15:
            departement = proche.departement
    return Lieu(ville or None, departement, latitude, longitude)

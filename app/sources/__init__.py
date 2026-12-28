"""Les sources d'offres. Pour en ajouter une : une classe avec `nom` et `chercher`."""
from __future__ import annotations

from app.config import Config
from app.sources.commun import Offre, Source, SourceIndisponible
from app.sources.entreprises import SiteEntreprise
from app.sources.eures import Eures
from app.sources.francetravail_api import FranceTravailApi
from app.sources.wttj import Wttj

__all__ = ["Offre", "Source", "SourceIndisponible", "sources_actives"]


def sources_actives(config: Config) -> list[Source]:
    actives: list[Source] = []
    if config.francetravail_api:
        actives.append(FranceTravailApi())
    if config.eures:
        actives.append(Eures())
    if config.wttj:
        actives.append(Wttj())
    actives.extend(SiteEntreprise(e) for e in config.entreprises)
    return actives

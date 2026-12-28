"""Décide si une offre est gardée, et dit pourquoi elle ne l'est pas."""
from __future__ import annotations

from dataclasses import dataclass

from app.config import Config
from app.lieux import Lieu
from app.texte import expressions_trouvees, normaliser, racines, suite_de_racines


@dataclass(frozen=True)
class Verdict:
    gardee: bool
    raison: str | None = None   # pourquoi l'offre est écartée
    intitule: str | None = None  # intitulé de config.toml reconnu dans le titre


def contrat_normalise(libelle: str | None, titre: str = "") -> str | None:
    """Ramène les libellés des sources à un des types de config.CONTRATS.

    Le titre passe d'abord : beaucoup d'alternances sont publiées comme CDD.
    """
    t = f" {normaliser(titre)} "
    if any(m in t for m in (" alternance ", " alternant ", " alternante ", " apprentissage ",
                            " apprenti ", " apprentie ", " contrat pro ", " contrat de professionnalisation ")):
        return "Alternance"
    if any(m in t for m in (" stage ", " stagiaire ")):
        return "Stage"
    texte = f" {normaliser(libelle)} "
    for mots, contrat in (
        ((" apprenti", " professionnalisation ", " alternance ", " apprenticeship "), "Alternance"),
        ((" stage ", " stagiaire ", " intern ", " internship "), "Stage"),
        ((" cdi ", " duree indeterminee ", " permanent ", " full time ", " part time "), "CDI"),
        ((" interim", " mission interimaire "), "Intérim"),
        ((" saison", " seasonal "), "Saisonnier"),
        ((" cdd ", " duree determinee ", " temporary ", " contract ", " vie "), "CDD"),
        ((" independant ", " liberale ", " freelance ", " franchise ", " selfemployed "), "Indépendant"),
    ):
        if any(m in texte for m in mots):
            return contrat
    return None


def intitule_reconnu(titre: str, intitules: list[str]) -> str | None:
    """Intitulé dont tous les mots importants sont dans le titre ; le plus précis d'abord."""
    presentes = racines(titre)
    for intitule in sorted(intitules, key=lambda i: -len(racines(i))):
        if racines(intitule) <= presentes:
            return intitule
    return None


def a_un_rapport(titre: str, intitules: list[str]) -> bool:
    """Au moins un mot en commun : en dessous, l'offre n'est même pas montrée comme écartée."""
    presentes = racines(titre)
    return any(presentes & racines(i) for i in intitules)


def juger(config: Config, *, titre: str, entreprise: str | None, description: str | None,
          contrat: str | None, lieu: Lieu) -> Verdict:
    intitule = intitule_reconnu(titre, config.intitules)
    if intitule is None:
        return Verdict(False, "intitulé différent")

    exclus = expressions_trouvees(suite_de_racines(titre), config.exclure_du_titre)
    if exclus:
        return Verdict(False, f"titre exclu ({exclus[0]})", intitule)

    if config.secteur:
        texte = suite_de_racines(" . ".join(filter(None, (titre, entreprise, description))))
        if not expressions_trouvees(texte, config.secteur):
            return Verdict(False, "autre secteur", intitule)

    if config.contrats and contrat and contrat not in config.contrats:
        return Verdict(False, f"contrat {contrat}", intitule)

    refus = config.zone.refuse(lieu)
    if refus:
        return Verdict(False, refus, intitule)
    return Verdict(True, None, intitule)

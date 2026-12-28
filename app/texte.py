"""Comparaison d'intitulés français : accents, féminin/masculin, pluriel, écriture inclusive.

« Assistant(e) administratif(ve) travaux H/F » et « assistante travaux » doivent
se reconnaître sans que l'utilisateur ait à écrire toutes les variantes.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

# Terminaisons ajoutées par l'écriture inclusive : assistant(e), coordinateur/trice, chargé·e
_TERMINAISONS = (
    "atrice|trice|rice|euse|eure|iere|ière|ère|ere|ive|sse|lle|che|es|ne|ve|le|se|re|te|e|s"
)
_INCLUSIF_PARENTHESES = re.compile(rf"(?<=[^\W\d_])\s?\(-?(?:{_TERMINAISONS})\)", re.IGNORECASE)
_INCLUSIF_SEPARATEUR = re.compile(
    rf"(?<=[^\W\d_]{{3}})(?:[.·•‧/-](?:{_TERMINAISONS}))+(?![\w])", re.IGNORECASE
)

# Mots de liaison ignorés dans un intitulé
MOTS_VIDES = frozenset(
    "a au aux d de des du en et l la le les ou par pour sur un une h f hf fh x m w nb".split()
)

# Formes ramenées au masculin singulier. L'ordre compte (du plus long au plus court).
_FEMININS = (
    ("trice", "teur"), ("euse", "eur"), ("iere", "ier"), ("ienne", "ien"),
    ("ive", "if"), ("elle", "el"), ("onne", "on"),
)
# Mots en -elle / -ive / -onne… qui ne sont pas des féminins
_INVARIABLES = frozenset({"personne", "archive", "matrice", "vaisselle", "zone", "matiere"})


def sans_accents(texte: str) -> str:
    texte = texte.replace("œ", "oe").replace("Œ", "OE").replace("æ", "ae").replace("Æ", "AE")
    decompose = unicodedata.normalize("NFKD", texte)
    return "".join(c for c in decompose if not unicodedata.combining(c))


def normaliser(texte: str | None) -> str:
    """Minuscules, sans accents ni ponctuation ni marques inclusives."""
    if not texte:
        return ""
    texte = _INCLUSIF_PARENTHESES.sub("", texte)
    texte = _INCLUSIF_SEPARATEUR.sub("", texte)
    return re.sub(r"[^a-z0-9]+", " ", sans_accents(texte).lower()).strip()


@lru_cache(maxsize=20_000)
def racine(mot: str) -> str:
    """Forme commune d'un mot déjà normalisé : assistante, assistants → assistant."""
    if len(mot) <= 3 or mot.isdigit():
        return mot
    if mot.endswith("eaux"):
        return mot[:-1]
    if mot.endswith("aux"):
        return mot[:-3] + "al"
    if mot[-1] in "sx":
        mot = mot[:-1]
    if mot not in _INVARIABLES:
        for feminin, masculin in _FEMININS:
            if mot.endswith(feminin) and len(mot) > len(feminin) + 1:
                return mot[: -len(feminin)] + masculin
    mot = mot.rstrip("e") or mot
    if len(mot) > 4 and mot[-1] == mot[-2]:
        mot = mot[:-1]
    return mot


def mots_importants(texte: str | None) -> list[str]:
    """Mots d'un intitulé sans les mots de liaison, dans l'ordre et sans répétition."""
    return list(dict.fromkeys(m for m in normaliser(texte).split() if m not in MOTS_VIDES))


def racines(texte: str | None) -> frozenset[str]:
    return frozenset(racine(m) for m in mots_importants(texte))


def suite_de_racines(texte: str | None) -> str:
    """Texte complet réduit à ses racines, encadré d'espaces, pour chercher des expressions."""
    if not texte:
        return " "
    # Certaines sources collent les paragraphes : « …clientèle.Profil recherchéVous… »
    texte = re.sub(r"(?<=[a-zà-ÿ])(?=[A-ZÀ-Ý])", " ", texte)
    return " " + " ".join(racine(m) for m in normaliser(texte).split()) + " "


def expressions_trouvees(texte_racines: str, expressions: list[str]) -> list[str]:
    """Expressions présentes dans un texte passé par `suite_de_racines`."""
    trouvees = []
    for expression in expressions:
        cherchee = suite_de_racines(expression)
        if cherchee.strip() and cherchee in texte_racines:
            trouvees.append(expression)
    return trouvees


def formes(mot: str) -> list[str]:
    """Graphies à envoyer à un moteur de recherche : genres, avec et sans accents.

    EURES rapproche seul « adjoint » et « adjointe », « chargé » et « chargée », mais distingue
    « coordinatrice » de « coordinateur » et « étude » de « etude ».
    """
    mot = mot.lower().strip()
    variantes = {mot}
    paires = (
        ("trice", "teur"), ("euse", "eur"), ("ière", "ier"), ("ienne", "ien"), ("ive", "if"),
        ("elle", "el"), ("ale", "al"),
    )
    for feminin, masculin in paires:
        if mot.endswith(feminin):
            variantes.add(mot[: -len(feminin)] + masculin)
            break
        if mot.endswith(masculin) and len(mot) > 4:
            variantes.add(mot[: -len(masculin)] + feminin)
            break
    if mot.endswith("eur") and not mot.endswith("teur"):
        variantes.add(mot[:-3] + "euse")
    if sans_accents(mot) != mot:
        variantes |= {sans_accents(v) for v in variantes}
    return sorted(variantes)


def decouper(texte: str) -> list[str]:
    """Mots importants tels qu'écrits (accents gardés), pour construire une recherche."""
    propre = _INCLUSIF_SEPARATEUR.sub("", _INCLUSIF_PARENTHESES.sub("", texte))
    mots = re.findall(r"[^\W_]+", propre)
    return list(dict.fromkeys(m for m in mots if sans_accents(m).lower() not in MOTS_VIDES))


def aerer(texte: str | None) -> str:
    """Rend lisible une description dont les retours à la ligne ont été perdus."""
    if not texte:
        return ""
    texte = re.sub(r"(?<=[a-zà-ÿ0-9)»%][.!?;:])(?=[A-ZÀ-Ý•\-*])", "\n", texte)
    texte = re.sub(r"[ \t]*([•▪●])[ \t]*", r"\n\1 ", texte)
    texte = re.sub(r"[ \t\xa0]+", " ", texte)
    return re.sub(r"\n\s*\n\s*(?:\n\s*)*", "\n\n", texte).strip()

"""Interface web locale."""
from __future__ import annotations

import csv
import io
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from math import ceil
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import base, collecte
from app.config import Config
from app.lieux import departements

DOSSIER = Path(__file__).resolve().parent
PAR_PAGE = 50
SUIVIS = {"a_traiter": "À traiter", "nouvelles": "Nouvelles", "Intéressante": "Intéressantes",
          "candidatures": "Mes candidatures", "Pas intéressante": "Pas intéressantes", "toutes": "Toutes"}
MOIS = ("janv.", "févr.", "mars", "avril", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc.")


def date_courte(valeur: str | None) -> str:
    """« aujourd'hui », « hier », « il y a 5 jours », puis « 3 nov. »"""
    if not valeur:
        return "date inconnue"
    jour = date.fromisoformat(valeur[:10])
    ecart = (date.today() - jour).days
    if ecart <= 0:
        return "aujourd'hui"
    if ecart == 1:
        return "hier"
    if ecart < 15:
        return f"il y a {ecart} jours"
    annee = "" if jour.year == date.today().year else f" {jour.year}"
    return f"{jour.day} {MOIS[jour.month - 1]}{annee}"


def titre_propre(titre: str) -> str:
    """« Assistant administratif H/F (H/F) » → « Assistant administratif »."""
    marque = r"\(?\b[HF]\s?/\s?[HF](?:\s?/\s?[A-Z])?\b\)?"
    propre = re.sub(rf"(?:\s*[-–,]?\s*{marque})+\s*$", "", titre, flags=re.I)
    return propre.strip(" -–,") or titre


def lien_sur(url: str | None) -> str:
    """Seuls les liens web sont cliquables (jamais javascript:, data:…)."""
    return url if url and url.startswith(("https://", "http://")) else "#"


def heure(valeur: str | None) -> str:
    if not valeur:
        return "jamais"
    moment = datetime.fromisoformat(valeur)
    return f"{date_courte(valeur)} à {moment:%Hh%M}"


def collecte_a_faire(config: Config, reglages_changes: bool = False) -> bool:
    if config.actualiser_apres_heures <= 0:
        return False
    derniere = base.derniere_collecte()
    return reglages_changes or derniere is None or (
        datetime.now() - datetime.fromisoformat(derniere) > timedelta(hours=config.actualiser_apres_heures))


def creer_app(config: Config) -> FastAPI:
    @asynccontextmanager
    async def demarrage(_app: FastAPI):
        base.initialiser()
        reglages_changes = base.retrier(config)
        if collecte_a_faire(config, reglages_changes):
            collecte.lancer_en_fond(config)
        yield

    app = FastAPI(title=config.titre, lifespan=demarrage, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=DOSSIER / "static"), name="static")
    vues = Jinja2Templates(directory=DOSSIER / "templates")
    vues.env.filters |= {"date_courte": date_courte, "heure": heure, "lien_sur": lien_sur,
                          "titre_propre": titre_propre}
    vues.env.globals |= {"config": config, "etat": collecte.ETAT, "statuts": base.STATUTS,
                         "noms_departements": {c: d.nom for c, d in departements().items()}}

    # L'application n'est joignable que depuis cet ordinateur, et une page web
    # ouverte dans un autre onglet ne peut pas modifier vos données.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def meme_origine(request: Request, suite):
        origine = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origine and origine != f"http://{request.headers.get('host')}":
            return JSONResponse({"detail": "Origine refusée"}, status_code=403)
        return await suite(request)

    def filtres_valides(texte: str, suivi: str, contrat: str, departement: str, distance: str, tri: str) -> dict:
        return {
            "texte": texte[:200], "suivi": suivi if suivi in SUIVIS or suivi in base.STATUTS else "a_traiter",
            "contrat": contrat, "departement": departement,
            "distance_max": float(distance) if distance.isdigit() else None,
            "tri": tri if tri in base.TRIS else base.TRI_PAR_DEFAUT,
        }

    @app.get("/", response_class=HTMLResponse)
    def liste(request: Request, texte: str = "", suivi: str = "a_traiter", contrat: str = "",
              departement: str = "", distance: str = "", tri: str = base.TRI_PAR_DEFAUT, page: int = 1):
        filtres = filtres_valides(texte, suivi, contrat, departement, distance, tri)
        page = max(page, 1)
        offres, total = base.lister(**filtres, limite=PAR_PAGE, debut=(page - 1) * PAR_PAGE)
        parametres = {"texte": filtres["texte"], "suivi": filtres["suivi"], "contrat": contrat,
                      "departement": departement, "distance": distance, "tri": filtres["tri"]}
        parametres = {c: v for c, v in parametres.items() if v}
        return vues.TemplateResponse(request, "liste.html", {
            "offres": offres, "total": total, "page": page, "pages": max(ceil(total / PAR_PAGE), 1),
            "filtres": filtres, "distance": distance, "lien": lambda **k: "/?" + urlencode(parametres | k),
            "export": "/export.csv?" + urlencode(parametres),
            "suivis": SUIVIS, "tris": base.TRIS, "compteurs": base.compteurs(),
            "contrats": base.valeurs_presentes("contrat"),
            "departements": base.valeurs_presentes("departement"),
            "derniere": base.derniere_collecte(), "bilan": base.dernier_bilan(),
        })

    @app.get("/offre/{identifiant}", response_class=HTMLResponse)
    def detail(request: Request, identifiant: int):
        offre = base.lire(identifiant)
        if offre is None:
            raise HTTPException(404, "Offre introuvable")
        return vues.TemplateResponse(request, "offre.html", {"o": offre})

    @app.post("/offre/{identifiant}")
    def enregistrer(identifiant: int, statut: Annotated[str, Form()] = "",
                    date_candidature: Annotated[str, Form()] = "", date_relance: Annotated[str, Form()] = "",
                    notes: Annotated[str, Form()] = ""):
        try:
            trouve = base.suivre(identifiant, statut=statut, date_candidature=date_candidature,
                                 date_relance=date_relance, notes=notes)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        if not trouve:
            raise HTTPException(404, "Offre introuvable")
        return RedirectResponse(f"/offre/{identifiant}?ok=1", status_code=303)

    @app.post("/offre/{identifiant}/statut", response_class=HTMLResponse)
    def changer_statut(request: Request, identifiant: int, statut: Annotated[str, Form()] = ""):
        try:
            trouve = base.suivre(identifiant, statut=statut)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        if not trouve:
            raise HTTPException(404, "Offre introuvable")
        return vues.TemplateResponse(request, "_offre.html", {"o": base.lire(identifiant)})

    @app.get("/ecartees", response_class=HTMLResponse)
    def ecartees(request: Request, raison: str = ""):
        offres, raisons = base.ecartees(raison)
        return vues.TemplateResponse(request, "ecartees.html",
                                     {"offres": offres, "raisons": raisons, "raison": raison})

    @app.post("/collecte", response_class=HTMLResponse)
    def lancer(request: Request):
        collecte.lancer_en_fond(config)
        return vues.TemplateResponse(request, "_collecte.html", {"derniere": base.derniere_collecte()})

    @app.get("/collecte", response_class=HTMLResponse)
    def avancement(request: Request):
        reponse = vues.TemplateResponse(request, "_collecte.html", {"derniere": base.derniere_collecte()})
        if not collecte.ETAT.en_cours:
            reponse.headers["HX-Refresh"] = "true"  # terminé : recharge la liste
        return reponse

    @app.get("/export.csv")
    def exporter(texte: str = "", suivi: str = "toutes", contrat: str = "", departement: str = "",
                 distance: str = "", tri: str = base.TRI_PAR_DEFAUT):
        filtres = filtres_valides(texte, suivi, contrat, departement, distance, tri)
        return Response(en_csv(base.lister(**filtres, limite=100_000)[0]), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="offres-{date.today()}.csv"'})

    return app


COLONNES_CSV = {
    "titre": "Titre", "entreprise": "Entreprise", "ville": "Ville", "departement": "Département",
    "distance_km": "Distance (km)", "contrat": "Contrat", "duree": "Durée", "salaire": "Salaire",
    "publiee_le": "Publiée le", "source": "Source", "statut": "Statut",
    "date_candidature": "Candidature le", "date_relance": "Relance le", "notes": "Notes", "url": "Lien",
}


def _cellule(valeur) -> str:
    texte = "" if valeur is None else str(valeur)
    if isinstance(valeur, float):
        return texte.replace(".", ",")
    # Un texte commençant par = + - @ serait exécuté comme une formule par Excel.
    return "'" + texte if texte[:1] in "=+-@\t\r" and texte else texte


def en_csv(offres) -> bytes:
    """CSV lisible directement par Excel en français (points-virgules, accents)."""
    sortie = io.StringIO()
    ecrire = csv.writer(sortie, delimiter=";")
    ecrire.writerow(COLONNES_CSV.values())
    for o in offres:
        valeurs = dict(o) | {"titre": titre_propre(o["titre"])}
        ecrire.writerow(_cellule(valeurs[c]) for c in COLONNES_CSV)
    return sortie.getvalue().encode("utf-8-sig")

"""Régénère app/donnees/ depuis les sources officielles (inutile au quotidien).

- communes : https://geo.api.gouv.fr (Licence Ouverte)
- codes européens des départements (NUTS 2021) : Eurostat / GISCO
"""
from __future__ import annotations

import csv
import gzip
import io
import unicodedata
from pathlib import Path

import httpx

DOSSIER = Path(__file__).resolve().parent.parent / "app" / "donnees"
URL_COMMUNES = "https://geo.api.gouv.fr/communes?fields=nom,code,codeDepartement,centre,population"
URL_DEPARTEMENTS = "https://geo.api.gouv.fr/departements?fields=nom,code"
URL_NUTS = "https://gisco-services.ec.europa.eu/distribution/v2/nuts/csv/NUTS_AT_2021.csv"


def _cle(nom: str) -> str:
    texte = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode().lower()
    return "".join(c for c in texte if c.isalnum())


def main() -> None:
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        communes = client.get(URL_COMMUNES).raise_for_status().json()
        departements = client.get(URL_DEPARTEMENTS).raise_for_status().json()
        nuts = client.get(URL_NUTS).raise_for_status().content.decode("utf-8-sig")

    codes_nuts = {
        _cle(ligne["NAME_LATN"]): ligne["NUTS_ID"]
        for ligne in csv.DictReader(io.StringIO(nuts))
        if ligne["CNTR_CODE"] == "FR" and len(ligne["NUTS_ID"]) == 5
    }
    manquants = [d["nom"] for d in departements if _cle(d["nom"]) not in codes_nuts]
    if manquants:
        raise SystemExit(f"Départements sans code européen : {manquants}")

    with (DOSSIER / "departements.csv").open("w", encoding="utf-8", newline="\n") as f:
        sortie = csv.writer(f, lineterminator="\n")
        sortie.writerow(["code", "nom", "nuts"])
        sortie.writerows([d["code"], d["nom"], codes_nuts[_cle(d["nom"])]] for d in departements)

    tampon = io.StringIO()
    sortie = csv.writer(tampon, lineterminator="\n")
    sortie.writerow(["code", "nom", "departement", "latitude", "longitude", "population"])
    for c in sorted(communes, key=lambda c: c["code"]):
        if not c.get("centre"):
            continue
        longitude, latitude = c["centre"]["coordinates"]
        sortie.writerow([c["code"], c["nom"], c["codeDepartement"],
                         round(latitude, 4), round(longitude, 4), c.get("population") or 0])
    (DOSSIER / "communes.csv.gz").write_bytes(gzip.compress(tampon.getvalue().encode("utf-8"), mtime=0))
    print(f"{len(departements)} départements, {len(communes)} communes")


if __name__ == "__main__":
    main()

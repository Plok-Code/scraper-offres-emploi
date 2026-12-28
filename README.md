# Scraper d'offres d'emploi

Une application à lancer sur son ordinateur : elle récupère les offres d'emploi en France pour **vos** métiers et
**votre** zone, écarte celles qui ne correspondent pas, et permet de suivre ses candidatures.

Tout se règle dans un seul fichier, [`config.toml`](config.toml). Aucun compte, aucune clé, aucune ligne de code.

## Démarrer

1. Installez [Python](https://www.python.org/downloads/) 3.11 ou plus récent. Sous Windows, cochez
   « Add python.exe to PATH » pendant l'installation.
2. Téléchargez ce dépôt : bouton vert **Code**, puis **Download ZIP**, et décompressez-le.
3. Ouvrez `config.toml` avec le Bloc-notes et remplacez les exemples par vos métiers et votre ville.
4. Double-cliquez sur `lancer.bat` (Mac et Linux : `sh lancer.sh`).

La première fois, l'installation prend environ une minute. L'application s'ouvre ensuite dans le navigateur et lance
la première recherche, qui dure quelques minutes selon le nombre de métiers et la taille de la zone.

## Régler sur vos métiers

| Dans `config.toml` | À quoi ça sert |
|---|---|
| `intitules` | Les postes cherchés. Le titre de l'offre doit contenir tous les mots importants d'un intitulé. Le genre, les accents et le pluriel ne comptent pas. |
| `exclure_du_titre` | Mots qui éliminent une offre. |
| `secteur` | Facultatif : l'offre doit parler d'au moins un de ces mots. Pratique pour « assistante » dans un secteur précis. |
| `ville`, `rayon_km` | Le centre et le rayon de recherche, à vol d'oiseau. |
| `departements` | Facultatif : limite à certains départements. |
| `acceptes` | Types de contrat voulus. |
| `[[entreprises]]` | Facultatif : interroge directement le site de recrutement d'une entreprise. |

Après chaque modification, relancez l'application : les offres déjà récoltées sont triées à nouveau et une recherche
repart. La page **Offres écartées par le tri** montre ce qui a été éliminé et pourquoi ; c'est le meilleur moyen de
trouver les intitulés qui manquent.

Une offre dont le contrat ou la commune n'est pas précisé est gardée, jamais éliminée en silence.

## D'où viennent les offres

| Source | Contenu | Réglage |
|---|---|---|
| [EURES](https://europa.eu/eures) | Offres de France Travail et de ses partenaires. Source principale. | activée |
| [Welcome to the Jungle](https://www.welcometothejungle.com) | Surtout les grandes villes. | activée |
| Sites d'entreprises | Celles qui utilisent SmartRecruiters, Lever, Greenhouse ou Workable. | à ajouter |
| API France Travail | Les mêmes offres qu'EURES. Accès réservé aux organismes autorisés. | désactivée |

LinkedIn et HelloWork ne sont pas interrogés : ils interdisent ou bloquent la lecture automatique. Une partie de leurs
annonces se retrouve chez France Travail.

L'application lit les pages une par une, avec des pauses, et se présente sous son vrai nom. Merci de garder cette
lenteur si vous modifiez le code.

## Vos données

Les offres, vos statuts et vos notes sont dans `data/offres.db`, sur votre ordinateur. Ce dossier n'est jamais envoyé
sur GitHub. Pour sauvegarder ou changer d'ordinateur, copiez le dossier `data`. Pour repartir de zéro, supprimez-le.

L'application n'est accessible que depuis votre ordinateur.

## Sans l'interface

```
python -m app verifier             contrôle config.toml
python -m app collecter            fait une recherche
python -m app exporter offres.csv  enregistre les offres pour Excel
```

Sous Windows, `lancer.bat collecter` fait la même chose sans rien installer d'autre : utile avec le Planificateur de
tâches pour une recherche chaque matin.

## En cas de problème

- **« config.toml est à corriger »** : le message indique la ligne ou le réglage en cause.
- **Une source ne répond pas** : un bandeau orange l'indique. Les autres sources sont lues normalement ; réessayez
  plus tard avec **Actualiser**.
- **Le port est déjà utilisé** : changez `port` dans `config.toml`.
- **Autre chose** : le détail des erreurs est dans `data/journal.log`.

## Pour les développeurs

```
app/config.py      lecture et contrôle de config.toml
app/texte.py       rapprochement des mots (genre, accents, pluriel)
app/lieux.py       communes, départements, distances (données dans app/donnees)
app/tri.py         garde ou écarte une offre, avec la raison
app/sources/       une source par fichier
app/collecte.py    déroulé d'une recherche
app/base.py        base SQLite
app/web.py         interface (FastAPI, Jinja2, HTMX)
```

Ajouter une source : créez une classe avec un attribut `nom` et une méthode `chercher(config, suivre)` qui produit des
`Offre`, puis ajoutez-la dans `app/sources/__init__.py`. Le tri, les doublons et l'affichage suivent.

```
pip install -r requirements-dev.txt
pytest
ruff check .
```

Les communes viennent de [geo.api.gouv.fr](https://geo.api.gouv.fr) (Licence Ouverte) et se mettent à jour avec
`python outils/maj_communes.py`.

## Sources et droits

Code sous licence MIT. Offres : © Autorité européenne du travail (EURES), France Travail et les sites indiqués sur chaque
annonce. Cette application n'est liée à aucun d'eux.

# Lire avec ses propres lieux

*English: [Use your own places, in any country](local-references.md).*

GeoOCR peut lire des documents avec une liste de lieux fournie par l'utilisateur : captages, ouvrages, sites suivis, secteurs,
parcelles. La liste reste sur le poste et aucun paquet de données n'est nécessaire.

## Le fichier

Pour chaque lieu, un **nom** et une **position** ; un **code** est facultatif, mais donne l'identification la plus sûre.

| Fichier | Position |
|---|---|
| CSV, TSV, Parquet simple, table DuckDB | colonnes `lon` et `lat`, ou une colonne `wkt` |
| GeoJSON, GeoPackage, Shapefile, GeoParquet | la géométrie du fichier (point, ligne ou surface) |

Une table PostGIS, ou toute autre base, s'exporte d'abord dans l'un de ces formats.

## Trois commandes

```bash
geoocr referentiel ajouter captages.csv --libelle "Captage" --mot captage --mot forage
geoocr referentiel lire rapport.pdf --sortie lieux.geojson
geoocr referentiel lister
```

`--mot` donne un mot écrit à côté du nom ou du code dans les textes ; il se répète. Le GeoJSON s'ouvre dans QGIS : chaque lieu y
porte ses mentions, avec la page, le texte lu et son contexte.

## Ce qui est reconnu

- le **code**, écrit comme dans le fichier ; un code fait de chiffres seuls n'est lu que suivi de son
  nom (ligne de tableau) ou après un mot déclaré ;
- un **mot déclaré suivi du nom** : « captage de la Foux » (ou, comme en anglais, le nom suivi du mot : « Nakuru County ») ;
- le **nom complet**, avec ses majuscules, s'il compte au moins deux mots porteurs de sens ; un nom d'un seul mot demande un mot
  déclaré.

Deux lieux de même nom : la mention est marquée `"ambigu": true` ; `--zone ouest,sud,est,nord` permet de choisir.

Les autres options (`--id`, `--nom`, `--code`, `--table`, `--crs`, `--licence`, `--remplacer`, `--avec`) sont décrites par
`geoocr referentiel --help`. Les motifs de chaque liste se règlent dans `~/.geoocr/registre/referentiels/<id>/regle.json`.

## Partager une liste, ou en rejoindre une

Une liste ajoutée avec sa licence se publie comme un paquet, que toute autre installation de GeoOCR peut ajouter :

```bash
geoocr referentiel publier captages --vers mon_depot/ --producteur "Agence de l'eau"
# copier mon_depot/ sur un serveur web, un jeu Hugging Face ou S3, puis, ailleurs :
geoocr donnees installer referentiel-captages --depuis hf://mon-organisation/mon-jeu
```

Chaque fichier est vérifié par son empreinte, et une liste partagée n'écrit que dans son propre dossier. Une mise à jour se publie
avec une nouvelle `--version`.

## Limites

- `geoocr referentiel lire` n'utilise que ces listes. Elles ne sont pas encore combinées à la lecture complète
  (`geoocr lire`), qui s'appuie sur les référentiels nationaux.
- Les noms se comparent en alphabet latin, sans accents.
- Le texte d'une image n'est lu que par un service d'OCR (`--envoi`).

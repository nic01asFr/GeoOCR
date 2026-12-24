# Use your own places, in any country

GeoOCR can read documents with a list of places that you supply: survey sites, wells, bridges, health districts, plots.
The list stays on your computer. It needs no French data package, so it works in any country.

## What you need

One file that holds, for each place, a **name** and a **position**. A **code** is optional, but it gives the surest match.

| File | Position |
|---|---|
| CSV, TSV, plain Parquet, DuckDB table | columns `lon` and `lat`, or a `wkt` column |
| GeoJSON, GeoPackage, Shapefile, GeoParquet | the geometry in the file (point, line or area) |

A PostGIS table, or any other database, is exported to one of these formats first.

## Three commands

Take this file, `sites.csv`:

```csv
code,name,lon,lat
KE-014,Lake Naivasha,36.35,-0.77
KE-020,Mount Longonot,36.45,-0.91
KE-040,Kisumu,34.76,-0.09
```

1. Add the file. `--mot` ("word") gives a word that your documents write next to the name or the code. Repeat it as needed.

   ```bash
   geoocr referentiel ajouter sites.csv --libelle "Survey site" --mot town --mot site
   ```

2. Read a document with it (PDF, text, or a scanned page if you allow an OCR service with `--envoi`).

   ```bash
   geoocr referentiel lire report.pdf --sortie places.geojson
   ```

3. Open `places.geojson` in QGIS or in any web map. Each place lists its mentions, with the page, the words read and the text around them.

For the sentence "Sampling took place at Lake Naivasha and at site KE-020. The town of Kisumu was visited in March.", the result is:

| Words read | Place | Recognised by |
|---|---|---|
| Lake Naivasha | Lake Naivasha | full name |
| site KE-020 | Mount Longonot | code |
| town of Kisumu | Kisumu | declared word, then name |

`geoocr referentiel lister` shows the lists you have added. `geoocr referentiel retirer sites` removes one.

## How a place is recognised

- **By its code**, written exactly as in the file. A code made only of digits is read only when its name
  follows it, as in a table row, or after a word given with `--mot`; otherwise any number in the document could match.
- **By a declared word and its name**, in either order: "town of Kisumu", "well: Oak Farm", "Nakuru County".
- **By its full name**, with its capital letters, when the name has at least two meaningful words. A one-word name such as
  "Kisumu" is read only next to a declared word, because it could also be a surname or a common word.

If two places share a name, the mention is marked `"ambigu": true`. Give the area of your document to choose between them:
`--zone west,south,east,north`, in degrees.

## Useful options

| Option | Use |
|---|---|
| `--id wells` | short name of the list (default: the file name) |
| `--nom COLUMN`, `--code COLUMN` | columns, when they are not called `name` and `code` |
| `--table NAME` | table of a DuckDB file, or layer of a GeoPackage |
| `--crs EPSG:32737` | coordinate system, when the file does not state it |
| `--licence "CC BY 4.0"` | licence, kept with the list |
| `--remplacer` | replace a list after you update its file |
| `--avec wells` | when reading, use this list only |

A column called `id` is not searched for in documents unless you ask for it with `--code id`, because it is often only a row number.

## Share a list, or join one made by others

A list can be published as a package that any other GeoOCR installation can add. Give its licence when you add the file.

```bash
geoocr referentiel publier wells --vers my_repository/ --producteur "Water agency"
```

Copy the folder `my_repository/` as it is to a web server, a Hugging Face dataset or an S3 bucket. Anyone can then join it:

```bash
geoocr donnees installer referentiel-wells --depuis hf://my-organisation/my-dataset
geoocr referentiel lire report.pdf
```

Each file is checked against its fingerprint, and a shared list can write only in its own folder. One repository can hold many
lists. When the data change, publish again with a new `--version`.

## Tune the reading

Each list is a folder in the registry (`~/.geoocr/registre/referentiels/<id>/` by default). Its `regle.json` holds the patterns:
the declared words, the linking words ("of the", "de la"), and the words ignored when names are compared. You can edit it; no
code is involved.

## Start with a new country

1. Get the official list of administrative areas with their codes, for example from the national statistics office or the
   mapping agency. Check that its licence allows your use.
2. Add one list per level, each with the words used in your documents:

   ```bash
   geoocr referentiel ajouter counties.geojson --id county --nom name --code county_code --mot county
   geoocr referentiel ajouter towns.csv --id town --nom name --mot town --mot village
   ```

3. Add your own lists: sites, roads, rivers, protected areas.
4. Read a few documents that you know well. Count the places found, missed and wrong, then adjust the words.

## What this does not do

- `geoocr referentiel lire` uses your lists and nothing else. It does not guess places that are missing from them.
- Your lists are not yet combined with the full reading of a French document (`geoocr lire`). That reading uses French
  national references, and its rules (addresses, road numbers, communes, French grammar) are specific to France. Porting them to
  another country means new data and new rules, not a setting.
- Names are compared in the Latin alphabet, without accents. Names written only in another script (Arabic, Cyrillic, Chinese) are
  not matched; their codes are, if they are written in Latin letters or digits.
- Text in images is read only through an OCR service.

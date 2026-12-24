# Droits et sources

## Code

Copyright © 2026 nic01asFr. Sous licence EUPL, version 1.2 seulement ([texte](LICENSE)).

Le code est fourni sans garantie, dans les conditions des articles 7 et 8 de la licence.

## Données

Les données ne sont pas dans ce dépôt. Elles se téléchargent depuis https://huggingface.co/datasets/nicO1asFr/GeoOCR ; chaque
paquet porte ses sources, leurs dates et leurs licences.

| Paquet | Producteurs | Licence |
|---|---|---|
| `noyau` | INSEE, IGN, BAN, DINUM, Sandre, PatriNat ; classes d'objets d'OpenStreetMap (id-tagging-schema) | Licence Ouverte 2.0 ; ISC |
| `routes`, `traces` | IGN (BD TOPO) | Licence Ouverte 2.0 |
| `transport` | autorités organisatrices, par transport.data.gouv.fr | Licence Ouverte 2.0 ou ODbL 1.0, selon le réseau |
| `zonages` | PatriNat (OFB, MNHN) | Licence Ouverte 2.0 |
| `eau` | Sandre (OFB) | Licence Ouverte 2.0 |
| `savoirs` | GeoOCR | Licence Ouverte 2.0 |

Le paquet `savoirs` est appris de documents publics consultables sur https://doc.cerema.fr (état de décembre 2026). Il contient des
comptes et des formes de mots vus dans au moins cinq documents, sans extrait. Les documents d'origine restent soumis à leurs propres
conditions. Ce paquet n'est ni produit ni validé par leur éditeur.

## Composants inclus

- Polices Atkinson Hyperlegible et Figtree : SIL Open Font License 1.1 (`navigateur/maison/OFL-*.txt`).

## Dépendances

Installées à part, chacune sous sa licence : duckdb, numpy, pandas, geopandas, pyarrow, pyproj, shapely, scipy, pyahocorasick, h3,
jsonschema, requests, pypdf, pdfminer.six, pypdfium2, pillow ; en option fastapi, uvicorn, python-multipart. La page web charge
Pyodide et pdf.js.

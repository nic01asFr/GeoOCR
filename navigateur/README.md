# GeoOCR dans le navigateur

Question : une page web peut-elle lire un document avec les règles de GeoOCR, sans serveur, et trouver les mêmes lieux ?
Réponse (2026-12-23, Chrome 159) : oui, sur onze documents de métropole et de Martinique, avec le code du moteur inchangé.

## Principe

- Le moteur (`src/geoocr`) tourne dans un worker avec Pyodide 0.27.7 (Python 3.12, DuckDB, pyarrow, shapely, pyproj).
- `worker.js` monte le registre comme un disque : chaque fichier des paquets publiés est téléchargé à sa première lecture.
- `navigateur.py` remplace les seuls accès aux gros fichiers (gazetteer, services locaux, contours, traces) par des index en
  seaux lus par requêtes partielles. Un nom est rangé au seau de son mot le plus rare : chercher les mots du texte suffit
  donc à trouver tous les noms dont chaque mot y figure.
- Un objet dont l'index n'a pas le tracé (rue, quartier, équipement, cours d'eau) est demandé à la BD TOPO (WFS de l'IGN, par lots) ;
  sans réponse, il garde son point. Sur la carte, une forme trop petite pour le zoom courant porte un repère.
- `ahocorasick.py` remplace la seule dépendance absente de Pyodide.

## Résultats

Comparaison au serveur, mêmes paquets, même version du code. Les écarts restants sont des arrondis de
coordonnées (moins de 1 m sur les centroïdes, quelques mètres sur le tracé d'une route).

| Document | Faits retrouvés | Lieux | Relations et parcours |
|---|---|---|---|
| Texte de trois paragraphes | 9 / 9 | 9 / 9 | identiques |
| PDF de 6 pages | 48 / 48 (44 / 44 depuis la règle des noms répandus) | 28 / 28 | identiques |
| PDF de 50 pages | 202 / 202 (196 / 196 depuis) | 99 / 99 | identiques |
| Brest | 13 / 13 | 4 / 4 | identiques |
| Rouen | 55 / 55 | 32 / 32 | identiques |
| Pas-de-Calais | 5 / 5 | 1 / 1 | identiques |
| Moselle | 371 / 371 | 335 / 335 | identiques |
| Yvelines | 138 / 138 | 68 / 68 | identiques |
| Gironde | 91 / 91 | 37 / 37 | identiques |
| Martinique | 61 / 61 | 18 / 18 | identiques |
| Étude de densification | 12 / 12 | 9 / 9 | identiques |

Après la règle `noms_repandus` du moteur, les deux PDF ont été relus dans la page publiable et comparés au serveur, faits seulement.
Les huit autres documents, que la règle ne change pas sur le serveur, n'ont pas été relus dans le navigateur.

## La page (`carte.html`)

Le document s'affiche à côté de sa carte (`lecteur.js`, pdf.js). La carte montre les lieux de la page visible, ou des deux pages en
double page. Survoler un mot éclaire son lieu, survoler un lieu éclaire ses mots. « Carte de la page » coupé, la carte garde tout
le document. Flèches gauche et droite : page précédente et suivante.

La personne dépose un document ; le moteur le lit dans le worker ; la carte est dessinée par Atlas, embarqué depuis son
adresse publique par son contrat de composant (`carte.js`). La page garde la liste, les passages, les filtres et la sélection ;
Atlas affiche et rend les clics. Un lieu sans tracé (France, Europe) reste dans la liste. Un document sans texte est annoncé
comme tel, et les pages illisibles sont citées. En local, `carte.html?relire=court.pdf` reprend un résultat enregistré.

## Limites

- L'essai sans envoi : ni OCR ni vision. SIRENE et les autres services publics n'ont pas été éprouvés un par un.
- Durées mesurées : PDF de 6 pages en 48 s, moteur à charger compris (89 s de lecture seule avant l'optimisation) ; 50 pages en 122 s (176 s avant) ; documents
  suivants, 14 à 36 s. Les lectures partielles se font avec `cache: "no-store"` : sans cela, Chrome les met en file.
- Deux défauts du moteur, sur le serveur comme ici, antérieurs à la règle des noms répandus : « l'Huveaune », citée dans un texte sur
  Aubagne, n'est rattachée à la rivière que si la métropole est aussi citée ; « massif de la Sainte-Baume » peut donner un ensemble
  d'itinéraires au lieu du massif (vu dans le navigateur).
- La carte demande le réseau (Atlas et son fond de plan).
- Demande JSPI (`run_sync`) : essayé dans Chrome seulement ; un navigateur sans JSPI est prévenu à l'ouverture.

## Construire l'index

`index/construire.py`, `entrees2.py`, `contours.py` et `assembler.py` construisent l'index depuis un registre installé ; `config.local.json`
(non versionné) donne son adresse et la position de ses parties.

## Publier

`python publier.py <dossier> --site … --index … --positions … --depot … [--theme ds/maison.css]` écrit la page en français
(`geoocr/`) et en anglais (`en/geoocr/`), avec `textes.en.json` pour traduction. En ligne : https://nic01asfr.github.io/geoocr/ ;
données : https://huggingface.co/datasets/nicO1asFr/GeoOCR.

Le moteur publié est une version allégée (`moteur_public.py`) : modules que la lecture charge, sans commentaires ni notes, et sans les
termes de `termes.local.json` (hors dépôt). La construction refuse une adresse signée, un secret ou un terme resté en place.
Effet mesuré sur huit études : aucun lieu perdu ; un organisme retiré des listes devient un faux lieu, 26 fois sur six études.

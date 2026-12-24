# Référence de GeoOCR

« geomind » est l'ancien nom du moteur ; il reste dans certains identifiants.

## Paquets de données

Une machine neuve n'a pas à acquérir ni compiler les référentiels : elle installe des paquets, construits depuis un registre
compilé.

```
geoocr donnees installer noyau savoirs --depuis DEPOT    # puis : geoocr lire document.pdf
geoocr donnees lister [--depuis DEPOT]                   # installés (et disponibles)
geoocr donnees verifier                                  # chaque fichier installé contre son manifeste (sha256)
geoocr donnees retirer transport
```

`DEPOT` est un dossier, `http(s)://…`, `hf://<organisation>/<jeu>[@révision]` (jeu de données Hugging Face) ou
`s3://<seau>/<préfixe>` (lu en HTTPS anonyme sur `GEOOCR_S3_ENDPOINT`). La variable `GEOOCR_DEPOT_DONNEES` le donne par défaut.

| Paquet | Contenu | Taille | Licences |
|---|---|---|---|
| `noyau` | gazetteer national, contours des communes, communes et territoires, grammaire des noms, classes, index des services locaux, contours des EPCI, descriptions des services | 1,7 Go | Licence Ouverte 2.0, ISC |
| `savoirs` | savoirs de lecture appris d'un corpus : clés de lecture, grammaire interrogée, mots courants, prédicats, noms courants | 0,5 Mo | Licence Ouverte 2.0 |
| `routes` | routes numérotées et points de repère déjà acquis | 154 Mo | Licence Ouverte 2.0 |
| `transport` | réseaux de transport en commun déjà acquis (lignes, arrêts) | 369 Mo | Licence Ouverte 2.0, ODbL 1.0 (par réseau) |
| `zonages` | zonages INPN déjà acquis | 20 Mo | Licence Ouverte 2.0 |
| `eau` | masses d'eau déjà acquises | 2 Mo | Licence Ouverte 2.0 |
| `traces` | tracés BD TOPO déjà acquis (lignes, surfaces) | 44 Mo | Licence Ouverte 2.0 |

- Le noyau est national : une lecture n'ouvre que des index nationaux (mesure : 1,7 Go ouverts pour lire trois documents).
  La toponymie des départements, la BPE et les vecteurs ne sont pas lus. Un paquet par département n'aurait donc rien à porter.
- `routes`, `transport`, `zonages`, `eau` et `traces` sont des caches préalables : sans eux, une route, un réseau ou un zonage
  lu par un document s'acquiert à la demande. Sans `traces`, un objet garde le point du gazetteer.
- Un réseau de transport sans licence indiquée ou sous licence propre reste hors du paquet et s'acquiert à la demande.
- Un ensemble installé est figé. Ses sources brutes ne sont pas sur la machine : son manifeste installé fait foi, et le
  registre ne compile pas ce qu'aucun paquet n'apporte (`etat` le compte dans `hors_paquets`). Un ensemble nommé à
  `geoocr registre compiler CIBLE` se compile quand même.
- L'installation vérifie la taille et le sha256 de chaque fichier avant de le mettre en place. Une erreur ne laisse aucun
  fichier faux, et une reprise garde ce qui est déjà vérifié. Un fichier local qui n'appartient à aucun paquet n'est jamais
  remplacé sans `--remplacer`. Un paquet construit pour une autre série de geoocr (majeure.mineure) est refusé.

Construire (mainteneur), depuis un registre compilé et à jour :

```
geoocr donnees construire noyau savoirs routes transport zonages eau traces --vers DOSSIER
```

Les paquets sont déclarés dans `declarations_paquets.py`. Chaque paquet porte un manifeste `paquet.json` : version, série de
geoocr, fichiers (octets, sha256), ensembles (empreinte, licence, sources amont avec producteur et millésime), licences.
Le manifeste dit aussi si le paquet est publiable et, sinon, pourquoi. Le constructeur refuse un ensemble périmé et tout
fichier DVF. Un savoir appris d'un corpus ne se publie qu'avec la décision de l'espace qui l'a appris, et que s'il respecte la
règle de publication : au moins 5 documents distincts, aucun identifiant de document, aucun passage. Le constructeur écrit un dossier ; la publication (Hugging Face, S3) est une autre
étape.

## Utiliser GeoOCR

```python
import geoocr

lecture = geoocr.lire("rapport.pdf")          # PDF, image, texte, liste de pages, {"titre", "pages"}
lecture.lieux                                  # geofacts au contrat geofact/0.2, un par mention
lecture.relations, lecture.parcours            # relation/0.1, parcours/0.1
lecture.document, lecture.pages_a_extraire     # document/0.1 ; pages que rien n'a extraites
lecture.ecrire("sortie/", formats=["jsonl", "geojson", "atlas"])

geoocr.lire("restreint.pdf", envoi_permis=False)  # aucune page ne part à un service d'OCR
document = geoocr.ingerer("scan.pdf")            # document/0.1 seul, sans lecture

espace = geoocr.Espace.ouvrir("mon_espace/")  # ou Espace.creer(dossier, base=..., corpus=...)
espace.compiler()                              # ensembles périmés, puis rejeu du journal
espace.exporter()                              # export/geofacts, fichiers au contrat compris
for g in espace.lieux(): ...

with geoocr.Lecteur() as L:                    # moteur et index du registre gardés en mémoire
    for f in fichiers:
        geoocr.lire(f, lecteur=L)

geoocr.lire("rapport.pdf", morceaux=[{"id": "m1", "page": 1, "debut": 0, "fin": 1200}, {"id": "m2", "texte": "..."}])
                                               # chaque lieu rattaché aux morceaux du client qui le contiennent

documents = geoocr.Espace.creer("mes_documents/")   # espace par documents
documents.ajouter(["a.pdf", {"cle": "b", "source": "b.pdf"}], lecteur=L)   # seuls les nouveaux et les modifiés sont lus
documents.changements(depuis=3)                # documents dont les résultats ont changé, documents retirés
documents.retirer(["b"]); documents.compiler(lecteur=L); documents.exporter()

g = next(espace.lieux())
espace.juger(g, "faux", "alice", correction={"commune": "Carqueiranne"})   # inscrit au journal, appliqué à l'export
espace.juger_corrections(corrections_du_client)   # corrections au format du client -> jugements
espace.jugements()                             # entrées du journal et leur état au rejeu
espace.publier("publication/", client="client_a")   # savoirs de l'espace, au seuil de la règle de publication
geoocr.fusionner_savoirs(["publication/", "autre/"], vers="fusion/", decisions="decisions.jsonl")

faits = geoocr.decrire((5.3698, 43.2965))        # ce qu'il y a en un lieu, au contrat fait/0.1
geoocr.geocoder("2 rue de la République Marseille"); geoocr.geocoder_inverse(5.3698, 43.2965)
geoocr.plus_proches((5.3698, 43.2965), "arret_tc", k=3, rayon_km=1)
```

La même chose en ligne de commande :

```
geoocr lire rapport.pdf --sortie sortie/
geoocr lire restreint.pdf --sans-envoi
geoocr ingerer scan.pdf --sortie document.json
geoocr espace creer mon_espace/ --base corpus.duckdb --corpus mon.corpus --uri-document "mon:document:{code}"
geoocr espace compiler mon_espace/
geoocr espace exporter mon_espace/
geoocr espace creer mes_documents/              # espace par documents
geoocr espace ajouter mes_documents/ a.pdf b.pdf c.pdf --sans-envoi
geoocr espace changements mes_documents/ --depuis 2
geoocr espace retirer mes_documents/ b
geoocr espace creer mon_espace/ --base corpus.duckdb --corpus mon.corpus --savoirs   # apprend aussi ses savoirs
geoocr espace juger mon_espace/ <geofact> --verdict faux --auteur alice --correction '{"commune": "Carqueiranne"}'
geoocr espace jugements mon_espace/
geoocr espace publier mon_espace/ --vers publication/ --client client_a
geoocr savoirs fusionner publication/ autre/ --vers fusion/ [--decisions decisions.jsonl]
geoocr decrire 5.3698,43.2965 [--couches admin transport] [--budget 800] [--sans-reseau] [--format fact]
geoocr geocoder "2 rue de la République Marseille"
geoocr plus-proches 5.3698,43.2965 --predicat equipement -k 3 --rayon-km 0.5
geoocr registre etat
geoocr valider sortie/geofacts.jsonl.gz        # code retour 1 si un enregistrement n'est pas conforme
geoocr contrats
```

La lecture et la compilation tournent dans un processus à part, dans le contexte de l'espace : un programme peut ouvrir
plusieurs espaces. Sans lecteur, chaque document recharge le moteur et les index du registre dans deux processus neufs ;
un `Lecteur` les garde d'un document à l'autre (voir « Lire beaucoup de documents »). `juger`, `publier` et
`fusionner_savoirs` sont décrits dans « Apprendre de ses clients ».

## Lire avec ses propres lieux

Un fichier de l'utilisateur (CSV, GeoJSON, GeoPackage, Parquet, DuckDB) devient un référentiel de son instance, sans code ni
paquet de données, dans n'importe quel pays :

```bash
geoocr referentiel ajouter captages.csv --libelle "Captage" --mot captage
geoocr referentiel lire rapport.pdf --sortie lieux.geojson
```

Guide : [docs/referentiels-locaux.md](docs/referentiels-locaux.md) ; in English, other countries included:
[docs/local-references.md](docs/local-references.md).

## Contrats de sortie

Les schémas sont dans `src/geoocr/contrats/` (JSON Schema 2020-12) ; `sortie.py` construit et valide les enregistrements.

| Contrat | Ce qu'il décrit | Fichier d'un export |
|---|---|---|
| `fait/0.1` | tronc commun : cible, prédicat, valeur, source, validité, confiance, statut, méthode, provenance ; correspond champ à champ au `Fact` de l'ancien Geomind | |
| `geofact/0.2` | un fait lu dans un document : `fait/0.1` + document, ancrage (page, passage, position, morceau du client), mention, rôles, identité, citation | `geofacts.jsonl.gz` |
| `relation/0.1` | relation entre lieux énoncée dans une phrase, vérifiée sur leurs géométries | `relations.jsonl.gz` |
| `parcours/0.1` | plan du document, lu dans l'enchaînement de ses motifs | `parcours.jsonl.gz` |
| `savoir/0.1` | un savoir publié ou fusionné : ensemble, clé, valeur, comptes (documents, occurrences, accords, désaccords), statut, clients | `savoirs.jsonl.gz` (publication, fusion) |
| `document/0.1` | document normalisé : pages, méthode d'extraction par page, blocs (un par passage) | `document.json` (document lu seul) |

Un geofact a pour cible le lieu (identifiant, référentiel, code, centroïde, emprise, communes) et pour valeur le document.
Le prédicat dit ce que le document fait du lieu : `document_etudie`, `document_localise`, `document_mentionne`…
La géométrie est rangée une fois par lieu dans `lieux.geojson.gz` (identifiant = `cible.uri`), pour ne pas la répéter
à chaque mention.

Ce qui est propre au client se déclare dans `espace.json`, jamais dans le moteur :

| Clé | Rôle | Défaut |
|---|---|---|
| `uri_document` | modèle de l'identifiant d'un document | `document:{code}` (`geoocr:document:{code}` pour un document lu seul) |
| `source` | `{autorite, licence}` du corpus | inconnues (`null`) |
| `extraction` | `{methode, service, modele}` des textes du corpus | `client` (texte extrait par le client) |

Les fichiers de l'écosystème (Strate, Fact v0, features et edge_a du client, scènes) restent écrits tels quels à côté.

## Principes

- **Registre** : seules les déclarations (`declarations/`) et les journaux de jugements s'écrivent à la main. Tout le reste est compilé : index, faits, savoirs. Chaque ensemble compilé porte une empreinte faite de sa déclaration, de son code, de ses entrées et de ses règles. Quand l'une d'elles change, l'ensemble est périmé et se recompile.
- **Pertinence par construction** : un lieu n'est produit que si la forme lue désigne un objet d'un référentiel, soit par un code exact, soit par une tête suivie d'un nom connu. Il est livré avec sa preuve et un statut (présomption haute, à vérifier).
- **Mesurer d'abord** : chaque famille d'entités est mesurée dans des textes réels avant d'être lue.
- **Interroger, ne pas télécharger** : les référentiels interrogeables sont lus à la demande, avec un cache. Ce sont les WFS de la Géoplateforme et du Sandre, la BAN, SIRENE et transport.data.gouv.fr.
- **Générique** : le code ne fait référence à aucun département ni à aucun corpus.
- **Propositions, pas faits** : ce qui vient d'un LLM ou d'embeddings reste une proposition à juger. Aucun fait géographique n'en dépend.

## Espaces de lecture

Un espace est un dossier qui contient :
- `espace.json` : son nom, l'identifiant de son corpus et `base`, le chemin de la base DuckDB du corpus (relatif à l'espace ou absolu) ;
- `declarations/ensembles` : son corpus, et la chaîne de lecture de geomind tirée de `ecrire_declarations.LECTURE` ;
- `index/`, `journal/`, `export/` et `out/`.

geomind travaille pour un espace quand la variable `GEOOCR_ESPACE` donne le chemin du dossier :

```
GEOOCR_ESPACE=/chemin/espace python3 -m geoocr.geomind_pilote etat      # ce qui est périmé
GEOOCR_ESPACE=/chemin/espace python3 -m geoocr.geomind_pilote publier   # savoirs de l'espace -> geomind
```

Un index appartient à l'espace quand c'est un de ses ensembles ou une de leurs tables. Les autres sont lus dans geomind (`espaces.py`).

Le cœur n'a pas de corpus : un ensemble qui lit des documents prend la base déclarée par l'espace, et s'arrête avec une erreur explicite hors espace.

Les savoirs sont publiés par `publier`. Elle recopie la table de l'espace et note dans le manifeste de quel espace elle vient, avec quelle empreinte et à quelle date. Un savoir ne contient que des formes et des comptes, jamais un identifiant de document.

| Savoir | Contenu |
|---|---|
| `c.patrons` | signatures de texte (ex. « #eme NOM ») et ce qu'elles donnent |
| `c.cles_de_lecture` | tête et connecteur, puis la classe de lieu |
| `c.grammaire_interrogee` | têtes de noms confrontées à BD TOPO et SIRENE |
| `c.predicats_textuels` | expressions des relations |
| `c.lecture.mots_courants` | mots à ne pas prendre pour des lieux |
| `c.territoire_documents.noms_courants` | idem, pour les noms de territoire |
| `c.graphe` | graphe des notions |
| `c.vecteurs` | vecteurs du graphe des notions |


## Ingestion des documents

Le premier étage du package (`ingestion/`) rend les pages que le moteur lit, quel que soit le fichier : PDF avec ou sans
couche texte, image, texte. L'aiguillage se fait page par page.

1. **La couche texte fait foi quand elle existe.** Son texte est celui de pypdf : un PDF à couche texte rend les mêmes
   passages, donc les mêmes lieux, qu'avant l'ingestion. pdfminer.six donne la position de chaque mot, alignée sur ce texte.
2. **Diagnostic.** Une page est sans texte si sa couche texte est vide, trop courte pour sa surface, ou faite de glyphes
   qui n'ont pas la forme de mots. Elle est figurée si ses images couvrent la moitié de la page.
3. **OCR par service.** Une page sans texte est rendue en image (pypdfium2, 200 dpi) et envoyée à un service compatible
   OpenAI (`/chat/completions`) : modèle `lightonocr-3-4b`, puis en repli le modèle `gemma-4-31b-it` avec une consigne de
   transcription, puis un second service. Une erreur passagère est réessayée puis passe au service suivant ; une erreur définitive
   (clé absente ou refusée, modèle inconnu) écarte le service pour le document. Le Markdown rendu est mis à plat en texte.
4. **Cache.** Le texte d'une page est gardé par empreinte du document, numéro de page, rendu et modèle, sous
   `<registre>/cache/ingestion/pages` (ou `GEOOCR_CACHE_INGESTION`) : une page n'est jamais payée deux fois.
5. **Pages à extraire.** Sans service disponible, ou quand le client n'a pas permis l'envoi (`envoi_permis=False`), la
   page garde sa couche texte, même vide, et reste à extraire. Le document est lu sur ses autres pages.
6. **Vision des cartes et figures.** Une page passe à la vision quand le modèle d'OCR y a signalé une image qu'il n'a pas
   transcrite, ou, sur une page à couche texte, quand ses images couvrent la moitié de la page ou que ses traits
   vectoriels dessinent un plan. modèle `gemma-4-31b-it` transcrit alors les textes de ses cartes et figures, un par
   ligne, sans rien inventer. On écarte :
   - les commentaires du modèle ;
   - les lignes trop longues (texte courant recopié) ;
   - les lignes répétées ;
   - les lignes déjà présentes dans le texte de la page ;
   - toute réponse coupée par la limite de jetons, qui est une génération en boucle.

   Les textes gardés forment des passages de rôle `figure`, après ceux de la page, que le moteur lit comme le reste.

Le modèle de vision ne décide jamais d'un lieu : un texte lu sur une carte ne devient un lieu que s'il se résout dans un
référentiel, et ce lieu ne dépasse pas le statut `presomption` (règle `geofacts.plafonds`). Un code lu par un service
(route, point de repère, masse d'eau, code INSEE écrit en chiffres), par l'OCR comme par la vision, est contrôlé : il
doit correspondre au motif déclaré de son référentiel, porter le code de l'objet résolu et avoir une position ; sinon le
geofact est `a_verifier` (`identite.controle_code`). Un texte de la couche texte n'est pas contrôlé : il est écrit, pas lu.

Chaque page garde sa méthode, son service et son modèle (`document.json`), un bloc de figure les siens (`vision`), et
chaque geofact ceux de son passage (`provenance.extraction`). Sur une page à couche texte, un geofact porte le cadre de sa mention (`ancrage.cadre`, en
points, origine en haut à gauche de la page) ; l'OCR ne rend pas de position, son cadre reste vide.
Les services et les seuils sont déclarés dans `regles.json`, clé `ingestion`. La clé d'un service se donne dans la
variable que sa déclaration nomme (`GEOMIND_LLM_API_KEY` pour le premier service, `GEOOCR_VLM_API_KEY` pour un second service).

## Lire un document

Un document seul se lit dans un espace éphémère, `lectures/<id>/`. Son corpus ne contient que lui, et la chaîne est celle de geomind jusqu'à `c.geofacts`. Il lit avec les savoirs publiés de geomind et n'apprend rien (`"apprend": false`).

```
geoocr lire rapport.pdf             # PDF, image, .txt ou .json {titre, pages} ; --sans-envoi
```

Le résultat :
- les geofacts du document (`export/geofacts/`, contrats `geofact/0.2`, `relation/0.1`, `parcours/0.1`, et les formats de l'écosystème) ;
- `document.json`, le document normalisé (`document/0.1`) : méthode et diagnostic de chaque page, mots situés ; une page que rien n'a extraite y est marquée `a_extraire` ;
- `scene.json`, une scène pour Atlas (Scene Manifest 0.2.2), à ouvrir par `index_v7.html?scene=<url>`.

Un document dont aucune page n'a de texte n'est pas compilé : sa lecture est vide et liste ses pages à extraire.

La scène a une couche par forme (surfaces, lignes, points), une couleur par famille de lieu (`familles_lieux.py`) et une fiche par lieu (rôle, statut, passage qui le cite). Son récit présente la scène du document, puis ses secteurs.


Un espace qui lit peu de documents déclare `"gazetteer": "texte"`. Les index y sont alors interrogés, pas chargés :
- le gazetteer est réduit aux noms dont tous les mots sont dans le texte ;
- les services d'identité sont lus clé par clé dans leur index compilé, `cache/services_locaux/<empreinte>/index.duckdb`, écrit à la première lecture ;
- les communes voisines et les contours sont calculés à la demande.

Sur un document d'essai, la lecture passe de 670 s à 46 s et la mémoire de 9,9 Go à 3,8 Go. Les faits sont identiques.

## Lire beaucoup de documents

### Le lecteur

Un `Lecteur` est un processus qui charge le moteur une fois et garde en mémoire les fichiers du registre (index, contours,
tracés), tant qu'ils ne changent pas. Il change d'espace à chaque document (`espaces.basculer`). Ses résultats sont ceux
d'une lecture en processus neufs, à l'identique : les essais l'ont vérifié sur trois documents, lus dans les deux ordres.

Compilation et export d'un document, en secondes ; résultats identiques dans toutes les colonnes :

| Document | Avant, processus neufs | Processus neufs | Lecteur, document suivant |
|---|---|---|---|
| Toulon (texte) | 31,7 | 27,8 | 5,9 |
| Gapeau (PDF, 18 pages) | 30,3 | 26,6 | 10,7 |
| Martigues (PADD, PDF) | 53,5 | 32,0 | 22,2 |

L'extraction du PDF s'y ajoute (4 à 6 s). Le premier document d'un lecteur coûte autant qu'une lecture en processus neufs.
Le reste du temps est du calcul propre au document : convergence des homonymes, lexique de lecture, résolution des
identités. Le lecteur occupe 5 à 7 Go de mémoire. Hors lecteur, le gazetteer réduit au texte est filtré en Arrow plutôt
que par une requête DuckDB (5 s au lieu de 15 s pour Martigues), et les contours de département et de région sont gardés
dans `cache/contours/`.

### L'espace par documents

`Espace.creer(dossier)` sans base ni corpus crée un espace par documents. Chaque document y est lu seul, dans
`documents/<id>/`, avec les savoirs figés du registre. Ses résultats ne dépendent que de lui et des versions :
- un document dont l'empreinte et la clé de lecture n'ont pas changé n'est pas relu ; un fichier se reconnaît à son
  empreinte sans être extrait ;
- la clé de lecture réunit la version de GeoOCR, le contenu de son code, de ses déclarations et de ses contrats, les
  paquets installés et les manifestes des index du registre ;
- après un changement de version, `compiler` relit les documents depuis leur extraction gardée (sans OCR), et
  `changements` dit lesquels ont des résultats différents, sans compter la provenance ;
- `etat.json` garde l'état de chaque document et `versions.jsonl` une ligne par version, en ajout seul ;
- `exporter` réunit les résultats de tous les documents dans `export/geofacts/`.

Les savoirs d'un espace qui apprend se réapprennent par lot, sur un espace de corpus (`compiler`, puis `publier`) ;
l'espace par documents lit avec la version publiée.

### Les morceaux du client

Un client qui garde son découpage transmet ses morceaux : `{id, page, debut, fin}`, positions dans le texte de la page,
ou `{id, texte}`, cherché dans le document. GeoOCR lit avec ses propres passages, puis rattache chaque lieu aux morceaux
qui le contiennent : `ancrage.morceau_client` (le premier) et `ancrage.morceaux_client` (tous, quand des morceaux se
recouvrent). Un lieu lu sur une carte n'a pas de position dans la page : il n'est rattaché à aucun morceau.

## Séquences de motifs

Chaque motif reconnu dans un passage (un lieu et sa famille, un prédicat de relation, un indice de rôle, un motif de passage, une année, une mesure) devient un jeton placé dans le texte, et la fin de phrase en est un aussi. L'ordre de ces jetons porte du sens à trois échelles :

| Échelle | Ce que l'enchaînement dit | Table |
|---|---|---|
| phrase | « lieu, prédicat, lieu » : une relation énoncée entre deux lieux (`le Gapeau entre Solliès-Pont et Hyères`) | `c.sequences.relations` |
| passage | la forme du passage (`I:exemple L:commune`, `R:dans L:commune M:annee`) annonce le rôle de ses lieux et la fonction du passage | `c.sequences.passages` |
| document | la suite des fonctions des passages (étude, comparaison, contexte, sommaire, bibliographie, annexe, édition) : le parcours du document | `c.sequences.parcours` |

Une relation est vérifiée sur la géométrie des lieux (`verifiee`, `contredite` ou `non_verifiable`). Quand elle est contredite parce que le sujet est sans doute un homonyme (une rivière lue comme un département), elle le signale.

Les enchaînements appris sur un corpus, c'est-à-dire les formes qui annoncent un rôle et le contexte d'un lieu, forment un savoir, `c.enchainements`, que l'espace publie vers geomind. Les instances (jetons, relations, parcours de chaque document) restent dans l'espace qui a lu. Les seuils (occurrences et documents minimum, n-grammes, lissage du parcours, mots de coordination qui coupent une relation) sont des règles déclarées dans `declarations/regles.json`, section `sequences`.

L'export des faits ajoute `geomind_relations.jsonl.gz` et `geomind_parcours.jsonl.gz`. La scène d'un document lu seul porte les relations dans la fiche de chaque lieu.

## Décrire un lieu

`decrire` reprend le `describe` de l'ancien Geomind : ce qu'il y a en un lieu, fait par fait, au contrat `fait/0.1` (le
tronc commun des geofacts). Chaque fait cite sa source (référentiel, millésime, autorité, licence) et dit sa méthode :
`compile` pour un référentiel du registre lu en local, `interroge` pour un service.

| Couche | Prédicats | Source | Méthode |
|---|---|---|---|
| `admin` | `commune`, `departement`, `region`, `epci` | contours des communes et des EPCI (ADMIN EXPRESS, BD TOPO), COG | compile |
| `adresse` | `adresse_proche` (point) ; `adresse` (`geocoder`) | Base Adresse Nationale, géocodage de la Géoplateforme | interroge |
| `transport` | `arret_tc` | arrêts des réseaux acquis, puis transport.data.gouv.fr | compile, interroge |
| `cadastre` | `parcelle` | PCI Express (DGFiP, IGN) | interroge |
| `urbanisme` | `zone_urba`, `document_urbanisme`, `prescription_urba` | Géoportail de l'urbanisme | interroge |
| `risques` | `risque` (un fait par risque, code Géorisques) | Géorisques, rapport de risques au point | interroge |
| `topo` | `altitude`, `troncon_route` | RGE ALTI ; BD TOPO, tronçons à 30 m | interroge |
| `bati` | `batiment`, `classe_dpe` | BDNB, par l'adresse BAN la plus proche | interroge |
| `immobilier` | `mutation_dvf` | DVF, les 5 mutations les plus récentes de la section cadastrale | interroge |
| `economie` | `equipement` ; `etablissement` | Base permanente des équipements (INSEE) ; SIRENE à 100 m, personnes morales seulement | compile ; interroge |

Les couches interrogées le sont en parallèle (`description_services.py`) : un point complet se décrit en quelques
secondes la première fois, puis depuis le cache (`<registre>/cache/description/interrogations/`), dont la date
d'interrogation devient le millésime du fait. Les risques, le bâti et les mutations ne décrivent qu'un point ; sur une
surface, `manques` le dit. Sur une surface, une requête lit au plus 200 objets, et `manques` dit quand la liste est
tronquée. `geometrie=True` (`--geometrie`) ajoute les contours et les tracés des objets interrogés.

La cible est un point `(lon, lat)`, une emprise `[ouest, sud, est, nord]`, une géométrie GeoJSON ou shapely, un
identifiant de commune (`insee:commune:13056`), une adresse, ou une cible de l'ancien format (`point`, `bbox`, `polygon`,
`address`, `id`). Autour d'un point, les équipements se cherchent à 100 m et les arrêts à 300 m, du plus proche au plus
loin ; une surface prend tout ce qu'elle couvre. Les faits viennent dans l'ordre de priorité de l'ancien Geomind : le
pivot administratif d'abord. `budget` borne la taille estimée de la réponse, en jetons, en retirant la queue.

Un service qui ne répond pas laisse sa couche partielle, jamais une erreur : `Description.manques` dit quelle couche et
pourquoi. `reseau=False` s'en tient aux référentiels compilés et aux réponses déjà en cache. `compat.fait_vers_fact`
(`--format fact`) rend un fait au format `Fact` de l'ancien Geomind : mêmes prédicats (`commune`, `department`, `region`,
`epci`, `address`, `reverse_address`, `tc_stop`, `equipment`, `plu_zone`, `plu_doc`, `parcel`, `elevation`, `road_segment`,
`building`, `building_energy_class`, `dvf_transactions`, `establishment`, et pour les risques `flood_risk`,
`clay_shrinkage`, `seismic_zone`, `radon`, `forest_fire_risk`), mêmes référentiels, `extras.centroid` pour les faits
localisés.

Les contours, les équipements et les arrêts sont lus depuis des index dérivés, écrits au premier besoin dans
`<registre>/cache/description/` (480 Mo) : coordonnées et bornes en mémoire, le reste lu par groupes de lignes.
Les tests d'acceptation de l'ancien Geomind sont repris dans `tests/description/cas_acceptation.json`.

## Le service HTTP

Un client qui n'est pas écrit en Python passe par le service :

```
pip install ".[service]"
geoocr servir --hote 127.0.0.1 --port 8790 --espaces DOSSIER
```

| Variable | Rôle |
|---|---|
| `GEOOCR_SERVICE_ESPACES` | dossier des espaces servis (un sous-dossier par espace) ; `--espaces` le donne aussi |
| `GEOOCR_SERVICE_JETON` | jeton des écritures (`Authorization: Bearer …`) ; sans lui, toute écriture dans un espace est refusée (403) |
| `GEOOCR_SERVICE_LECTEUR` | `1` (défaut) : un lecteur persistant garde le moteur en mémoire d'une lecture à l'autre |

| Route | Rend |
|---|---|
| `POST /lectures` | dépôt d'un document seul : JSON `{titre, texte}` ou `{titre, pages}`, avec `morceaux` et `envoi_permis` en option, ou fichier (PDF, image, texte) ; 202, ou 200 si le document est déjà lu |
| `GET /lectures/{id}` | état : `attente`, `en_cours`, `fait` ou `echec` |
| `GET /lectures/{id}/geofacts` | geofacts au contrat `geofact/0.2` ; `?format=fact-v0` : l'ancien format des clients ; `?format=geo_facts` : lignes de la table `geo_facts` du client |
| `GET /lectures/{id}/relations`, `/parcours`, `/document` | `relation/0.1`, `parcours/0.1`, `document/0.1` |
| `GET /lectures/{id}/lieux.geojson`, `/carte.geojson`, `/scene.json` | lieux et géométries, carte, scène Atlas |
| `GET /espaces`, `GET /espaces/{nom}` | espaces servis ; configuration publique et manifeste d'un espace |
| `GET /espaces/{nom}/lieux` | geofacts de l'espace, par pages (`document`, `debut`, `nombre`, `suite`) |
| `GET /espaces/{nom}/jugements`, `/changements` | journal des jugements ; documents changés (espace par documents) |
| `POST /espaces/{nom}/jugements`, `/corrections` | juger un lieu ; traduire des corrections au format du client (jeton) |
| `POST /espaces/{nom}/documents` | ajouter ou remplacer un document dans un espace par documents : JSON `{cle, titre, texte \| pages, morceaux}`, ou fichier (PDF, image) avec `cle`, `titre`, `morceaux`, `envoi_permis` (jeton) |
| `GET /espaces/{nom}/documents/{cle}`, `/geofacts` ; `POST …/retirer` | état et geofacts d'un document (mêmes formats) ; retrait (jeton) |
| `GET /contrats`, `GET /contrats/{nom}` | schémas des contrats de sortie |
| `GET /sante` | version, registre, file d'attente |
| `GET /` | page de dépôt |

Le service lit un document à la fois, dans un seul processus, et ouvre CORS, car Atlas lit la scène depuis une autre origine.
Il n'écrit dans un espace qu'avec le jeton ; le chemin de base d'un espace n'est jamais publié.

`compat.faits_geo_facts(geofacts, geometries)` (et `?format=geo_facts` au service) traduit les geofacts d'un document en lignes de la table `geo_facts` du client : une
ligne par morceau du client, prédicat et précision selon le type et la nature du lieu, tracé (`geom_wkt`) pour les voies,
routes, lignes de transport et cours d'eau.

## Apprendre de ses clients

GeoOCR apprend de deux façons dans un client : par ses lectures (les savoirs que l'espace compile quand il apprend), et par
les jugements de ses utilisateurs. Le circuit :

1. **Juger.** `espace.juger(lieu, verdict, auteur, correction=None)` inscrit un jugement au journal de l'espace, en ajout
   seul. Verdicts : `juste`, `partiel`, `ambigu`, `faux` ; une correction porte sur `uri`, `point`, `commune` ou
   `description`. Le lieu est un geofact de l'export ou son identifiant ; ses positions (texte d'origine) sont ramenées à
   celles de la lecture (texte normalisé) par `c.geofacts`. Un jugement validé par une personne s'applique à l'export :
   `juste` donne `verifie`, `faux` donne `exclu`, un désaccord donne `a_verifier` ; le geofact porte ses `jugements`.
   Un jugement sans validation (`valide=False`) est gardé et rejoué, sans effet. À chaque compilation le journal est
   rejoué : un jugement dont la mention a changé passe `a_revoir`, celui dont la mention a disparu `orphelin`, et ni l'un
   ni l'autre ne s'applique plus. Dans un espace par documents, juger ouvre une version (`changements` la rapporte).
2. **Traduire les corrections d'un client.** `espace.juger_corrections(corrections)` prend des corrections au format
   du client (`chunk_id`, `correction_type`, `corrected_value`, `original_text`) et les rattache aux geofacts par les
   morceaux du client (`compat.py`). Une correction de commune sur un lieu que la lecture avait rejeté devient un
   jugement `faux` sur la mention rejetée ; une description est une annotation, pas un jugement.
3. **Contredire.** Une relation énoncée contredite par les géométries, dont le sujet est sans doute un homonyme, est un
   indice contre l'identité du sujet : son geofact porte `identite.contredite_par` et passe `a_verifier`.
4. **Publier.** `espace.publier(vers, client)` écrit les savoirs de l'espace au contrat `savoir/0.1`, jamais un
   identifiant de document ni un passage. Seuls les savoirs vus dans assez de documents passent (règle
   `PUBLICATION_SAVOIRS` de `declarations_paquets.py` : 5 documents, texte de 120 caractères au plus, colonnes interdites).
   Chaque savoir porte son client et ses comptes ; les jugements donnent les accords et désaccords des clés de lecture.
   Seuls les index propres à l'espace sont publiés, jamais les savoirs du registre qu'il a lus. Un espace qui n'apprend
   pas refuse de publier.
5. **Fusionner.** `geoocr.fusionner_savoirs(publications, vers, decisions=None)` réunit les publications de plusieurs
   clients. Les comptes s'additionnent, les moyennes se pondèrent, les distributions se somment. Quand deux clients
   donnent des valeurs différentes, ou que leurs jugements se contredisent, le savoir passe `a_juger` et n'est pas
   appliqué ; une décision (`{ensemble, cle, valeur}` dans un fichier JSONL) le tranche. Un savoir appris ne remplace
   jamais une règle déclarée (`regle_declaree`). La fusion écrit `savoirs.jsonl.gz`, `a_juger.jsonl` et, pour chaque
   ensemble, la table appliquée dans `index/`, au schéma du registre.
6. **Revenir aux clients.** Les tables de la fusion forment la prochaine version du paquet de savoirs.

Un espace apprend ses propres savoirs quand il est créé avec `savoirs=True` (et `apprend=True`) ; sinon il lit ceux du
registre.

## Organisation

Les modules sont dans `src/geoocr/`.

| Élément | Rôle |
|---|---|
| `api.py`, `cli.py` | API publique (`lire`, `ingerer`, `Lecture`, `Espace`, `Lecteur`) et commande `geoocr` |
| `lecteur.py`, `memoire.py`, `parallele.py` | lecteur persistant, fichiers du registre gardés en mémoire, lots en processus fils seulement s'il y a de quoi les occuper |
| `incremental.py` | espace par documents : clé de lecture, empreinte des résultats, ajout, retrait, changements, export |
| `ingestion/` | ingestion : couche texte et position des mots, diagnostic des pages, OCR et vision par service avec repli et cache |
| `sortie.py` | contrats de sortie : construction et validation des enregistrements |
| `chemins.py` | chemins du package et du registre (`GEOOCR_REGISTRE`) |
| `normalisation.py` | forme normalisée des noms et table des positions dans le texte d'origine, pluriels |
| `docs/contrat.md` | contrat du registre : ensembles, opérations (résoudre, décrire, relier, chercher), index, liens, prédicats |
| `ecrire_declarations.py` | écrit `declarations/` : ensembles du cœur, savoirs, règles, prédicats ; expose `LECTURE` aux espaces |
| `declarations_services.py` | services interrogeables : clés, requêtes types, tests de qualification |
| `declarations_referentiels.py` | référentiels nommés, un par déclaration : zonages INPN, masses d'eau DCE |
| `donnees/`, `declarations_paquets.py` | paquets de données : construire, installer, vérifier, retirer ; déclarations des paquets et règle de publication des savoirs |
| `geomind_pilote.py`, `espaces.py` | moteur : `compiler`, `etat`, `publier`, empreintes, manifestes, routage des index par espace |
| `referentiels_nommes.py` | lecture générique d'un référentiel nommé : codes, tête + nom, homonymes, diffusion |
| `convergence.py`, `identites.py`, `geofacts.py`, `roles_passages.py` | lecture générale des lieux, identités, faits, rôles des passages |
| `sequences.py` | séquences de motifs : jetons par passage, relations énoncées entre lieux et leur vérification, enchaînements appris, parcours du document |
| `routes.py`, `transport.py` | routes numérotées et points de repère (BD TOPO), transport en commun (GTFS) |
| `lire_texte.py`, `rechercher.py`, `chercher.py`, `rag.py` | lecture d'un texte inconnu, recherche, récupération |
| `lire_document.py`, `service.py`, `familles_lieux.py` | lecture d'un document seul, service HTTP (`geoocr servir`), scène Atlas |
| `services_locaux.py` | requêtes d'identité servies par les index acquis, en mémoire ou compilés sur disque |
| `exporter_geofacts.py`, `exporter_territoires.py`, `exporter.py` | export des faits par référence (`contrats/geofact-0.1`) et des index (`contrats/referentiel-table`) |
| `journal.py` | journal des jugements, en ajout seul, rejoué à chaque compilation ; jugements des clients, positions export et lecture, application à l'export |
| `savoirs.py` | publication des savoirs d'un espace (`savoir/0.1`, seuil de la règle de publication) et fusion entre clients |
| `description.py`, `description_services.py` | `decrire`, `geocoder`, `geocoder_inverse`, `plus_proches` : ce qu'il y a en un lieu (`fait/0.1`) ; couches interrogées (urbanisme, risques, cadastre, altitude, voirie, bâti, DVF, SIRENE) |
| `compat.py` | format du client : corrections en jugements, geofacts en lignes `geo_facts` ; format `Fact` de l'ancien Geomind |
| `tests/contrats/` | schémas, tronc commun, enregistrements construits ; fichiers d'un export avec `GEOOCR_TEST_EXPORT` |
| `tests/incremental/` | répartition en lots, mémoire du lecteur, changement d'espace, morceaux du client ; espace par documents et lecteur avec `GEOOCR_TEST_LECTURE` |
| `tests/donnees/` | paquets de données : installation depuis un dossier ou un serveur HTTP, refus (fichier corrompu, série, fichiers locaux), vérification, retrait, adresses de dépôt, règle de publication des savoirs |
| `tests/ingestion/` | Markdown de l'OCR, diagnostic, alignement des mots, repli et cache (services doublés), redépôt au service, vision (sélection des pages, textes de figure, réponse tronquée), plafond de statut et contrôle des codes ; un PDF réel avec `GEOOCR_TEST_PDF` |

## Ajouter un référentiel nommé

Cela vaut pour un référentiel d'objets nommés ou codés : zonages, masses d'eau, monuments, installations classées.

1. Ajouter une entrée dans `declarations_referentiels.py`, avec un `ensemble` et une `regle` : source, couches, lecture, décision, diffusion.
2. Déclarer son service dans `SERVICES` et un test dans `TESTS`.
3. Lancer `python3 ecrire_declarations.py`, puis compiler `c.<famille>` dans un espace.

Aucun code n'est à écrire tant que le protocole de la source est déjà pris en charge. Aujourd'hui, c'est WFS avec un filtre CQL ou FES.

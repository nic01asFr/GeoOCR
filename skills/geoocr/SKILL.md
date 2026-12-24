---
name: geoocr
description: Lieux cités dans un document, identifiés et situés avec GeoOCR. À utiliser pour extraire, cartographier ou croiser les lieux d'un PDF, d'un rapport ou d'un arrêté (codes INSEE, routes, cours d'eau, zonages), pour repérer dans un document les lieux d'une liste fournie, dans tout pays, ou pour décrire un point ou une commune de France (risques, urbanisme, cadastre). Find and geocode the places cited in a document.
---

# GeoOCR

GeoOCR rend des **présomptions** : un lieu, son identifiant, son rôle, et la **citation** qui le prouve. L'identifiant et la position
viennent de GeoOCR, jamais de ta mémoire. Le sens se vérifie dans la citation.

## Choisir le chemin

| Besoin | Chemin |
|---|---|
| Lieux français d'un document | « Lire un document » |
| Lieux d'une liste de l'utilisateur, ou document hors de France | « Lire avec une liste » |
| Ce qu'il y a à un endroit de France | « Décrire un lieu » |

## Préparer

1. `geoocr --version`. Commande absente : installer dans un environnement Python 3.12 ou plus récent, avec
   `pip install "geoocr @ git+https://github.com/nic01asFr/GeoOCR"`.
2. `geoocr donnees lister` (inutile pour « Lire avec une liste »). Il faut `noyau` et `savoirs`. S'ils manquent, demander l'accord de
   l'utilisateur, car le téléchargement pèse 1,7 Go, puis
   `geoocr donnees installer noyau savoirs --depuis hf://nicO1asFr/GeoOCR`.
3. Sous Windows, poser `PYTHONUTF8=1` avant chaque commande.

## Lire un document

1. **Lire**, en tâche de fond si possible : compter 30 secondes pour une page, une minute pour 50 pages.

   ```bash
   geoocr lire etude.pdf --sans-envoi --sortie lecture/
   ```

   `--sans-envoi` garde les pages sur la machine ; les citations que tu lis ensuite passent, elles, par la conversation. Si l'utilisateur
   veut que rien ne sorte, le lui dire avant de les afficher. Retirer `--sans-envoi` envoie les pages sans texte à un service d'OCR : seulement avec l'accord de
   l'utilisateur et un service configuré (`GEOOCR_LLM_BASE`, `GEOMIND_LLM_API_KEY`).

2. **Résumer** avec le script de ce dossier. Les fichiers bruts, un enregistrement par mention, rempliraient
   le contexte.

   ```bash
   python scripts/resumer.py lecture/                                  # les lieux, du plus central au plus lointain
   python scripts/resumer.py lecture/ --role territoire_etude site     # filtrer aussi par --page, --statut
   python scripts/resumer.py lecture/ --lieu "Carro"                   # toutes les citations d'un lieu
   python scripts/resumer.py lecture/ --chercher "La Couronne"         # un nom dans le texte, lu ou non comme un lieu
   python scripts/resumer.py lecture/ --csv lieux.csv                  # tout, pour un tableur ou un croisement
   ```

3. **Vérifier la citation** de chaque lieu que la réponse va affirmer. Fini quand chacun a une citation qui dit bien ce que tu en dis.
   Erreurs connues :
   - une adresse de contact ou de siège classée `territoire_etude` ou `site`, même en `presomption_haute` ;
   - un nom juste rattaché au mauvais objet (la Côte Bleue à un itinéraire de randonnée) : comparer l'identifiant et le type au sens ;
   - un organisme ou une personne pris pour un lieu ;
   - un lieu absent, ou rattaché à un voisin de nom proche (La Couronne lue une fois « La Couronne Vieille ») : passer par `--chercher`
     avant de conclure que le document n'en parle pas. Citer alors la page et le texte, sans inventer d'identifiant.

4. **Répondre** avec, pour chaque lieu, son identifiant, la page et la citation. Dire les pages `NON LUES` et les lieux `a_verifier` :
   le document peut citer d'autres lieux sur les pages non lues.

### Rôles et statuts

| Rôle | Sens |
|---|---|
| `objet_reglemente`, `territoire_etude`, `site` | ce sur quoi porte le document |
| `mention`, `contexte`, `enumeration`, `illustration` | cité, sans être le sujet |
| `exemple` | donné en comparaison |
| les autres (`affiliation`, `citation`, `acteur`, `signature`, `sommaire`…) | lié à un organisme, une référence ou la mise en page |

Dans une étude locale, presque tout est `site` : le nombre de mentions, les pages et les citations disent ce qui est central.

Statuts, du plus sûr au moins sûr : `verifie`, `presomption_haute`, `presomption`, `presomption_basse`, `a_verifier`, `exclu`.

### Croiser et cartographier

- Croiser les communes par le **code INSEE**, à la fin de l'identifiant (`adminexpress-cog:commune:13005`) : les noms ont des homonymes.
- Un quartier n'a pas de code officiel : il sort comme `toponymie:Zone d'habitation`, avec un identifiant de la BD TOPO (`PAIHABIT…`).
- `lecture/lieux.geojson.gz` porte les tracés (`uri`, `libelle`), à décompresser pour QGIS ou une carte web.
- `lecture/relations.jsonl.gz` porte les relations énoncées (« la RD 2, entre Aubagne et Gémenos »).

## Lire avec une liste

Un fichier de noms et de positions (CSV avec `lon` et `lat`, GeoJSON, GeoPackage…) suffit. `--mot` donne un mot que les documents
écrivent à côté du nom ou du code : sans lui, un nom d'un seul mot n'est pas reconnu.

```bash
geoocr referentiel ajouter sites.csv --libelle "Site" --mot site --mot town
geoocr referentiel lire rapport.pdf --sortie lieux.geojson
```

`ajouter` garde la liste pour les lectures suivantes, et `lire` se sert de toutes les listes gardées. Pour n'en utiliser qu'une :
`--avec sites`. Pour l'enlever ensuite : `geoocr referentiel retirer sites`.

Chaque lieu du GeoJSON porte ses `mentions` (page, texte lu). `"ambigu": true` signale des homonymes : relancer avec
`--zone ouest,sud,est,nord`.

## Décrire un lieu

```bash
geoocr decrire 5.571,43.293 --couches admin risques --budget 1500
geoocr decrire insee:commune:13005 --couches admin
```

La cible est `lon,lat` (longitude d'abord), une emprise, une commune ou une adresse. `--budget` borne la réponse, en jetons. Les couches
interrogent des services publics en ligne. Citer la source et le millésime de chaque fait ; `manques` dit ce qui n'a pas répondu.

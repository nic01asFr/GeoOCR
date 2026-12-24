# Contrat geomind : ensembles, liens, prédicats (v0)

Version 0, écrite pour le pilote Bouches-du-Rhône (13), décembre 2026.
Le pilote qui l'applique est dans `declarations/` et `geomind_pilote.py`.

## 1. Principe

geomind ne stocke pas de données. Il stocke trois choses :

| Quoi | Écrit par | Modifiable | Rôle |
|---|---|---|---|
| **Déclarations** | des personnes | oui, versionnées | décrire les ensembles, les classes, les prédicats et les règles |
| **Journal des jugements** | des personnes | ajout seulement | les seules vérités que nous produisons nous-mêmes |
| **Index compilés** | le compilateur | jamais à la main | ce que les solutions interrogent ; reconstructibles à tout moment |

Le détail d'un objet se lit à la source, en direct ; l'index dit où et comment.
Une source qu'on ne peut pas interroger en direct est mise en **cache déclaré** : la déclaration le dit, le cache est reconstructible, il ne fait jamais autorité.

L'unité est l'**ensemble**. Une source est un ensemble.
Le résultat d'une opération sur des ensembles est un ensemble qui respecte le même contrat : on peut donc composer des compositions.
Les applications qui s'en servent sont des compositions d'ensembles.

## 2. L'ensemble

### 2.1 Déclaration

```json
{
  "id": "insee.cog.communes",
  "titre": "Code officiel géographique, communes",
  "nature": "source",
  "source": {
    "producteur": "INSEE",
    "acces": {"type": "fichier", "url": "...", "regles": []},
    "licence": "Licence Ouverte 2.0",
    "rythme": "annuel",
    "detection": {"type": "millesime", "valeur": "2025"},
    "precision_m": null,
    "acces_direct": true
  },
  "identite": {"cle": "COM", "espace": "insee:commune", "pivots": [], "validite": {"debut": null, "fin": null}},
  "noms": [{"champ": "LIBELLE", "role": "principal"}],
  "classes": [{"classe": "unite_administrative/commune", "critere": "TYPECOM = 'COM'"}],
  "geometrie": {"type": "aucune", "acces": "aucune"},
  "operations": ["resoudre", "relier"]
}
```

| Champ | Obligatoire | Contenu |
|---|---|---|
| `id` | oui | Espace de noms stable : `producteur.produit.objet`, ou `c.nom` pour une composition |
| `nature` | oui | `source` ou `composition` |
| `source` | si source | Accès (et règles d'accès, par exemple WFS : BBOX en EPSG:4326 et SORTBY sur la clé), licence, rythme, mode de détection d'un changement (`millesime`, `etag`, `date`, `diff`, `empreinte`), précision planimétrique en mètres, accès direct ou cache |
| `composition` | si composition | `operateur`, `entrees` (identifiants d'ensembles), `parametres` |
| `identite` | oui | Clé, espace d'identifiants, pivots vers d'autres espaces (code INSEE, cleabs, id OSM, SIREN, Wikidata), champs de validité |
| `noms` | non | Champs qui alimentent l'index lexical, avec leur rôle : `principal`, `variante`, `ancien` |
| `classes` | non | Rattachement des objets au graphe de classes, avec le critère |
| `geometrie` | oui | Type (`point`, `ligne`, `surface`, `aucune`), système de coordonnées, accès (`index`, `source`, `aucune`) |
| `operations` | oui | Sous-ensemble de `resoudre`, `decrire`, `relier`, `chercher` |

### 2.1 bis Source interrogée (service)

Un référentiel qu'on peut interroger n'est pas copié. Sa déclaration porte un bloc `interrogation`, et son index dit seulement comment l'interroger.

| Partie du bloc | Contenu |
|---|---|
| `protocole`, `url`, `debit_par_s`, `page_max` | Comment l'appeler, et à quel rythme |
| `cles` | Chaque clé de recherche du service, rapportée à une de nos clés (nom, tête, spécifique, territoire, identifiant, classe), avec ce que la qualification a appris de sa lecture (casse, accents, normalisation) |
| `requetes` | Requêtes types : `compter`, `echantillonner`, `resoudre`. Chacune a ses paramètres et la correspondance de ses champs de réponse avec nos structures |

Les réponses sont gardées dans un cache de requêtes. Ce cache est reconstructible et ne fait jamais autorité.
La composition `c.qualification_services` pose à chaque requête type une question dont on connaît la réponse (pilote 13, cas jugés).
Une limite constatée reste un test, marqué `echec_attendu` : si le service change de comportement, le test le signale.

### 2.2 Manifeste (produit par la compilation)

```json
{
  "ensemble": "c.gazetteer_13",
  "empreinte": "sha256 de tout ce qui suit",
  "empreinte_declaration": "...",
  "entrees": {"insee.cog.communes": "empreinte de son manifeste", "...": "..."},
  "empreinte_regles": "...",
  "effectifs": {"objets": 0, "liens": 0},
  "licence_resultante": "Licence Ouverte 2.0",
  "compile_le": "2026-12-16T14:30:00Z"
}
```

Un ensemble est **périmé** quand sa déclaration, ses règles ou l'empreinte d'une de ses entrées ne correspondent plus à son manifeste.
Les manifestes forment un graphe de dépendances : on recompile un ensemble périmé et tout ce qui en dépend, rien d'autre.

### 2.3 Les quatre opérations

| Opération | Entrée | Sortie |
|---|---|---|
| `resoudre` | texte, avec son territoire | candidats classés : entité, classe, prédicat |
| `decrire` | géométrie ou entité | faits cités, en couches |
| `relier` | entité | entités liées, avec la famille du lien et sa preuve |
| `chercher` | classe et territoire | objets, lus à la source en direct |

## 3. Les index compilés

| Index | Forme | Contenu |
|---|---|---|
| Lexical | automate (formes exactes), trigrammes et phonétique (formes approchées), embeddings (sens) | forme normalisée → entrées (entité, classe, prédicat) |
| Spatial | cellules H3 multi-résolution | cellule → objets, et objet → cellules |
| Identités | graphe | entité → identifiants dans chaque espace, avec validité ; succession quand un code disparaît |
| Classes | graphe | équivalence, plus large, plus étroit entre référentiels ; classe → termes, attributs, couche et filtre à interroger |
| Structure | graphe | liens de structure (§ 4) |
| Rangs | table | population, fréquence, importance |
| Assertions | table | mention → entité, avec Localisation, confiance, provenance |

## 4. Les liens

Un lien est l'enregistrement suivant :
`(a, relation, b, famille, preuve, versions de a et b, confiance)`.

| Famille | Preuve | Fiabilité | Exemple |
|---|---|---|---|
| **structure** | un champ du schéma (clé étrangère, code officiel, hiérarchie déclarée) | exacte par construction | tronçon → commune par `insee_commune_gauche` |
| **prédicat** | un prédicat géométrique, sa tolérance, la distance mesurée | dépend des précisions des deux géométries | arbre dans commune, arbre à 12 m de la voie |

Les liens de prédicat servent à :
- **combler** les liens absents des schémas (OSM, IGN, BAN et les documents n'ont souvent aucune clé commune) ;
- **vérifier** les liens de structure ;
- **fonder l'identité de niveau 2**, par la position et le libellé.

**Règle d'arbitrage.**
Quand un lien de structure existe, il prime.
Un prédicat qui le contredit produit un **signalement**, sous la forme d'une incertitude avec ses candidats, jamais une correction silencieuse.

## 5. Les prédicats

Un prédicat est déclaré comme une classe : il a une implémentation géométrique et des formes dans la langue.

```json
{
  "id": "en_amont_de",
  "famille": "reseau",
  "signature": ["objet", "objet_sur_reseau_hydrographique"],
  "parametres": {"reseau": "ign.bdtopo.troncon_hydrographique"},
  "implementation": "parcours du réseau vers l'amont depuis la projection de b",
  "expressions": ["en amont de {X}", "à l'amont de {X}"],
  "incertitude_par_defaut": "moyenne"
}
```

| Famille | Prédicats |
|---|---|
| topologique | `dans`, `contient`, `intersecte`, `traverse`, `touche`, `a_cheval_sur` |
| métrique | `a_moins_de(d)`, `proche_de`, `plus_proche` |
| directionnel | `au_nord_de` (et les autres directions), `face_a`, `au_droit_de`, `au_pied_de`, `en_surplomb_de` |
| réseau | `en_amont_de`, `en_aval_de`, `le_long_de`, `au_pr(n, abscisse)`, `entre_pr`, `a_l_intersection_de`, `rive_droite`, `rive_gauche` |
| intervalle | `entre(X, Y)` |

**Tolérance.**
La tolérance d'un prédicat entre deux ensembles se calcule à partir de leurs précisions déclarées, `max(précision_a, précision_b)`, à laquelle s'ajoute la marge propre au prédicat.
Ce n'est jamais un chiffre fixé dans le code.

**Formes dans la langue.**
Une expression est un motif de syntagme avec des cases (`{X}`, `{N} m`).
L'index lexical reconnaît l'expression dans le texte.
La case est remplie par une entité ou une classe résolue dans le même passage.
Le prédicat s'évalue ensuite sur les géométries.
Une expression vague (« à proximité de ») porte un paramètre par défaut et une incertitude explicite, au sens de `GeoPrecision` (DATEX GeoSituation).

**Calcul en deux temps.**
D'abord un filtre par cellules H3 donne les candidats.
Ensuite le prédicat exact se calcule sur la géométrie, lue à la source ou gardée en index si elle est souvent demandée.
Les prédicats entre référentiels stables sont compilés en liens ; les autres se calculent à la demande.

## 6. Les opérateurs

| Opérateur | Paramètres | Sortie |
|---|---|---|
| `restreindre` | territoire, classe, période | sous-ensemble |
| `unir` | stratégie d'identité : pivot, puis position + libellé, puis embedding (jamais seul) | ensemble sans doublons, chaque entité gardant ses membres |
| `relier_structure` | champ de a, clé de b | ensemble de liens de structure |
| `relier_predicat` | prédicat, paramètres | ensemble de liens de prédicat |
| `projeter` | cible : graphe de classes ou grille H3 | ensemble projeté |
| `deriver` | extracteur et règles | nouvel ensemble (par exemple des assertions tirées d'un corpus) |

**Licence résultante** : la plus contraignante des entrées.
Un ensemble dont une entrée est sous ODbL (OSM) est sous ODbL ; il reste séparé des ensembles sous Licence Ouverte.

## 7. Règles déclarées

Les règles de lecture sont déclarées dans `declarations/regles.json`, et non dans le code.
Elles viennent des mesures faites sur le 13 (v1 à v3) :

1. un nom propre exige une majuscule qui n'est pas due au seul début de phrase ;
2. un nom est un mot courant si on le rencontre en minuscule plus de deux fois sur trois ;
3. les classes OSM se reconnaissent par le nom du preset, pas par ses termes d'autocomplétion ;
4. un mot de classe polysémique exige un indice de contexte ;
5. un toponyme local mineur s'efface devant un pays, une région, un département, une ville homonyme de plus de 50 000 habitants, et devant toute commune du territoire du document ;
6. un prénom courant n'est pas un toponyme, sauf s'il est précédé d'un article (« La Valentine ») ;
7. le territoire du document se fixe avant toute résolution, et le lexique est restreint à ce territoire ;
8. un nom d'organisme (ADEME, DIR, DREAL…) n'est pas un toponyme.
9. un nom de commune se reconnaît aussi sans son article initial s'il reste au moins deux mots (« Pennes Mirabeau ») ;
10. les prénoms sont écartés dès l'étape du territoire, sinon ils y attirent des départements (ce sont parfois des noms de commune) ;
11. le territoire se calcule en deux passages : une fois le territoire pressenti (part du 13 ≥ 0,3), un nom de commune extérieure qui est aussi un lieu de ce territoire ne compte plus pour l'extérieur (Saint-Estève).
12. la grammaire des noms est extraite des référentiels, pas écrite à la main (ensemble `c.grammaire_noms`).
   - Chaque nom de la BD TOPO ou de la BAN se découpe en tête, connecteur et spécifique (« échangeur » + « des » + « arnavaux »).
   - Un premier mot devient une tête de nom s'il ouvre au moins 3 noms et n'est pas un composant de nom. Il passe si l'une de ces conditions est vraie :
     - il est surtout employé en tête ;
     - à l'intérieur d'un nom, il suit un connecteur et finit le nom (« avenue de la gare »), alors qu'un composant suit directement un mot (« rue saint jean ») ou précède un nom (« chemin du grand pin »).
   - Sont exclus les noms de commune employés moins de 20 fois en tête, et les préfixes d'organismes.
   - Chaque tête est reliée aux classes et natures qui la portent, et aux nœuds du lexique des classes.
   - Chaque tête reçoit un motif compilé qui ne contient que les connecteurs observés.
   - Les abréviations (« Ech », « Bd », « St ») sont déclarées.
13. un objet est la composition d'une tête et d'un nom (ensemble `c.composition_13`).
   - Le spécifique est la suite de mots en majuscule qui suit la tête. Il s'arrête à un chiffre, à une ponctuation forte, ou à une autre tête séparée par une espace. Une tête collée par un trait d'union ou précédée d'un article ne l'arrête pas (Berre-l'Étang).
   - L'objet est une référence si le gazetteer porte ce nom exact, éventuellement en raccourcissant le spécifique.
   - Il est aussi une référence si un nom du gazetteer commence par la même tête et contient tous ces mots. Les mots en plus doivent former ensemble un nom de commune (gare de Marseille Saint-Charles).
   - Sinon, l'objet est composé : une classe, un nom et une ancre (le lieu que désigne le spécifique). Une commune hors du 13 n'est une ancre que si son département appartient au territoire du document.
   - S'il n'y a pas d'ancre, l'objet est composé sans ancre : il est nommé et classé, mais pas localisé.

## 8. Journal des jugements

Entrée : `(horodatage, auteur, objet jugé, verdict, ensemble où le jugement est porté, version de cet ensemble)`.

- L'objet jugé peut être une mention, un lien ou une identité (fusion ou séparation).
- Les jugements se rejouent après chaque recompilation.
- Un jugement dont l'objet a disparu est signalé comme orphelin, jamais effacé.
- Un jugement se propage aux compositions qui dépendent de son ensemble, sans y être recopié.

Dans le pilote : `journal/jugements.jsonl`, écrit par `journal.py inscrire` (ajout seulement, une entrée n'est jamais inscrite deux fois).
L'objet d'une mention est `(passage, debut, fin, motif)` dans `c.lecture_13` ; la version est l'empreinte du manifeste.
Chaque compilation rejoue le journal : `valide` (même version), `rejoue` (version changée, même résolution), `a_revoir` (résolution changée), `orphelin` (objet disparu).

## 9. Ce que le pilote 13 vérifie

1. Les déclarations suffisent à reconstruire le gazetteer et la lecture « territoire d'abord » du corpus.
2. L'union par identifiant officiel puis par position et libellé fusionne les doublons entre BD TOPO et BAN.
3. Les liens de structure sont vérifiés par prédicat :
   - tronçons de route → commune ;
   - équipements BPE → commune.
4. Les liens que les schémas ne prévoient pas sont comblés par prédicat : arbres OSM → commune → voie → documents.
5. Les expressions de prédicats sont repérées dans les textes, avec leur case remplie.
6. Changer une déclaration ne rend périmé que ce qui en dépend.

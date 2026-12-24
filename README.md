# GeoOCR

GeoOCR lit un document (rapport, étude, arrêté) et dit quels lieux il cite, où, et avec quelle preuve.

- **Identité** : chaque lieu est rattaché à un référentiel public (code INSEE, BD TOPO, BAN, INPN, Sandre…).
- **Preuve** : page, position et mots lus.
- **Rôle** : lieu étudié, exemple, citation, siège d'un organisme…
- **Sans IA générative obligatoire** : la lecture repose sur des règles et des référentiels. Un service d'OCR ou de vision est
  facultatif et ne décide jamais d'un lieu.

[Essayer dans le navigateur](https://nic01asfr.github.io/geoocr/) : le document est lu sur votre ordinateur, sans être envoyé.

*English: GeoOCR finds the places cited in a document and links each one to a public reference, with its page and position.
[Try it online](https://nic01asfr.github.io/en/geoocr/), or [use it with your own places, in any country](docs/local-references.md).*

## Installer

Python 3.12 ou plus récent.

```bash
pip install "geoocr @ git+https://github.com/nic01asFr/GeoOCR"
geoocr donnees installer noyau savoirs --depuis hf://nicO1asFr/GeoOCR
```

Le paquet `noyau` pèse 1,7 Go. Les autres sont facultatifs : `routes`, `transport`, `zonages`, `eau`, `traces`.

## Lire un document

```bash
geoocr lire rapport.pdf --sortie sortie/ --sans-envoi
```

```python
import geoocr

lecture = geoocr.lire("rapport.pdf", envoi_permis=False)
lecture.lieux        # un enregistrement geofact/0.2 par mention
lecture.relations    # relations énoncées entre lieux
lecture.ecrire("sortie/", formats=["jsonl", "geojson", "atlas"])
```

Avec `--sans-envoi`, aucune page ne part vers un service d'OCR. Certains référentiels publics (IGN, SIRENE…) peuvent être interrogés
en ligne : ils reçoivent alors les noms ou codes à identifier, pas le document.

## Lire avec ses propres lieux

Une liste de noms et de positions suffit, dans n'importe quel pays et sans les données françaises :

```bash
geoocr referentiel ajouter sites.csv --libelle "Site" --mot site
geoocr referentiel lire rapport.pdf --sortie lieux.geojson
```

Guides : [français](docs/referentiels-locaux.md), [English](docs/local-references.md).

## Lire des pages scannées

Une page sans texte peut être envoyée à un service de vision compatible avec l'API OpenAI, que vous choisissez :

| Variable | Rôle |
|---|---|
| `GEOOCR_LLM_BASE`, `GEOMIND_LLM_API_KEY` | adresse et clé du premier service |
| `GEOOCR_VLM_BASE`, `GEOOCR_VLM_API_KEY` | adresse et clé du service de repli |

Les modèles attendus sont déclarés dans `src/geoocr/ecrire_declarations.py`, règle `ingestion`. Sans service, la page est signalée
comme non lue et le reste du document est lu.

## Avec un assistant IA

[skills/geoocr/SKILL.md](skills/geoocr/SKILL.md) apprend à un assistant qui a accès au terminal à lire un document avec GeoOCR et à vérifier
ce qu'il en tire. Pour Claude Code, copier le dossier `skills/geoocr` dans `~/.claude/skills/`.

## Aller plus loin

| Document | Sujet |
|---|---|
| [docs/reference.md](docs/reference.md) | API, commandes, service HTTP, espaces de lecture, paquets de données |
| [docs/contrat.md](docs/contrat.md) | contrat du registre : ensembles, opérations, liens, prédicats |
| [navigateur/README.md](navigateur/README.md) | la version qui tourne dans une page web |

## Limites

- Les lieux français sont reconnus d'office ; ailleurs, il faut fournir sa liste.
- Une lecture automatique se trompe : homonymes, noms partiels, organismes pris pour des lieux. Chaque lieu porte un statut, et les
  cas douteux sont marqués « à vérifier ».
- Le numéro de version est provisoire (`0.1.0.dev0`) : les formats peuvent encore changer.

## Tests

```bash
pip install -e ".[dev,service]"
pytest
```

Les tests qui demandent les données installées sont ignorés si elles manquent. Trois tests supposent Linux (chemins, processus) et
échouent sous Windows.

## Licence

Code : [EUPL-1.2](LICENSE), © 2026 nic01asFr. Données et dépendances : voir [NOTICE.md](NOTICE.md).

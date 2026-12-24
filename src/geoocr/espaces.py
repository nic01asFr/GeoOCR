"""Espaces : geomind (le coeur) et les espaces de lecture d'un corpus.

geomind (ce dossier) : referentiels, regles, predicats, services, savoirs publies et code ; il se compile sans corpus.
Un espace de lecture (corpus...) est un dossier hors de geomind :
- espace.json                 : {nom, geomind (dossier de geomind), corpus (identifiant de la source du corpus),
                                 base (base DuckDB du corpus, chemin relatif a l'espace ou absolu), apprend (defaut true)}
- declarations/ensembles/     : la source de son corpus et la chaine de lecture qui en derive (ecrite par ecrire_espace.py)
- declarations/regles.json    : regles propres a l'espace (facultatif ; s'ajoutent a celles de geomind)
- index/                      : index compiles de l'espace (lecture, convergence, roles, geofacts, scenes...)
- journal/                    : jugements de cas (passages du corpus), rejoues apres chaque compilation de l'espace
- export/, out/               : sorties de l'espace (export des geofacts, rapports)

Corpus d'un espace : une base DuckDB avec deux tables, livrables (id, titre, millesime, source_url, subject_code,
subject_source, commanditaire_code) et chunks (chunk_id, livrable_id, page, section, text) ; un passage = un rowid de chunks.
Un espace qui n'apprend pas (apprend: false, ex. un document lu seul) lit avec les savoirs publies de geomind (mots et noms
courants) au lieu de les apprendre sur son corpus.

Contexte : GEOMIND_ESPACE=<dossier de l'espace> ; sans cette variable, contexte geomind seul. Un processus qui lit des
documents successifs (lecteur.py) change d'espace par basculer(dossier) : chaque module qui garde un etat lie a l'espace
courant le remet a zero dans une fonction declaree par a_reinitialiser.
Un index appartient a l'espace qui le declare : IDX / "<ensemble>[.<table>].parquet" mene au dossier de son proprietaire.
Un savoir (patrons, cles de lecture, grammaire interrogee...) est produit par un espace et publie dans geomind
(geomind_pilote.py publier) : geomind lit sa copie publiee, l'espace la sienne.
"""
import json
import os
from pathlib import Path

from .chemins import REG, PAQUET, variable
ESPACE = Path(variable("ESPACE")).resolve() if variable("ESPACE") else None
_ids = None


def config():
    """espace.json de l'espace courant ({} hors espace)."""
    return json.loads((ESPACE / "espace.json").read_text()) if ESPACE else {}


def corpus_id():
    """Identifiant de la source du corpus de l'espace courant."""
    return config().get("corpus")


def base():
    """Base DuckDB du corpus de l'espace courant (None hors espace, ou si l'espace ne la declare pas)."""
    b = config().get("base")
    return None if not b else (Path(b) if Path(b).is_absolute() else ESPACE / b)


def base_corpus():
    """Chemin de la base du corpus de l'espace courant ; erreur explicite s'il n'y en a pas (le coeur n'a pas de corpus)."""
    b = base()
    if b is None:
        raise RuntimeError("aucun corpus : ouvrir un espace de lecture (GEOOCR_ESPACE) dont espace.json declare \"base\"")
    return str(b)


def toutes_les_mentions():
    """L'export de l'espace garde-t-il chaque mention d'un lieu ("mentions": "toutes", document lu seul) ou quelques preuves ?"""
    return config().get("mentions") == "toutes"


def apprend():
    """L'espace apprend-il ses savoirs (mots et noms courants) sur son corpus ? Sinon il lit avec ceux de geomind."""
    return bool(config().get("apprend", True))


def index_interroges():
    """Espace qui lit peu de documents ("gazetteer": "texte") : gazetteer restreint aux noms dont tous les mots sont dans
    le corpus, services d'identite lus dans leur index compile, cle par cle ; sinon tout est charge pour le corpus entier."""
    return config().get("gazetteer") == "texte"


def ids_espace():
    """Identifiants des ensembles declares par l'espace courant (vide hors espace)."""
    global _ids
    if _ids is None:
        d = ESPACE / "declarations" / "ensembles" if ESPACE else None
        _ids = sorted((f.stem for f in d.glob("*.json")), key=len, reverse=True) if d and d.exists() else []
    return _ids


def proprietaire(nom):
    """« espace » si le fichier d'index nomme appartient a un ensemble de l'espace courant, sinon « geomind »."""
    for i in ids_espace():
        if nom == i or nom.startswith(i + "."):
            return "espace"
    return "geomind"


class Index:
    """Dossier d'index route : IDX / nom mene a l'index de l'espace pour ses ensembles, a celui de geomind sinon."""

    def __init__(self, coeur, espace):
        self.coeur, self.espace = coeur, espace

    def __truediv__(self, nom):
        nom = str(nom)
        return (self.espace if self.espace is not None and proprietaire(nom) == "espace" else self.coeur) / nom

    def mkdir(self, *a, **k):
        self.coeur.mkdir(*a, **k)
        if self.espace is not None: self.espace.mkdir(*a, **k)

    def __fspath__(self): return str(self.coeur)
    def __str__(self): return str(self.coeur)
    def __repr__(self): return f"Index(coeur={self.coeur}, espace={self.espace})"


IDX = Index(REG / "index", ESPACE / "index" if ESPACE else None)
SORTIE = (ESPACE or REG) / "out"
JOURNAL = (ESPACE or REG) / "journal"
EXPORT = (ESPACE or REG) / "export"
_REINITIALISER = []


def a_reinitialiser(fonction):
    """Declare fonction, a appeler apres chaque changement d'espace (basculer) : elle remet a zero l'etat de son module qui
    depend de l'espace courant (chemins recopies a l'import, resultats intermediaires d'une compilation)."""
    _REINITIALISER.append(fonction)
    return fonction


def basculer(dossier):
    """Fait de dossier l'espace courant du processus (None : contexte geomind seul), comme si GEOOCR_ESPACE avait cette valeur
    a l'import des modules. Les processus fils (OCR, sous-processus) recoivent la variable."""
    global ESPACE, _ids, SORTIE, JOURNAL, EXPORT
    ESPACE = Path(dossier).resolve() if dossier else None
    _ids = None
    IDX.espace = ESPACE / "index" if ESPACE else None
    SORTIE, JOURNAL, EXPORT = (ESPACE or REG) / "out", (ESPACE or REG) / "journal", (ESPACE or REG) / "export"
    for nom in ("GEOOCR_ESPACE", "GEOMIND_ESPACE"):
        if ESPACE: os.environ[nom] = str(ESPACE)
        else: os.environ.pop(nom, None)
    for f in _REINITIALISER:
        f()

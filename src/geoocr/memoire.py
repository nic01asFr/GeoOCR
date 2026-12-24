"""Memoire d'un processus de lecture : les index du registre lus une fois, gardes tant que leur fichier ne change pas.

Inactive par defaut : chaque lecture relit ses fichiers, comme avant. Le lecteur (lecteur.py) l'active pour ses racines (index
et cache du registre) : un fichier d'une racine est lu une fois, puis rendu en copie tant que sa taille et sa date ne changent
pas. Un fichier hors des racines (l'espace d'un document lu seul, un corpus) est toujours relu.

- parquet(chemin, ...) / parquet_geo(chemin, ...) : pandas.read_parquet / geopandas.read_parquet, avec memoire ;
- selon(fichiers, cle, fabrique) : un objet construit depuis des fichiers des racines (contours, automates...), garde tant
  qu'aucun de ces fichiers ne change ; fabrique() le construit ; il est rendu tel quel, a ne pas modifier ;
- par_contenu(cle, fabrique) : un objet construit depuis des valeurs (regles, table de tetes), garde sous cle, qui doit
  contenir tout ce dont il depend.
"""
import os
from pathlib import Path

_RACINES = ()
_OBJETS = {}
_COMPTES = {"lus": 0, "gardes": 0}


def activer(racines):
    """Garde en memoire les fichiers sous ces dossiers."""
    global _RACINES
    _RACINES = tuple(str(Path(r).resolve()) + os.sep for r in racines)


def desactiver():
    global _RACINES
    _RACINES = ()
    _OBJETS.clear()


def active():
    return bool(_RACINES)


def etat():
    """Objets gardes et comptes de lectures (lus : depuis le disque ; gardes : rendus depuis la memoire)."""
    return {"objets": len(_OBJETS), **_COMPTES}


def _signature(chemin):
    """(chemin resolu, taille, date) si le fichier est sous une racine, sinon None."""
    if not _RACINES:
        return None
    p = str(Path(chemin).resolve())
    if not p.startswith(_RACINES):
        return None
    st = os.stat(p)
    return (p, st.st_size, st.st_mtime_ns)


def _figer(valeur):
    """Valeur hashable d'une option (colonnes, filtres)."""
    if isinstance(valeur, (list, tuple)):
        return tuple(_figer(v) for v in valeur)
    if isinstance(valeur, (set, frozenset)):
        return tuple(sorted(_figer(v) for v in valeur))
    if isinstance(valeur, dict):
        return tuple(sorted((k, _figer(v)) for k, v in valeur.items()))
    return valeur


def _garde(cle, fabrique, copier):
    if cle in _OBJETS:
        _COMPTES["gardes"] += 1
        v = _OBJETS[cle]
        return v.copy() if copier else v
    _COMPTES["lus"] += 1
    v = _OBJETS[cle] = fabrique()
    return v.copy() if copier else v


def parquet(chemin, **options):
    """pandas.read_parquet(chemin, **options) ; une copie de la table gardee quand le fichier est sous une racine."""
    import pandas as pd
    sig = _signature(chemin)
    if sig is None or options.get("filters") is not None:
        return pd.read_parquet(chemin, **options)
    return _garde(("parquet", sig, _figer(options)), lambda: pd.read_parquet(chemin, **options), True)


def parquet_geo(chemin, **options):
    """geopandas.read_parquet(chemin, **options) ; une copie de la table gardee quand le fichier est sous une racine."""
    import geopandas as gpd
    sig = _signature(chemin)
    if sig is None or options.get("filters") is not None:
        return gpd.read_parquet(chemin, **options)
    return _garde(("parquet_geo", sig, _figer(options)), lambda: gpd.read_parquet(chemin, **options), True)


def par_contenu(cle, fabrique):
    """Objet construit par fabrique(), garde sous cle (tout ce dont il depend, en valeurs) quand la memoire est active ;
    construit a chaque appel sinon. Rendu tel quel, a ne pas modifier."""
    if not _RACINES:
        return fabrique()
    return _garde(("contenu", _figer(cle)), fabrique, False)


def selon(fichiers, cle, fabrique):
    """Objet construit par fabrique() depuis fichiers, garde tant qu'aucun ne change (tous sous une racine) ; sinon construit
    a chaque appel."""
    sigs = [_signature(f) if Path(f).exists() else None for f in fichiers]
    if not sigs or any(s is None for s in sigs):
        return fabrique()
    return _garde(("objet", tuple(sigs), _figer(cle)), fabrique, False)

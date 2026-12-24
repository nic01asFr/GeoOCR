"""Vecteurs des passages du corpus dans l'espace de c.vecteurs (service_llm:bge-m3:1024) : meme modele que les objets de geomind,
donc passages et objets (classes, patrons, expressions) se comparent directement.

Stockage : cache/vecteurs_passages/<espace>/tranche_NNNNN.npy (float16, une ligne par texte distinct) + tranche_NNNNN.parquet
(empreinte du texte par ligne). Cache adresse par l'empreinte du texte, en ajout seul : une interruption se reprend, un passage
modifie est revectorise, un texte repete (en-tete) ne l'est qu'une fois. Regle : passages_vectorises.
"""
import sys
import concurrent.futures as CF, glob, hashlib, json, time
from pathlib import Path

import numpy as np, pandas as pd

from .chemins import REG, PAQUET
from . import espaces as ES


def empreinte_texte(t):
    """Meme empreinte que c.vecteurs (canon d'une chaine) : un texte deja vectorise ailleurs dans l'espace est reconnu."""
    return hashlib.sha256(json.dumps(t, ensure_ascii=False).encode()).hexdigest()[:16]


def dossier(nom_ev):
    d = REG / "cache" / "vecteurs_passages" / nom_ev.replace(":", "_").replace("/", "_")
    d.mkdir(parents=True, exist_ok=True)
    return d


def passages(R):
    """(rowid, livrable_id, texte vectorise, empreinte) des passages assez longs ; texte borne a longueur_max."""
    import duckdb
    from . import normalisation as V
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    rows = con.execute("select rowid, livrable_id, text from chunks where length(text) >= ? order by rowid", [R["longueur_min"]]).fetchall()
    con.close()
    out = []
    for rid, lid, t in rows:
        t = " ".join(str(t).split())[: R["longueur_max"]]
        out.append((int(rid), str(lid), t, empreinte_texte(t)))
    return out


def connus(d):
    """empreinte -> (tranche, ligne) pour toutes les tranches completes (une tranche sans son .npy est ignoree)."""
    out = {}
    for f in sorted(glob.glob(str(d / "tranche_*.parquet"))):
        npy = f[:-8] + ".npy"
        if not Path(npy).exists(): continue
        tr = int(Path(f).stem.split("_")[1])
        for i, e in enumerate(pd.read_parquet(f).empreinte_texte): out.setdefault(e, (tr, i))
    return out


def calculer(a_faire, client, d, taille_tranche, paralleles, journal=print):
    """a_faire : [(empreinte, texte)] distincts. Une tranche est ecrite d'un bloc (npy puis parquet) quand tous ses lots sont revenus."""
    lot = client.modeles["embeddings"]["lot"]
    deja = [int(Path(f).stem.split("_")[1]) for f in glob.glob(str(d / "tranche_*.parquet"))]
    tr = max(deja) + 1 if deja else 0
    t0, faits = time.time(), 0
    with CF.ThreadPoolExecutor(paralleles) as ex:
        for i in range(0, len(a_faire), taille_tranche):
            part = a_faire[i:i + taille_tranche]
            lots = [part[j:j + lot] for j in range(0, len(part), lot)]
            res = list(ex.map(lambda L: client.embeddings([t for _e, t in L])[0], lots))
            M = np.asarray([v for vs in res for v in vs], dtype="float32")
            M /= np.linalg.norm(M, axis=1, keepdims=True)
            np.save(d / f"tranche_{tr:05d}.npy", M.astype("float16"))
            pd.DataFrame({"empreinte_texte": [e for e, _t in part]}).to_parquet(d / f"tranche_{tr:05d}.parquet")
            tr += 1; faits += len(part)
            journal(f"  passages vectorises : {faits}/{len(a_faire)} ({client.requetes} requetes, {round(time.time() - t0)} s)")
    return faits


# ------------------------------------------------------------------ lecture (recherche dense)
_DENSE = {}

@ES.a_reinitialiser
def _nouvel_espace():
    _DENSE.clear()


def matrice(nom_ev):
    """Toutes les tranches en memoire (float16) et l'empreinte de chaque ligne ; charge une fois par processus."""
    if nom_ev not in _DENSE:
        d = dossier(nom_ev)
        fs = sorted(f for f in glob.glob(str(d / "tranche_*.parquet")) if Path(f[:-8] + ".npy").exists())
        _DENSE[nom_ev] = (np.concatenate([np.load(f[:-8] + ".npy") for f in fs]) if fs else np.zeros((0, 1024), "float16"),
                          np.concatenate([pd.read_parquet(f).empreinte_texte.values for f in fs]) if fs else np.array([]))
    return _DENSE[nom_ev]


def similarites(q, empreintes, nom_ev):
    """Cosinus de q avec chaque texte (par empreinte) ; nan pour un texte sans vecteur (trop court)."""
    M, E = matrice(nom_ev)
    if (nom_ev, "pos") not in _DENSE:
        pos = {}
        for i, e in enumerate(E): pos.setdefault(e, i)
        _DENSE[(nom_ev, "pos")] = pos
    pos = _DENSE[(nom_ev, "pos")]
    lignes = np.array([pos.get(e, -1) for e in empreintes], dtype=np.int64)
    s = np.full(len(lignes), np.nan, dtype="float32")
    ok = lignes >= 0
    if ok.any(): s[ok] = M[lignes[ok]].astype("float32") @ q
    return s


def chercher(q, nom_ev, k=300, bloc=200000):
    """Les k textes les plus proches du vecteur q (norme) : produit par blocs en float32. -> [(empreinte, score)]."""
    M, E = matrice(nom_ev)
    if not len(M): return []
    s = np.concatenate([M[i:i + bloc].astype("float32") @ q for i in range(0, len(M), bloc)])
    o = np.argpartition(-s, min(k, len(s) - 1))[:k]
    o = o[np.argsort(-s[o], kind="stable")]
    return [(E[j], float(s[j])) for j in o]

"""Recherche semantique dans le graphe de geomind (c.graphe + c.vecteurs), dans UN espace vectoriel.

  python chercher.py requete "<texte>" [espace] [k]      une requete ServiceLlm (le modele de l'espace vectoriel)
  python chercher.py voisins <espace> <cle> [espace_cible] [k]   aucune requete : vecteur deja compile
  python chercher.py rapprocher <espace_a> <espace_b> [seuil]    meilleur voisin de chaque noeud de a dans b -> out/rapprochements_*.csv

Les rapprochements ne sont pas des faits : ce sont des candidats a proposer (journal/propositions.jsonl) puis a corroborer.
"""
import json, sys
import numpy as np, pandas as pd
from pathlib import Path

from .chemins import REG, PAQUET
from . import espaces as ES
IDX = ES.IDX          # dans un espace (GEOMIND_ESPACE) : son graphe et ses vecteurs s'il les compile, ceux de geomind sinon


def charger():
    N = pd.read_parquet(IDX / "c.graphe.parquet")
    V = pd.read_parquet(IDX / "c.vecteurs.parquet")
    if V.espace_vectoriel.nunique() != 1: raise RuntimeError("plusieurs espaces vectoriels melanges dans c.vecteurs")
    G = N.merge(V[["espace", "cle", "vec"]], on=["espace", "cle"], how="inner").reset_index(drop=True)
    M = np.stack(G.vec.values).astype("float32")
    M /= np.linalg.norm(M, axis=1, keepdims=True)
    return G.drop(columns="vec"), M, V.espace_vectoriel.iloc[0]


def _top(G, M, q, espace=None, k=10, exclure=None):
    s = M @ q
    masque = np.ones(len(G), bool) if not espace else (G.espace == espace).values
    if exclure is not None: masque[exclure] = False
    idx = np.where(masque)[0]
    o = idx[np.argsort(-s[idx], kind="stable")[:k]]
    return G.iloc[o].assign(score=np.round(s[o], 3))[["score", "espace", "cle", "texte"]]


def requete(texte, espace=None, k=10):
    from . import service_llm as AL
    G, M, ev = charger()
    four, modele, dim = ev.split(":")
    F = json.load(open(PAQUET / "declarations" / "regles.json"))["fournisseurs_semantiques"][four]
    m = F["interrogation"]["modeles"]["embeddings"]
    if (m["id"], str(m["dimension"])) != (modele, dim): raise RuntimeError(f"le fournisseur ne sert plus l'espace {ev}")
    vs, _ = AL.ServiceLlm(F).embeddings([texte])
    q = np.asarray(vs[0], dtype="float32"); q /= np.linalg.norm(q)
    return _top(G, M, q, espace, int(k))


def voisins(espace, cle, espace_cible=None, k=10):
    G, M, _ = charger()
    i = G.index[(G.espace == espace) & (G.cle == cle)]
    if not len(i): raise KeyError(f"{espace}:{cle} absent du graphe")
    return _top(G, M, M[i[0]], espace_cible, int(k), exclure=i[0])


def rapprocher(espace_a, espace_b, seuil=0.75):
    G, M, ev = charger()
    a, b = np.where(G.espace == espace_a)[0], np.where(G.espace == espace_b)[0]
    S = M[a] @ M[b].T
    if espace_a == espace_b: np.fill_diagonal(S, -1)
    j = S.argmax(axis=1)
    R = pd.DataFrame({"cle_a": G.cle.values[a], "texte_a": G.texte.values[a], "cle_b": G.cle.values[b[j]],
                      "texte_b": G.texte.values[b[j]], "score": np.round(S[np.arange(len(a)), j], 3)})
    R = R[R.score >= float(seuil)].sort_values(["score", "cle_a"], ascending=[False, True])
    sortie = REG / "out" / f"rapprochements_{espace_a.split(':')[-1]}__{espace_b.split(':')[-1]}.csv"
    R.to_csv(sortie, index=False)
    return R, sortie, ev


if __name__ == "__main__":
    pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 110)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "requete": print(requete(*args).to_string(index=False))
    elif cmd == "voisins": print(voisins(*args).to_string(index=False))
    elif cmd == "rapprocher":
        R, sortie, ev = rapprocher(*args)
        print(ev, len(R), "rapprochements ->", sortie); print(R.head(25).to_string(index=False))

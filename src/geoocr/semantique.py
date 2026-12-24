"""Etapes semantiques compilees (appelees par geomind_pilote.py ; plus de script lance a la main) :
- voisinages(...)    : proposeur sans LLM (patron proche d'une expression declaree) -> lignes de propositions ;
- dossiers_sens(...) : dossiers RAG (plan rag.plans.sens_d_expression) des expressions corroborees ;
- sens(...)          : classement en contexte par un LLM, reponses en cache par (fournisseur, modele, prompt, dossier).
Une sortie de LLM n'est pas un fait : elle reste une proposition, en attente d'un echantillon juge.
"""
import collections, json
from pathlib import Path

import numpy as np, pandas as pd

from . import rag as RG

from .chemins import REG, PAQUET


def voisinages(G, M, ev, R, version_vecteurs):
    """Patron (familles declarees) proche d'une expression declaree et nettement plus proche de ce predicat que du suivant."""
    four, modele, dim = ev.split(":")
    E = np.where(G.espace == "geomind:expression_de_predicat")[0]
    pred_e = np.array([c.split("|")[0] for c in G.cle.values[E]])
    fam = G.cle.str.split("|").str[0]
    C = np.where((G.espace == "geomind:patron") & fam.isin(R["familles"]) & G.nom.str.endswith(" NOM")
                 & ~G.texte.str.contains(R["exclure"]))[0]
    S = M[C] @ M[E].T
    retenus = collections.defaultdict(list)
    for i, c in enumerate(C):
        o = np.argsort(-S[i], kind="stable"); j = o[0]
        autre = next((k for k in o[1:] if pred_e[k] != pred_e[j]), None)
        ecart = float(S[i, j] - S[i, autre]) if autre is not None else 1.0
        if S[i, j] >= R["score_min"] and ecart >= R["ecart_min"]:
            retenus[pred_e[j]].append((G.texte.values[c], G.texte.values[E[j]], round(float(S[i, j]), 3)))
    dossier = RG.empreinte({"vecteurs": version_vecteurs, "regle": R})
    props = []
    for pred in sorted(retenus):
        g = sorted(retenus[pred])
        p = {"type": "proposition", "nature": "expression_de_predicat",
             "cible": {"espace": "geomind:predicat", "cle": pred, "ensemble": "declarations/predicats.json"},
             "contenu": {"expressions": [t.rsplit(" X", 1)[0] + " {X}" for t, _v, _s in g]},
             "proposeur": {"type": "voisinage_vectoriel", "fournisseur": four, "modele": modele, "dimension": int(dim),
                           "prompt": "voisinage@1", "dossier": dossier},
             "justification": " ; ".join(f"{t} ~ {v} ({s})" for t, v, s in g)[:2000]}
        p["id"] = RG.empreinte({k: v for k, v in p.items()})
        props.append(p)
    return props


def dossiers_sens(P, predicats, X):
    """Un dossier par expression corroboree (forme distincte), selon le plan declare rag.plans.sens_d_expression."""
    preds = {p["id"]: p for p in predicats}
    out = []
    for r in P[(P.nature == "expression_de_predicat") & (P.etat == "corroboree")].drop_duplicates("contenu").sort_values("contenu").itertuples():
        pred = r.cible.split(":")[-1]
        objet = {"expression": r.contenu, "predicat_propose": pred, "sens_geometrique": preds[pred].get("implementation"),
                 "expressions_declarees": X[X.predicat == pred].sort_values(["occurrences", "expression"], ascending=[False, True])
                 .expression.head(4).tolist()}
        d = RG.dossier("sens_d_expression", {"espace": "geomind:proposition", "cle": f"{r.proposition}|{r.contenu}"}, objet,
                       expression=r.contenu)
        out.append(d)
    return out


def _cache_llm(four, modele):
    f = REG / "cache" / "llm" / f"{four}_{modele}.jsonl"; f.parent.mkdir(parents=True, exist_ok=True)
    connus = {}
    if f.exists():
        for l in open(f): e = json.loads(l); connus[e["cle"]] = e
    return f, connus


def sens(dossiers, prompt, nom_prompt, F, modele):
    """Classement en contexte ; reponses en cache (ajout seul) par empreinte (modele, prompt declare, dossier)."""
    from . import service_llm as AL
    f, connus = _cache_llm("service_llm", modele)
    client = AL.ServiceLlm(F)
    resumes, classements = [], []
    for d in dossiers:
        if not d["items"]: continue
        remis = {"objet": d["objet"], "contextes": [{"id": it["id"], "texte": it["texte"]} for it in d["items"]],
                 "reponse_attendue": prompt["reponse"]}
        cle = RG.empreinte([modele, nom_prompt, prompt, remis])
        if cle not in connus:
            texte, _prov = client.chat([{"role": "system", "content": prompt["consigne"]},
                                        {"role": "user", "content": json.dumps(remis, ensure_ascii=False)}], modele=modele)
            e = {"cle": cle, "modele": modele, "prompt": nom_prompt, "dossier": d["empreinte"], "reponse": texte}
            with open(f, "a") as fh: fh.write(json.dumps(e, ensure_ascii=False) + "\n")
            connus[cle] = e
        texte = connus[cle]["reponse"]
        try:
            rep = json.loads(texte[texte.index("{"):texte.rindex("}") + 1])
        except ValueError:
            rep = {"classements": [], "justification": "reponse illisible"}
        ids = {it["id"]: it for it in d["items"]}
        cl = [c for c in rep.get("classements", []) if c.get("id") in ids and c.get("categorie") in prompt["categories"]]
        n = collections.Counter(c["categorie"] for c in cl)
        prop, contenu = d["cible"]["cle"].split("|", 1)
        resumes.append({"proposition": prop, "contenu": contenu, "predicat": d["objet"]["predicat_propose"],
                        "contextes": len(d["items"]), "classes": len(cl), **{k: n.get(k, 0) for k in prompt["categories"]},
                        "part_relation": round(n.get("relation", 0) / len(cl), 3) if cl else None,
                        "justification": str(rep.get("justification", ""))[:300], "dossier": d["empreinte"], "reponse": cle,
                        "proposeur": f"llm:service_llm:{modele}", "prompt": nom_prompt})
        for c in cl:
            it = ids[c["id"]]
            classements.append({"proposition": prop, "contenu": contenu, "contexte": c["id"], "ref": it["ref"], "document": it["document"],
                                "categorie": c["categorie"], "texte": it["texte"]})
    return pd.DataFrame(resumes), pd.DataFrame(classements), client.requetes

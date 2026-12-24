"""Controle des roles de passage par le LLM declare : echantillon stratifie par role (reproductible), lots de passages,
reponses en cache (ajout seul) par empreinte (modele, prompt, lot). Mesure l'accord regle / LLM au niveau du role et de la famille
(contenu / appareil), la seule distinction qui decide si un lieu va sur la carte."""
import json, collections, random

import pandas as pd

from . import rag as RG
from . import semantique as SM


def echantillon(RO, par_role, graine):
    out = []
    for role, g in sorted(RO.groupby("role"), key=lambda x: x[0]):
        ids = sorted(g.passage.astype(int))
        random.Random(f"{graine}:{role}").shuffle(ids)
        out += [(p, role) for p in ids[:par_role]]
    return out


def controler(RO, textes, prompt, nom_prompt, F, modele, par_role, graine, taille_lot, familles):
    from . import service_llm as AL
    f, connus = SM._cache_llm("service_llm", modele)
    client = AL.ServiceLlm(F)
    E = echantillon(RO, par_role, graine)
    regle = dict(E)
    lots = [E[i:i + taille_lot] for i in range(0, len(E), taille_lot)]
    rep_par_passage = {}
    for lot in lots:
        remis = {"passages": [{"id": str(p), "texte": " ".join(textes.get(p, "").split())[:900]} for p, _r in lot],
                 "reponse_attendue": prompt["reponse"]}
        cle = RG.empreinte([modele, nom_prompt, prompt, remis])
        if cle not in connus:
            texte, _prov = client.chat([{"role": "system", "content": prompt["consigne"]},
                                        {"role": "user", "content": json.dumps(remis, ensure_ascii=False)}], modele=modele, max_tokens=2500)
            e = {"cle": cle, "modele": modele, "prompt": nom_prompt, "reponse": texte}
            with open(f, "a") as fh: fh.write(json.dumps(e, ensure_ascii=False) + "\n")
            connus[cle] = e
        t = connus[cle]["reponse"]
        try:
            rep = json.loads(t[t.index("{"):t.rindex("}") + 1])
        except ValueError:
            rep = {"classements": []}
        for c in rep.get("classements", []):
            if str(c.get("id")) in {str(p) for p, _r in lot} and c.get("role") in prompt["categories"]:
                rep_par_passage[int(c["id"])] = c["role"]
    fam = {r: k for k, rs in familles.items() for r in rs}
    lignes = [{"passage": p, "role_regle": regle[p], "role_llm": rep_par_passage.get(p), "famille_regle": fam.get(regle[p]),
               "famille_llm": fam.get(rep_par_passage.get(p)), "texte": " ".join(textes.get(p, "").split())[:400]} for p, _r in E]
    X = pd.DataFrame(lignes)
    return X, client.requetes

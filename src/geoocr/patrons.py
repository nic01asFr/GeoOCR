"""Memoire des patrons de lecture, enchainements de patrons, empreinte d'analyse des documents et liens entre documents.

Demandes de l'utilisateur (2026-12-17) :
- conserver les patrons des documents pour reconnaitre les memes patrons ailleurs et savoir quoi chercher, comment, et dans
  quelles sources ;
- relier les documents qui partagent des patrons ;
- l'enchainement des patrons est lui-meme un patron ; c'est l'empreinte d'analyse du document.
Generique : aucune reference a un territoire ; codes et nombres masques (#).

Niveaux :
1. patron (observation) : compose « tete connecteur NOM » (etang de NOM ; recette = chemin qui l'a resolu, classe trouvee) ;
   contexte « deux mots avant NOM » (quartier de NOM ; succes = etabli par la convergence) ; gabarit = ligne repetee sur
   plusieurs pages (en-tete, adresse : signe d'une serie ou d'un auteur). Une mention incluse dans un compose n'est pas un
   second patron : le compose la porte.
2. enchainement : suite de 2 ou 3 patrons consecutifs dans un passage (« commune du NOM -> calanque de NOM »).
3. empreinte d'analyse du document : ses patrons et enchainements, ponderes par leur rarete dans l'ensemble lu (tf-idf),
   resumee par un simhash de 64 bits et par ses traits les plus caracteristiques.
Agregats : plan de recherche par signature (quoi chercher, comment, ou ; et ce qui suit d'habitude un patron) ; liens entre
documents par similarite d'empreinte (cosinus), avec gabarits et objets communs pour les expliquer.
"""
import collections
import hashlib
import math
import re

import pandas as pd

CHIFFRES = re.compile(r"\d+")
ETABLIS = {"commune", "confirme", "departage", "repris", "rattache", "recoupe"}
FLECHE = " -> "
COLONNES = ["document", "passage", "position", "famille", "signature", "recette", "classe", "succes"]


def abstraire(s):
    return CHIFFRES.sub("#", " ".join(str(s or "").split()))


def signature_contexte(g2, car_avant):
    """Deux mots avant le nom ; une ponctuation collee au nom remplace les mots (« ( NOM », « , NOM »)."""
    if car_avant not in ("espace", "debut_ou_fin", "saut_de_ligne", "apostrophe"):
        return abstraire(f"[{car_avant}] NOM")
    return abstraire(f"{g2} NOM") if str(g2).strip() else ""


def observations(document, composes, contextes, gabarits):
    """composes : [(passage, debut, fin, tete, connecteur, statut, resolution, categorie, service, service_ancre, service_classe)]
    contextes : [(passage, debut, g2, car_avant, categorie, convergence)] ; gabarits : [(passage, debut, ligne)]."""
    lignes, spans = [], collections.defaultdict(list)
    for p, deb, fin, tete, conn, statut, resol, categ, srv, ancre, scl in composes:
        spans[p].append((deb, fin))
        sig = abstraire(" ".join(x for x in (str(tete), str(conn or ""), "NOM") if x))
        if statut == "reference":
            rec, cls, ok = "gazetteer:" + str(resol).split(":")[0], str(categ), True
        elif srv and srv not in ("introuvable", "non_interroge_ponctuation"):
            rec, cls, ok = f"service:{srv}@{str(ancre).split(':')[0]}", str(scl or ""), True
        else:
            rec, cls, ok = (f"service:{srv}" if srv else f"gazetteer:{statut}"), "", False
        lignes.append((document, p, deb, "compose", sig, rec, cls, ok))
    for p, deb, g2, car, categ, conv in contextes:
        if any(a <= deb < b for a, b in spans.get(p, [])): continue  # incluse dans un compose : le compose porte le patron
        sig = signature_contexte(g2, car)
        if not sig: continue
        cat = str(categ or "")
        lignes.append((document, p, deb, "contexte", sig, cat, "", conv in ETABLIS))
    vues = set()
    for p, deb, ligne in gabarits:
        s = abstraire(ligne)
        if len(s) < 12 or s in vues: continue
        vues.add(s); lignes.append((document, p, deb, "gabarit", s, "", "", True))
    return lignes


def enchainements(obs, longueurs=(2, 3)):
    """Suites de patrons consecutifs dans un passage (gabarits exclus) : un enchainement est lui-meme un patron."""
    out = []
    o = obs[obs.famille != "gabarit"].sort_values(["document", "passage", "position"], kind="stable")
    for (doc, p), g in o.groupby(["document", "passage"], sort=False):
        el = [f"{f}:{s}" for f, s in zip(g.famille, g.signature)]
        ok = list(g.succes); pos = list(g.position)
        for n in longueurs:
            for i in range(len(el) - n + 1):
                out.append((doc, p, pos[i], f"enchainement_{n}", FLECHE.join(el[i:i + n]), "", "", all(ok[i:i + n])))
    return pd.DataFrame(out, columns=COLONNES)


def _tete3(df, cles, col):
    """Trois valeurs les plus frequentes de col par cle, egalites dans l'ordre de premiere apparition : « v:n | v:n »."""
    if not len(df): return pd.Series(dtype=object)
    c = df.groupby(cles + [col], sort=False).agg(n=("_i", "size"), premier=("_i", "min")).reset_index()
    c = c.sort_values(["n", "premier"], ascending=[False, True], kind="stable")
    c = c.groupby(cles, sort=False).head(3)
    c["t"] = c[col].astype(str) + ":" + c.n.astype(str)
    return c.groupby(cles, sort=False).t.agg(" | ".join)


def plan(obs):
    """Par signature : documents, occurrences, part de succes, recettes et classes qui ont marche ; pour un patron, ce qui le
    suit le plus souvent (anticiper quoi chercher ensuite). Calcul par regroupements (des millions de signatures sur le
    corpus) ; egalites departagees par l'ordre de premiere apparition."""
    o = obs.reset_index(drop=True).assign(_i=lambda d: range(len(d)))
    cles = ["famille", "signature"]
    B = o.groupby(cles, sort=True).agg(documents=("document", "nunique"), occurrences=("_i", "size"), n_ok=("succes", "sum"))
    B["part_succes"] = [round(int(k) / int(n), 3) for k, n in zip(B.n_ok, B.occurrences)]
    ok = o[o.succes]
    B["recettes_qui_marchent"] = _tete3(ok[ok.recette != ""], cles, "recette").reindex(B.index).fillna("")
    B["classes_trouvees"] = _tete3(ok[ok.classe != ""], cles, "classe").reindex(B.index).fillna("")
    e2 = o[o.famille == "enchainement_2"]
    if len(e2):
        ab = e2.signature.str.split(FLECHE, n=1, expand=True)
        S = pd.DataFrame({"a": ab[0].values, "b": ab[1].values, "_i": e2._i.values})
    else:
        S = pd.DataFrame(columns=["a", "b", "_i"])
    suiv = _tete3(S, ["a"], "b")
    cle_fs = B.index.get_level_values(0) + ":" + B.index.get_level_values(1)
    B["suivis_le_plus_souvent_par"] = suiv.reindex(cle_fs).fillna("").values
    B["documents"] = B.documents.astype(int); B["occurrences"] = B.occurrences.astype(int)
    return B.reset_index()[["famille", "signature", "documents", "occurrences", "part_succes", "recettes_qui_marchent",
                            "classes_trouvees", "suivis_le_plus_souvent_par"]]


def _simhash(poids):
    v = [0.0] * 64
    for f, w in poids.items():
        h = int(hashlib.sha256(f.encode()).hexdigest()[:16], 16)
        for i in range(64): v[i] += w if (h >> i) & 1 else -w
    return f"{sum(1 << i for i in range(64) if v[i] > 0):016x}"


def empreintes(obs, R):
    """Empreinte d'analyse de chaque document : patrons et enchainements (tf-idf sur l'ensemble lu), vecteur norme, simhash,
    traits caracteristiques. Renvoie (E, vecteurs)."""
    traits = obs.assign(f=obs.famille + ":" + obs.signature).groupby(["document", "f"]).size()
    n = obs.document.nunique(); df = traits.reset_index().groupby("f").document.nunique()
    vecteurs, lignes = {}, []
    for doc, g in traits.groupby(level=0):
        w = {f: (1 + math.log(c)) * math.log((1 + n) / (1 + df[f])) for (_d, f), c in g.items()}
        w = {f: x for f, x in w.items() if x > 0}
        norme = math.sqrt(sum(x * x for x in w.values())) or 1.0
        vecteurs[doc] = {f: x / norme for f, x in w.items()}
        top = sorted(vecteurs[doc].items(), key=lambda kv: (-kv[1], kv[0]))[: R["traits_caracteristiques"]]
        lignes.append([doc, _simhash(w), int(g.sum()), len(g), " || ".join(f for f, _x in top)])
    E = pd.DataFrame(lignes, columns=["document", "empreinte_simhash", "observations", "traits_distincts", "traits_caracteristiques"])
    return E, vecteurs


def _voisins_creux(vecteurs, R):
    """Similarites cosinus de tous les documents entre eux par produit de matrices creuses (corpus entier) ; pour chaque
    document, les candidats au-dessus du seuil (au plus 4 fois liens_max_par_document, le tri final reste celui du parcours)."""
    import numpy as np
    from scipy import sparse
    docs = sorted(vecteurs, key=str); traits = {}
    lig, col, val = [], [], []
    for i, d in enumerate(docs):
        for f, x in vecteurs[d].items():
            lig.append(i); col.append(traits.setdefault(f, len(traits))); val.append(x)
    X = sparse.csr_matrix((val, (lig, col)), shape=(len(docs), len(traits)))
    out, k = {}, 4 * R["liens_max_par_document"]
    for a0 in range(0, len(docs), 512):
        S = (X[a0:a0 + 512] @ X.T).toarray()
        for r in range(S.shape[0]):
            i = a0 + r; S[r, i] = 0.0
            j = np.nonzero(S[r] >= R["similarite_min"] - 1e-9)[0]
            if len(j) > k: j = j[np.argsort(-S[r, j], kind="stable")[:k]]
            out[docs[i]] = {docs[c]: float(S[r, c]) for c in j}
    return out


def liens_documents(vecteurs, obs, objets, R, documents=None):
    """Paires de documents par similarite d'empreinte (cosinus) ; gabarits et objets communs pour expliquer le lien.
    documents : ne calculer que les liens de ces documents (lecture d'un texte isole) ; sinon tous."""
    inv = collections.defaultdict(list)
    for d, v in vecteurs.items():
        for f, x in v.items(): inv[f].append((d, x))
    gab = obs[obs.famille == "gabarit"].groupby("document").signature.apply(set).to_dict()
    obj = objets.groupby("document").objet.apply(set).to_dict() if len(objets) else {}
    lignes = []
    voisins = _voisins_creux(vecteurs, R) if documents is None else None
    for a in sorted(documents or vecteurs):
        if voisins is not None:
            sim = voisins.get(a, {})
        else:
            sim = collections.Counter()
            for f, x in vecteurs.get(a, {}).items():
                for b, y in inv[f]:
                    if b != a: sim[b] += x * y
        for b, s in sorted(sim.items(), key=lambda kv: (-kv[1], str(kv[0])))[: R["liens_max_par_document"]]:
            if s < R["similarite_min"]: break
            communs = sorted(set(vecteurs[a]) & set(vecteurs[b]), key=lambda f: (-(vecteurs[a][f] * vecteurs[b][f]), f))[:3]
            lignes.append([a, b, round(s, 3), len(gab.get(a, set()) & gab.get(b, set())), len(obj.get(a, set()) & obj.get(b, set())),
                           " || ".join(communs)])
    return pd.DataFrame(lignes, columns=["document_a", "document_b", "similarite", "gabarits_communs", "objets_communs",
                                         "traits_communs_principaux"])

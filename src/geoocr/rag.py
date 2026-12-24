"""RAG de geomind : recuperation DECLAREE sur les index compiles (regle rag), pour les dossiers remis aux LLM et pour la recherche.

Recuperateurs (chaque item porte : id, document, passage, texte, recuperateur, index, rang, score) :
  motif     : gabarit d'expression sur les passages lus (texte normalise), « lieu lu apres » en option -> exact, pour une FORME
  lexical   : BM25 du corpus (fts_main_chunks, lecture seule, tous les documents)                -> rappel par les mots
  vectoriel : cosinus dans c.vecteurs (un seul espace vectoriel ; la requete est vectorisee par son modele) -> objets du graphe
  graphe    : voisins par les aretes de c.graphe
Fusion : RRF par les RANGS (les scores de recuperateurs ou d'espaces differents ne se comparent jamais).
Reordonnancement : reranker d'ServiceLlm, cache par (modele, requete, texte).
Selection : « echantillon » pour ESTIMER (tirage reproductible stratifie par document, sans tri par pertinence, qui biaiserait
l'estimation) ; « pertinence » pour REPONDRE (fusion, reordonnancement, plafond par document).
"""
import sys
import collections, hashlib, json
from pathlib import Path

import numpy as np, pandas as pd

from .chemins import REG, PAQUET
from . import espaces as ES
IDX = ES.IDX
CACHE = REG / "cache"


def canon(o): return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
def empreinte(o): return hashlib.sha256(canon(o).encode()).hexdigest()[:16]


def regles():
    return json.load(open(PAQUET / "declarations" / "regles.json"))


def version(index):
    """Empreinte du manifeste d'un index compile : elle entre dans la provenance de tout item qui en sort."""
    f = IDX / f"{index}.manifeste.json"
    return json.load(open(f)).get("empreinte") if f.exists() else None


# ------------------------------------------------------------------ corpus lu (charge une fois par processus)
_CORPUS = {}


def corpus():
    """Passages lus (ceux de c.lecture) : texte d'origine et normalise, debuts des mentions lues."""
    if "p" not in _CORPUS:
        import duckdb
        from . import normalisation as V
        L = pd.read_parquet(IDX / "c.lecture.parquet", columns=["passage", "debut"])
        con = duckdb.connect(ES.base_corpus(), read_only=True)
        con.execute("create temp table p as select unnest(?) as rid", [sorted({int(p) for p in L.passage})])
        rows = con.execute("select c.rowid, c.livrable_id, c.text from chunks c join p on c.rowid = p.rid order by c.rowid").fetchall()
        con.close()
        _CORPUS["p"] = [(int(rid), str(lid), t, *V.norm_map(t)) for rid, lid, t in rows if t]
        _CORPUS["debuts"] = L.groupby("passage").debut.apply(set).to_dict()
    return _CORPUS["p"], _CORPUS["debuts"]


def _fenetre(t, idx, a, b, avant, apres):
    a, b = idx[min(a, len(idx) - 1)], idx[min(b, len(idx) - 1)]
    return " ".join((t[max(0, a - avant):a] + "[[" + t[a:b].strip() + "]] " + t[b:b + apres]).split())


def motif(expression, lieu_lu=True, fenetre=(160, 120)):
    """Toutes les occurrences d'une expression (gabarit de relations_enoncees) dans les passages lus."""
    from . import relations_enoncees as RE
    g = RE.gabarits(pd.DataFrame([{"predicat": "x", "expression": expression}]), {"verification": {"x": "x"}})
    if not g: return []
    rx = g[0][2]
    P, debuts = corpus()
    out = []
    for rid, lid, t, tn, idx in P:
        for m in rx.finditer(tn):
            px = m.end("X"); fa = RE.ARTICLE.match(tn, px).end()
            lu = any(px <= d <= fa for d in debuts.get(rid, ()))
            if lieu_lu and not lu: continue
            out.append({"id": f"{rid}:{m.start()}", "document": lid, "passage": rid, "lieu_lu": lu,
                        "texte": _fenetre(t, idx, m.start() + 1, px, *fenetre), "recuperateur": "motif", "index": "c.lecture"})
    for i, it in enumerate(out): it["rang"] = i + 1
    return out


def lexical(requete, k=300, documents=None, longueur=500, phrase=False, conjonctif=False):
    """BM25 du corpus sur les passages (tous les documents, ou ceux donnes). phrase : tous les mots requis (conjonctif) et la
    forme normalisee presente telle quelle dans le passage (un nom de lieu n'est pas un sac de mots : « Saintes-Maries-de-la-Mer »)."""
    import duckdb
    from . import normalisation as V
    con = duckdb.connect(ES.base_corpus(), read_only=True); con.execute("load fts")
    filtre, params = "", [requete]
    if documents is not None:
        con.execute("create temp table d as select unnest(?) as lid", [sorted({str(x) for x in documents})])
        filtre = " and livrable_id in (select lid from d)"
    conj = ", conjunctive := 1" if (phrase or conjonctif) else ""
    lim = int(k) * (5 if phrase else 1)
    rows = con.execute(f"select rowid, livrable_id, text, s from (select rowid, livrable_id, text, fts_main_chunks.match_bm25(chunk_id, ?{conj}) s "
                       f"from chunks) where s is not null{filtre} order by s desc limit {lim}", params).fetchall()
    con.close()
    if phrase:
        n = f" {' '.join(V.norm(requete).split())} "
        rows = [r for r in rows if n in f" {' '.join(V.norm(str(r[2])).split())} "][: int(k)]
    return [{"id": f"{rid}", "document": str(lid), "passage": int(rid), "texte": " ".join(str(t).split())[:longueur],
             "recuperateur": "lexical", "index": "corpus.chunks.bm25", "rang": i + 1, "score": round(float(s), 3)}
            for i, (rid, lid, t, s) in enumerate(rows)]


# ------------------------------------------------------------------ vecteurs (un seul espace)
_VEC = {}

@ES.a_reinitialiser
def _nouvel_espace():
    _CORPUS.clear()
    _VEC.clear()


def _espace():
    if "G" not in _VEC:
        from . import chercher as CH
        _VEC["G"], _VEC["M"], _VEC["ev"] = CH.charger()
    return _VEC["G"], _VEC["M"], _VEC["ev"]


def vecteur_requete(texte):
    """Vecteur d'un texte dans l'espace de c.vecteurs ; cache partage avec c.vecteurs (meme espace, meme empreinte de texte)."""
    from . import service_llm as AL
    _G, _M, ev = _espace()
    four, modele, dim = ev.split(":")
    F = regles()["fournisseurs_semantiques"][four]
    m = F["interrogation"]["modeles"]["embeddings"]
    if (m["id"], str(m["dimension"])) != (modele, dim): raise RuntimeError(f"le fournisseur ne sert plus l'espace {ev}")
    f = CACHE / "vecteurs" / (ev.replace(":", "_").replace("/", "_") + ".parquet")
    C = pd.read_parquet(f)
    cle = hashlib.sha256(json.dumps(texte, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    hit = C[C.empreinte_texte == cle]
    if len(hit): v = np.asarray(hit.vec.iloc[0], dtype="float32")
    else:
        vs, _ = AL.ServiceLlm(F).embeddings([texte]); v = np.asarray(vs[0], dtype="float32")
        pd.concat([C, pd.DataFrame({"empreinte_texte": [cle], "vec": [v]})], ignore_index=True).to_parquet(f)
    return v / np.linalg.norm(v)


def vectoriel(requete, espaces=None, k=10, score_min=0.0):
    G, M, ev = _espace()
    s = M @ vecteur_requete(requete)
    masque = G.espace.isin(espaces).values if espaces else np.ones(len(G), bool)
    idx = np.where(masque & (s >= score_min))[0]
    o = idx[np.argsort(-s[idx], kind="stable")[:k]]
    return [{"id": f"{G.espace.iloc[j]}:{G.cle.iloc[j]}", "document": None, "espace": G.espace.iloc[j], "cle": G.cle.iloc[j],
             "texte": G.texte.iloc[j], "recuperateur": "vectoriel", "index": f"c.vecteurs[{ev}]", "rang": r + 1, "score": round(float(s[j]), 3)}
            for r, j in enumerate(o)]


def _index_passages():
    """empreinte du texte -> [(passage, document)] (index c.vecteurs_passages), charge une fois par processus."""
    if "passages" not in _VEC:
        I = pd.read_parquet(IDX / "c.vecteurs_passages.parquet", columns=["passage", "livrable_id", "empreinte_texte"])
        d = collections.defaultdict(list)
        for p, l, e in zip(I.passage.values, I.livrable_id.values, I.empreinte_texte.values): d[e].append((int(p), str(l)))
        _VEC["passages"] = d
    return _VEC["passages"]


def dense(requete, k=300, longueur=500):
    """Passages les plus proches de la requete dans l'espace de c.vecteurs (memes vecteurs que les objets de geomind) : le rappel
    par le sens (« erosion cotiere » trouve « recul du trait de cote »), que le BM25 n'a pas."""
    import duckdb
    from . import normalisation as V, vecteurs_passages as VP
    _G, _M, ev = _espace()
    idx = _index_passages()
    trouves = []
    for e, sc in VP.chercher(vecteur_requete(requete), ev, k * 2):
        for p, l in idx.get(e, [])[:1]:  # un texte repete : son premier passage
            trouves.append((p, l, sc))
        if len(trouves) >= k: break
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    con.execute("create temp table r as select unnest(?) as rid", [[p for p, _l, _s in trouves]])
    textes = dict(con.execute("select c.rowid, c.text from chunks c join r on c.rowid = r.rid").fetchall())
    con.close()
    return [{"id": str(p), "document": l, "passage": p, "texte": " ".join(str(textes.get(p, "")).split())[:longueur],
             "recuperateur": "dense", "index": f"c.vecteurs_passages[{ev}]", "rang": i + 1, "score": round(sc, 3)}
            for i, (p, l, sc) in enumerate(trouves)]


def _plier(t):
    """Minuscules sans accents, un caractere pour un caractere (les positions restent celles du texte d'origine)."""
    import unicodedata
    return "".join(unicodedata.normalize("NFD", ch)[0].lower() if ch.isalnum() else " " for ch in t)


def extrait(texte, noms, longueur=300, avant=110):
    """Extrait du texte centre sur la premiere mention d'un des noms (sinon le debut)."""
    import re
    p = _plier(texte)
    for n in noms:
        m = re.search(r"(?<![^\W_])" + r"[\W_]+".join(map(re.escape, _plier(n).split())) + r"(?![^\W_])", p)
        if m:
            a = max(0, m.start() - avant)
            return ("..." if a else "") + texte[a:a + longueur] + ("..." if a + longueur < len(texte) else "")
    return texte[:longueur]


def roles_de(passages):
    """passage -> role (c.roles_passages), lu par filtre : pas de chargement des 965 000 lignes."""
    ids = sorted({int(x) for x in passages})
    if not ids: return {}
    X = pd.read_parquet(IDX / "c.roles_passages.parquet", columns=["passage", "role"], filters=[("passage", "in", ids)])
    return dict(zip(X.passage.astype(int), X.role))


def appareil():
    """Roles de la famille appareil (regle roles_passages) : un lieu qui n'y figure que la n'est pas un lieu du document."""
    return set(regles()["roles_passages"]["familles"]["appareil"])


def cooccurrences(theme, noms, documents, fenetre, seuil_dense, longueur=300):
    """Ou le theme et le lieu se rencontrent dans chaque document, au grain du passage (rowid contigus dans l'ordre du document).
    Passage du theme : il contient tous les mots du theme (BM25 conjonctif) ou son vecteur est aussi proche du theme que les
    passages retenus sur tout le corpus (cosinus >= seuil_dense, le score du dernier retenu). Passage du lieu : il nomme le lieu
    (forme normalisee telle quelle). Preuve : passage (le meme), voisin (a fenetre passages au plus), document (ailleurs).
    -> {document: {preuve, distance, passages_theme, passages_lieu, passage}}."""
    import bisect, duckdb
    from . import normalisation as V, vecteurs_passages as VP
    documents = sorted({str(x) for x in documents})
    if not documents or not noms or not theme: return {}
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    con.execute("create temp table d as select unnest(?) as lid", [documents])
    rows = con.execute("select c.rowid, c.livrable_id, c.text from chunks c join d on c.livrable_id = d.lid order by c.rowid").fetchall()
    con.close()
    lex = {x["passage"] for x in lexical(theme, 100000, documents, conjonctif=True)}
    _G, _M, ev = _espace()
    lmax = regles()["passages_vectorises"]["longueur_max"]
    sim = VP.similarites(vecteur_requete(theme), [VP.empreinte_texte(" ".join(str(t).split())[:lmax]) for _r, _l, t in rows], ev)
    motifs = [f" {' '.join(V.norm(n).split())} " for n in noms]
    ROLE, EXCLU = roles_de([r for r, _l, _t in rows]), appareil()
    T, L, X = collections.defaultdict(list), collections.defaultdict(list), {}
    for (rid, lid, t), s in zip(rows, sim):
        rid = int(rid)
        if rid in lex or (s == s and s >= seuil_dense): T[lid].append(rid)
        n = f" {' '.join(V.norm(str(t)).split())} "
        if any(m in n for m in motifs) and ROLE.get(rid) not in EXCLU: L[lid].append(rid); X[rid] = " ".join(str(t).split())
    out = {}
    for lid in documents:
        t_, l_ = T.get(lid, []), L.get(lid, [])
        best = None
        for r in l_:  # passage du lieu le plus proche d'un passage du theme
            i = bisect.bisect_left(t_, r)
            dist = min([abs(r - t_[j]) for j in (i - 1, i) if 0 <= j < len(t_)] or [None], key=lambda x: 1e18 if x is None else x)
            if dist is not None and (best is None or dist < best[0]): best = (dist, r)
        preuve = None if not l_ else ("document" if best is None or best[0] > fenetre else ("passage" if best[0] == 0 else "voisin"))
        out[lid] = {"preuve": preuve, "distance": best[0] if best else None, "passages_theme": len(t_), "passages_lieu": len(l_),
                    "passage": extrait(X[best[1]] if best and best[0] <= fenetre else X[l_[0]], noms, longueur) if l_ else ""}
    return out


def graphe(noeud, k=50):
    A = pd.read_parquet(IDX / "c.graphe.aretes.parquet")
    V_ = A[(A.source == noeud) | (A.cible == noeud)].head(k)
    return [{"id": (r.cible if r.source == noeud else r.source), "document": None, "texte": r.predicat, "recuperateur": "graphe",
             "index": r.ensemble, "rang": i + 1} for i, r in enumerate(V_.itertuples())]


# ------------------------------------------------------------------ fusion, reordonnancement, selection
def rrf(listes, k=60, poids=None):
    """Fusion par les rangs, ponderee par recuperateur (poids declares : force de la preuve) ; chaque item garde ses rangs."""
    tot, items = collections.defaultdict(float), {}
    for L in listes:
        for it in L:
            tot[it["id"]] += (poids or {}).get(it["recuperateur"], 1.0) / (k + it["rang"])
            x = items.setdefault(it["id"], {**it, "rangs": {}})
            x["rangs"][it["recuperateur"]] = it["rang"]
    out = sorted(items.values(), key=lambda x: (-tot[x["id"]], x["id"]))
    for i, x in enumerate(out): x["rrf"] = round(tot[x["id"]], 5); x["rang"] = i + 1
    return out


def reordonner(requete, items, n=40):
    """Reranker d'ServiceLlm sur les n premiers ; cache par (modele, requete, texte). Les suivants gardent leur ordre, apres."""
    from . import service_llm as AL
    if not items: return items
    F = regles()["fournisseurs_semantiques"]["service_llm"]
    modele = F["interrogation"]["modeles"]["rerank"]["id"]
    f = CACHE / "rerank" / f"service_llm_{modele}.parquet"; f.parent.mkdir(parents=True, exist_ok=True)
    C = pd.read_parquet(f) if f.exists() else pd.DataFrame(columns=["cle", "score"])
    connus = dict(zip(C.cle, C.score))
    tete, queue = items[:n], items[n:]
    cles = [empreinte([modele, requete, it["texte"]]) for it in tete]
    manque = [i for i, c in enumerate(cles) if c not in connus]
    if manque:
        sc, _ = AL.ServiceLlm(F).rerank(requete, [tete[i]["texte"] for i in manque])
        for i, s in zip(manque, sc): connus[cles[i]] = s
        pd.DataFrame({"cle": list(connus), "score": list(connus.values())}).to_parquet(f)
    for it, c in zip(tete, cles): it["score_rerank"] = round(float(connus[c]), 4)
    tete = sorted(tete, key=lambda x: (-x["score_rerank"], x["rang"]))
    return tete + queue


def selectionner(items, mode, n, par_document=1, graine=0):
    if mode == "echantillon":
        par_doc = collections.defaultdict(list)
        for it in items: par_doc[it["document"]].append(it)
        docs = sorted(par_doc, key=lambda d: empreinte([graine, d]))
        out = []
        for d in docs:
            out += sorted(par_doc[d], key=lambda it: empreinte([graine, it["id"]]))[:par_document]
            if len(out) >= n: break
        return out[:n]
    vus, out = collections.Counter(), []
    for it in items:
        if vus[it.get("document")] >= par_document and it.get("document") is not None: continue
        vus[it.get("document")] += 1; out.append(it)
        if len(out) >= n: break
    return out


def dossier(nom_plan, cible, objet, **params):
    """Execute un plan declare (regle rag.plans) : le dossier dit ce qui a ete cherche, ou, comment, et dans quelle version
    des index ; son empreinte est la cle du cache des reponses du LLM."""
    P = regles()["rag"]["plans"][nom_plan]
    listes = []
    for r in P["recuperateurs"]:
        if r["type"] == "motif":
            listes.append(motif(params["expression"], r.get("lieu_lu", True), tuple(P.get("fenetre", (160, 120)))))
        elif r["type"] == "lexical":
            listes.append(lexical(params["requete"], r.get("k", 300), params.get("documents")))
        elif r["type"] == "vectoriel":
            listes.append(vectoriel(params["requete"], r.get("espaces"), r.get("k", 10)))
    items = listes[0] if len(listes) == 1 else rrf(listes, regles()["rag"]["fusion"]["k"])
    if P.get("reordonner"): items = reordonner(params["requete"], items, regles()["rag"]["reordonnancement"]["candidats_max"])
    choisis = selectionner(items, P["mode"], P["n"], P.get("par_document", 1), P.get("graine", 0))
    d = {"plan": {"nom": nom_plan, **P}, "cible": cible, "objet": objet,
         "trouves": len(items), "documents_trouves": len({it["document"] for it in items}),
         "items": [{"id": f"c{i + 1}", "ref": it["id"], "document": it["document"], "texte": it["texte"]} for i, it in enumerate(choisis)],
         "versions": {ix: version(ix) for ix in sorted({it["index"] for it in choisis if not it["index"].startswith(("c.vecteurs[", "corpus"))})}}
    d["empreinte"] = empreinte(d)
    return d

"""Recherche textuelle. Une requete est un texte court : elle est lue par le MEME Lecteur que les documents (territoire,
mentions, cles de lecture, composition, service, convergence). La lecture dit DANS QUOI et COMMENT chercher (le plan), le plan
s'execute, les resultats s'assemblent en un resultat final qui dit d'ou il vient.

  python rechercher.py "<requete>" [--sans-service]      -> out/recherches/<empreinte>.json + resume a l'ecran

Plan derive de la lecture (regle recherche) :
  lieux etablis (convergence)      -> emprise ; documents LUS qui etablissent ces lieux (c.geofacts : identite revisee, role du
                                      lieu, couche de carte retenue ; la recherche et la carte disent la meme chose d'un document)
  classes lues (noeud de c.classes) -> couche et filtre du referentiel ; objets de la classe dans l'emprise (service)
                                      classe OSM : equivalents BD TOPO par les aretes du graphe ; aucune classe lue : voisinage vectoriel
  relations enoncees (« a proximite de X », « au nord de X ») -> emprise elargie autour de X, relation verifiee sur les geometries
  theme (les mots qui restent)     -> passages BM25 de tous les documents, reordonnes par la requete entiere (reranker)
Resultat : documents (fusion des rangs theme + lieu, meilleur passage), objets (relation verifiee), et le plan suivi.
"""
import sys
import collections, json, re
from pathlib import Path

import pandas as pd
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform

from . import lire_texte as LT
from . import geomind_pilote as GP
from . import convergence as CV
from . import interroger as IQ
from . import rag as RG
from . import relations_enoncees as RE
from . import normalisation as V

from .chemins import REG, PAQUET
VERS_L93 = Transformer.from_crs(4326, 2154, always_xy=True)
VERS_WGS84 = Transformer.from_crs(2154, 4326, always_xy=True)


class Recherche:
    def __init__(self, lecteur=None):
        self.lecteur = lecteur or LT.Lecteur()
        self.R = RG.regles()["recherche"]
        self.R_re = RG.regles()["relations_enoncees"]
        corpus = GP.lire(GP.ES.corpus_id())
        self.titres = dict(zip(corpus.livrable_id.astype(str), corpus.titre))
        self.lus = set(GP.lire("c.territoire_documents").livrable_id.astype(str))
        # preuves de lieu = geofacts des couches retenues (roles d'appareil, acteurs, credits, identites non etablies : exclus)
        G = GP.lire("c.geofacts")
        G = G[G.couche_carte.isin(self.R["couches_preuve_lieu"]) & (G.statut != "exclu") & ~G.ambigu.astype(bool)].copy()
        pref = self.R["prefixe_identite"]
        G["ident"] = [f"{pref.get(r, r)}:{c}" for r, c in zip(G.referentiel, G.code)]
        G["poids"] = G.couche_carte.map(self.R["poids_couche"]).fillna(1.0)
        self.geofacts = G
        self.classes = GP.lire("c.classes").set_index("noeud").libelle.to_dict()
        self.couches = sorted({n.split(":")[1] for n in self.classes if n.startswith("bdtopo:") and not n.startswith("bdtopo:toponymie:")})
        T = GP.lire("c.convergence_relue", ".territoire_communal")
        self.territoire = T[T.role == "principale"].assign(commune=lambda d: "insee:" + d.commune.astype(str))

    # ------------------------------------------------------------------ comprendre : la lecture de la requete
    def comprendre(self, q, service=True):
        L = self.lecteur.lire([{"id": "requete", "titre": q, "pages": [q]}], service=service, patrons=False)
        M, O, C = L["M"], L["O"], L["C"]
        tn, idx = V.norm_map(q)
        lieux, pris = {}, []
        for r in C[C.convergence.isin(self.R["lieux_etablis"])].itertuples():
            for i in [x for x in str(r.choix).split(" ; ") if x]:
                lieux.setdefault(i, {"id": i, "nom": r.motif, "statut": r.convergence, "debut": int(r.debut), "fin": int(r.fin), "source": "lecture"})
            pris.append((int(r.debut), int(r.fin)))
        for i, l in L["ligne_objet"].items():
            o = O.loc[i]
            lieux.setdefault(l["id"], {"id": l["id"], "nom": l["nom"], "statut": "objet_service", "debut": int(o.debut), "fin": int(o.fin),
                                       "source": f"service:{o.service}", "classe": l.get("classe")})
            pris.append((int(o.debut), int(o.fin)))
        classes = []
        for r in M[(M.genre == "classe") & (M.statut == "retenu")].itertuples():
            for n in [x for x in str(r.resolution).split("|") if x]:  # une mention de classe peut designer plusieurs noeuds
                classes.append({"noeud": n, "mot": r.motif, "libelle": self.classes.get(n, ""), "source": "lecture"})
        relations = []
        for predicat, expression, rx, _u in self.lecteur.gabarits:
            for m in rx.finditer(tn):
                px = m.end("X"); fa = RE.ARTICLE.match(tn, px).end()
                cibles = [l for l in lieux.values() if px <= l["debut"] <= fa]
                if cibles:
                    relations.append({"predicat": predicat, "expression": expression, "objet": cibles[0]["id"], "objet_nom": cibles[0]["nom"]})
                    pris.append((m.start(), px))
        mots = []
        for m in re.finditer(r"[a-z0-9]+", tn):
            if any(a <= m.start() < b for a, b in pris) or m.group() in self.R["mots_outils"] or len(m.group()) < 3: continue
            mots.append(q[idx[m.start()]: idx[min(m.end(), len(idx) - 1)]].strip() if m.end() < len(idx) else q[idx[m.start()]:].strip())
        return {"requete": q, "lieux": list(lieux.values()), "classes": classes, "relations": relations, "theme": " ".join(mots),
                "_lecture": L}

    # ------------------------------------------------------------------ chercher : executer le plan
    def classes_a_chercher(self, comp):
        """Classes BD TOPO interrogeables : lues, ou equivalentes par le graphe (OSM -> BD TOPO), ou voisines par les vecteurs."""
        out, plan = [], []
        reelles = {c["mot"] for c in comp["classes"] if c["noeud"].startswith("bdtopo:") and not c["noeud"].startswith("bdtopo:toponymie:")}
        for c in comp["classes"]:
            if c["noeud"].startswith("bdtopo:toponymie:") and c["mot"] in reelles:
                continue  # la toponymie double la couche reelle (points sans nom) : la couche reelle suffit
            if c["noeud"].startswith("bdtopo:"):
                out.append({**c, "par": "lecture"})
            else:
                eq = [x["id"].split("geomind:classe:", 1)[1] for x in RG.graphe(f"geomind:classe:{c['noeud']}")
                      if x["id"].startswith("geomind:classe:bdtopo:")]
                out += [{"noeud": n, "mot": c["mot"], "libelle": self.classes.get(n, ""), "par": f"graphe:equivalent de {c['noeud']}"} for n in eq]
                couche = self.couche_nommee(c["mot"]) if not eq else None
                if couche:
                    out.append({"noeud": f"bdtopo:{couche}", "mot": c["mot"], "libelle": couche, "par": f"couche nommee par le mot ({c['noeud']} sans equivalent)"})
                elif not eq:
                    vois = [v for v in RG.vectoriel(c["mot"], ["geomind:classe"], k=10, score_min=self.R["classe_voisine_score_min"])
                            if v["cle"].startswith("bdtopo:") and "=" in v["cle"] and not v["cle"].startswith("bdtopo:toponymie:")][:1]
                    out += [{"noeud": v["cle"], "mot": c["mot"], "libelle": self.classes.get(v["cle"], ""),
                             "par": f"vectoriel:{v['score']} (pas d'equivalent declare de {c['noeud']})"} for v in vois]
                    if not vois: plan.append(f"classe {c['noeud']} : ni service, ni equivalent declare, ni voisine BD TOPO")
        if not out and comp["theme"]:
            for v in RG.vectoriel(comp["theme"], ["geomind:classe"], k=10, score_min=self.R["classe_voisine_score_min"]):
                if v["cle"].startswith("bdtopo:"):
                    out.append({"noeud": v["cle"], "mot": comp["theme"], "libelle": self.classes.get(v["cle"], ""),
                                "par": f"vectoriel:{v['score']}"})
        vus, uniques = set(), []
        for c in out:
            if c["noeud"] not in vus: vus.add(c["noeud"]); uniques.append(c)
        return uniques[: self.R["classes_max"]], plan

    def couche_nommee(self, mot):
        """Couche BD TOPO dont le nom est le mot (normalise, au singulier) : « cimetieres » -> cimetiere."""
        m = V.norm(mot).replace(" ", "_")
        for f in (m, re.sub(r"(s|x)$", "", m), re.sub(r"(s|x)(_|$)", r"\2", m)):
            if f in self.couches: return f
        return None

    def emprise(self, lieu, marge_m, GEO):
        g = GEO.de(lieu["id"]) if GEO is not None and not lieu["id"].startswith(("BATIMENT", "ZONE", "SURF")) else None
        if g is None and lieu.get("statut") == "objet_service" and GEO is not None:
            g = GEO.objet(lieu["id"], lieu.get("classe"))
        if g is None: return None, None
        x0, y0, x1, y1 = g.buffer(marge_m).bounds if marge_m else g.bounds
        lon0, lat0 = VERS_WGS84.transform(x0, y0); lon1, lat1 = VERS_WGS84.transform(x1, y1)
        return f"{lon0:.6f},{lat0:.6f},{lon1:.6f},{lat1:.6f}", g

    def objets(self, comp, classes, GEO):
        ign = self.lecteur.ign
        rel = {r["objet"]: r for r in comp["relations"]}
        out, plan = [], []
        for lieu in comp["lieux"]:
            r = rel.get(lieu["id"])
            marge = self.R["marge_emprise_m"].get(r["predicat"], self.R["marge_emprise_m"]["defaut"]) if r else self.R["marge_emprise_m"]["defaut"]
            bbox, gx = self.emprise(lieu, marge, GEO)
            if not bbox: plan.append(f"{lieu['nom']} : pas de geometrie, pas d'emprise"); continue
            for c in classes:
                parties = c["noeud"].split(":", 2)
                couche, filtre = parties[1], (parties[2] if len(parties) > 2 else "")
                attribut, valeur = filtre.split("=", 1) if "=" in filtre else (None, None)
                if attribut:
                    rep = IQ.executer(ign, "objets_classe_emprise", couche=couche, attribut=attribut, valeur=valeur, bbox=bbox)
                else:
                    rep = IQ.executer(ign, "objets_couche_emprise", couche=couche, bbox=bbox)
                plan.append(f"service BD TOPO {couche} [{f'{attribut} = {valeur}' if attribut else 'toute la couche'}] dans l'emprise de {lieu['nom']}"
                            + (f" elargie de {marge} m ({r['predicat']})" if r and marge else "") + f" : {len(rep['lignes'])} objets")
                for l in rep["lignes"][: self.R["objets_max"]]:
                    g = transform(VERS_L93.transform, shape(l["geometrie"])) if l.get("geometrie") else None
                    verdict, mesure = ("", "")
                    if r and g is not None and gx is not None:
                        verdict, mesure = RE.verifier(r["predicat"], r["expression"], g, gx, None, None, None, self.R_re)
                    elif not r and g is not None and gx is not None:
                        verdict, mesure = RE.verifier("dans", "dans {X}", g, gx, None, None, None, self.R_re) if gx.geom_type.endswith("Polygon") else ("", "")
                    c4326 = transform(VERS_WGS84.transform, g.centroid) if g is not None else None
                    out.append({"id": l["id"], "nom": l.get("nom"), "classe": c["libelle"] or c["noeud"], "par": c["par"],
                                "lieu": lieu["nom"], "relation": r["predicat"] if r else "dans_l_emprise", "verdict": verdict,
                                "mesure": mesure, "lon": round(c4326.x, 5) if c4326 else None, "lat": round(c4326.y, 5) if c4326 else None})
        ordre = {"verifiee": 0, "confirmee": 0, "vraie": 0}
        out.sort(key=lambda o: (ordre.get(str(o["verdict"]).split(":")[0], 1), str(o["nom"])))
        return out, plan

    def documents(self, comp):
        plan, listes = [], []
        ids = {l["id"] for l in comp["lieux"]}
        noms = list(dict.fromkeys(l["nom"] for l in comp["lieux"]))
        terr_ids = set()  # un nom a plusieurs codes (commune et arrondissements) : une fois
        if ids:
            terr = self.territoire[self.territoire.commune.isin(ids)].sort_values(["part", "livrable_id"], ascending=[False, True])
            L_terr = [{"id": str(d), "document": str(d), "texte": "", "recuperateur": "lieu_territoire", "index": "c.convergence_relue.territoire_communal",
                       "rang": i + 1} for i, d in enumerate(dict.fromkeys(terr.livrable_id.astype(str)))]
            # le lieu lui-meme, ou un objet situe dans la commune (communes de rattachement du geofact)
            G = self.geofacts
            hit = G[G.ident.isin(ids) | G.communes.fillna("").map(lambda s: bool(ids & {"insee:" + c for c in s.split("|") if c}))]
            par = hit.groupby("livrable_id").poids.sum().sort_values(ascending=False, kind="stable")
            L_ment = [{"id": str(d), "document": str(d), "texte": "", "recuperateur": "lieu_mention", "index": "c.geofacts",
                       "rang": i + 1} for i, d in enumerate(par.index)]
            L_txt, vus = [], set()
            for nom in noms:
                for it in RG.lexical(nom, self.R["lexical_k"], phrase=True):  # un document a le rang de son meilleur passage
                    if it["document"] not in vus:
                        vus.add(it["document"]); L_txt.append({**it, "id": it["document"], "recuperateur": "lieu_texte"})
            for i, it in enumerate(L_txt): it["rang"] = i + 1
            listes += [L_terr, L_ment, L_txt]
            terr_ids = {x["document"] for x in L_terr}
            plan.append(f"documents lus dont {', '.join(noms)} ({len(ids)} codes) est le territoire principal : {len(L_terr)} ; "
                        f"qui l'etablissent en passant : {len(L_ment)} ; passages qui le nomment (tous les documents) : {len(L_txt)}")
        # le theme est cherche sur ses seuls mots : le lieu a ses propres signaux et ne compte qu'une fois dans la fusion
        theme = comp["theme"].strip()
        passages = {}
        if theme:
            P_lex = RG.lexical(theme, self.R["lexical_k"])
            P_den = RG.dense(theme, self.R["dense_k"])
            P = RG.rrf([P_lex, P_den], RG.regles()["rag"]["fusion"]["k"])
            P = RG.reordonner(theme, P, self.R["rerank_candidats"])
            n_lex, n_den = len({x["document"] for x in P_lex}), len({x["document"] for x in P_den})
            seuls_dense = len({x["document"] for x in P_den} - {x["document"] for x in P_lex})
            for it in P:
                passages.setdefault(it["document"], it)
            L_theme = [{"id": d, "document": d, "texte": it["texte"], "recuperateur": "theme", "index": "corpus.chunks.bm25+c.vecteurs_passages+rerank",
                        "rang": i + 1} for i, (d, it) in enumerate(passages.items())]
            listes.append(L_theme)
            plan.append(f"theme « {theme} » : BM25 ({n_lex} documents) + vecteurs ({n_den} documents, dont "
                        f"{seuls_dense} que le BM25 ne trouve pas), fusion des rangs, {min(len(P), self.R['rerank_candidats'])} reordonnes "
                        f"par la requete : {len(L_theme)} documents")
        k, w = RG.regles()["rag"]["fusion"]["k"], self.R["poids_documents"]
        rangs = collections.defaultdict(dict)
        for L_ in listes:
            for it in L_: rangs[it["document"]][it["recuperateur"]] = it["rang"]
        def score(d):
            r = rangs[d]
            lieu = max([w[s] / (k + r[s]) for s in ("lieu_territoire", "lieu_texte", "lieu_mention") if s in r] or [0.0])
            return (w["theme"] / (k + r["theme"]) if "theme" in r else 0.0) + lieu
        theme_present = any(L_ and L_[0]["recuperateur"] == "theme" for L_ in listes)
        candidats = [d for d in rangs if "theme" in rangs[d]] if theme_present and comp["theme"] else list(rangs)
        # intention « theme ET lieu » : la preuve de leur rencontre ordonne les groupes (regle recherche.cooccurrence), le score
        # ordonne chaque groupe. La rencontre se lit au grain du passage dans tous les documents du theme, pas seulement dans les
        # documents ou un passage nommant le lieu a ete retrouve.
        CO, preuve = self.R["cooccurrence"], {}
        if ids and theme and candidats:
            seuil = min(x["score"] for x in P_den) if P_den else 1.0
            C = RG.cooccurrences(theme, noms, candidats, CO["fenetre_passages"], seuil)
            for d in candidats:
                c = C.get(d, {})
                pr = c.get("preuve")
                if d in terr_ids and pr != "passage": pr = "territoire"
                if pr is None and "lieu_mention" in rangs[d]: pr = "document"
                preuve[d] = {**c, "preuve": pr}
        groupe = {p_: i for i, g in enumerate(CO["groupes"]) for p_ in g}
        F = sorted(candidats, key=lambda d: (groupe.get((preuve.get(d) or {}).get("preuve"), len(groupe)), -score(d), d))
        plan.append("fusion : " + ("theme requis, " if theme_present and comp["theme"] else "") + "lieu compte une fois (sa meilleure preuve)")
        if preuve:
            n = collections.Counter(v["preuve"] or "theme seul" for v in preuve.values())
            plan.append("rencontre du theme et du lieu, par passage (" + str(len(preuve)) + " documents du theme) : "
                        + " ; ".join(f"{k_} {n[k_]}" for k_ in [p_ for g in CO["groupes"] for p_ in g] + ["theme seul"] if n[k_])
                        + f" -> ordre : {' > '.join('/'.join(g) for g in CO['groupes'])} > theme seul")
        out = []
        for d in F[: self.R["documents_max"]]:
            p, c = passages.get(d), preuve.get(d) or {}
            out.append({"document": d, "titre": str(self.titres.get(d, ""))[:110], "rangs": rangs[d], "score": round(score(d), 5),
                        "lu_par_geomind": d in self.lus, "preuve_lieu": c.get("preuve"), "distance_passages": c.get("distance"),
                        "passage": (c.get("passage") if c.get("preuve") in ("passage", "voisin") else (p or {}).get("texte", ""))[:300],
                        "score_rerank": (p or {}).get("score_rerank")})
        return out, plan

    def rechercher(self, q, service=True):
        comp = self.comprendre(q, service)
        GEO = comp["_lecture"]["GEO"]
        classes, plan_c = self.classes_a_chercher(comp)
        objets, plan_o = self.objets(comp, classes, GEO) if (classes and comp["lieux"] and service) else ([], [])
        docs, plan_d = self.documents(comp)
        res = {"requete": q, "compris": {k: comp[k] for k in ("lieux", "classes", "relations", "theme")},
               "classes_interrogees": classes, "plan": plan_c + plan_o + plan_d, "objets": objets, "documents": docs}
        res["empreinte"] = RG.empreinte({"requete": q, "service": service})
        f = GP.SORTIE / "recherches" / f"{res['empreinte']}.json"; f.parent.mkdir(parents=True, exist_ok=True)
        json.dump(res, open(f, "w"), ensure_ascii=False, indent=1, default=str)
        return res


def afficher(res):
    c = res["compris"]
    print(f"\n=== {res['requete']}")
    print("lieux     :", "; ".join(f"{l['nom']} -> {l['id']} ({l['statut']})" for l in c["lieux"]) or "-")
    print("classes   :", "; ".join(f"{x['mot']} -> {x['noeud']}" for x in c["classes"]) or "-")
    print("relations :", "; ".join(f"{r['predicat']} {r['objet_nom']}" for r in c["relations"]) or "-")
    print("theme     :", c["theme"] or "-")
    print("interroge :", "; ".join(f"{x['libelle'] or x['noeud']} [{x['par']}]" for x in res["classes_interrogees"]) or "-")
    print("plan :"); [print("  -", p) for p in res["plan"]]
    print(f"objets ({len(res['objets'])}) :")
    for o in res["objets"][:8]: print(f"  {o['nom']} [{o['classe']}] {o['relation']} {o['lieu']} : {o['verdict']} {o['mesure']}")
    print(f"documents ({len(res['documents'])}) :")
    for d in res["documents"][:8]:
        print(f"  {d['document']:>8} {'lu ' if d['lu_par_geomind'] else '   '} {str(d.get('preuve_lieu') or '-'):<10} {d['rangs']} {d['titre'][:80]}")
        if d.get("preuve_lieu") in ("passage", "voisin"): print(f"           « {d['passage'][:170]} »")


if __name__ == "__main__":
    args = sys.argv[1:]
    R = Recherche()
    for q in [a for a in args if not a.startswith("--")]:
        afficher(R.rechercher(q, service="--sans-service" not in args))

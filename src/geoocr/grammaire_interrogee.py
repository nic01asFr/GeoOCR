"""Grammaire nationale par interrogation : le corpus propose des tetes, les services disent ce qu'elles sont.

1. Candidates : dans c.contextes, le mot place devant un nom propre, soit en minuscule suivi d'un connecteur
   (« rade de [Toulon] »), soit en majuscule colle au nom (« Direction [Territoriale Mediterranee] »).
   On garde la forme ecrite (accents), car la BD TOPO respecte les accents ; mots outils exclus (classe fermee declaree).
2. Pour chaque candidate, on interroge (sans rien copier) :
   - BD TOPO toponymie : nombre de noms qui commencent par la tete, echantillon (classes, natures, connecteurs) ;
   - BD TOPO voies nommees : nombre de voies de ce type (type_voie) ;
   - SIRENE, services publics : nombre d'organismes, part de ceux dont le nom commence par la tete.
3. Statut : tete_de_lieu, tete_de_voie, tete_d_organisme (plusieurs possibles), ou non_tete.
   Le motif compile a le meme format que c.grammaire_noms, avec les connecteurs observes dans les reponses.
"""
import collections, json, math, re

import pandas as pd
from . import normalisation as V
from . import grammaire as GR
from . import interroger as IQ


def _candidates(C, R, conns):
    mots_conn = {w for c in conns for w in c.split()}
    outils = set(R["mots_outils"]) | set(V.ARTICLES) | mots_conn
    vu = collections.defaultdict(lambda: {"mentions": 0, "livrables": set(), "formes": collections.Counter(), "positions": collections.Counter(),
                                          "minuscules": 0})
    for r in C.itertuples():
        # tete en minuscule : <mot> <connecteur> [Nom]
        tn = r.g3.replace("’", " ").replace("'", " ").split()
        tb = r.g3_brut.replace("’", " ").replace("'", " ").split()
        if len(tn) == len(tb):
            for k in (2, 1):
                if len(tn) > k and " ".join(tn[-k:]) in set(conns) | {"d", "l"}:
                    w, f = tn[-k - 1], tb[-k - 1]
                    if w.isalpha() and len(w) >= R["lettres_min"] and w not in outils:
                        v = vu[w]; v["mentions"] += 1; v["livrables"].add(r.livrable_id); v["formes"][f.lower()] += 1; v["positions"]["avant_connecteur"] += 1
                        v["minuscules"] += f[:1].islower()
                    break
        # tete en majuscule collee au nom : premier mot de la suite en majuscule
        if r.suite_avant:
            f = r.suite_avant.split()[0]
            w = V.norm(f).strip()
            if w.isalpha() and len(w) >= R["lettres_min"] and w not in outils:
                v = vu[w]; v["mentions"] += 1; v["livrables"].add(r.livrable_id); v["formes"][f.lower()] += 1; v["positions"]["majuscule_collee"] += 1
    # seuil relatif au corpus lu (meme selectivite que le pilote : 2 livrables sur 803) ; jamais sous livrables_min
    n_livrables = C.livrable_id.nunique()
    seuil = max(R["livrables_min"], math.ceil(R.get("part_livrables_min", 0) * n_livrables))
    rows = []
    for w, v in vu.items():
        if len(v["livrables"]) < seuil: continue
        # formes d'interrogation (le service ne neutralise pas les accents) : la plus frequente des formes accentuees et la plus frequente
        # tout court ; quand elles different, c'est le service qui tranche (« sité » faute isolee contre « site » ; « étang » contre « ETANG »)
        formes = [f for f, _ in v["formes"].most_common()]
        accentuees = [f for f in formes if f != V.norm(f).strip()]
        forme = (accentuees or formes)[0]
        rows.append({"tete": w, "forme": forme, "forme_alt": formes[0] if formes[0] != forme else "",
                     "formes": " | ".join(formes[:4]), "mentions": v["mentions"], "part_minuscule": round(v["minuscules"] / v["mentions"], 3),
                     "livrables": len(v["livrables"]), "positions": json.dumps(dict(v["positions"]), ensure_ascii=False)})
    return pd.DataFrame(rows).sort_values(["livrables", "mentions", "tete"], ascending=[False, False, True]).reset_index(drop=True)


def mots_de_predicats(preds, R):
    """Premier mot lexical des expressions de predicats declarees (sud, pres, bord, mais aussi carrefour, sommet, quartier) :
    simple indicateur, la syntaxe ne separe pas « au sud de » de « au carrefour de » ; c'est la BD TOPO qui tranche."""
    determinants = set(R["determinants"])
    mots = set()
    for p in preds:
        for ex in p["expressions"]:
            t = V.norm(ex.replace("{X}", " ")).replace("'", " ").replace("’", " ").split()
            t = [w for w in t if w not in R["prepositions"]]
            if t and t[0] not in determinants and t[0].isalpha() and len(t[0]) >= R["lettres_min"]:
                mots.add(t[0])
    return mots


def c_grammaire_interrogee(ctx, lire, ecrire, ens, preds):
    R = ctx.regles["grammaire_interrogee"]
    Rg = ctx.regles["grammaire_noms"]
    conns = GR._connecteurs(Rg)
    C = lire("c.contextes")
    C = C[C.strate != "classe"]
    cand = _candidates(C, R, conns)
    g13 = set(lire("c.grammaire_noms").tete)
    mots_predicats = mots_de_predicats(preds, R)
    ign, sir = ens["ign.bdtopo.service"], ens["insee.sirene.service"]
    k = ctx.regles["composition"]["specifique_mots_max"] - 1
    def une(c):
        """Une candidate : interrogations et statut ; les fils partagent l'espacement declare de chaque service."""
        erreurs = 0
        forme = c.forme
        t_ign = IQ.executer(ign, "compter_tete", tete=forme)
        if c.forme_alt:
            t_alt = IQ.executer(ign, "compter_tete", tete=c.forme_alt)
            if (t_alt["total"] or 0) > (t_ign["total"] or 0):
                forme, t_ign = c.forme_alt, t_alt
        t_voie = IQ.executer(ign, "compter_type_voie", type_voie=c.tete)
        t_sir = IQ.executer(sir, "compter_tete_organisme", tete=forme)
        erreurs += sum(1 for x in (t_ign, t_voie, t_sir) if x["erreur"])
        n_ign, n_voie, n_sir = t_ign["total"] or 0, t_voie["total"] or 0, t_sir["total"] or 0
        classes, connecteurs = [], collections.Counter()
        classe_dom, part_classe = "", 0.0
        if n_ign >= R["tete_total_min"]:
            # echantillon etale sur toute la reponse (trie par nom : le prefixe de cleabs range par classe, une page serait une classe)
            pages = R["echantillon_pages"] if n_ign > R["echantillon"] else 1
            par_page = R["echantillon"] // pages
            L = []
            for i in range(pages):
                e = IQ.executer(ign, "echantillon_tete", tete=forme, n=par_page, depart=i * n_ign // pages)
                erreurs += bool(e["erreur"]); L += e["lignes"]
            cl = collections.Counter((l["classe"], l["nature"]) for l in L)
            classes = [{"referentiel": "bdtopo", "classe": a, "nature": b, "n": n} for (a, b), n in cl.most_common(Rg["natures_max_par_tete"])]
            for l in L:
                d = GR.decouper(V.norm(l["nom"] or "").strip(), conns)
                if d and d[0] == c.tete: connecteurs[d[1]] += 1
            n_ech = len(L)
            info = collections.Counter(l["classe"] for l in L if l["classe"] not in R["classes_non_informatives"]
                                       and l["nature"] not in R["classes_non_informatives"])
            if info: classe_dom, n_dom = info.most_common(1)[0]; part_classe = n_dom / n_ech
        else:
            n_ech = 0
        noms_sir = [V.norm(l["nom"] or "").strip() for l in t_sir["lignes"]]
        publics = [str(l.get("nature") or "")[:1] in R["categories_juridiques_publiques"] for l in t_sir["lignes"]]
        part_sir = round(sum(1 for n, p in zip(noms_sir, publics) if p and n.split()[:1] == [c.tete]) / len(noms_sir), 3) if noms_sir else 0.0
        part_conn = (sum(n for a, n in connecteurs.items() if a) / n_ech) if n_ech else 0.0
        minuscule = c.part_minuscule >= R["part_minuscule_min"]
        statut = []
        # meme usage des deux cotes : le corpus lit « <tete> <connecteur> Nom », la BD TOPO doit nommer ses objets de la meme facon
        # (« l'ensemble de » contre « Ensemble scolaire X » : meme mot, pas la meme tete)
        if minuscule and n_ign >= R["tete_total_min"] and part_conn >= R["part_connectee_min"] and part_classe >= R["part_classe_min"]:
            statut.append("tete_de_lieu")
        if minuscule and n_voie >= R["tete_total_min"]: statut.append("tete_de_voie")
        if part_sir >= R["part_en_tete_min_organisme"]: statut.append("tete_d_organisme")
        tot = sum(connecteurs.values())
        conn = {a: int(b) for a, b in connecteurs.items() if tot and b / tot >= Rg["connecteur_part_min"]}
        cl_conn = [x for x in conn if x]
        partie = ""
        if cl_conn:
            partie = "(?:(?P<conn>" + "|".join(re.escape(x) for x in sorted(cl_conn, key=len, reverse=True)) + ") )" + ("" if conn.get("", 0) else "")
            partie += "" if not conn.get("", 0) else "?"
        motif = (r" (?P<tete>" + re.escape(c.tete) + r")(?:s|x)? " + partie + r"(?P<specifique>[^ ]+(?: [^ ]+){0,%d})(?= |$)" % k) if "tete_de_lieu" in statut or "tete_de_voie" in statut else ""
        return {"tete": c.tete, "forme_interrogee": forme, "formes_lues": c.formes, "mentions_corpus": c.mentions, "livrables_corpus": c.livrables,
                       "positions_corpus": c.positions, "dans_grammaire": c.tete in g13,
                       "mot_de_predicat": c.tete in mots_predicats, "part_minuscule": c.part_minuscule, "bdtopo_noms": n_ign, "bdtopo_echantillon": n_ech,
                       "part_connectee": round(part_conn, 3), "classe_dominante": classe_dom, "part_classe_dominante": round(part_classe, 3),
                       "bdtopo_classes": json.dumps(classes, ensure_ascii=False),
                       "connecteurs": json.dumps(conn, ensure_ascii=False), "bdtopo_voies": n_voie,
                       "sirene_services_publics": n_sir, "sirene_part_en_tete": part_sir,
                       "sirene_exemples": " | ".join(l["nom"] or "" for l in t_sir["lignes"][:3])[:300],
                       "statut": "+".join(statut) or "non_tete", "motif": motif}, erreurs

    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(max_workers=R.get("fils", 1)) as ex:
        res = list(ex.map(une, cand.itertuples()))   # map garde l'ordre des candidates
    lignes = [r for r, _ in res]; erreurs = sum(e for _, e in res)
    G = pd.DataFrame(lignes)
    ecrire(ctx.id, G)
    vc = G.statut.str.split("+").explode().value_counts().to_dict()
    return {"candidates": len(G), "requetes_en_erreur": erreurs, "par_statut": vc,
            "tetes_de_lieu_hors_grammaire": " ".join(G[G.statut.str.contains("tete_de_lieu") & ~G.dans_grammaire].tete.head(40)),
            "tetes_d_organisme": " ".join(G[G.statut.str.contains("organisme")].tete.head(40))}

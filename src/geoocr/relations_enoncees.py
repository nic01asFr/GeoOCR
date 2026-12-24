"""Relations enoncees : les expressions de relation du texte (c.predicats_textuels : « au nord de X », « traverse X »,
« a 300 m de X », « entre X et Y »), lues entre des resultats remontes, verifiees sur leurs geometries reelles.

Le sujet d'une relation est le resultat le plus proche avant l'expression, dans la meme phrase ; son objet commence juste
apres l'expression (article admis). Sujet et objet peuvent etre encore ambigus : chaque couple de candidats est verifie, et un
candidat qui verifie la relation enoncee avec un resultat etabli recoit l'appui « geo:relation_enoncee » (convergence).
Verdicts : verifiee, contredite, non_verifiable (pas de geometrie, ou predicat sans verification : amont/aval, PR).
"""
import math, re

from shapely.ops import unary_union

from . import normalisation as V

PLACE = re.compile(r"\{([XYN])\}")
ARTICLE = re.compile(r"(?:la |le |les |l |du |des |de la |de l |d )?")
FIN_DE_PHRASE = re.compile(r"[.;!?](\s|$)")
SECTEURS = {"nord": 0, "nord-est": 45, "est": 90, "sud-est": 135, "sud": 180, "sud-ouest": 225, "ouest": 270, "nord-ouest": 315}
UNITES = {"km": 1000.0, "m": 1.0, "metres": 1.0, "mètres": 1.0}


def gabarits(P, R):
    """Expressions declarees -> [(predicat, expression, regex sur le texte normalise, unite)]. Seules les expressions dont
    l'objet suit l'expression ({X} en dernier, ou « entre {X} et {Y} ») sont lues."""
    out = []
    for r in P.itertuples():
        if r.predicat not in R["verification"]: continue
        parts = PLACE.split(r.expression)
        if parts[-1].strip() or parts[-2] not in ("X", "Y") or parts[0].strip() == "": continue
        rx, unite = "", None
        for i, p in enumerate(parts):
            if i % 2 == 0:
                n = " ".join(V.norm(p).split())
                if n:
                    e = re.escape(n)
                    if n == "de" or n.endswith(" de"): e = e[:-2] + "d(?:e)?"  # elision : « au nord d'Aix » (normalise « d aix »)
                    rx += " " + e
            elif p == "N":
                rx += r" (?P<N>\d+)"
                unite = next((UNITES[u] for u in UNITES if re.search(rf"\{{N\}}\s*{u}\b", r.expression)), None)
            elif p == "X":
                rx += " (?P<X>)"; break  # « entre {X} et {Y} » : Y est cherche apres la fin de X
        out.append((r.predicat, r.expression, re.compile(rx), unite))
    return out


def _secteur(expression):
    e = V.norm(expression)
    for s in sorted(SECTEURS, key=len, reverse=True):
        if f" {V.norm(s)} " in f" {e} ": return s
    return None


def verifier(predicat, expression, ga, gb, gy, n, unite, R):
    """(verdict, mesure) d'une relation sujet ga -> objet gb (gy : second objet de « entre »)."""
    if ga is None or gb is None or ga.is_empty or gb.is_empty: return "non_verifiable", ""
    v = R["verification"][predicat]; tol = R["tolerance_m"]
    d = ga.distance(gb)
    surf_a, surf_b = ga.geom_type.endswith("Polygon"), gb.geom_type.endswith("Polygon")
    ponct_a, ponct_b = ga.geom_type == "Point", gb.geom_type == "Point"
    # un point ne represente qu'une position : ni contenant, ni etendue, ni bord
    if v == "dans" and not surf_b: return "non_verifiable", "objet_sans_surface"
    if v == "intersecte" and not (surf_a or surf_b or (not ponct_a and not ponct_b)): return "non_verifiable", "sans_etendue"
    if v == "contact" and ponct_a and ponct_b: return "non_verifiable", "deux_points"
    if v == "dans":
        ok = ga.within(gb.buffer(tol)) or (ga.geom_type.endswith("Polygon") and ga.intersection(gb).area >= R["part_dans_min"] * ga.area) \
            or (not ga.geom_type.endswith("Polygon") and ga.intersection(gb.buffer(tol)).length >= R["part_dans_min"] * ga.length > 0)
        return ("verifiee" if ok else "contredite"), round(d, 1)
    if v == "intersecte":
        return ("verifiee" if ga.intersects(gb.buffer(tol)) else "contredite"), round(d, 1)
    if v == "contact":
        return ("verifiee" if d <= R["contact_m"] else "contredite"), round(d, 1)
    if v == "proximite":
        return ("verifiee" if d <= R["proche_m"] else "contredite"), round(d, 1)
    if v == "distance_enoncee":
        if n is None or unite is None: return "non_verifiable", ""
        lim = n * unite * R["distance_enoncee_marge"] + tol
        return ("verifiee" if d <= lim else "contredite"), round(d, 1)
    if v == "direction":
        s = _secteur(expression)
        if s is None: return "non_verifiable", ""
        a, b = ga.centroid, gb.centroid
        if a.distance(b) < tol: return "non_verifiable", "confondus"
        cap = math.degrees(math.atan2(a.x - b.x, a.y - b.y)) % 360
        ecart = min(abs(cap - SECTEURS[s]), 360 - abs(cap - SECTEURS[s]))
        return ("verifiee" if ecart <= R["direction_demi_secteur_deg"] else "contredite"), round(cap)
    if v == "entre":
        if gy is None or gy.is_empty: return "non_verifiable", ""
        couloir = unary_union([gb, gy]).convex_hull.buffer(max(tol, R["entre_couloir_part"] * gb.centroid.distance(gy.centroid)))
        return ("verifiee" if ga.intersects(couloir) else "contredite"), round(ga.distance(couloir), 1)
    return "non_verifiable", ""


ETABLIS = ("commune", "confirme", "departage", "repris", "rattache")


def resultats(Cd, Od, resol, ids_service=None, candidats_max=8):
    """Resultats d'un document, par passage : (debut, fin, designation, [ids], etabli). Mentions evaluees par la convergence
    (etablies : leur choix ; encore ouvertes : leurs candidats, s'ils sont peu nombreux) et objets composes resolus
    (trouves par service, ids_service : index de Od -> id, ou reference unique du gazetteer)."""
    res = {}
    for r in Cd.itertuples():
        etabli = r.convergence in ETABLIS
        ids = [x for x in str(r.choix).split(" ; ") if x] if etabli else [x for x in str(resol.get((r.passage, r.debut), "")).split("|") if x]
        if etabli or 0 < len(ids) <= candidats_max: res.setdefault(r.passage, []).append((int(r.debut), int(r.fin), r.motif, ids, etabli))
    for i, o in Od.iterrows():
        nom = " ".join(str(o.forme).split())
        if ids_service and i in ids_service:
            res.setdefault(o.passage, []).append((int(o.debut), int(o.fin), nom, [ids_service[i]], True))
        elif o.statut == "reference" and len([x for x in str(o.resolution).split("|") if x]) == 1:
            res.setdefault(o.passage, []).append((int(o.debut), int(o.fin), nom, [str(o.resolution)], True))
    return res


def lire_relations(passages, resultats, G, R):
    """passages : passage -> (texte, t, idx) ; resultats : passage -> [(debut, fin, motif, [ids candidats], etabli)] ;
    G : id -> geometrie L93 ou None. Renvoie (relations, appuis) : une ligne par relation et par couple de candidats verifie,
    et {(passage, debut): {ids qui verifient une relation avec un resultat etabli}}."""
    lignes, appuis = [], {}
    for passage, (texte, t, idx) in passages.items():
        res = sorted(resultats.get(passage, []))
        if not res: continue
        for predicat, expression, rx, unite in G["gabarits"]:
            for m in rx.finditer(t):
                px = m.end("X")
                a_x = ARTICLE.match(t, px)
                ob = [r for r in res if px <= r[0] <= a_x.end()]
                if not ob: continue
                ob = ob[0]
                av = [r for r in res if r[1] <= m.start() and m.start() - r[1] <= R["fenetre_sujet"]]
                if not av: continue
                su = av[-1]
                if FIN_DE_PHRASE.search(texte[idx[su[1] - 1] + 1: idx[m.start()] if m.start() < len(idx) else len(texte)]): continue
                oy = None
                if R["verification"][predicat] == "entre":
                    my = re.compile(r" et ").match(t, ob[1])
                    if not my: continue
                    a_y = ARTICLE.match(t, my.end())
                    oy = next((r for r in res if my.end() <= r[0] <= a_y.end()), None)
                    if oy is None: continue
                n = int(m.group("N")) if "N" in rx.groupindex else None
                for ca in su[3]:
                    for cb in ob[3]:
                        for cy in (oy[3] if oy else [None]):
                            if ca == cb or ca == cy: continue
                            verdict, mesure = verifier(predicat, expression, G["geom"](ca), G["geom"](cb), G["geom"](cy) if cy else None, n, unite, R)
                            ga_, gb_ = G["geom"](ca), G["geom"](cb)
                            rep = "geometries" if all(g is not None and g.geom_type != "Point" for g in (ga_, gb_)) else "points"
                            lignes.append({"passage": passage, "debut": m.start(), "predicat": predicat, "expression": expression,
                                           "representation": rep,
                                           "sujet": su[2], "sujet_id": ca, "sujet_etabli": su[4], "objet": ob[2], "objet_id": cb,
                                           "objet_etabli": ob[4], "objet_2": oy[2] if oy else "", "objet_2_id": cy or "",
                                           "verdict": verdict, "mesure": mesure,
                                           "phrase": texte[idx[su[0]]: idx[min(ob[1], len(idx)) - 1] + 1] if ob[1] <= len(idx) else ""})
                            if verdict != "verifiee": continue
                            # appui : seulement avec un resultat etabli en face (pas deux hypotheses qui se soutiennent)
                            if ob[4] and (oy is None or oy[4]) and len(su[3]) > 1: appuis.setdefault((passage, su[0]), set()).add(ca)
                            if su[4] and len(ob[3]) > 1: appuis.setdefault((passage, ob[0]), set()).add(cb)
    return lignes, appuis

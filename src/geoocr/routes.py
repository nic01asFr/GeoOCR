"""Routes numerotees et points de repere (PR) : referentiel BD TOPO et lecture des motifs routiers.

Referentiel (source ign.bdtopo.service, couches route_numerotee_ou_nommee et point_de_repere) : rien n'est telecharge en
masse. Une route n'est acquise que si un document la lit : ses objets (un par gestionnaire : departement, DIR,
concessionnaire, metropole), sans geometrie, et tous ses PR (departement, numero, cote, position) ; la geometrie d'un objet
n'est lue qu'au premier besoin. Tout est garde en cache (cache/routes).

Lecture (regle routes) :
- motifs de texte : formes sures (« RD 7 », « RN 12 », « autoroute A7 », « route départementale 643 ») ; formes avec
  article (« l'A7 », « la D59 ») ; formes nues (« A34/A304 ») qui ne valent que si le document lit la meme route sous une
  forme sure ou avec article (motif de document) ; enumerations (« les RD 7, 12 et 35 ») ; un mot qui precede et designe
  autre chose (fiche A1, panneau A14, norme NF, classe, niveau) ecarte la lecture ;
- PR : « PR 12 », « PR 53+574 », « du PR 4+285 au PR 5+840 », « entre les PR 100 et 103 » ;
- associations : un PR appartient a la route lue avant lui dans le passage, sinon juste apres, sinon a la route du
  document quand le document n'en lit qu'une (motif de document) ;
- territoire : une route departementale est celle du departement du passage (communes, departements, « (02) »), puis du
  document ; une autoroute ou une nationale est restreinte aux departements du document qu'elle traverse, sinon entiere.
"""
import json
import math
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

from .chemins import REG, PAQUET
CACHE = REG / "cache" / "routes"
UA = {"User-Agent": "geoocr/0.1"}
WFS = "https://data.geopf.fr/wfs/ows"
LICENCE = "Licence Ouverte 2.0 (IGN, BD TOPO)"
OUTRE_MER = ("97", "98")


# ------------------------------------------------------------------ acces
def _wfs(couche, cql, proprietes, page=5000, delai=90, essais=3, espace="BDTOPO_V3:", tri="cleabs"):
    """Toutes les features d'une couche (BD TOPO par defaut) pour un filtre CQL (pagination STARTINDEX)."""
    out, depart = [], 0
    while True:
        p = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "OUTPUTFORMAT": "application/json",
             "SRSNAME": "EPSG:4326", "TYPENAMES": espace + couche, "CQL_FILTER": cql, "PROPERTYNAME": proprietes,
             "COUNT": page, "STARTINDEX": depart, "SORTBY": tri}
        for k in range(essais):
            try:
                with urllib.request.urlopen(urllib.request.Request(WFS + "?" + urllib.parse.urlencode(p), headers=UA), timeout=delai) as r:
                    d = json.loads(r.read().decode("utf-8"))
                break
            except Exception:
                if k == essais - 1: raise
                time.sleep(2 * (k + 1))
        fs = d.get("features") or []
        out += fs
        if len(fs) < page: return out
        depart += page


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def numero_bdtopo(type_, num, suffixe=""):
    """« RD », « 113 », « a » -> « D113A » (forme de la BD TOPO : lettre du type, numero, suffixe en capitales)."""
    t = {"RN": "N", "RD": "D", "RM": "M"}.get(type_.upper(), type_.upper())
    return f"{t}{int(num)}{(suffixe or '').upper()}"


# ------------------------------------------------------------------ referentiel
class Referentiel:
    """Routes acquises a la demande (objets par gestionnaire, PR) et geometries lues au premier besoin."""

    def __init__(self, R, noms_departements):
        self.R = R
        self.noms_dep = {norm(n): c for c, n in noms_departements.items()}
        self.routes, self.geoms = {}, {}
        self.journal = {"routes_acquises": 0, "routes_absentes": 0, "routes_en_erreur": 0, "geometries_lues": 0}
        (CACHE / "geom").mkdir(parents=True, exist_ok=True)

    def route(self, numero):
        """{numero, objets: [{id, gestionnaire, type, deps}], prs: [{dep, num, cote, type, lon, lat, objet}]} ou None."""
        if numero in self.routes: return self.routes[numero]
        p = CACHE / f"{numero}.json"
        if p.exists():
            r = json.loads(p.read_text())
        else:
            try:
                objs = _wfs("route_numerotee_ou_nommee", f"numero='{numero}'", "cleabs,numero,type_de_route,gestionnaire")
                prs = _wfs("point_de_repere", f"route='{numero}'",
                           "cleabs,route,numero,cote,type_de_pr,code_insee_du_departement,lien_vers_route_nommee,gestionnaire,geometrie")
            except Exception as e:
                self.journal["routes_en_erreur"] += 1
                self.routes[numero] = None
                return None
            P = [{"dep": f["properties"]["code_insee_du_departement"], "num": f["properties"]["numero"], "cote": f["properties"]["cote"],
                  "type": f["properties"]["type_de_pr"], "objet": f["properties"]["lien_vers_route_nommee"],
                  "lon": f["geometry"]["coordinates"][0], "lat": f["geometry"]["coordinates"][1]}
                 for f in prs if f.get("geometry")]
            deps_objet = {}
            for x in P: deps_objet.setdefault(x["objet"], set()).add(x["dep"])
            O = []
            for f in objs:
                q = f["properties"]
                deps = set(deps_objet.get(q["cleabs"], set()))
                if not deps and norm(q.get("gestionnaire")) in self.noms_dep: deps = {self.noms_dep[norm(q["gestionnaire"])]}
                O.append({"id": q["cleabs"], "gestionnaire": q.get("gestionnaire") or "", "type": q.get("type_de_route") or "",
                          "deps": sorted(d for d in deps if d)})
            r = {"numero": numero, "lu_le": time.strftime("%Y-%m-%d"), "licence": LICENCE, "objets": O, "prs": P}
            p.write_text(json.dumps(r, ensure_ascii=False))
        if r["objets"]: self.journal["routes_acquises"] += 1
        else: self.journal["routes_absentes"] += 1
        self.routes[numero] = r if r["objets"] else None
        return self.routes[numero]

    def contour_departement(self, dep):
        """Contour d'un departement (ADMIN EXPRESS COG CARTO, Geoplateforme), en Lambert 93 ; lu une fois puis en cache."""
        if dep in self.geoms: return self.geoms[dep]
        p = CACHE / "departements" / f"{dep}.json"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            fs = _wfs("departement", f"code_insee='{dep}'", "code_insee,geometrie", espace="ADMINEXPRESS-COG-CARTO.LATEST:", tri="code_insee")
            p.write_text(json.dumps(fs[0]["geometry"] if fs else None))
        g = json.loads(p.read_text())
        if g is not None:
            from shapely.geometry import shape
            from shapely.ops import transform
            vers, _ = _tr()
            g = transform(lambda x, y, z=None: vers.transform(x, y), shape(g))
        self.geoms[dep] = g
        return g

    def geometrie_objet(self, oid):
        """Lignes (liste de listes [lon, lat]) d'un objet route, simplifiees ; lues une fois puis en cache."""
        if oid in self.geoms: return self.geoms[oid]
        p = CACHE / "geom" / f"{oid}.json"
        if p.exists():
            g = json.loads(p.read_text())
        else:
            fs = _wfs("route_numerotee_ou_nommee", f"cleabs='{oid}'", "cleabs,geometrie")
            g = []
            if fs and fs[0].get("geometry"):
                from shapely.geometry import shape
                geo = shape(fs[0]["geometry"]).simplify(self.R["acquisition"]["simplification_deg"])
                parts = list(geo.geoms) if hasattr(geo, "geoms") else [geo]
                g = [[[round(x, 6), round(y, 6)] for x, y in l.coords] for l in parts if not l.is_empty]
            p.write_text(json.dumps(g))
            self.journal["geometries_lues"] += 1
        self.geoms[oid] = g
        return g


# ------------------------------------------------------------------ lecture
class Lecteur:
    def __init__(self, R):
        L = R["lecture"]
        self.R = R
        # [motif, type] : le type est fixe par la forme (« autoroute 7 ») ou lu dans le groupe « type »
        self.sures = [(re.compile(m), t) for m, t in L["formes_sures"]]
        self.articles = [(re.compile(m), t) for m, t in L["formes_article"]]
        self.nue = re.compile(L["forme_nue"])
        self.suite = re.compile(L["enumeration"])
        self.exclus = re.compile(L["mots_qui_precedent_exclus"])
        self.pr = re.compile(R["pr"]["motif"])
        self.dep_parenthese = re.compile(R["territoire"]["departement_entre_parentheses"])

    def _exclu(self, t, a):
        return bool(self.exclus.search(t[max(0, a - 40):a]))

    def routes(self, t):
        """[(debut, fin, forme, numero, force)] ; force : sure, article, enumeration, nue."""
        out, pris = [], set()
        def ajoute(a, b, m, force, type_=None):
            if any(a < y and x < b for x, y in pris): return False
            num = numero_bdtopo(type_ or m.group("type"), m.group("num"), m.groupdict().get("suf") or "")
            out.append((a, b, t[a:b], num, force)); pris.add((a, b))
            return True
        for force, motifs in (("sure", self.sures), ("article", self.articles)):
            for rx, fixe in motifs:
                for m in rx.finditer(t):
                    if force != "sure" and self._exclu(t, m.start()): continue
                    a0 = m.start("type") if force == "article" else m.start()
                    if not ajoute(a0, m.end(), m, force, fixe): continue
                    # enumeration : « les RD 7, 12 et 35 », « A7 et A9 » ; un numero seul herite du type, et seulement
                    # s'il clot l'enumeration ou en est suivi (pas « la RN 12, 2 accidents »)
                    fin, type_ = m.end(), fixe or m.group("type")
                    while True:
                        s = self.suite.match(t, fin)
                        if not s: break
                        if s.group("numnu") and s.group("sep") in self.R["lecture"]["separateurs_sans_numero_seul"]: break
                        ty = s.group("type") or type_
                        n = s.group("num") or s.group("numnu")
                        a = s.start("type") if s.group("type") else s.start("numnu")
                        if any(a < y and x < s.end() for x, y in pris): break
                        num = numero_bdtopo(ty, n, s.groupdict().get("suf") or "")
                        out.append((a, s.end(), t[a:s.end()], num, "enumeration")); pris.add((a, s.end()))
                        fin, type_ = s.end(), ty
        for m in self.nue.finditer(t):
            if self._exclu(t, m.start()): continue
            ajoute(m.start(), m.end(), m, "nue")
        return sorted(out)

    def prs(self, t):
        """[(debut, fin, forme, (pr, abscisse), (pr, abscisse) ou None)]."""
        out = []
        for m in self.pr.finditer(t):
            a = (int(m.group("a")), int(m.group("aa") or 0))
            b = (int(m.group("b")), int(m.group("bb") or 0)) if m.group("b") else None
            if b is not None:
                # un numero nu apres « a / et » n'est un PR que si la forme le dit (« du PR », « entre les PR », « PR » repete, « + »)
                fort = bool(m.group("tete")) or bool(m.group("pr2")) or m.group("bb") is not None
                if not fort or b == a or abs(b[0] - a[0]) > self.R["pr"]["ecart_max_intervalle"]: b = None
            fin = m.end() if b is not None else m.end("aa") if m.group("aa") else m.end("a")
            out.append((m.start("pr1"), fin, t[m.start("pr1"):fin], a, b))
        return out

    def deps_parentheses(self, t):
        return {m.group(1) for m in self.dep_parenthese.finditer(t)}


# ------------------------------------------------------------------ geometrie (partagee avec l'export)
_TR = {}


def _tr():
    if not _TR:
        from pyproj import Transformer
        _TR["vers"] = Transformer.from_crs("EPSG:4326", "EPSG:2154", always_xy=True)
        _TR["depuis"] = Transformer.from_crs("EPSG:2154", "EPSG:4326", always_xy=True)
    return _TR["vers"], _TR["depuis"]


def _l93(lignes):
    from shapely.geometry import LineString
    vers, _ = _tr()
    out = []
    for l in lignes:
        if len(l) < 2: continue
        xs, ys = vers.transform([p[0] for p in l], [p[1] for p in l])
        out.append(LineString(list(zip(xs, ys))))
    return out


def _wgs(geom):
    from shapely.ops import transform
    _, depuis = _tr()
    return transform(lambda x, y, z=None: depuis.transform(x, y), geom)


def _pr_point(route, dep, num, objets):
    """Position moyenne (L93) des PR de ce numero dans ce departement (les deux cotes d'une chaussee separee)."""
    from shapely.geometry import Point
    vers, _ = _tr()
    pts = [vers.transform(p["lon"], p["lat"]) for p in route["prs"]
           if p["dep"] == dep and p["num"] == str(num) and (not objets or p["objet"] in objets)]
    if not pts: return None
    return Point(sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))


def position(REF, numero, dep, pr, abscisse):
    """Point (L93) d'un PR + abscisse : abscisse portee le long de la route vers le PR suivant (ou depuis le precedent)."""
    from shapely.geometry import Point
    r = REF.route(numero)
    if not r: return None
    objets = {o["id"] for o in r["objets"] if dep in o["deps"]}
    p0 = _pr_point(r, dep, pr, objets)
    if p0 is None or not abscisse: return p0
    p1, signe = _pr_point(r, dep, pr + 1, objets), 1
    if p1 is None: p1, signe = _pr_point(r, dep, pr - 1, objets), -1
    if p1 is None: return p0
    lignes = [l for o in objets for l in _l93(REF.geometrie_objet(o))]
    tol = REF.R["pr"]["distance_pr_ligne_max_m"]
    best = min(lignes, key=lambda l: l.distance(p0), default=None)
    if best is not None and best.distance(p0) <= tol and best.distance(p1) <= tol:
        s0, s1 = best.project(p0), best.project(p1)
        sens = 1 if (s1 - s0) * signe >= 0 else -1
        return best.interpolate(max(0.0, min(best.length, s0 + sens * abscisse)))
    # repli : droite entre les deux PR, au prorata de l'abscisse (un PR fait environ 1 000 m)
    d = p0.distance(p1) or 1.0
    f = min(abscisse / d, 1.0) * signe   # depuis le PR precedent : on s'en eloigne
    return Point(p0.x + (p1.x - p0.x) * f, p0.y + (p1.y - p0.y) * f)


def objets_entiers(REF, r):
    """Objets d'une route prise entiere : du type attendu (autoroute, nationale), en metropole, hors gestionnaires etrangers
    ou ultramarins et pistes DFCI (« A10 » : Cofiroute, ASF, DIR, pas l'A10 italienne)."""
    T = REF.R["territoire"]
    attendu = T["type_de_route_par_lettre"].get(r["numero"][0])
    exclus = re.compile(T["gestionnaires_exclus_route_entiere"])
    return [o for o in r["objets"] if (not attendu or o["type"] == attendu) and not exclus.search(o["gestionnaire"])
            and not any(d.startswith(OUTRE_MER) for d in o["deps"])]


def objets_du_code(REF, code):
    """Objets route dont la geometrie sert a ce code (ceux des departements retenus ; tous, hors outre-mer, pour « * »)."""
    parts = code.split("|")
    r = REF.route(parts[0])
    if not r: return []
    deps = [d for d in parts[1].split(",") if d] if len(parts) > 1 else []
    if deps == ["*"]:
        return [o["id"] for o in objets_entiers(REF, r)]
    return [o["id"] for o in r["objets"] if not deps or set(o["deps"]) & set(deps)]


def sans_departement(REF, r):
    """Objets d'une route departementale dont ni les PR ni le gestionnaire ne disent le departement : tronçons transferes a une
    metropole ou a une intercommunalite (« Route intercommunale »), qui gardent le numero."""
    if r["numero"][0] in REF.R["territoire"]["type_de_route_par_lettre"]: return []
    return [o["id"] for o in r["objets"] if not o["deps"]]


def raccorder(REF, r, lignes):
    """Lignes (L93) des objets sans departement qui prolongent celles du departement, de proche en proche."""
    from shapely.geometry import MultiLineString
    dist = REF.R["territoire"]["raccord_sans_departement_m"]
    reste = {o: _l93(REF.geometrie_objet(o)) for o in sans_departement(REF, r)}
    while lignes:
        g = MultiLineString(lignes)
        touche = [o for o, L in reste.items() if L and MultiLineString(L).distance(g) <= dist]
        if not touche: break
        for o in touche: lignes = lignes + reste.pop(o)
    return lignes


def geometrie(REF, code):
    """Geometrie WGS84 (shapely) d'un code, gardee en cache disque (la decoupe par contour coute : 850 s pour 5 000 codes)."""
    import hashlib
    from shapely.geometry import shape, mapping
    # la cle porte les regles qui font la geometrie : une regle changee ne relit pas un ancien resultat
    T, P = REF.R["territoire"], REF.R["pr"]
    regles = [T["marge_departement_m"], T["longueur_min_dans_departement_m"], T["type_de_route_par_lettre"],
              T["gestionnaires_exclus_route_entiere"], P["distance_pr_ligne_max_m"], REF.R["acquisition"]["simplification_deg"]]
    # le raccord n'entre dans la cle que des routes qu'il touche : les autres geometries gardees restent valables
    if len(code.split("|")) == 2 and not code.endswith("|*"):
        r = REF.route(code.split("|")[0])
        if r and sans_departement(REF, r): regles.append(["raccord", T["raccord_sans_departement_m"]])
    p = CACHE / "codes" / (hashlib.sha1((code + json.dumps(regles, sort_keys=True)).encode("utf-8")).hexdigest() + ".json")
    if p.exists():
        g = json.loads(p.read_text())
        return shape(g) if g else None
    g = _geometrie(REF, code)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(mapping(g) if g is not None and not g.is_empty else None))
    return g


def _geometrie(REF, code):
    """Geometrie WGS84 (shapely) d'un code : « D7|13 » route, « N102|07|53+574 » PR, « D612|35|4+285~5+840 » section."""
    from shapely.geometry import MultiLineString, MultiPoint
    from shapely.ops import substring, unary_union
    parts = code.split("|")
    numero, deps = parts[0], [d for d in parts[1].split(",") if d] if len(parts) > 1 else []
    r = REF.route(numero)
    if not r: return None
    if len(parts) == 2:
        ids = set(objets_du_code(REF, code))
        lignes = [l for o in r["objets"] if o["id"] in ids for l in _l93(REF.geometrie_objet(o["id"]))]
        if not lignes: return None
        if deps and deps != ["*"]: lignes = raccorder(REF, r, lignes)
        g = MultiLineString(lignes)
        if deps and deps != ["*"]:
            # portion de la route dans le departement (contour ADMIN EXPRESS, marge pour les routes qui longent la limite) ;
            # les PR ne suffisent pas : ceux de la RN 7 geree par la DIR Centre-Est portent presque tous le code 26
            cs = [c for c in (REF.contour_departement(d) for d in deps) if c is not None]
            if cs: g = g.intersection(unary_union(cs).buffer(REF.R["territoire"]["marge_departement_m"]))
            # quelques centaines de metres dans la marge : la route ne traverse pas le departement
            if g.length < REF.R["territoire"]["longueur_min_dans_departement_m"]: return None
        return None if g.is_empty else _wgs(g)
    dep = deps[0]
    bornes = [tuple(int(x) for x in b.split("+")) for b in parts[2].split("~")]
    pts = [position(REF, numero, dep, a, b) for a, b in bornes]
    if any(p is None for p in pts): return None
    if len(pts) == 1: return _wgs(pts[0])
    objets = {o["id"] for o in r["objets"] if dep in o["deps"]}
    lignes = [l for o in objets for l in _l93(REF.geometrie_objet(o))]
    tol = REF.R["pr"]["distance_pr_ligne_max_m"]
    best = min(lignes, key=lambda l: l.distance(pts[0]) + l.distance(pts[1]), default=None)
    if best is not None and best.distance(pts[0]) <= tol and best.distance(pts[1]) <= tol:
        s0, s1 = sorted((best.project(pts[0]), best.project(pts[1])))
        return _wgs(substring(best, s0, s1))
    # repli : suite des PR de la section
    a, b = sorted((bornes[0][0], bornes[1][0]))
    seq = [pts[0]] + [p for p in (_pr_point(r, dep, k, objets) for k in range(a + 1, b + 1)) if p is not None] + [pts[1]]
    from shapely.geometry import LineString
    return _wgs(LineString([(p.x, p.y) for p in seq])) if len(seq) >= 2 else None


# ------------------------------------------------------------------ resolution
def libelle_route(numero, objets, noms_dep, dep=None):
    """« Autoroute A7 » (entiere), « RN 102 · Ardèche », « RD 7 · Bouches-du-Rhône » (portion d'un departement)."""
    t = numero[0]
    num = numero[1:]
    if t == "A": base = f"Autoroute A{num}"
    elif t == "N": base = f"RN {num}"
    elif t == "D": base = f"RD {num}"
    else: base = f"{numero} ({objets[0]['gestionnaire']})" if objets else numero
    if dep is None and t == "D" and objets and objets[0]["deps"]: dep = objets[0]["deps"][0]
    if dep and dep != "*": base += " · " + noms_dep.get(dep, dep)
    return base


def resoudre_route(REF, numero, deps_passage, deps_doc):
    """-> (objets, deps du code, niveau, ambigu) ou None."""
    r = REF.route(numero)
    if not r: return None
    O = r["objets"]
    t = numero[0]
    for niveau, scope in (("passage", deps_passage), ("document", deps_doc)):
        if not scope: continue
        c = [o for o in O if set(o["deps"]) & scope]
        if c:
            deps = sorted({d for o in c for d in o["deps"]} & scope)
            ambigu = t in "DM" and len({tuple(o["deps"]) for o in c}) > 1
            if ambigu: c, deps = c[:1], sorted(set(c[0]["deps"]) & scope)
            return c, deps, niveau, ambigu
    # une autoroute garde son numero partout ; une nationale hors du territoire du document est le plus souvent un ancien
    # numero declasse (RN 112 devenue RD 612 dans l'Herault) : elle n'est prise entiere que pour un document sans territoire
    if t == "A" or (t == "N" and not deps_doc):
        c = objets_entiers(REF, r)
        if c: return c, ["*"], "national", False
    if t == "M" and len(O) == 1:
        return O, O[0]["deps"] or ["*"], "unique", False
    return None


def lire_document(lid, textes, deps_doc, deps_passages, REF, lec, noms_dep):
    """Faits routiers d'un document. textes : {passage: texte} ; deps_doc : departements du document ;
    deps_passages : {passage: departements lus dans le passage}."""
    R = REF.R
    lus = {p: lec.routes(t) for p, t in textes.items()}
    # motif de document : une route lue sous une forme sure, avec article ou en enumeration valide ses formes nues
    sures = {num for L in lus.values() for _, _, _, num, f in L if f != "nue"}
    compte = {}
    for L in lus.values():
        for _, _, _, num, f in L:
            if f != "nue" or num in sures: compte[num] = compte.get(num, 0) + 1
    tot = sum(compte.values())
    route_du_doc = None
    if compte:
        num, n = max(compte.items(), key=lambda kv: kv[1])
        if n / tot >= R["associations"]["part_route_du_document"]: route_du_doc = num
    faits = []
    for p, t in textes.items():
        dp = set(deps_passages.get(p, set())) | lec.deps_parentheses(t)
        routes_p = []
        for a, b, forme, num, force in lus[p]:
            if force == "nue" and num not in sures: continue
            res = resoudre_route(REF, num, dp, deps_doc)
            if not res: continue
            objets, deps, niveau, ambigu = res
            routes_p.append((a, b, num, deps, objets))
            # une entite par (route, departement) : la meme portion de route est la meme entite d'un document a l'autre
            for dep in deps:
                ob = [o for o in objets if dep == "*" or dep in o["deps"]] or objets
                faits.append({"livrable_id": lid, "passage": p, "debut": a, "fin": b, "forme": forme, "objet": "route",
                              "referentiel": "route:bdtopo", "code": f"{num}|{dep}", "libelle": libelle_route(num, ob, noms_dep, dep),
                              "gestionnaire": "|".join(sorted({o["gestionnaire"] for o in ob})), "type_route": ob[0]["type"],
                              "niveau": niveau, "raison": f"route:{force}", "ambigu": ambigu})
        for a, b, forme, pa, pb in lec.prs(t):
            # route du PR : avant lui dans le passage, sinon juste apres, sinon celle du document
            av = [x for x in routes_p if x[1] <= a]
            ap = [x for x in routes_p if x[0] >= b and x[0] - b <= R["associations"]["route_apres_pr_max_car"]]
            if av: rt, raison = av[-1], "route_avant"
            elif ap: rt, raison = ap[0], "route_apres"
            elif route_du_doc:
                res = resoudre_route(REF, route_du_doc, dp, deps_doc)
                if not res: continue
                rt, raison = (None, None, route_du_doc, res[1], res[0]), "route_du_document"
            else: continue
            num, deps = rt[2], rt[3]
            r = REF.route(num)
            cands = sorted({x["dep"] for x in r["prs"] if x["num"] == str(pa[0]) and (deps == ["*"] or x["dep"] in deps)})
            if len(cands) > 1 and dp: cands = [d for d in cands if d in dp] or cands
            if not cands: continue
            dep, ambigu = cands[0], len(cands) > 1
            bornes = f"{pa[0]}+{pa[1]}" + (f"~{pb[0]}+{pb[1]}" if pb else "")
            code = f"{num}|{dep}|{bornes}"
            g = geometrie(REF, code)
            if g is None: continue
            c = g.representative_point() if pb else g
            lib = libelle_route(num, [o for o in r["objets"] if dep in o["deps"]][:1], noms_dep, dep)
            lib += f" · PR {pa[0]}+{pa[1]:03d}" + (f" à {pb[0]}+{pb[1]:03d}" if pb else "")
            faits.append({"livrable_id": lid, "passage": p, "debut": a, "fin": b, "forme": forme, "objet": "section" if pb else "pr",
                          "referentiel": "route:bdtopo", "code": code, "libelle": lib,
                          "gestionnaire": "|".join(sorted({o["gestionnaire"] for o in r["objets"] if dep in o["deps"]})),
                          "type_route": r["objets"][0]["type"], "niveau": "pr", "raison": f"pr:{raison}", "ambigu": ambigu,
                          "lon": round(c.x, 6), "lat": round(c.y, 6)})
    return faits

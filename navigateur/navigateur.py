"""Lecture d'un document dans le navigateur (Pyodide) : le moteur de GeoOCR, inchange, et une couche d'acces a distance.

Le registre est monte comme un disque dont chaque fichier n'est telecharge que s'il est lu (worker.js). Seuls les acces aux
gros fichiers sont remplaces ici, par des index en seaux (construire_index.py) lus cle par cle : noms et entites du
gazetteer, services locaux, contours des communes et des EPCI, traces."""
import base64, collections, contextlib, io, json, os, re, sys, time, traceback, types, zlib
from pathlib import Path

import js
import numpy as np
from pyodide.ffi import run_sync, to_js

REG = Path(os.environ["GEOOCR_REGISTRE"])
MESURES = collections.OrderedDict()


# ------------------------------------------------------------------ execution sans fils
class _Futur:
    def __init__(self, f, a, k):
        try: self.r, self.e = f(*a, **k), None
        except Exception as e: self.r, self.e = None, e

    def result(self, timeout=None):
        if self.e: raise self.e
        return self.r


class _EnSerie:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *e): return False
    def map(self, f, *its, **k): return [f(*x) for x in zip(*its)]
    def submit(self, f, *a, **k): return _Futur(f, a, k)
    def shutdown(self, *a, **k): pass


def _sans_fils():
    import concurrent.futures as cf
    cf.ThreadPoolExecutor = _EnSerie
    cf.as_completed = lambda fs, timeout=None: iter(list(fs))


def _simplifier_sans_risque():
    """Remplace la simplification a topologie conservee de GEOS : compilee pour le navigateur, elle echoue au hasard sur des
    contours sains (« orientationIndex encountered NaN/Inf ») et arrete tout le moteur. Simplification simple, puis remise en
    validite ; une forme que la simplification viderait est gardee telle quelle."""
    import shapely
    from shapely.geometry.base import BaseGeometry

    def simplify(self, tolerance, preserve_topology=True):
        g = shapely.simplify(self, tolerance, preserve_topology=False)
        if g.is_empty: return self
        return g if g.is_valid else shapely.make_valid(g)
    BaseGeometry.simplify = simplify


# ------------------------------------------------------------------ index a distance
def _octets(plages):
    """Contenu de plages [(debut, longueur)] du fichier d'index ; telechargees en parallele, voisines groupees (worker.js)."""
    plages = [(int(a), int(n)) for a, n in plages]
    if not plages: return []
    t = time.time()
    MESURES["index_appels"] = MESURES.get("index_appels", 0) + 1
    r = [bytes(x.to_py()) for x in run_sync(js.lirePlages(to_js(plages)))]
    MESURES["index_reseau_s"] = round(MESURES.get("index_reseau_s", 0) + time.time() - t, 2)
    return r


class Seaux:
    def __init__(self, nom):
        self.base = POS[nom + ".bin"][0]
        lon = np.frombuffer(zlib.decompress(_octets([POS[nom + ".lon"]])[0]), dtype="<u4").astype(np.int64)
        self.n, self.lon, self.deb = len(lon), lon, np.concatenate([[0], np.cumsum(lon)])
        self.memo = {}
        # mots courants des documents : un seau chacun, ranges cote a cote en tete du fichier
        self.tete = {w: i for i, w in enumerate(zlib.decompress(_octets([POS[nom + ".tete"]])[0]).decode().split("\n"))} if nom + ".tete" in POS else {}

    def _seau(self, cle):
        i = self.tete.get(cle)
        return i if i is not None else len(self.tete) + zlib.crc32(cle.encode()) % (self.n - len(self.tete))

    def lire(self, cles):
        """{cle: seau}, un seau etant {colonne: valeurs} (lignes d'autres cles comprises)."""
        s = {c: self._seau(c) for c in cles}
        faux = sorted({k for k in s.values() if k not in self.memo and self.lon[k]})
        for k, z in zip(faux, _octets([(self.base + self.deb[k], self.lon[k]) for k in faux])):
            self.memo[k] = json.loads(zlib.decompress(z))
        return {c: self.memo.get(k) for c, k in s.items()}

    def lignes(self, cles, colonne):
        """Colonnes des lignes dont la cle est dans cles."""
        cles = set(cles); out = None
        for d in {id(d): d for d in self.lire(cles).values() if d}.values():
            if out is None: out = {c: [] for c in d}
            garde = [i for i, c in enumerate(d[colonne]) if c in cles]
            for c, v in d.items(): out[c].extend([v[i] for i in garde])
        return out


class Contours:
    """Contours un par un (communes, EPCI) : codes, noms et bornes tenus en memoire, geometries lues a la demande."""

    def __init__(self, nom):
        d = json.loads(_octets([POS[nom + ".json"]])[0])
        self.codes, self.rang = d["code"], {c: i for i, c in enumerate(d["code"])}
        self.d, self.base, self.lon = d, POS[nom + ".bin"][0], np.array(d["lon"], dtype=np.int64)
        self.deb = np.concatenate([[0], np.cumsum(self.lon)])
        self.bornes = np.array(d["bornes"]) if "bornes" in d else None
        self.memo = {}

    def lire(self, rangs):
        import shapely
        faux = sorted({int(i) for i in rangs if int(i) not in self.memo})
        for i, z in zip(faux, _octets([(self.base + self.deb[i], self.lon[i]) for i in faux])):
            self.memo[i] = shapely.from_wkb(zlib.decompress(z))
        return [self.memo[int(i)] for i in rangs]

    def croisent(self, x0, y0, x1, y1):
        b = self.bornes
        return np.flatnonzero((b[:, 0] <= x1 + 1) & (b[:, 2] >= x0 - 1) & (b[:, 1] <= y1 + 1) & (b[:, 3] >= y0 - 1))


_index = {}


def seaux(nom):
    if nom not in _index: _index[nom] = Seaux(nom)
    return _index[nom]


def contours(nom):
    if nom not in _index: _index[nom] = Contours(nom)
    return _index[nom]


# ------------------------------------------------------------------ traces demandes a l'IGN
# prefixe d'identifiant -> couche BD TOPO des objets qui ont une forme (comme outils/acquerir_traces.py) ; un cap, un col ou
# un lieu-dit n'a qu'un point dans la BD TOPO : il n'est pas demande
COUCHES_TRACES = {
    "PAIHABIT": "zone_d_habitation", "SURFACTI": "zone_d_activite_ou_d_interet", "COURDEAU": "cours_d_eau",
    "EQ_RESEA": "equipement_de_transport", "SURFPARC": "parc_ou_reserve", "CONSLINE": "construction_lineaire",
    "PLANDEAU": "plan_d_eau", "ITI_AUT_": "itineraire_autre", "CONSSURF": "construction_surfacique",
    "ROUTNOMM": "route_numerotee_ou_nommee", "AERODROM": "aerodrome", "FORETPUB": "foret_publique",
    "TRANCABL": "transport_par_cable", "VOIEFERR": "voie_ferree_nommee", "CIMETIER": "cimetiere"}
LOT_OBJETS, LOT_VOIES, REQUETES_MAX = 40, 15, 60


def _requete_wfs(couche, filtre, champs):
    from urllib.parse import urlencode
    return "https://data.geopf.fr/wfs/ows?" + urlencode({
        "service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": "BDTOPO_V3:" + couche, "outputFormat": "application/json",
        "srsName": "EPSG:4326", "propertyName": champs + ",geometrie", "cql_filter": filtre})


def traces_ign(cles):
    """{cle: geometrie GeoJSON} des objets et des rues que l'index n'a pas ; une cle sans reponse garde son point."""
    import shapely
    from shapely.geometry import mapping, shape
    objets, voies, demandes = collections.defaultdict(list), [], []
    for c in sorted(cles):
        if c.startswith("ign-bdtopo:objet:"):
            i = c.split(":")[2]
            if i[:8] in COUCHES_TRACES and i.isalnum() | ("_" in i): objets[COUCHES_TRACES[i[:8]]].append(i)
        elif c.startswith("ban:voie:") and "|" in c: voies.append(c[len("ban:voie:"):].split("|", 1))
    for couche, L in objets.items():
        for i in range(0, len(L), LOT_OBJETS):
            demandes.append(_requete_wfs(couche, "cleabs IN (" + ",".join(f"'{x}'" for x in L[i:i + LOT_OBJETS]) + ")", "cleabs"))
    for i in range(0, len(voies), LOT_VOIES):
        demandes.append(_requete_wfs("voie_nommee", " OR ".join("(insee_commune='{}' AND nom_voie_ban ILIKE '{}')".format(c, n.replace("'", "''"))
                                                               for c, n in voies[i:i + LOT_VOIES]), "insee_commune,nom_voie_ban"))
    if not demandes: return {}
    t, trouves = time.time(), collections.defaultdict(list)
    voulues = {(c, n.lower()): f"ban:voie:{c}|{n}" for c, n in voies}
    reponses = run_sync(js.lireReponses(to_js(demandes[:REQUETES_MAX]))).to_py()
    for r in reponses:
        try: F = json.loads(r)["features"] if r else []
        except ValueError: F = []           # le service rend une erreur en XML avec un code 200
        for f in F:
            p = f["properties"]
            cle = "ign-bdtopo:objet:" + p["cleabs"] if "nom_voie_ban" not in p else voulues.get((p["insee_commune"], (p["nom_voie_ban"] or "").lower()))
            if cle and f.get("geometry"): trouves[cle].append(shape(f["geometry"]))
    MESURES["traces_ign"] = {"demandes": sum(map(len, objets.values())) + len(voies), "traces": len(trouves), "requetes": len(reponses),
                             "sans_reponse": sum(r is None for r in reponses), "s": round(time.time() - t, 1)}
    return {c: mapping(shapely.force_2d(G[0] if len(G) == 1 else shapely.union_all(G))) for c, G in trouves.items()}


# ------------------------------------------------------------------ raccords du moteur
def _table(colonnes, schema):
    import pyarrow as pa
    types_ = {"string": pa.string(), "large_string": pa.string(), "int64": pa.int64(), "double": pa.float64()}
    return pa.table({c: pa.array(colonnes[c], types_[t]) for c, t in schema.items()}).to_pandas()


def raccorder():
    import geopandas as gpd, pandas as pd, shapely
    from pyproj import CRS
    from geoocr import (convergence as CV, exporter_geofacts as X, geomind_pilote as G, lecteur as L, memoire as ME,
                        sequences as SQ, services_locaux as SL)
    SCH = json.loads(_octets([POS["schemas.json"]])[0])
    ETAT = {}

    # -- gazetteer : les entrees dont tous les mots sont dans le texte ; chaque entree est rangee au mot le plus rare de son nom
    def entrees_du_texte(chemin, mots):
        t = time.time()
        L_ = seaux("entrees").lignes(mots, "_cle") or {}
        noms = L_.get("e_nom_norm", [])
        MESURES["gazetteer_lignes"] = len(noms)
        garde = sorted((i for i, m in enumerate(noms) if all(w in mots for w in m.split())), key=lambda i: L_["_re"][i])
        E = _table({c: [L_["e_" + c][i] for i in garde] for c in SCH["entrees"]} if noms else {c: [] for c in SCH["entrees"]}, SCH["entrees"])
        vus = {}
        for i in garde:
            if L_["_rn"][i] is not None: vus.setdefault(L_["_rn"][i], i)
        N = {c: [L_["e_entite_id" if c == "entite_id" else "n_" + c][vus[r]] for r in sorted(vus)] for c in SCH["entites"]}
        ETAT["entites"] = _table(N, SCH["entites"])
        MESURES["gazetteer"] = {"mots": len(mots), "entrees": len(E), "s": round(time.time() - t, 1)}
        return E

    def lignes_des_entites(chemin, ids):
        N = ETAT["entites"]
        return N[N.entite_id.isin(ids)].reset_index(drop=True)
    G.entrees_du_texte, G.lignes_des_entites = entrees_du_texte, lignes_des_entites

    # -- fichiers du registre lus par la memoire du moteur : contours et gazetteer sont servis a distance
    pq_, pg_ = ME.parquet, ME.parquet_geo

    def communes(geo, columns=None):
        C = contours("communes").d
        d = pd.DataFrame({"code_insee": C["code"], "nom_officiel": C["nom"], "population": C["population"]})
        if geo: d = gpd.GeoDataFrame(d, geometry=gpd.GeoSeries([None] * len(d)), crs=2154)
        return d[columns] if columns else d

    def parquet(chemin, **o):
        nom = Path(chemin).name
        if nom == "c.gazetteer.communes.parquet": return communes(False, o.get("columns"))
        if nom == "c.gazetteer.parquet":
            f = o.get("filters")
            if not f: return G.gazetteer()
            ids = set(f[0][2]); N = ETAT["entites"]; N = N[N.entite_id.isin(ids)][o["columns"]]
            R_ = seaux("entites").lignes({i for i in ids - set(N.entite_id)}, "entite_id")
            return pd.concat([N, pd.DataFrame(R_)[o["columns"]]], ignore_index=True) if R_ and R_["entite_id"] else N
        return pq_(chemin, **o)

    def parquet_geo(chemin, **o):
        if Path(chemin).name == "c.gazetteer.communes.parquet": return communes(True, o.get("columns"))
        return pg_(chemin, **o)
    ME.parquet, ME.parquet_geo = parquet, parquet_geo

    # -- convergence : communes qui contiennent les entites du territoire, voisines calculees au besoin
    LieuxOrigine = CV.Lieux

    class VoisinesDistantes(dict):
        def __init__(self, marge): super().__init__(); self.marge = marge

        def __missing__(self, code):
            C = contours("communes"); v = set(); i = C.rang.get(code)
            if i is not None:
                z = C.lire([i])[0].buffer(self.marge)
                k = [int(j) for j in C.croisent(*z.bounds) if j != i]
                v = {C.codes[j] for j, g in zip(k, C.lire(k)) if z.intersects(g)}
            self[code] = v
            return v

    class Lieux(LieuxOrigine):
        def __init__(self, ent, communes_, R):
            C = contours("communes")
            deps = set().union(*G.territoires_des_documents().values()) if len(ent) else set()
            e = ent[ent.x.notna() & ent.y.notna()]
            e = e[np.array([bool(set(str(d).split("|")) & deps) for d in e.deps], dtype=bool)]      # dtype : la liste peut etre vide
            b = C.bornes; rangs = set()
            for x, y in set(zip(e.x, e.y)):
                rangs.update(np.flatnonzero((b[:, 0] <= x + 1) & (b[:, 2] >= x - 1) & (b[:, 1] <= y + 1) & (b[:, 3] >= y - 1)).tolist())
            rangs = sorted(rangs)
            super().__init__(ent, gpd.GeoDataFrame({"code_insee": [C.codes[i] for i in rangs]}, geometry=C.lire(rangs), crs=2154), R)
            self.voisines = VoisinesDistantes(R["communes_voisines_marge_m"])
    CV.Lieux = Lieux

    # -- sequences : contours des seules communes comparees
    geometries_origine = SQ.geometries

    def geometries(ids, G_, communes_, communes_france, S):
        C = contours("communes"); g = G_[G_.id.isin(ids)]
        codes = {str(c) for c in g.code if str(c) in C.rang}
        cf = communes_france[communes_france.typecom == "COM"]
        codes |= {c for c in cf[cf.dep.isin(set(g[g.referentiel == "insee:departement"].code))].code if c in C.rang}
        rangs = sorted(C.rang[c] for c in codes)
        return geometries_origine(ids, G_, gpd.GeoSeries(C.lire(rangs), index=[C.codes[i] for i in rangs], crs=2154), communes_france, S)
    SQ.geometries = geometries

    # -- export : contours et traces un par un
    def _4326(g): return gpd.GeoSeries([g], crs=2154).to_crs(4326).iloc[0]
    X._epci_contours = lambda: gpd.GeoDataFrame({"code_siren": contours("epci").codes},
                                                geometry=gpd.GeoSeries([None] * len(contours("epci").codes)), crs=2154)

    acquis = {}

    class Traces:
        def get(self, cle, defaut=None):
            if cle in acquis: return acquis[cle]
            r = seaux("traces").lignes([cle], "cle")
            return json.loads(r["geometrie"][0]) if r and r["geometrie"] else defaut
    X._lire_traces = lambda f: Traces()
    init = X.Geometries.__init__

    def __init__(self, *a, **k):
        init(self, *a, **k)
        codes = set(pd.read_parquet(X.IDX / "c.geofacts.documents.parquet", columns=["code"]).code.astype(str))
        cles = {"ign-bdtopo:objet:" + c.split(":")[0] for c in codes} | {"ban:" + c for c in codes}
        connus = set((seaux("traces").lignes(cles, "cle") or {}).get("cle", []))
        acquis.update(traces_ign(cles - connus - set(acquis)))
        for nom in ("communes", "epci"):
            C = contours(nom)
            C.lire([C.rang[c] for c in codes if c in C.rang])
            setattr(self, nom, X.Paresseux(C.codes, lambda c, C=C: _4326(C.lire([C.rang[c]])[0])))
    X.Geometries.__init__ = __init__

    # -- services locaux
    class ServicesDistants(SL.ServicesIndexes):
        def __init__(self, cle, parent, requetes):
            self.cle, self.requetes = cle, frozenset(tuple(r) for r in requetes)
            self.enfants = collections.defaultdict(set)
            for a, c in (parent or {}).items(): self.enfants[str(c)].add(str(a))
            self.t_id, self.t_nom, self.t_classe, self.t_nature, self.t_lon, self.t_lat, self.t_insee = ({} for _ in range(7))
            self.t_bas = SL._Paresseux(lambda k: self._rangs("bas", k)); self.t_cle = SL._Paresseux(lambda k: self._rangs("cle", k))
            self.v = SL._Paresseux(self._voies)
            d = json.loads(zlib.decompress(_octets([POS["services.json.z"]])[0]))
            self.epci = [(i, n, set(m.split())) for i, n, m in d["epci"]]
            self.e_commune = {r[0]: tuple(r[1:]) for r in d["communes"]}
            self.e_dep = {r[0]: tuple(r[1:]) for r in d["departements"]}
            self.appels = collections.Counter()
            self.collecte, self.manques = False, set()

        def _absent(self, nom, cle):
            S_ = seaux(nom); k = S_._seau(cle)
            if not self.collecte or k in S_.memo or not S_.lon[k]: return False
            self.manques.add((nom, cle)); return True

        def oublier(self):
            self.t_bas.clear(); self.t_cle.clear(); self.v.clear()

        def _rangs(self, forme, k):
            if self._absent("toponymes", f"{forme}:{k}"): return []
            r = seaux("toponymes").lignes([f"{forme}:{k}"], "_cle")
            if not r: return []
            for i, rg in enumerate(r["rang"]):
                self.t_id[rg], self.t_nom[rg], self.t_classe[rg], self.t_nature[rg] = r["id"][i], r["nom"][i], r["classe"][i], r["nature"][i]
                self.t_lon[rg], self.t_lat[rg], self.t_insee[rg] = r["lon"][i], r["lat"][i], r["insee"][i]
            return sorted(r["rang"])

        def _voies(self, c):
            d = collections.defaultdict(list)
            if self._absent("voies", c): return d
            r = seaux("voies").lignes([c], "insee")
            if r:
                for k, i, n in zip(r["cle"], r["id"], r["nom"]): d[k].append((i, n))
            return d
    SL.services = lambda cle, version_cle, parent=None, requetes=SL.REQUETES, indexes=False: ServicesDistants(cle, parent, requetes)

    # -- identites : des passes a blanc relevent les noms cherches, lus ensuite ensemble ; la derniere passe est la vraie
    from geoocr import identites as IDM, interroger as I
    reviser_origine = IDM.reviser_tout

    def reviser_tout(X_, *a, **k):
        S_ = X_.local
        if isinstance(S_, ServicesDistants):
            t = time.time(); compteurs = {n: v.copy() for n, v in vars(X_).items() if isinstance(v, (collections.Counter, set))}
            executer, memo = I.executer, dict(X_._memo)
            I.executer = lambda *b, **c: {"erreur": "passe a blanc", "lignes": []}
            S_.collecte = True
            try:
                for passe in range(8):
                    S_.manques = set(); reviser_origine(X_, *a, **k)
                    X_._memo.clear(); X_._memo.update(memo); S_.oublier()
                    for n, v in compteurs.items(): getattr(X_, n).clear(); getattr(X_, n).update(v)
                    if not S_.manques: break
                    for nom in ("toponymes", "voies"): seaux(nom).lire({c for n, c in S_.manques if n == nom})
            finally:
                I.executer, S_.collecte = executer, False
            MESURES["identites_a_blanc"] = {"passes": passe + 1, "s": round(time.time() - t, 1)}
        return reviser_origine(X_, *a, **k)
    IDM.reviser_tout = reviser_tout

    G.lire = L._lire_garde(G)
    ME.activer([REG / "index", REG / "cache"])
    re._MAXCACHE = 1 << 16
    for m in list(sys.modules.values()):       # modules qui ont deja copie le nom a l'import
        if getattr(m, "__name__", "").startswith("geoocr") and hasattr(m, "ThreadPoolExecutor"): m.ThreadPoolExecutor = _EnSerie


def _contours_departements():
    for f, b in json.loads(zlib.decompress(_octets([POS["contours.json.z"]])[0])).items():
        p = REG / f
        p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(base64.b64decode(b))


def demarrer(positions, paquets):
    global POS
    t = time.time()
    POS = json.loads(positions)
    paquets = json.loads(paquets)
    (REG / "paquets.json").write_text(json.dumps({"format": "geoocr-registre-paquets/0.1", "paquets": paquets}))
    import pyodide_http
    pyodide_http.patch_all()
    _sans_fils()
    _simplifier_sans_risque()
    raccorder()
    _contours_departements()
    MESURES["raccord_s"] = round(time.time() - t, 1)


def lire(fichier, titre):
    MESURES.clear()
    from geoocr import espaces as ES, geomind_pilote as G, exporter_geofacts as X, ingestion, lire_document as LD
    t0 = time.time()
    ext = ingestion.extraire(fichier, titre=titre, envoi_permis=False)
    if not any(p["texte"].strip() for p in ext["pages"]): raise RuntimeError("SANS_TEXTE")
    D = LD.preparer_extraction(ext, None, "/lectures", metadonnees={"envoi_permis": False})
    MESURES["ingestion_s"] = round(time.time() - t0, 1)
    ES.basculer(D); os.chdir(D)
    try:
        for nom, f in (("compiler", G.compiler), ("exporter", X.main)):
            t = time.time(); js.etape(nom); sortie = io.StringIO()
            try:
                with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(sortie): f()
            except BaseException:
                raise RuntimeError(f"{nom} : {traceback.format_exc()}\n{sortie.getvalue()[-3000:]}")
            MESURES[nom + "_s"] = round(time.time() - t, 1)
            if "ECHEC" in sortie.getvalue(): raise RuntimeError(sortie.getvalue()[-6000:])
            if nom == "compiler": MESURES["ensembles"] = re.findall(r"^(\S+) \(([\d.]+) s\)", sortie.getvalue(), re.M)
    finally:
        ES.basculer(None)
    scene = LD.scene_atlas(D)
    from geoocr import sortie as S
    X_ = D / "export" / "geofacts"
    fichiers = {f.name: base64.b64encode(f.read_bytes()).decode() for f in sorted(X_.iterdir()) if f.is_file() and f.suffix == ".gz"}
    MESURES["total_s"] = round(time.time() - t0, 1)
    return json.dumps({"scene": scene, "pages": len(ext["pages"]), "pages_sans_texte": ext["pages_a_extraire"], "mesures": MESURES, "fichiers": fichiers}, ensure_ascii=False, default=str)

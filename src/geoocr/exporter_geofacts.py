"""Export des geofacts (c.geofacts) vers les formats de l'ecosysteme : ecrit des fichiers, n'ecrit dans aucune base.

    python exporter_geofacts.py            -> export/geofacts/ (l'export precedent est remplace une fois le nouveau ecrit)

Ne sort que les geofacts surs a montrer : identite non ambigue, statut non exclu, couche de carte non exclue. Les geometries sont
lues a la source, jamais inventees : contours des communes (ADMIN EXPRESS du gazetteer, geo.api a defaut), contours des EPCI
(BD TOPO acquise par departement, geo.api a defaut), points des objets (gazetteer IGN/BAN, service a defaut). Une entite sans
geometrie lisible est exportee sans geometrie et comptee.

Regle geofacts.export : chaque geometrie est calculee une fois par entite ; les contours sont simplifies (simplification_deg,
topologie preservee) et arrondis (decimales) ; les fichiers sont compresses (gzip).

Fichiers (.gz) :
  strate_entity.jsonl, strate_assertion.jsonl, strate_source.jsonl   colonnes de kb/schema.sql (Strate)
  geomind_facts_v0.jsonl                                              contrat Fact v0 de geomind (preuve et roles dans extras)
  corpus_features.geojson, corpus_edge_a.jsonl                  forme des tables features / edge_a du corpus
  carte.geojson                                                       un point par entite (documents, roles), pour regarder
  corpus_scenes.jsonl                                              une scene par document (regle scenes), lieux par feature_id

    python exporter_geofacts.py scenes     -> scenes seules, depuis l'export en place
  manifeste.json (non compresse)                                      effectifs, version, regles, tailles

Fichiers au contrat de GeoOCR (sortie.py) : geofacts.jsonl.gz (geofact/0.2), lieux.geojson.gz, relations.jsonl.gz
(relation/0.1), parcours.jsonl.gz (parcours/0.1). L'espace donne l'identifiant de ses documents (espace.json « uri_document »,
« document:{code} » par defaut), l'autorite et la licence de son corpus (« source ») et la methode d'extraction de ses textes
(« extraction », « client » par defaut).
"""
import sys, os, re, json, time, gzip, shutil, urllib.request, collections, datetime, hashlib, unicodedata
from pathlib import Path

import numpy as np, pandas as pd, geopandas as gpd, shapely
from shapely.geometry import Polygon, Point, shape, mapping
from pyproj import Transformer

from .chemins import REG, PAQUET
from . import memoire as ME
from . import espaces as ES
from . import sortie as S
IDX = ES.IDX
DEPS = REG / "cache" / "departements"
PART_MIN_DEG2 = 0.0005
SORTIE = ES.EXPORT / "geofacts"


@ES.a_reinitialiser
def _nouvel_espace():
    global SORTIE
    SORTIE = ES.EXPORT / "geofacts"
CACHE_GEOAPI = REG / "cache" / "geoapi"
CACHE_CONTOURS = REG / "cache" / "contours"
UA = {"User-Agent": "geoocr/0.1"}
L93 = Transformer.from_crs(2154, 4326, always_xy=True)


def _geoapi(code, niveau="communes"):
    """Contour d'une commune (ou d'un EPCI : niveau epcis) par geo.api (cache par code, ajout seul)."""
    f = CACHE_GEOAPI / niveau / f"{code}.json"
    if f.exists():
        return json.loads(f.read_text())
    f.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://geo.api.gouv.fr/{niveau}/{code}?fields=nom,contour,centre&format=json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            d = json.loads(r.read())
    except Exception as e:
        return {"erreur": str(e)[:120]}
    f.write_text(json.dumps(d))
    time.sleep(0.05)
    return d


def _lire_traces(fichier):
    traces = {}
    with open(fichier) as f:
        for l in f:
            d = json.loads(l)
            if d.get("geometrie"):
                traces[d["cle"]] = d["geometrie"]
    return traces


def _cle_contours(tolerance):
    """Empreinte des contours de departement et de region : celle des index dont ils sont calcules (manifestes du registre),
    de la simplification et du seuil des parties gardees ; None si un manifeste manque (pas de cache)."""
    ms = []
    for i in ("c.gazetteer", "c.territoires_fr", "dinum.geoapi.departements"):
        f = IDX / f"{i}.manifeste.json"
        if not f.exists():
            return None
        ms.append(json.loads(f.read_text())["empreinte"])
    return hashlib.sha256(json.dumps([ms, tolerance, PART_MIN_DEG2]).encode()).hexdigest()[:16]


def _contour_garde(cle, niveau, code, calcul):
    """Contour d'un departement ou d'une region, calcule une fois par registre (fusion des communes : plusieurs secondes pour
    un departement) puis lu dans REG/cache/contours/<cle>/ ; le WKB garde les coordonnees a l'identique."""
    if cle is None:
        return calcul()
    f = CACHE_CONTOURS / cle / f"{niveau}-{code}.wkb"
    if f.exists():
        return shapely.from_wkb(f.read_bytes())
    g = calcul()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    tmp.write_bytes(shapely.to_wkb(g))
    os.replace(tmp, f)
    return g


def _epci_contours():
    EP = pd.concat([ME.parquet_geo(f, columns=["code_siren", "geometry"]) for f in sorted(DEPS.glob("*/epci.parquet"))],
                   ignore_index=True).drop_duplicates("code_siren")
    return gpd.GeoDataFrame(EP, geometry="geometry", crs=2154)


class Paresseux(dict):
    """Contours calcules au premier besoin : cle in P dit si le contour existe, P[cle] le calcule une fois."""

    def __init__(self, cles, calcul):
        super().__init__(); self.cles, self.calcul = set(cles), calcul

    def __contains__(self, k): return k in self.cles

    def __missing__(self, k):
        v = self[k] = self.calcul(k)
        return v


class Geometries:
    def __init__(self, simplification, decimales, simplification_territoire, traces=None, entites=None):
        """entites : identifiants du gazetteer (ign:..., ban:...) dont l'export a besoin (None : tous)."""
        self.tol, self.dec, self.tol_territoire = simplification, decimales, simplification_territoire
        # traces reels des objets (lignes, surfaces) acquis par acquerir_traces.py ; cle = entity_key de l'objet
        self.traces, self.trace_cfg = {}, traces or {}
        tf = REG / self.trace_cfg["fichier"] if self.trace_cfg.get("fichier") else None
        if tf and tf.exists():
            self.traces = ME.selon([tf], "traces", lambda: _lire_traces(tf))
        # export de peu de documents (entites donnees) : contours reprojetes au premier besoin, pas les 35 000 communes
        paresseux = entites is not None

        def a_4326(G):
            return G.to_crs(4326) if G.crs and G.crs.to_epsg() != 4326 else G
        CO = ME.parquet_geo(IDX / "c.gazetteer.communes.parquet", columns=["code_insee", "geometry"])
        if not paresseux: CO = a_4326(CO)
        rang_co = {c: i for i, c in enumerate(CO.code_insee.astype(str))}      # derniere occurrence d'un code, comme dict(zip())
        self.communes = Paresseux(rang_co, lambda c: a_4326(CO.iloc[[rang_co[c]]]).geometry.iloc[0]) if paresseux \
            else dict(zip(CO.code_insee.astype(str), CO.geometry))
        # departements et regions : contours par fusion des communes (pas d'acquisition supplementaire)
        DP = ME.parquet(IDX / "dinum.geoapi.departements.parquet", columns=["code", "nom", "codeRegion"])
        RG = ME.parquet(IDX / "dinum.geoapi.regions.parquet", columns=["code", "nom"])
        TF = ME.parquet(IDX / "c.territoires_fr.parquet")
        TF = TF[TF.niveau == "commune"]
        dep_de = dict(zip(TF.code.astype(str), TF.deps.astype(str)))
        reg_de = dict(zip(DP.code.astype(str), DP.codeRegion.astype(str)))
        CO["dep"] = CO.code_insee.astype(str).map(dep_de)
        CO["reg"] = CO.dep.map(reg_de)
        tt = self.tol_territoire

        def contour_territoire(g):
            # la fusion des communes laisse des interstices (trous) et des ilots minuscules : contour exterieur des parties
            # de plus de PART_MIN_DEG2 (~5 km2), suffisant pour une emprise de departement ou de region
            parts = [Polygon(p.exterior) for p in getattr(g, "geoms", [g]) if p.area >= PART_MIN_DEG2]
            return shapely.union_all(parts).simplify(tt) if parts else g.simplify(tt)
        # contours de departement et de region : fusion des communes au premier besoin (un document n'en demande que quelques-uns)
        cle = _cle_contours(tt)
        self.departements = Paresseux(CO.dep.dropna(), lambda d: _contour_garde(cle, "departement", d, lambda: contour_territoire(
            shapely.union_all(a_4326(CO[CO.dep == d]).geometry.values))))
        self.regions = Paresseux(CO.reg.dropna(), lambda r: _contour_garde(cle, "region", r, lambda: contour_territoire(
            shapely.union_all(a_4326(CO[CO.reg == r]).geometry.values))))
        CN = ME.parquet(IDX / "c.gazetteer.communes.parquet", columns=["code_insee", "nom_officiel"])
        self.noms = {"insee:commune": dict(zip(CN.code_insee.astype(str), CN.nom_officiel)),
                     "insee:departement": dict(zip(DP.code.astype(str), DP.nom)),
                     "insee:region": dict(zip(RG.code.astype(str), RG.nom))}
        EP = ME.selon(sorted(DEPS.glob("*/epci.parquet")), "epci", _epci_contours)
        if not paresseux: EP = EP.to_crs(4326)
        rang_ep = {c: i for i, c in enumerate(EP.code_siren.astype(str))}
        self.epci = Paresseux(rang_ep, lambda c: a_4326(EP.iloc[[rang_ep[c]]]).geometry.iloc[0]) if paresseux \
            else dict(zip(EP.code_siren.astype(str), EP.geometry))
        if entites is not None and not entites:
            # aucun lieu retenu (document dont toutes les assertions sont exclues) : pyarrow refuse un filtre « in » vide
            G = pd.DataFrame(columns=["entite_id", "nom", "categorie", "x", "y"])
        else:
            G = ME.parquet(IDX / "c.gazetteer.parquet", columns=["entite_id", "nom", "categorie", "x", "y"],
                                filters=[("entite_id", "in", sorted(entites))] if entites is not None else None)
        self.gaz = {e: (x, y) for e, x, y in zip(G.entite_id, G.x, G.y) if pd.notna(x) and pd.notna(y)}
        self.gaz_nom = dict(zip(G.entite_id, G.nom))
        self.gaz_nature = dict(zip(G.entite_id, G.categorie))
        self.sources = collections.Counter()

    def libelle(self, referentiel, code, defaut, formes=None):
        """Nom d'affichage de l'entite (le libelle lu est une forme normalisee, sans majuscules ni accents) ; pour un objet,
        la forme ecrite dans les textes la plus frequente qui porte des majuscules et designe le meme nom que le referentiel."""
        if formes and referentiel in ("ign:bdtopo", "ban"):
            ref_nom = self.gaz_nom.get("ign:" + code) if referentiel == "ign:bdtopo" else (code.split("|", 1)[1] if "|" in code else "")
            k = _cle_nom(ref_nom or defaut)
            bons = [(n, f) for f, n in formes.most_common() if _cle_nom(f) == k and f != f.lower() and f != f.upper()]
            if bons:
                f = max(bons, key=lambda x: x[0])[1]
                return f[:1].upper() + f[1:]
            # nom de reference avec article, ecrit sans lui dans le texte (« crues du Gapeau » : le Gapeau) : article + forme ecrite
            art, _, reste = k.partition(" ")
            if art in ("le", "la", "les", "l") and reste:
                bons = [(n, f) for f, n in formes.most_common() if _cle_nom(f) == reste and f != f.lower() and f != f.upper()]
                if bons:
                    f = max(bons, key=lambda x: x[0])[1]
                    return ("L'" if art == "l" else art.capitalize() + " ") + f[:1].upper() + f[1:]
        if referentiel in self.noms:
            return self.noms[referentiel].get(code) or defaut
        if referentiel == "ban" and "|" in code:
            return code.split("|", 1)[1]
        if referentiel == "ign:bdtopo":
            n = self.gaz_nom.get("ign:" + code) or defaut
            return n[:1].upper() + n[1:] if n else n
        return defaut[:1].upper() + defaut[1:] if defaut and defaut.islower() else defaut

    def nature(self, referentiel, code):
        """Classe de l'objet (gazetteer : toponymie:<classe BD TOPO>, ban:voie, ban:lieu_dit) ; vide hors objets."""
        if referentiel == "transport:gtfs":
            return "transport:" + code.split(":")[1]
        R = self._nommes().get(referentiel)
        if R:
            return R["diffusion"]["nature"].format(couche=code.split("|")[0])
        if referentiel == "route:bdtopo":
            p = code.split("|")
            return "route:" + ("route" if len(p) == 2 else "section" if "~" in p[2] else "pr")
        if referentiel == "ign:bdtopo":
            return self.gaz_nature.get("ign:" + code) or ""
        if referentiel == "ban":
            return "ban:" + code.split(":", 1)[0]
        return ""

    def _contour(self, g, tol=None):
        g = shapely.make_valid(g.simplify(tol or self.tol, preserve_topology=True))
        return shapely.transform(g, lambda c: np.round(c, self.dec))

    def _trace(self, referentiel, code):
        """Trace reel de l'objet (ligne ou surface) s'il est acquis ; simplifie jusqu'a sommets_max sommets."""
        cle = ("ign-bdtopo:objet:" + code.split(":")[0]) if referentiel == "ign:bdtopo" else ("ban:" + code)
        gj = self.traces.get(cle)
        if gj is None:
            return None
        g = shape(gj)
        tol, smax = self.trace_cfg.get("simplification_deg", 0.00005), self.trace_cfg.get("sommets_max", 3000)
        g = g.simplify(tol, preserve_topology=True)
        while shapely.get_num_coordinates(g) > smax and tol < 0.01:
            tol *= 2
            g = g.simplify(tol, preserve_topology=True)
        g = shapely.transform(g, lambda c: np.round(c, self.dec))
        return None if g.is_empty else g

    def _transport(self, code):
        """Arret (point) ou ligne (traces) d'un reseau GTFS reduit par transport.py (cache/transport/reseaux/<ressource>.json)."""
        rid, objet, oid = code.split(":", 2)
        if not hasattr(self, "_reseaux"): self._reseaux = {}
        if rid not in self._reseaux:
            p = REG / "cache" / "transport" / "reseaux" / f"{rid}.json"
            self._reseaux[rid] = json.loads(p.read_text()) if p.exists() else {}
        d = self._reseaux[rid]
        if objet == "arret":
            a = (d.get("arrets") or {}).get(oid)
            return self._point(a["lon"], a["lat"]) if a else None
        for l in d.get("lignes") or []:
            if l["id"] == oid and l.get("traces"):
                return shape({"type": "MultiLineString", "coordinates": l["traces"]})
        return None

    def _route(self, code):
        """Route (portion du territoire), PR ou section de route : geometrie calculee par routes.py sur son cache (cache/routes)."""
        from . import routes as RT
        if not hasattr(self, "_routes"):
            R = json.loads((PAQUET / "declarations" / "regles.json").read_text())["routes"]
            pd_ = RT.CACHE / "departements.json"
            noms = {d["code"]: d["nom"] for d in json.loads(pd_.read_text())} if pd_.exists() else {}
            self._routes = RT.Referentiel(R, noms)
        try:
            g = RT.geometrie(self._routes, code)
        except Exception:
            return None
        if g is None or g.is_empty: return None
        tol, smax = self.trace_cfg.get("simplification_deg", 0.00005), self.trace_cfg.get("sommets_max", 3000)
        while shapely.get_num_coordinates(g) > smax and tol < 0.01:
            g = g.simplify(tol, preserve_topology=True); tol *= 2
        g = shapely.transform(g, lambda c: np.round(c, self.dec))
        return None if g.is_empty else g

    def _nommes(self):
        """{referentiel: regle} des referentiels nommes declares (zonages, masses d'eau...)."""
        if not hasattr(self, "_regles_nommes"):
            from . import referentiels_nommes as RN
            self._regles_nommes, self._refs_nommes = RN.par_referentiel(RN.regles_declarees()), {}
        return self._regles_nommes

    def _nomme(self, referentiel, code):
        """Objet d'un referentiel nomme (surface ou ligne) : geometrie lue par referentiels_nommes.py et gardee dans son cache."""
        from . import referentiels_nommes as RN
        if referentiel not in self._refs_nommes: self._refs_nommes[referentiel] = RN.Referentiel(self._nommes()[referentiel])
        couche, oid = code.split("|", 1)
        try:
            g = self._refs_nommes[referentiel].geometrie({"couche": couche, "id": oid})
        except Exception:
            return None
        if g is None or g.is_empty: return None
        tol, smax = self.trace_cfg.get("simplification_deg", 0.00005), self.trace_cfg.get("sommets_max", 3000)
        while shapely.get_num_coordinates(g) > smax and tol < 0.01:
            g = shapely.make_valid(g.simplify(tol, preserve_topology=True)); tol *= 2
        g = shapely.transform(g, lambda c: np.round(c, self.dec))
        return None if g.is_empty else g

    def _point(self, x, y):
        return Point(round(float(x), self.dec), round(float(y), self.dec))

    def __call__(self, referentiel, code, lon=None, lat=None):
        """-> (geometrie EPSG:4326 ou None, type d'entite)"""
        if referentiel in ("transport:gtfs", "route:bdtopo") or referentiel in self._nommes():
            g = (self._transport(code) if referentiel == "transport:gtfs" else self._route(code) if referentiel == "route:bdtopo"
                 else self._nomme(referentiel, code))
            if g is not None:
                self.sources[referentiel.replace(":", "_")] += 1; return g, "objet"
            if lon is not None and lat is not None and pd.notna(lon) and pd.notna(lat):
                self.sources["service_point"] += 1; return self._point(lon, lat), "objet"
            self.sources["sans_geometrie"] += 1; return None, "objet"
        if referentiel == "insee:commune":
            if code in self.communes:
                self.sources["admin_express_commune"] += 1; return self._contour(self.communes[code]), "commune"
            d = _geoapi(code)
            if d.get("contour"):
                self.sources["geoapi_contour"] += 1; return self._contour(shape(d["contour"])), "commune"
            self.sources["sans_geometrie"] += 1; return None, "commune"
        if referentiel in ("ign:bdtopo", "ban"):
            t = self._trace(referentiel, code)
            if t is not None:
                self.sources["trace_bdtopo"] += 1; return t, "objet"
            xy = self.gaz.get(("ign:" if referentiel == "ign:bdtopo" else "ban:") + code)
            if xy:
                self.sources["gazetteer_point"] += 1; return self._point(*L93.transform(*xy)), "objet"
            if lon is not None and lat is not None and pd.notna(lon) and pd.notna(lat):
                self.sources["service_point"] += 1; return self._point(lon, lat), "objet"
            self.sources["sans_geometrie"] += 1; return None, "objet"
        if referentiel == "siren:epci":
            if code in self.epci:
                self.sources["bdtopo_epci"] += 1; return self._contour(self.epci[code]), "epci"
            d = _geoapi(code, "epcis")
            if d.get("contour"):
                self.sources["geoapi_contour_epci"] += 1; return self._contour(shape(d["contour"])), "epci"
            self.sources["sans_geometrie"] += 1; return None, "epci"
        if referentiel == "insee:departement" and code in self.departements:
            self.sources["departement_fusion_communes"] += 1; return self._contour(self.departements[code], self.tol_territoire), "departement"
        if referentiel == "insee:region" and code in self.regions:
            self.sources["region_fusion_communes"] += 1; return self._contour(self.regions[code], self.tol_territoire), "region"
        self.sources["reference_seule"] += 1
        return None, referentiel.split(":")[-1]


def _situation(g, dec):
    """(centroide [lon, lat], emprise [o, s, e, n]) d'une geometrie, arrondis ; (None, None) sans geometrie."""
    if g is None or g.is_empty: return None, None
    c = g.centroid
    return [round(c.x, dec), round(c.y, dec)], [round(v, dec) for v in g.bounds]


def _cle_nom(s):
    """Meme nom a la casse, aux accents et aux separateurs pres."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def _pluriel(n, mot, mots=None):
    return f"{n} {mot if n == 1 else (mots or mot + 's')}"


def _secteurs(info, S, ordre, version, peu_surs):
    """Regle scenes.secteurs : scenes par secteur d'un document (lien simple a distance_deg entre lieux d'etendue <= etendue_max_deg).
    info : {lieu: [calque, libelle, (x0, y0, x1, y1), feature_ids, commune]}. [] si moins de deux secteurs."""
    T = S.get("secteurs")
    if not T: return []
    d, emax = T["distance_deg"], T["etendue_max_deg"]
    lieux = [k for k, v in info.items() if max(v[2][2] - v[2][0], v[2][3] - v[2][1]) <= emax]
    if len(lieux) < 2: return []
    centre = {k: ((info[k][2][0] + info[k][2][2]) / 2, (info[k][2][1] + info[k][2][3]) / 2) for k in lieux}
    parent = {k: k for k in lieux}
    def racine(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]; k = parent[k]
        return k
    grille = collections.defaultdict(list)
    for k in lieux:
        grille[(int(centre[k][0] // d), int(centre[k][1] // d))].append(k)
    for (gx, gy), ks in grille.items():
        voisins = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in grille.get((gx + dx, gy + dy), ())]
        for a in ks:
            for b in voisins:
                if a < b and abs(centre[a][0] - centre[b][0]) <= d and abs(centre[a][1] - centre[b][1]) <= d:
                    parent[racine(a)] = racine(b)
    groupes = collections.defaultdict(list)
    for k in lieux: groupes[racine(k)].append(k)
    poids = {"etudie": 3, "sites": 2, "exemples": 1, "mentions": 0.25}
    ancres = set(T["calques_ancres"])
    retenus = [g for g in groupes.values() if any(info[k][0] in ancres for k in g)]
    if len(retenus) < 2: return []
    retenus.sort(key=lambda g: (-sum(poids.get(info[k][0], 0) for k in g), min(info[k][1] for k in g)))
    out = []
    for g in retenus[:T["max"]]:
        par = {c: [k for k in g if info[k][0] == c] for c in ordre}
        noms = [info[k][1] for k in par["etudie"]]
        if not noms:
            noms = [n for n, _ in collections.Counter(info[k][4] for k in par["sites"] if info[k][4]).most_common()]
        if not noms:
            noms = [info[k][1] for c in ("sites", "exemples") for k in par[c]]
        noms = list(dict.fromkeys(noms))
        titre = ", ".join(noms[:S["noms_max"]]) + (" …" if len(noms) > S["noms_max"] else "")
        phrases = []
        for c, un, plusieurs in (("etudie", "lieu étudié", "lieux étudiés"), ("sites", "site localisé", "sites localisés"),
                                 ("exemples", "lieu cité en exemple", "lieux cités en exemple"),
                                 ("mentions", "autre lieu mentionné", "autres lieux mentionnés")):
            if par[c]: phrases.append(_pluriel(len(par[c]), un, plusieurs))
        xs = [v for k in g for v in (info[k][2][0], info[k][2][2])]; ys = [v for k in g for v in (info[k][2][1], info[k][2][3])]
        out.append({"kind": S["kind"], "secteur": True, "title": titre, "rationale": ", ".join(phrases).capitalize() + ".",
                    "characterization": [],
                    "layers": [{"id": c, "role": next(r for cc, r, _ in S["calques"] if cc == c),
                                "feature_ids": [f for k in par[c] for f in info[k][3]]} for c in ordre if par[c]],
                    "groupes": [], "count": len(g), "bbox": [min(xs), min(ys), max(xs), max(ys)],
                    "provenance": {**S["provenance"], "statut": "presomption_basse" if set(g) <= peu_surs else S["provenance"]["statut"],
                                   "version": version, "contrat": "geofact/0.1"}})
    return out


def ecrire_scenes(dossier, version):
    """Scenes des documents (regle scenes) depuis les fichiers d'un export : corpus_scenes.jsonl.gz dans dossier.

    Une scene par document : ses lieux exportes et situes, ranges en calques par role de lieu (territoire d'etude, sites,
    exemples, mentions), designes par feature_id (la geometrie reste dans features, le service la relit) ; texte deterministe :
    territoire etudie, sites regroupes par commune, mentions. Renvoie les effectifs.
    """
    S = json.load(open(PAQUET / "declarations" / "regles.json"))["scenes"]
    calque_de = {r: (cid, role) for cid, role, roles in S["calques"] for r in roles}
    ordre = [c[0] for c in S["calques"]]
    ass = {}
    with gzip.open(dossier / "strate_assertion.jsonl.gz", "rt", encoding="utf-8") as h:
        for l in h:
            a = json.loads(l); ass["G" + a["id"][2:]] = a
    CN = ME.parquet(IDX / "c.gazetteer.communes.parquet", columns=["code_insee", "nom_officiel"])
    nom_commune = dict(zip(CN.code_insee.astype(str), CN.nom_officiel))
    with gzip.open(dossier / "corpus_features.geojson.gz", "rt", encoding="utf-8") as h:
        FC = json.load(h)["features"]
    docs = collections.defaultdict(list)
    for f in FC:
        p = f["properties"]
        if f.get("geometry") and p.get("role") in calque_de:
            docs[str(p["livrable_id"])].append((p, f["geometry"]))
    del FC
    cpt = collections.Counter()
    tmp = dossier / "corpus_scenes.jsonl.gz.nouveau"
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as out:
        for lid in sorted(docs):
            calques = {c: [] for c in ordre}; lieux = {c: {} for c in ordre}; xs, ys = [], []
            groupes = collections.Counter(); sur = collections.defaultdict(bool); calque_lieu = {}
            info = {}   # lieu -> [calque le plus fort, libelle, emprise, feature_ids, commune du site]
            # un lieu = une geometrie et un type (meme regle que la carte du service) ; il compte dans son calque le plus fort
            for p, g in sorted(docs[lid], key=lambda pg: (ordre.index(calque_de[pg[0]["role"]][0]),
                                                           -float(pg[0]["confidence"] or 0), pg[0]["feature_id"])):
                cid, role = calque_de[p["role"]]
                calques[cid].append(p["feature_id"])
                lieu = (hashlib.md5(json.dumps(g, sort_keys=True).encode()).hexdigest(), p.get("type"))
                sur[lieu] |= p["statut"] != "a_verifier"
                if lieu in info: info[lieu][3].append(p["feature_id"])
                else: info[lieu] = [cid, p["label"], shape(g).bounds, [p["feature_id"]], ""]
                if lieu in calque_lieu: continue
                calque_lieu[lieu] = cid
                lieux[cid][lieu] = p["label"]
                if cid in ("etudie", "sites"):
                    x0, y0, x1, y1 = shape(g).bounds; xs += [x0, x1]; ys += [y0, y1]
                if cid == "sites":
                    terr = (ass.get(p["feature_id"]) or {}).get("territoire") or ""
                    code = terr.rsplit(":", 1)[-1] if terr.startswith("adminexpress-cog:commune:") else ""
                    groupes[nom_commune.get(code, code) or "hors commune"] += 1
                    info[lieu][4] = nom_commune.get(code, code) or ""
            peu_surs = {k for k, v in sur.items() if not v}
            tous = set(calque_lieu)
            etudie = list(lieux["etudie"].values())[:S["noms_max"]]
            phrases = []
            if lieux["etudie"]:
                phrases.append("Territoire étudié : " + ", ".join(etudie) + (" …" if len(lieux["etudie"]) > S["noms_max"] else "") + ".")
            if lieux["sites"]:
                gr = [f"{n} ({k})" for n, k in groupes.most_common(S["groupes_max"]) if n != "hors commune"]
                phrases.append(_pluriel(len(lieux["sites"]), "site localisé", "sites localisés")
                               + (" : " + ", ".join(gr) + (" …" if len(groupes) > S["groupes_max"] else "") if gr else "") + ".")
            if lieux["exemples"]:
                phrases.append(_pluriel(len(lieux["exemples"]), "lieu cité en exemple", "lieux cités en exemple") + ".")
            if lieux["mentions"]:
                phrases.append(_pluriel(len(lieux["mentions"]), "autre lieu mentionné", "autres lieux mentionnés") + ".")
            if peu_surs:
                phrases.append(_pluriel(len(peu_surs), "lieu peu sûr", "lieux peu sûrs") + " (présomption basse).")
            titre = ("Territoire étudié : " + ", ".join(etudie)) if etudie else (
                "Sites localisés" if lieux["sites"] else "Lieux mentionnés")
            phrases = [ph[:-1] if ph.endswith("….") else ph for ph in phrases]   # « … » termine deja la phrase
            scene = {"kind": S["kind"], "title": titre, "rationale": " ".join(phrases), "characterization": [],
                     "layers": [{"id": c, "role": next(r for cc, r, _ in S["calques"] if cc == c), "feature_ids": calques[c]}
                                for c in ordre if calques[c]],
                     "groupes": [{"commune": n, "sites": k} for n, k in groupes.most_common(S["groupes_max"])],
                     "count": len(tous), "bbox": [min(xs), min(ys), max(xs), max(ys)] if xs else None,
                     "provenance": {**S["provenance"], "statut": "presomption_basse" if tous and tous <= peu_surs else S["provenance"]["statut"],
                                    "version": version, "contrat": "geofact/0.1"}}
            secteurs = _secteurs(info, S, ordre, version, peu_surs)
            if secteurs:
                scene["secteurs"] = [{"idx": i + 1, "titre": sc["title"], "bbox": sc["bbox"], "count": sc["count"]}
                                     for i, sc in enumerate(secteurs)]
            out.write(json.dumps({"livrable_id": lid, "idx": 0, "kind": S["kind"], "scene": scene}, ensure_ascii=False) + "\n")
            for i, sc in enumerate(secteurs):
                out.write(json.dumps({"livrable_id": lid, "idx": i + 1, "kind": S["kind"], "scene": sc}, ensure_ascii=False) + "\n")
            cpt["scenes"] += 1 + len(secteurs); cpt["lieux"] += len(tous)
            cpt["documents_a_secteurs"] += bool(secteurs); cpt["secteurs"] += len(secteurs)
            for c in ordre: cpt[f"documents_avec_{c}"] += bool(calques[c])
    tmp.rename(dossier / "corpus_scenes.jsonl.gz")
    return dict(cpt)


def _indices_de_contradiction(fichier, contredites):
    """Geofacts (par identifiant de mention) dont une relation contredite met l'identite en doute : identite.contredite_par,
    statut a_verifier. Reecrit le fichier ; rend le nombre de geofacts marques."""
    tmp, n = fichier.with_name(fichier.name + ".tmp"), 0
    with gzip.open(fichier, "rt", encoding="utf-8") as src, gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as dst:
        for l in src:
            g = json.loads(l)
            c = contredites.get(str(g["id"]))
            if c:
                g["identite"]["contredite_par"] = c
                g["statut"] = "a_verifier"; n += 1
                l = json.dumps(g, ensure_ascii=False, default=str) + "\n"
            dst.write(l)
    tmp.replace(fichier)
    return n


def main():
    import duckdb
    from . import normalisation as V
    REGLES = json.load(open(PAQUET / "declarations" / "regles.json"))["geofacts"]
    R, EX = REGLES, REGLES["export"]
    G = ME.parquet(IDX / "c.geofacts.parquet")
    D = ME.parquet(IDX / "c.geofacts.documents.parquet")
    D = D[(~D.ambigu) & (D.statut != "exclu") & (D.couche_carte != "exclue")].copy()
    G = G[G.id.isin({i for p in D.preuves for i in p.split("|")})]
    passages = sorted({int(x) for x in G.passage})
    con = duckdb.connect(ES.base_corpus(), read_only=True)      # base du corpus de l'espace, sinon celle du pilote
    meta = {str(i): (t, m, u) for i, t, m, u in con.execute("select id, titre, millesime, source_url from livrables").fetchall()}
    ch = {r: (p, c) for r, p, c in con.execute("select rowid, page, chunk_id from chunks where rowid in (select unnest(?))",
                                                 [passages]).fetchall()}
    con.close()
    IDS = R["identifiants_ecosysteme"]; REL = R["relations_strate"]
    # entites du gazetteer que l'export peut demander : celles des assertions et de leurs facettes (sur-ensemble)
    codes = set(D.code.astype(str))
    for fa in D.facettes.dropna().astype(str) if "facettes" in D.columns else ():
        codes |= {f.split(":", 2)[-1] for f in re.split(r"\|(?=(?:insee|ign|ban|siren):)", fa) if f}
        codes |= {f.split(":", 1)[-1] for f in re.split(r"\|(?=(?:insee|ign|ban|siren):)", fa) if f}
    entites = {p + c for c in codes for p in ("ign:", "ban:")} if len(D) < 20000 else None
    geo = Geometries(EX["simplification_deg"], EX["decimales"], EX["simplification_territoire_deg"], EX.get("traces"), entites)
    tmp = SORTIE.parent / (SORTIE.name + ".nouveau")
    if tmp.exists(): shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    ouvrir = lambda nom: gzip.open(tmp / (nom + ".gz"), "wt", encoding="utf-8", compresslevel=6)
    ligne = lambda x: json.dumps(x, ensure_ascii=False, default=str) + "\n"
    ent, cpt = {}, collections.Counter()
    carte = collections.defaultdict(lambda: {"documents": set(), "roles": collections.Counter()})
    preuves = {r.id: r for r in G.itertuples()}
    formes = collections.defaultdict(collections.Counter)
    if "forme" in G.columns:
        for r in D.itertuples():
            for pid in r.preuves.split("|"):
                p = preuves.get(pid)
                if p is not None and p.forme: formes[(r.referentiel, r.code)][p.forme] += 1
    aujourd_hui = datetime.date.today().isoformat()
    version_geofacts = str(G.version.iloc[0]) if len(G) else None
    f_ass, f_src, f_fct, f_edg, f_fea = (ouvrir(n) for n in ("strate_assertion.jsonl", "strate_source.jsonl", "geomind_facts_v0.jsonl",
                                                            "corpus_edge_a.jsonl", "corpus_features.geojson"))
    # contrat de GeoOCR : ce qui vient de l'espace (identifiant des documents, autorite, licence, extraction)
    cfg = ES.config()
    uri_document = cfg.get("uri_document") or S.URI_DOCUMENT_DEFAUT
    source02 = {"referentiel": ES.corpus_id() or "document", "autorite": (cfg.get("source") or {}).get("autorite"),
                "licence": (cfg.get("source") or {}).get("licence")}
    provenance02 = {"lecture": R["methode"], "extraction": cfg.get("extraction") or {"methode": "client", "service": None, "modele": None},
                    "empreinte_document": cfg.get("empreinte_document")}
    separer = S.separateur_identites([k for k, v in IDS.items() if isinstance(v, str) and "{code}" in v and k != "document"])
    # document lu par l'ingestion (espace d'un document seul) : extraction de chaque page et cadre de chaque mention
    situes = S.passages_situes(Path(ES.ESPACE) / "document.json") if ES.ESPACE else {}
    # morceaux du client (geoocr.lire(..., morceaux=...)) : ils remplacent les passages comme morceau de rattachement
    f_morceaux = Path(ES.ESPACE) / "morceaux.json" if ES.ESPACE else None
    morceaux = ({int(k): v for k, v in json.loads(f_morceaux.read_text()).items()}
                if f_morceaux is not None and f_morceaux.exists() else None)
    f_g02 = ouvrir("geofacts.jsonl")
    f_fea.write('{"type": "FeatureCollection", "features": [\n')
    premier = True
    for r in D.itertuples():
        eid = IDS[r.referentiel].format(code=r.code)
        did = IDS["document"].format(code=r.livrable_id)
        titre, millesime, url = meta.get(r.livrable_id, ("", None, None))
        if eid not in ent:
            g, typ = geo(r.referentiel, r.code, getattr(r, "lon", None), getattr(r, "lat", None))
            ent[eid] = {"id": eid, "type": typ, "label": geo.libelle(r.referentiel, r.code, r.libelle, formes.get((r.referentiel, r.code))),
                        "nature": geo.nature(r.referentiel, r.code),
                        "referentiel": eid.split(":")[0], "code": r.code,
                        "geom_geojson": json.dumps(mapping(g)) if g is not None else None,
                        "props": {"communes": r.communes, "source_identite": getattr(r, "source_identite", "") or "lecture",
                                  "nature_englobant": getattr(r, "nature_englobant", "")},
                        "_pt": g.representative_point() if g is not None else None}
            ent[eid]["_centroide"], ent[eid]["_emprise"] = _situation(g, EX["decimales"])
        fids = []
        # un identifiant BAN contient lui-meme « | » (ban:voie:<insee>|<nom>) : on ne coupe que devant un referentiel
        for fa in [f for f in re.split(r"\|(?=(?:insee|ign|ban|siren):)", str(getattr(r, "facettes", "") or "")) if f]:
            fref = max((k for k in IDS if isinstance(IDS[k], str) and "{code}" in IDS[k] and fa.startswith(k + ":")), key=len)
            fcode = fa[len(fref) + 1:]
            fid = IDS[fref].format(code=fcode)
            if fid not in ent:
                g, typ = geo(fref, fcode)
                ent[fid] = {"id": fid, "type": typ, "label": geo.libelle(fref, fcode, r.libelle), "nature": geo.nature(fref, fcode),
                            "referentiel": fid.split(":")[0], "code": fcode,
                            "geom_geojson": json.dumps(mapping(g)) if g is not None else None,
                            "props": {"communes": "", "source_identite": "meme_lieu", "facette_de": []}, "_pt": None}
                ent[fid]["_centroide"], ent[fid]["_emprise"] = _situation(g, EX["decimales"])
            fids.append(fid)
            if eid not in ent[fid]["props"].setdefault("facette_de", []): ent[fid]["props"]["facette_de"].append(eid)
            if fid not in ent[eid]["props"].setdefault("facettes", []): ent[eid]["props"]["facettes"].append(fid)
            cpt["facettes"] += 1
        ent.setdefault(did, {"id": did, "type": "document", "label": titre, "referentiel": "corpus", "code": r.livrable_id,
                             "geom_geojson": None, "props": {"url": url}, "_pt": None})
        terr = IDS["insee:commune"].format(code=r.communes.split("|")[0]) if r.communes else None
        aid = f"a_{r.id}"
        rel = REL[r.role_lieu]
        doc02 = {"uri": uri_document.format(code=r.livrable_id), "id": str(r.livrable_id), "titre": titre or None}
        src02 = {**source02, "millesime": str(millesime) if millesime else None, "adresse": url}
        cible02 = S.cible(eid, r.referentiel, r.code, ent[eid], r.communes, dict.fromkeys(fids))
        f_ass.write(ligne({"id": aid, "sujet": did, "relation": rel, "objet": eid, "couche": "donnee", "territoire": terr,
                           "valid_from": None, "valid_to": None, "confidence": r.confiance, "methode": R["methode"], "competence": None,
                           "source_count": r.mentions_role, "statut_effectif": r.statut,
                           "props": {"role_lieu": r.role_lieu, "couche_carte": r.couche_carte, "roles_vus": r.roles_vus}}))
        cpt["assertions"] += 1; cpt[f"couche:{r.couche_carte}"] += 1; cpt[f"relation:{rel}"] += 1; cpt[f"statut:{r.statut}"] += 1
        for pid in r.preuves.split("|"):
            p = preuves.get(pid)
            if p is None: continue
            page, chunk_id = ch.get(int(p.passage), (None, None))
            f_src.write(ligne({"assertion_id": aid, "corpus": "corpus", "ref_id": f"{r.livrable_id}#{p.passage}:{p.debut}-{p.fin}",
                               "millesime": str(millesime or "inconnu"), "authority": "GeoOCR",
                               "licence": "a determiner par livrable", "statut": p.statut, "url": url, "source_key": f"s_{pid}",
                               "citation": p.citation, "role_passage": p.role_passage}))
            f_edg.write(ligne({"feature_id": f"G{r.id}", "chunk_id": chunk_id, "page": page, "excerpt": p.citation, "geofact_id": pid,
                               "role_passage": p.role_passage}))
            cpt["sources"] += 1
            ex, mots = situes.get(int(p.passage), (None, ()))
            ids_morceaux = None
            if morceaux is not None:
                from .lire_document import morceaux_de_la_mention
                ids_morceaux = morceaux_de_la_mention(morceaux.get(int(p.passage), []), int(p.debut), int(p.fin))
            f_g02.write(ligne(S.geofact(p, r, cible02, rel, doc02, src02, provenance02, page,
                                        chunk_id if ids_morceaux is None else (ids_morceaux[0] if ids_morceaux else None), separer,
                                        S.cadre_mention(mots, int(p.debut), int(p.fin)) if mots else None, ex,
                                        morceaux_client=ids_morceaux)))
            cpt["geofacts_0_2"] += 1
        f_fct.write(ligne({"target": {"type": "id", "referential": eid.split(":")[0], "id": eid},
                           "predicate": f"document_{rel}",
                           "value": {"label": titre or r.livrable_id, "code": r.livrable_id,
                                     "extras": {"role_lieu": r.role_lieu, "couche_carte": r.couche_carte, "statut": r.statut,
                                                "preuves": r.preuves.split("|"), "citation": r.citation, "mentions": r.mentions}},
                           "source": {"referential": "corpus", "millesime": str(millesime or "inconnu"),
                                      "authority": "GeoOCR", "license": "a determiner par livrable"},
                           "validity": {"valid_from": aujourd_hui, "valid_to": None, "confidence": r.confiance}}))
        gj = ent[eid]["geom_geojson"]
        f_fea.write(("" if premier else ",\n") + json.dumps(
            {"type": "Feature", "geometry": None,
             "properties": {"feature_id": f"G{r.id}", "livrable_id": r.livrable_id, "entity_key": eid, "label": ent[eid]["label"],
                            "lu": r.libelle, "type": ent[eid]["type"], "nature": ent[eid]["nature"], "scale": "commune" if r.referentiel == "insee:commune" else "objet",
                            "source": "geomind (lecture + convergence)", "statut": r.statut, "confidence": r.confiance,
                            "role": r.role_lieu, "couche_carte": r.couche_carte, "titre": titre}},
            ensure_ascii=False, default=str).replace('"geometry": null', '"geometry": ' + (gj or "null"), 1))
        premier = False
        cpt["features"] += 1; cpt["features_avec_geometrie"] += gj is not None
        if ent[eid]["_pt"] is not None:
            carte[eid]["documents"].add(r.livrable_id); carte[eid]["roles"][r.role_lieu] += 1
    f_fea.write("\n]}\n")
    for f in (f_ass, f_src, f_fct, f_edg, f_fea, f_g02): f.close()
    # sequences de motifs (c.sequences) : relations enoncees entre lieux exportes, parcours de chaque document
    if (IDX / "c.sequences.relations.parquet").exists():
        RL = ME.parquet(IDX / "c.sequences.relations.parquet")
        PC = ME.parquet(IDX / "c.sequences.parcours.parquet")
        PC = PC[PC.livrable_id.astype(str).isin(set(D.livrable_id.astype(str)))]
        cle_de = {r.id: IDS[r.referentiel].format(code=r.code) for r in G.itertuples() if r.referentiel in IDS}
        RL = RL[RL.sujet.map(cle_de).isin(ent) & RL.objet.map(cle_de).isin(ent)
                & ((RL.objet_2 == "") | RL.objet_2.map(cle_de).isin(ent))]
        voulus = sorted({int(x) for x in RL.passage} | {int(x) for x in PC.premier_passage} | {int(x) for x in PC.dernier_passage})
        con = duckdb.connect(ES.base_corpus(), read_only=True)
        page = dict(con.execute("select rowid, page from chunks where rowid in (select unnest(?))", [voulus]).fetchall())
        con.close()
        # une relation restee non verifiable (lieu sans geometrie, ou etendu represente par un point dans c.sequences) est
        # verifiee sur les geometries de l'export, celles que la carte affiche (traces des cours d'eau, routes, zones)
        import pyproj
        from . import relations_enoncees as RE
        from shapely.geometry import shape
        from shapely.ops import transform
        R_re = json.load(open(PAQUET / "declarations" / "regles.json"))["relations_enoncees"]
        vers_l93 = pyproj.Transformer.from_crs(4326, 2154, always_xy=True).transform
        geom_l93 = {}
        def g93(eid):
            if eid not in geom_l93:
                gj = ent.get(eid, {}).get("geom_geojson")
                geom_l93[eid] = transform(vers_l93, shape(json.loads(gj))) if gj else None
            return geom_l93[eid]
        verdicts = []
        for r in RL.itertuples():
            if r.verdict != "non_verifiable":
                verdicts.append((r.verdict, r.mesure, r.representation)); continue
            a_, b_ = g93(cle_de[r.sujet]), g93(cle_de[r.objet])
            y_ = g93(cle_de[r.objet_2]) if r.objet_2 else None
            pts = [g.geom_type == "Point" for g in (a_, b_, y_) if g is not None]
            if a_ is None or b_ is None or (r.objet_2 and y_ is None) or any(pts):     # un point n'apporte rien de plus
                verdicts.append((r.verdict, r.mesure, r.representation)); continue
            vd, mesure = RE.verifier(r.predicat, r.expression, a_, b_, y_, None, None, R_re)
            verdicts.append((vd, str(mesure), "geometries_de_l_export") if vd != "non_verifiable" else (r.verdict, r.mesure, r.representation))
        RL = RL.assign(verdict=[v[0] for v in verdicts], mesure=[v[1] for v in verdicts], representation=[v[2] for v in verdicts])
        # contradictions vers l'identite : une relation contredite par les geometries, dont le sujet est sans doute un homonyme,
        # est un indice contre l'identite du sujet ; son geofact la porte (identite.contredite_par) et passe a_verifier
        contredites = collections.defaultdict(list)
        for r in RL[(RL.verdict == "contredite") & RL.identite_sujet_contredite.astype(bool)].itertuples():
            contredites[str(r.sujet)].append({"predicat": str(r.predicat), "expression": str(r.expression), "objet": cle_de[r.objet],
                                              "phrase": str(r.phrase), "mesure": None if r.mesure is None else str(r.mesure)})
        cpt["identites_contredites"] = _indices_de_contradiction(tmp / "geofacts.jsonl.gz", contredites) if contredites else 0
        with ouvrir("geomind_relations.jsonl") as f:
            for r in RL.itertuples():
                f.write(ligne({"document": IDS["document"].format(code=r.livrable_id), "sujet": cle_de[r.sujet], "predicat": r.predicat,
                               "objet": cle_de[r.objet], "objet_2": cle_de.get(r.objet_2, ""), "expression": r.expression,
                               "verdict": r.verdict, "mesure": r.mesure, "representation": r.representation,
                               "identite_sujet_contredite": bool(r.identite_sujet_contredite), "phrase": r.phrase,
                               "page": page.get(int(r.passage)), "passage": int(r.passage)}))
                cpt["relations"] += 1; cpt[f"relation_enoncee:{r.verdict}"] += 1
        with ouvrir("relations.jsonl") as f:
            for r in RL.itertuples():
                f.write(ligne(S.relation(r, uri_document.format(code=r.livrable_id), cle_de[r.sujet], cle_de[r.objet],
                                         cle_de.get(r.objet_2, ""), page.get(int(r.passage)), version_geofacts)))
        with ouvrir("geomind_parcours.jsonl") as f:
            for lid, g in PC.sort_values(["livrable_id", "rang"]).groupby("livrable_id"):
                f.write(ligne({"document": IDS["document"].format(code=lid),
                               "segments": [{"fonction": x.fonction, "passages": int(x.passages), "page_debut": page.get(int(x.premier_passage)),
                                             "page_fin": page.get(int(x.dernier_passage))} for x in g.itertuples()]}))
                cpt["parcours"] += 1
        with ouvrir("parcours.jsonl") as f:
            for lid, g in PC.sort_values(["livrable_id", "rang"]).groupby("livrable_id"):
                f.write(ligne(S.parcours(uri_document.format(code=lid),
                                         [{"fonction": x.fonction, "passages": int(x.passages), "page_debut": page.get(int(x.premier_passage)),
                                           "page_fin": page.get(int(x.dernier_passage))} for x in g.itertuples()], version_geofacts)))
    with ouvrir("strate_entity.jsonl") as f:
        for e in ent.values(): f.write(ligne({k: v for k, v in e.items() if not k.startswith("_")}))
    with ouvrir("lieux.geojson") as f:
        f.write('{"type": "FeatureCollection", "features": [\n')
        f.write(",\n".join(json.dumps(S.lieu(e, e["geom_geojson"]), ensure_ascii=False) for e in ent.values() if e["type"] != "document"))
        f.write("\n]}\n")
    with ouvrir("carte.geojson") as f:
        f.write(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": mapping(geo._point(ent[e]["_pt"].x, ent[e]["_pt"].y)),
             "properties": {"entity_key": e, "label": ent[e]["label"], "type": ent[e]["type"], "documents": len(c["documents"]),
                            "roles": dict(c["roles"])}} for e, c in carte.items()]}, ensure_ascii=False))
    # jugements des personnes (journal de l'espace) : statut verifie / exclu / a_verifier des geofacts juges
    from . import journal as JR
    jugements = JR.appliquer_a_l_export(tmp)
    man = {"contrat": R["contrat"], "version_geofacts": str(G.version.iloc[0]) if len(G) else None, "date": aujourd_hui,
           "documents": int(D.livrable_id.nunique()), "assertions": cpt["assertions"],
           "entites": sum(1 for e in ent.values() if e["type"] != "document"), "sources": cpt["sources"], "facts_v0": cpt["assertions"],
           "facettes_meme_lieu": cpt["facettes"], "features": cpt["features"], "features_avec_geometrie": cpt["features_avec_geometrie"], "carte_points": len(carte),
           "relations_enoncees": {k.split(":", 1)[1]: v for k, v in cpt.items() if k.startswith("relation_enoncee:")},
           "parcours": cpt["parcours"], **({"identites_contredites": cpt["identites_contredites"]} if cpt["identites_contredites"] else {}),
           "geometries": dict(geo.sources), "export": EX,
           "par_couche": {k.split(":", 1)[1]: v for k, v in cpt.items() if k.startswith("couche:")},
           "par_relation": {k.split(":", 1)[1]: v for k, v in cpt.items() if k.startswith("relation:")},
           "par_statut": {k.split(":", 1)[1]: v for k, v in cpt.items() if k.startswith("statut:")},
           "par_source_identite": dict(collections.Counter(e["props"].get("source_identite") for e in ent.values() if e["type"] != "document")),
           "exclus_de_l_export": "identite ambigue, statut exclu, couche exclue (affiliation, citation, sommaire, visa, signature, "
                                 "acteur, entete, credit, identite non etablie)",
           "fichiers_octets": {f.name: f.stat().st_size for f in sorted(tmp.iterdir())},
           "contrats": {**{n: c for n, c in S.FICHIERS.items() if (tmp / n).exists()}, "lieux.geojson.gz": "GeoJSON (id = cible.uri)"},
           "geofacts_0_2": cpt["geofacts_0_2"]}
    if jugements is not None: man["jugements"] = jugements
    man["scenes"] = ecrire_scenes(tmp, man["version_geofacts"])
    man["fichiers_octets"]["corpus_scenes.jsonl.gz"] = (tmp / "corpus_scenes.jsonl.gz").stat().st_size
    (tmp / "manifeste.json").write_text(json.dumps(man, ensure_ascii=False, indent=1))
    # remplacement : l'export precedent n'est retire qu'une fois le nouveau entierement ecrit
    if SORTIE.exists(): shutil.rmtree(SORTIE)
    tmp.rename(SORTIE)
    print(json.dumps(man, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    if sys.argv[1:] == ["scenes"]:
        # scenes seules, depuis l'export en place (sans le refaire) ; le manifeste est complete
        man = json.loads((SORTIE / "manifeste.json").read_text())
        man["scenes"] = ecrire_scenes(SORTIE, man["version_geofacts"])
        man["fichiers_octets"]["corpus_scenes.jsonl.gz"] = (SORTIE / "corpus_scenes.jsonl.gz").stat().st_size
        (SORTIE / "manifeste.json").write_text(json.dumps(man, ensure_ascii=False, indent=1))
        print(json.dumps(man["scenes"], ensure_ascii=False))
    else:
        main()

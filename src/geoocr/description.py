"""Ce qu'il y a en un lieu, au contrat fait/0.1 : decrire, geocoder, geocoder_inverse, plus_proches.

Reprise du describe de l'ancien Geomind. Trois sources de faits, sous le meme contrat :
- les referentiels compiles du registre, lus en local (methode « compile ») : communes et leurs contours (ADMIN EXPRESS),
  departements, regions, EPCI (contours), equipements de la BPE, arrets des reseaux de transport acquis ;
- les services interroges (methode « interroge ») : la Base Adresse Nationale (geocodage de la Geoplateforme) et les
  arrets publies sur transport.data.gouv.fr, par les declarations du registre ; urbanisme, risques, cadastre, altitude,
  voirie, bati, mutations et etablissements par description_services ; avec cache, un seul essai et un delai court ;
- (plus tard) les espaces de lecture du client.

Invariants repris de l'ancien Geomind :
- chaque fait est cite (referentiel, millesime, autorite, licence) ;
- un service qui ne repond pas donne un resultat partiel, jamais une erreur : la description dit ce qui manque
  (Description.manques) ;
- `budget` borne la taille de la reponse (en jetons estimes) en retirant la queue, les faits les plus prioritaires d'abord.

Cible : (lon, lat) ; [ouest, sud, est, nord] ; geometrie GeoJSON ; objet shapely en EPSG:4326 ; dictionnaire au format
Target de l'ancien Geomind (point, address, polygon, bbox, id) ; identifiant de commune (« insee:commune:13056 »,
« adminexpress-cog:commune:13056 ») ; toute autre chaine est une adresse, geocodee par la BAN.

Les index derives (bornes des contours, equipements et arrets en coordonnees geographiques) sont ecrits au premier besoin
dans <registre>/cache/description/<empreinte>/ : ils se reconstruisent, ils ne font jamais autorite.
"""
import functools
import hashlib
import json
import math
import re
import threading
import time
from pathlib import Path

from .chemins import PAQUET, REG

CONTRAT = "fait/0.1"
COUCHES = ("admin", "adresse", "cadastre", "urbanisme", "risques", "topo", "bati", "immobilier", "transport", "economie")
# ordre des faits dans une description : priorite des referentiels de l'ancien Geomind (pivot administratif d'abord)
PRIORITE = {p: i for i, p in enumerate((
    "commune", "departement", "region", "epci", "adresse_proche", "adresse", "parcelle", "troncon_route", "risque",
    "zone_urba", "document_urbanisme", "prescription_urba", "altitude", "batiment", "classe_dpe", "mutation_dvf", "arret_tc",
    "etablissement", "equipement"))}
PRIORITE["adresse"] = PRIORITE["adresse_proche"]
URI = {"commune": "adminexpress-cog:commune:{code}", "departement": "adminexpress-cog:departement:{code}",
       "region": "adminexpress-cog:region:{code}", "epci": "banatic:epci:{code}", "arret_tc": "transport-data-gouv:gtfs:{code}",
       "adresse": "ban:{code}", "adresse_proche": "ban:{code}", "parcelle": "cadastre:parcelle:{code}",
       "document_urbanisme": "gpu:document:{code}", "troncon_route": "ign-bdtopo:objet:{code}", "risque": "georisques:risque:{code}",
       "batiment": "bdnb:batiment_groupe:{code}", "classe_dpe": "bdnb:batiment_groupe:{code}", "mutation_dvf": "dvf:mutation:{code}",
       "etablissement": "sirene:etablissement:{code}", "equipement": None}
INTERROGEES = ("cadastre", "urbanisme", "risques", "topo", "bati", "immobilier")      # + etablissements dans economie
SOURCES = {
    "adminexpress-cog": {"referentiel": "adminexpress-cog", "autorite": "IGN", "licence": "Licence Ouverte 2.0",
                         "ensemble": "ign.bdtopo.departements", "index": "c.gazetteer"},
    "cog": {"referentiel": "cog", "autorite": "INSEE", "licence": "Licence Ouverte 2.0", "ensemble": "dinum.geoapi.departements",
            "index": "dinum.geoapi.departements"},
    "banatic": {"referentiel": "adminexpress-cog", "autorite": "IGN", "licence": "Licence Ouverte 2.0",
                "ensemble": "ign.bdtopo.departements", "index": "ign.bdtopo.departements"},
    "bpe": {"referentiel": "insee-bpe", "autorite": "INSEE", "licence": "Licence Ouverte 2.0", "ensemble": "insee.bpe_2025",
            "index": "insee.bpe_2025"},
    "gtfs": {"referentiel": "transport-data-gouv", "autorite": "PAN (transport.data.gouv.fr)", "licence": None,
             "ensemble": "transport.gtfs.service", "index": None},
    "ban": {"referentiel": "ban", "autorite": "IGN / DINUM", "licence": "Licence Ouverte 2.0", "ensemble": "ban.service",
            "index": None},
}
RAYON_POINT_M = {"economie": 100.0, "transport": 300.0}     # voisinage d'un point pour les couches d'objets ponctuels
SEUIL_SCORE_BAN = 0.4      # la BAN rend toujours quelque chose : sous ce score, aucune adresse n'est retenue
DELAI_SERVICE_S = 5
JETONS_PAR_CARACTERE = 0.25
# requetes de description sur le service BAN deja declare (ban.service) : meme adresse, meme cache, autres routes
REQUETES_BAN = {
    "geocoder": {"but": "adresse a partir d'une chaine libre", "chemin": "/search",
                 "parametres": {"q": "{adresse}", "index": "address", "limit": "{limite}", "autocomplete": "0"},
                 "resultat": "liste",
                 "lit": {"liste": "features", "champs": {
                     "libelle": "properties.label", "id": "properties.id", "insee": "properties.citycode",
                     "code_postal": "properties.postcode", "score": "properties.score", "type": "properties.type",
                     "lon": "geometry.coordinates.0", "lat": "geometry.coordinates.1"}}},
    "geocoder_inverse": {"but": "adresse la plus proche d'un point", "chemin": "/reverse",
                         "parametres": {"lon": "{lon}", "lat": "{lat}", "index": "address", "limit": "1"},
                         "resultat": "liste",
                         "lit": {"liste": "features", "champs": {
                             "libelle": "properties.label", "id": "properties.id", "insee": "properties.citycode",
                             "code_postal": "properties.postcode", "score": "properties.score", "type": "properties.type",
                             "distance_m": "properties.distance", "lon": "geometry.coordinates.0",
                             "lat": "geometry.coordinates.1"}}},
}
_verrou = threading.Lock()


# ------------------------------------------------------------------ cible
class Cible:
    """Cible resolue : geometrie EPSG:4326 (point ou surface) et sa description au contrat (cible de fait/0.1)."""

    def __init__(self, geometrie, uri, referentiel, code, type_):
        self.geometrie, self.uri, self.referentiel, self.code, self.type = geometrie, uri, referentiel, code, type_

    @property
    def est_point(self):
        return self.geometrie.geom_type == "Point"

    def au_contrat(self):
        c = self.geometrie.centroid if not self.est_point else self.geometrie
        out = {"uri": self.uri, "referentiel": self.referentiel, "code": self.code, "type": self.type,
               "centroide": [round(c.x, 6), round(c.y, 6)]}
        if not self.est_point: out["emprise"] = [round(v, 6) for v in self.geometrie.bounds]
        return out


def _nombre_xy(x, y):
    lon, lat = float(x), float(y)
    if not (-180 <= lon <= 180 and -90 <= lat <= 90): raise ValueError(f"point hors des bornes : {lon}, {lat}")
    return lon, lat


def resoudre_cible(cible, reseau=True):
    """Une cible sous l'une de ses formes -> Cible. Une adresse est geocodee par la BAN (reseau=True) ; une adresse qu'elle
    ne trouve pas leve ValueError, comme une cible qui n'a pas de forme connue."""
    from shapely.geometry import Point, box, shape
    from shapely.geometry.base import BaseGeometry
    if isinstance(cible, Cible): return cible
    if isinstance(cible, BaseGeometry):
        g = cible
    elif isinstance(cible, (tuple, list)) and len(cible) == 2 and all(isinstance(v, (int, float)) for v in cible):
        g = Point(*_nombre_xy(*cible))
    elif isinstance(cible, (tuple, list)) and len(cible) == 4 and all(isinstance(v, (int, float)) for v in cible):
        o, s, e, n = (float(v) for v in cible)
        if not (o < e and s < n): raise ValueError("emprise : ouest < est et sud < nord attendus")
        g = box(o, s, e, n)
    elif isinstance(cible, dict):
        t = str(cible.get("type", ""))
        if t == "point": g = Point(*_nombre_xy(cible["lon"], cible["lat"]))
        elif t == "bbox":
            return resoudre_cible([cible["min_lon"], cible["min_lat"], cible["max_lon"], cible["max_lat"]], reseau)
        elif t == "polygon": g = shape({"type": "Polygon", "coordinates": cible["coordinates"]})
        elif t == "address": return resoudre_cible(str(cible["address"]), reseau)
        elif t == "id": return resoudre_cible(f'{cible["referential"]}:{cible["id"]}', reseau)
        elif t in ("Point", "Polygon", "MultiPolygon", "LineString", "MultiLineString", "MultiPoint"): g = shape(cible)
        else: raise ValueError(f"cible de type inconnu : {t!r}")
    elif isinstance(cible, str):
        m = re.fullmatch(r"(?:insee:commune|adminexpress-cog:commune|insee|adminexpress-cog):(\d[0-9AB]\d{3})", cible.strip())
        if m:
            code = m.group(1)
            contour = _contours_communes().contour(code)
            if contour is None: raise ValueError(f"commune inconnue : {code}")
            return Cible(contour.representative_point(), URI["commune"].format(code=code), "insee:commune", code, "commune")
        trouves = geocoder(cible, reseau=reseau)
        if not trouves: raise ValueError(f"adresse introuvable : {cible!r}")
        v = trouves[0]["geometrie"]["coordinates"]
        return Cible(Point(*v), f"adresse:{cible.strip()}", "ban", trouves[0]["valeur"]["code"] or cible.strip(), "adresse")
    else:
        raise ValueError(f"cible non reconnue : {type(cible).__name__}")
    if g.is_empty: raise ValueError("cible vide")
    if g.geom_type == "Point":
        code = f"{g.x:.6f},{g.y:.6f}"
        return Cible(g, f"point:{code}", "wgs84", code, "point")
    o, s, e, n = g.bounds
    code = f"{o:.6f},{s:.6f},{e:.6f},{n:.6f}"
    return Cible(g, f"emprise:{code}", "wgs84", code, "emprise" if g.equals(box(o, s, e, n)) else "surface")


# ------------------------------------------------------------------ outils
def haversine_km(lon1, lat1, lon2, lat2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    d = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(d))


@functools.cache
def _vers_l93():
    from pyproj import Transformer
    return Transformer.from_crs(4326, 2154, always_xy=True)


def _l93(g):
    import numpy as np
    import shapely
    t = _vers_l93()
    return shapely.transform(g, lambda c: np.column_stack(t.transform(c[:, 0], c[:, 1])))


def _manifeste(ensemble):
    f = REG / "index" / f"{ensemble}.manifeste.json"
    return json.loads(f.read_text()) if f.exists() else {}


@functools.cache
def _declaration(ensemble):
    f = PAQUET / "declarations" / "ensembles" / f"{ensemble}.json"
    return json.loads(f.read_text()) if f.exists() else {}


@functools.cache
def millesime(ensemble):
    """Millesime d'un referentiel : celui que declare sa source (detection), sinon le mois de sa compilation."""
    det = ((_declaration(ensemble).get("source") or {}).get("detection") or {}).get("valeur")
    if det: return str(det).split(":", 1)[-1]
    m = _manifeste(ensemble).get("compile_le")
    return m[:7] if m else "inconnu"


def _source(nom, adresse=None):
    s = SOURCES[nom]
    return {"referentiel": s["referentiel"], "millesime": millesime(s["ensemble"]), "autorite": s["autorite"],
            "licence": s["licence"], "adresse": adresse}


def _version_donnees(noms):
    out = {}
    for n in noms:
        i = SOURCES[n]["index"]
        if i: out[i] = _manifeste(i).get("empreinte")
    return out


def _fait(cible, predicat, libelle, code, source, confiance, statut, couche, methode, complements=None, geometrie=None,
          donnees=None):
    from . import __version__
    uri = URI[predicat].format(code=code) if URI.get(predicat) and code not in (None, "") else None
    f = {"contrat": CONTRAT, "cible": cible.au_contrat() if isinstance(cible, Cible) else dict(cible), "predicat": predicat,
         "valeur": {"libelle": libelle, "code": None if code in (None, "") else str(code), "uri": uri,
                    "complements": {k: v for k, v in (complements or {}).items() if v is not None}},
         "source": source, "validite": {"debut": None, "fin": None}, "confiance": round(float(confiance), 4),
         "statut": statut, "couche": couche, "methode": methode,
         "provenance": {"moteur": f"geoocr {__version__}", "version": None, "donnees": donnees or {}}}
    if geometrie is not None: f["geometrie"] = geometrie
    return f


def _statut(confiance):
    return "presomption_haute" if confiance >= 0.85 else "presomption" if confiance >= 0.6 else "presomption_basse"


def _index_derive(nom, empreinte, construire):
    """Fichier derive <registre>/cache/description/<nom>-<empreinte>.parquet, ecrit une fois (fichier temporaire puis
    renommage : deux processus qui le construisent ensemble ne laissent jamais un fichier partiel)."""
    d = REG / "cache" / "description"
    f = d / f"{nom}-{empreinte}.parquet"
    if f.exists(): return f
    with _verrou:
        if f.exists(): return f
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".{f.name}.{time.time_ns()}"
        construire(tmp)
        tmp.replace(f)
    return f


# ------------------------------------------------------------------ communes, departements, regions, EPCI (compiles)
class ContoursCommunes:
    """Contours des communes (ADMIN EXPRESS, Lambert 93) : bornes en memoire, contours lus par groupes de 64 au besoin."""
    TAILLE_GROUPE = 64

    def __init__(self):
        import pyarrow.parquet as pq
        source = REG / "index" / "c.gazetteer.communes.parquet"
        if not source.exists(): raise FileNotFoundError(f"contours des communes absents du registre : {source}")
        emp = _manifeste("c.gazetteer").get("empreinte") or hashlib.sha256(str(source.stat().st_mtime_ns).encode()).hexdigest()[:16]
        self.fichier = _index_derive("communes", emp, lambda tmp: self._construire(source, tmp))
        self.pq = pq.ParquetFile(self.fichier)
        t = self.pq.read(columns=["code", "nom", "population", "xmin", "ymin", "xmax", "ymax"])
        self.codes = t.column("code").to_pylist()
        self.noms = t.column("nom").to_pylist()
        self.population = t.column("population").to_pylist()
        import numpy as np
        self.b = np.column_stack([t.column(c).to_numpy() for c in ("xmin", "ymin", "xmax", "ymax")])
        self.rang = {c: i for i, c in enumerate(self.codes)}

    @classmethod
    def _construire(cls, source, tmp):
        import numpy as np
        import pyarrow as pa
        import pyarrow.parquet as pq
        import shapely
        t = pq.read_table(source, columns=["code_insee", "nom_officiel", "population", "geometry"])
        g = shapely.from_wkb(t.column("geometry").to_numpy(zero_copy_only=False))
        b = shapely.bounds(g)
        cx, cy = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2
        ordre = np.lexsort((cx, np.floor(cy / 50000)))          # bandes de 50 km, d'ouest en est
        pop = t.column("population").to_pandas().astype("float64").to_numpy()
        tab = pa.table({"code": pa.array(t.column("code_insee").to_pandas().astype(str).to_numpy()[ordre]),
                        "nom": pa.array(t.column("nom_officiel").to_pandas().astype(str).to_numpy()[ordre]),
                        "population": pa.array(pop[ordre]),
                        "xmin": b[ordre, 0], "ymin": b[ordre, 1], "xmax": b[ordre, 2], "ymax": b[ordre, 3],
                        "wkb": pa.array(shapely.to_wkb(g[ordre]), type=pa.binary())})
        pq.write_table(tab, tmp, row_group_size=cls.TAILLE_GROUPE, compression="zstd")

    def candidats(self, geom_l93):
        x0, y0, x1, y1 = geom_l93.bounds
        b = self.b
        return [int(i) for i in ((b[:, 0] <= x1) & (b[:, 2] >= x0) & (b[:, 1] <= y1) & (b[:, 3] >= y0)).nonzero()[0]]

    def _geometries(self, rangs):
        import shapely
        groupes = sorted({r // self.TAILLE_GROUPE for r in rangs})
        if not groupes: return {}
        t = self.pq.read_row_groups(groupes, columns=["wkb"])
        wkb = t.column("wkb").to_pylist()
        base = {g: k * self.TAILLE_GROUPE for k, g in enumerate(groupes)}
        return {r: shapely.from_wkb(wkb[base[r // self.TAILLE_GROUPE] + r % self.TAILLE_GROUPE]) for r in rangs}

    def contenant(self, geom_l93, predicat="intersects"):
        """Communes qui intersectent (ou contiennent) la geometrie : [(rang, contour L93)]."""
        geoms = self._geometries(self.candidats(geom_l93))
        test = (lambda c: c.covers(geom_l93)) if predicat == "covers" else (lambda c: c.intersects(geom_l93))
        return [(r, c) for r, c in sorted(geoms.items()) if test(c)]

    def contour(self, code, wgs84=True):
        r = self.rang.get(str(code))
        if r is None: return None
        c = self._geometries([r])[r]
        if not wgs84: return c
        import numpy as np
        import shapely
        t = _vers_wgs84()
        return shapely.transform(c, lambda a: np.column_stack(t.transform(a[:, 0], a[:, 1])))


@functools.cache
def _vers_wgs84():
    from pyproj import Transformer
    return Transformer.from_crs(2154, 4326, always_xy=True)


@functools.cache
def _contours_communes():
    return ContoursCommunes()


@functools.cache
def _territoires():
    """commune -> departements ; departement -> (nom, region) ; region -> nom."""
    import pandas as pd
    T = pd.read_parquet(REG / "index" / "c.territoires_fr.parquet", columns=["niveau", "code", "deps"])
    T = T[T.niveau == "commune"]
    deps = {str(c): [d for d in str(v).split("|") if d] for c, v in zip(T.code, T.deps)}
    D = pd.read_parquet(REG / "index" / "dinum.geoapi.departements.parquet", columns=["code", "nom", "codeRegion"])
    R = pd.read_parquet(REG / "index" / "dinum.geoapi.regions.parquet", columns=["code", "nom"])
    return deps, {str(c): (n, str(r)) for c, n, r in zip(D.code, D.nom, D.codeRegion)}, dict(zip(R.code.astype(str), R.nom))


@functools.cache
def _epci(dep):
    """Contours des EPCI d'un departement (Lambert 93), ou None si le departement n'a pas ete acquis."""
    import geopandas as gpd
    f = REG / "cache" / "departements" / str(dep) / "epci.parquet"
    if not f.exists(): return None
    G = gpd.read_parquet(f)
    return G.to_crs(2154) if G.crs is not None and G.crs.to_epsg() != 2154 else G


def _couche_admin(cible, geom_l93, manques):
    try:
        CC = _contours_communes()
    except FileNotFoundError as e:
        manques.append({"couche": "admin", "raison": str(e)}); return []
    deps_de, deps, regs = _territoires()
    ci = cible.au_contrat()
    communes = CC.contenant(geom_l93, "covers" if cible.est_point else "intersects")
    src_c, src_t = _source("adminexpress-cog"), _source("cog")
    don = _version_donnees(["adminexpress-cog", "cog"])
    faits, vus_dep, vus_reg, vus_epci = [], [], [], set()
    for r, contour in communes:
        code = CC.codes[r]
        part = None if cible.est_point else round(contour.intersection(geom_l93).area / max(geom_l93.area, 1e-9), 4)
        pop = CC.population[r]
        faits.append(_fait(ci, "commune", CC.noms[r], code, src_c, 1.0, "verifie", "admin", "compile",
                           {"population": int(pop) if pop is not None and pop == pop else None, "part_de_la_cible": part},
                           donnees=don))
        for d in deps_de.get(code, []):
            if d not in vus_dep: vus_dep.append(d)
    for d in vus_dep:
        nom, reg = deps.get(d, (None, None))
        if nom: faits.append(_fait(ci, "departement", nom, d, src_t, 1.0, "verifie", "admin", "compile", donnees=don))
        if reg and reg not in vus_reg: vus_reg.append(reg)
    for g in vus_reg:
        if g in regs: faits.append(_fait(ci, "region", regs[g], g, src_t, 1.0, "verifie", "admin", "compile", donnees=don))
    for d in vus_dep:
        E = _epci(d)
        if E is None:
            manques.append({"couche": "admin", "raison": f"contours des EPCI du departement {d} absents du registre"}); continue
        for s, n, geom in zip(E.code_siren.astype(str), E.nom_officiel, E.geometry):
            if s in vus_epci: continue
            if (geom.covers(geom_l93) if cible.est_point else geom.intersects(geom_l93)):
                vus_epci.add(s)
                faits.append(_fait(ci, "epci", n, s, _source("banatic"), 1.0, "verifie", "admin", "compile", donnees=don))
    return faits


# ------------------------------------------------------------------ equipements de la BPE (compiles)
class Ponctuels:
    """Objets ponctuels d'un index derive trie par latitude : coordonnees en memoire, attributs lus par groupes de lignes."""

    def __init__(self, fichier):
        import pyarrow.parquet as pq
        self.pq = pq.ParquetFile(fichier)
        t = self.pq.read(columns=["lon", "lat"])
        self.lon, self.lat = t.column("lon").to_numpy(), t.column("lat").to_numpy()
        tailles = [self.pq.metadata.row_group(i).num_rows for i in range(self.pq.num_row_groups)]
        import numpy as np
        self.debuts = np.concatenate([[0], np.cumsum(tailles)]).astype(int)

    def dans(self, o, s, e, n):
        """Lignes de l'emprise : [dict] (attributs compris), dans l'ordre du fichier."""
        import numpy as np
        rangs = ((self.lon >= o) & (self.lon <= e) & (self.lat >= s) & (self.lat <= n)).nonzero()[0]
        if not len(rangs): return []
        groupes = sorted({int(g) for g in np.searchsorted(self.debuts, rangs, side="right") - 1})
        t = self.pq.read_row_groups(groupes).to_pylist()
        base, k = {}, 0
        for g in groupes:
            base[g] = k; k += int(self.debuts[g + 1] - self.debuts[g])
        return [t[base[g] + int(r - self.debuts[g])] for r, g in
                zip(rangs, np.searchsorted(self.debuts, rangs, side="right") - 1)]


@functools.cache
def _bpe():
    import pandas as pd
    source = REG / "index" / "insee.bpe_2025.parquet"
    if not source.exists(): raise FileNotFoundError(f"BPE absente du registre : {source}")

    def construire(tmp):
        import numpy as np
        from pyproj import Transformer
        X = pd.read_parquet(source, columns=["NOMRS", "DEPCOM", "TYPEQU", "SIRET", "LAMBERT_X", "LAMBERT_Y", "QUALITE_XY", "EPSG"])
        X["x"], X["y"] = pd.to_numeric(X.LAMBERT_X, errors="coerce"), pd.to_numeric(X.LAMBERT_Y, errors="coerce")
        X = X.dropna(subset=["x", "y"]).copy()
        X["lon"], X["lat"] = np.nan, np.nan
        for epsg, g in X.groupby(X.EPSG.fillna("2154").astype(str)):
            t = Transformer.from_crs(int(epsg), 4326, always_xy=True)
            lon, lat = t.transform(g.x.to_numpy(), g.y.to_numpy())
            X.loc[g.index, "lon"], X.loc[g.index, "lat"] = lon, lat
        L = pd.read_parquet(REG / "index" / "insee.bpe_typequ.parquet") if (REG / "index" / "insee.bpe_typequ.parquet").exists() \
            else pd.DataFrame(columns=["TYPEQU", "LIB"])
        X["libelle"] = X.TYPEQU.map(dict(zip(L.TYPEQU, L.LIB)))
        X = X.sort_values(["lat", "lon"])[["lon", "lat", "TYPEQU", "libelle", "NOMRS", "SIRET", "DEPCOM", "QUALITE_XY"]]
        X.to_parquet(tmp, index=False, row_group_size=4096)
    return Ponctuels(_index_derive("bpe2", _manifeste("insee.bpe_2025").get("empreinte") or "x", construire))


def _emprise_recherche(cible, rayon_m):
    """Emprise geographique de recherche (ouest, sud, est, nord) : celle de la cible, ou un carre de rayon_m autour du point."""
    if cible.est_point:
        p = cible.geometrie
        dlat = rayon_m / 111320.0
        dlon = rayon_m / (111320.0 * max(math.cos(math.radians(p.y)), 1e-6))
        return p.x - dlon, p.y - dlat, p.x + dlon, p.y + dlat
    return cible.geometrie.bounds


def _dans_cible(cible, lon, lat, rayon_m):
    """Distance (m) au point cible si elle est dans le rayon, 0 si le point est dans la surface cible, None sinon."""
    if cible.est_point:
        d = haversine_km(cible.geometrie.x, cible.geometrie.y, lon, lat) * 1000
        return d if d <= rayon_m else None
    from shapely.geometry import Point
    return 0.0 if cible.geometrie.covers(Point(lon, lat)) else None


def _couche_economie(cible, manques):
    try:
        P = _bpe()
    except FileNotFoundError as e:
        manques.append({"couche": "economie", "raison": str(e)}); return []
    rayon = RAYON_POINT_M["economie"]
    o, s, e, n = _emprise_recherche(cible, rayon)
    src, don = _source("bpe"), _version_donnees(["bpe"])
    qualite = {"B": 0.9, "A": 0.8, "M": 0.5}
    ci, out = cible.au_contrat(), []
    for r in P.dans(o, s, e, n):
        d = _dans_cible(cible, r["lon"], r["lat"], rayon)
        if d is None: continue
        c = qualite.get(str(r["QUALITE_XY"]), 0.7)
        out.append((d, _fait(ci, "equipement", str(r["libelle"] or r["TYPEQU"]).capitalize(), r["TYPEQU"], src, c, _statut(c),
                             "economie", "compile",
                             {"nom": r["NOMRS"] or None, "siret": r["SIRET"] or None, "commune": r["DEPCOM"],
                              "qualite_xy": r["QUALITE_XY"], "distance_m": round(d, 1) if cible.est_point else None},
                             {"type": "Point", "coordinates": [round(r["lon"], 6), round(r["lat"], 6)]}, don)))
    return [f for _, f in sorted(out, key=lambda x: (x[0], x[1]["valeur"]["code"] or ""))]


# ------------------------------------------------------------------ arrets de transport (compiles, puis interroges)
@functools.cache
def _arrets(signature):
    import pandas as pd
    d = REG / "cache" / "transport" / "reseaux"

    def construire(tmp):
        lignes = []
        for f in sorted(d.glob("*.json")):
            try: R = json.loads(f.read_text())
            except ValueError: continue
            for i, a in (R.get("arrets") or {}).items():
                if a.get("lon") is None or a.get("lat") is None: continue
                lignes.append({"id": str(i), "nom": a.get("nom"), "lon": float(a["lon"]), "lat": float(a["lat"]),
                               "reseau": R.get("titre_jeu"), "ressource": str(R.get("ressource")), "licence": R.get("licence"),
                               "source": R.get("source")})
        X = pd.DataFrame(lignes, columns=["id", "nom", "lon", "lat", "reseau", "ressource", "licence", "source"])
        X.sort_values(["lat", "lon"]).to_parquet(tmp, index=False, row_group_size=4096)
    return Ponctuels(_index_derive("arrets2", signature, construire))


def _signature_reseaux():
    d = REG / "cache" / "transport" / "reseaux"
    if not d.exists(): return None
    h = hashlib.sha256()
    for f in sorted(d.glob("*.json")):
        st = f.stat(); h.update(f"{f.name}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()[:16]


def _couche_transport(cible, reseau, manques):
    rayon = RAYON_POINT_M["transport"]
    o, s, e, n = _emprise_recherche(cible, rayon)
    src, ci = _source("gtfs"), cible.au_contrat()
    vus, out = set(), []

    def ajouter(i, nom, lon, lat, complements, methode, licence, adresse):
        d = _dans_cible(cible, lon, lat, rayon)
        if d is None or i in vus: return
        vus.add(i)
        out.append((d, _fait(ci, "arret_tc", nom, i, {**src, "licence": licence, "adresse": adresse}, 0.9, "presomption_haute",
                             "transport", methode, {**complements, "distance_m": round(d, 1) if cible.est_point else None},
                             {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]})))
    sig = _signature_reseaux()
    if sig:
        for r in _arrets(sig).dans(o, s, e, n):
            ajouter(r["id"], r["nom"], r["lon"], r["lat"], {"reseau": r["reseau"], "ressource": r["ressource"]}, "compile",
                    r["licence"], r["source"])
    if reseau:
        from . import interroger
        rep = interroger.executer(_declaration("transport.gtfs.service"), "arrets_emprise", essais=1, delai=DELAI_SERVICE_S,
                                  lon_min=round(o, 6), lat_min=round(s, 6), lon_max=round(e, 6), lat_max=round(n, 6))
        if rep.get("erreur"):
            manques.append({"couche": "transport", "raison": f"transport.data.gouv.fr : {rep['erreur']}"})
        for l in rep.get("lignes", []):
            if l.get("lon") is None or l.get("lat") is None: continue
            ajouter(str(l.get("id")), l.get("nom"), float(l["lon"]), float(l["lat"]), {"reseau": l.get("reseau")}, "interroge",
                    None, rep.get("url"))
    elif not sig:
        manques.append({"couche": "transport", "raison": "aucun reseau acquis dans le registre et reseau=False"})
    return [f for _, f in sorted(out, key=lambda x: (x[0], x[1]["valeur"]["code"] or ""))]


# ------------------------------------------------------------------ adresses (BAN, interrogee)
def _decl_ban():
    d = dict(_declaration("ban.service"))
    d["interrogation"] = {**d.get("interrogation", {}), "requetes": REQUETES_BAN}
    return d


def _fait_adresse(cible, predicat, l, rep_url):
    score = float(l.get("score") or 0)
    comp = {"commune": l.get("insee"), "code_postal": l.get("code_postal"), "score": score, "type": l.get("type"),
            "distance_m": l.get("distance_m")}
    return _fait(cible, predicat, l.get("libelle"), l.get("id"), _source("ban", rep_url), score, _statut(score), "adresse",
                 "interroge", comp, {"type": "Point", "coordinates": [round(float(l["lon"]), 6), round(float(l["lat"]), 6)]})


def geocoder(adresse, limite=1, reseau=True, manques=None):
    """Adresse libre -> faits « adresse » (BAN). Rien sous le seuil de score ; liste vide si le service ne repond pas."""
    from . import interroger
    if not str(adresse or "").strip(): raise ValueError("adresse vide")
    rep = interroger.executer(_decl_ban(), "geocoder", cache_seul=not reseau, essais=1, delai=DELAI_SERVICE_S,
                              adresse=str(adresse).strip(), limite=int(limite))
    if rep.get("erreur") and manques is not None: manques.append({"couche": "adresse", "raison": f"BAN : {rep['erreur']}"})
    texte = str(adresse).strip()
    ci = {"uri": f"adresse:{texte}", "referentiel": "texte", "code": texte, "type": "adresse"}
    return [_fait_adresse(ci, "adresse", l, rep.get("url")) for l in rep.get("lignes", [])
            if l.get("lon") is not None and float(l.get("score") or 0) >= SEUIL_SCORE_BAN]


def geocoder_inverse(lon, lat, reseau=True, manques=None):
    """Point -> fait « adresse_proche » (BAN), ou liste vide (en mer, service muet, reseau=False sans cache)."""
    from . import interroger
    cible = resoudre_cible((lon, lat))
    rep = interroger.executer(_decl_ban(), "geocoder_inverse", cache_seul=not reseau, essais=1, delai=DELAI_SERVICE_S,
                              lon=round(cible.geometrie.x, 6), lat=round(cible.geometrie.y, 6))
    if rep.get("erreur") and manques is not None: manques.append({"couche": "adresse", "raison": f"BAN : {rep['erreur']}"})
    return [_fait_adresse(cible, "adresse_proche", l, rep.get("url")) for l in rep.get("lignes", [])
            if l.get("lon") is not None and float(l.get("score") or 0) >= SEUIL_SCORE_BAN]


# ------------------------------------------------------------------ decrire, plus_proches
class Description(list):
    """Liste de faits (fait/0.1) ; manques : couches ou services qui n'ont pas repondu ; tronque : faits retires par le budget."""
    manques = ()
    tronque = 0


def estimer_jetons(fait):
    return math.ceil(len(json.dumps(fait, ensure_ascii=False, separators=(",", ":"))) * JETONS_PAR_CARACTERE)


def borner(faits, budget):
    """Garde la tete de la liste tant que la taille estimee reste dans le budget (en jetons)."""
    if budget is None: return list(faits), 0
    out, total = [], 0
    for f in faits:
        total += estimer_jetons(f)
        if total > budget: break
        out.append(f)
    return out, len(faits) - len(out)


class Contexte:
    def __init__(self, reseau, geometrie):
        self.reseau, self.geometrie, self.manques = reseau, geometrie, []


def decrire(cible, couches=None, espaces=(), budget=None, reseau=True, geometrie=False):
    """Ce qu'il y a en un lieu : faits au contrat fait/0.1, du plus prioritaire (commune) au moins prioritaire.

    couches : parmi admin, adresse, cadastre, urbanisme, risques, topo, bati, immobilier, transport, economie (toutes par
    defaut) ; reseau=False : referentiels compiles et reponses deja en cache seulement ; budget : taille maximale estimee de
    la reponse, en jetons ; geometrie=True : contours et traces des objets interroges (zones, parcelles, troncons), sinon
    seulement les points. Un service qui ne repond pas laisse sa couche partielle : Description.manques le dit. Les couches
    interrogees le sont en parallele. espaces : couche « corpus » des espaces de lecture, a venir."""
    if espaces: raise NotImplementedError("decrire : la couche corpus (espaces=) n'est pas encore prise en charge")
    inconnues = set(couches or ()) - set(COUCHES)
    if inconnues: raise ValueError(f"couches inconnues : {sorted(inconnues)} (connues : {', '.join(COUCHES)})")
    choisies = [c for c in COUCHES if couches is None or c in couches]
    c = resoudre_cible(cible, reseau=reseau)
    from . import description_services as DS
    ctx = Contexte(reseau, geometrie)
    manques, faits = ctx.manques, []
    interrogees = [k for k in INTERROGEES if k in choisies]
    for k in [k for k in interrogees if k in DS.POINT_SEUL and not c.est_point]:
        manques.append({"couche": k, "raison": "cette couche ne decrit qu'un point"}); interrogees.remove(k)
    lecteurs = [DS.LECTEURS[k] for k in interrogees] + ([DS.economie] if "economie" in choisies and c.est_point else [])
    from concurrent.futures import ThreadPoolExecutor
    ex = ThreadPoolExecutor(min(8, len(lecteurs))) if lecteurs else None
    futurs = [ex.submit(f, c, ctx) for f in lecteurs] if ex else []
    if "admin" in choisies: faits += _couche_admin(c, _l93(c.geometrie), manques)
    if "adresse" in choisies:
        if c.est_point: faits += geocoder_inverse(c.geometrie.x, c.geometrie.y, reseau=reseau, manques=manques)
    if "transport" in choisies: faits += _couche_transport(c, reseau, manques)
    if "economie" in choisies: faits += _couche_economie(c, manques)
    for fu in futurs: faits += fu.result()
    if ex: ex.shutdown()
    faits.sort(key=lambda f: PRIORITE.get(f["predicat"], 99))      # tri stable : l'ordre de chaque couche est garde
    garde, retires = borner(faits, budget)
    d = Description(garde)
    d.manques, d.tronque = manques, retires
    return d


def _position(fait):
    g = fait.get("geometrie")
    if g and g.get("type") == "Point": return g["coordinates"]
    return None


def plus_proches(cible, predicat=None, k=5, rayon_km=5.0, couches=None, reseau=True):
    """Les k faits les plus proches d'un point, dans rayon_km : [(fait, distance_km)], du plus proche au plus loin.
    Les communes, departements et EPCI sont a distance du centroide de leur contour, comme dans l'ancien Geomind."""
    c = resoudre_cible(cible, reseau=reseau)
    if not c.est_point: raise ValueError("plus_proches : un point (ou une adresse) est attendu")
    if k < 1 or rayon_km <= 0: raise ValueError("plus_proches : k >= 1 et rayon_km > 0 attendus")
    x, y = c.geometrie.x, c.geometrie.y
    dlat = rayon_km / 111.32
    dlon = rayon_km / (111.32 * max(math.cos(math.radians(y)), 1e-6))
    zone = resoudre_cible([x - dlon, y - dlat, x + dlon, y + dlat])
    if couches is None and predicat is not None:
        couches = [{"commune": "admin", "departement": "admin", "region": "admin", "epci": "admin", "arret_tc": "transport",
                    "equipement": "economie", "parcelle": "cadastre", "troncon_route": "topo", "zone_urba": "urbanisme",
                    "prescription_urba": "urbanisme"}.get(predicat, "admin")]
    d = decrire(zone, couches=[k_ for k_ in (couches or COUCHES) if k_ != "adresse"], reseau=reseau)
    classes = []
    for f in d:
        if predicat is not None and f["predicat"] != predicat: continue
        p = _position(f)
        if p is None and f["predicat"] == "commune":
            ct = _contours_communes().contour(f["valeur"]["code"])
            p = [ct.centroid.x, ct.centroid.y] if ct is not None else None
        if p is None: continue
        dist = haversine_km(x, y, p[0], p[1])
        if dist <= rayon_km:
            f["cible"] = c.au_contrat()
            classes.append((f, round(dist, 4)))
    classes.sort(key=lambda t: (t[1], t[0]["valeur"]["code"] or ""))
    return classes[:k]

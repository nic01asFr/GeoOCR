"""Sources du gazetteer, departement par departement, acquises a la demande et gardees en index.

Pour un departement : communes et EPCI (BD TOPO, WFS, filtre attributaire), toponymie (BD TOPO, WFS, tuiles BBOX
EPSG:4326 de 1 degre au plus, decoupee sur l'union des communes), BAN (fichier departemental, reduit a l'index des voies,
lieux-dits et anciennes communes : l'adressier brut n'est pas garde).
Regles WFS (client Atlas) : BBOX en EPSG:4326 jamais en CQL, SORTBY des que l'on pagine, reprise sur 429/5xx.

Usage : python sources_departements.py 13 84 ...   |   python sources_departements.py tous [nproc]
Cache : cache/departements/<dep>/{communes,epci,toponymie,ban}.parquet + acquis.json (date, comptes) ;
toponymie_mer.parquet (python sources_departements.py mer <deps|tous>) : toponymes hors de toute commune.
"""
import datetime, gzip, io, json, math, os, sys, tempfile, time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
from shapely import STRtree
from shapely.geometry import shape, Point

from .chemins import REG, PAQUET
CACHE = REG / "cache" / "departements"
WFS = "https://data.geopf.fr/wfs/ows"
BAN = "https://adresse.data.gouv.fr/data/ban/adresses/latest/csv/adresses-{dep}.csv.gz"
UA = {"User-Agent": "geoocr/0.1"}
PAGE = 5000
FICHIERS = ("communes", "epci", "toponymie", "ban")


def _get(url, params=None, essais=6, flux=False):
    for i in range(essais):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=300, stream=flux)
        except requests.RequestException:
            time.sleep(2 ** i); continue
        if r.status_code == 200:
            return r
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(float(r.headers.get("retry-after", 2 ** i))); continue
        raise RuntimeError(f"HTTP {r.status_code} {url} {r.text[:200]}")
    raise RuntimeError(f"echec apres reprises {url}")


def wfs(typename, bbox=None, cql=None):
    base = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": typename,
            "OUTPUTFORMAT": "application/json", "SRSNAME": "EPSG:4326", "COUNT": PAGE}
    if bbox: base["BBOX"] = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]},EPSG:4326"
    if cql: base["CQL_FILTER"] = cql
    vus, feats, start = set(), [], 0
    while True:
        p = dict(base, STARTINDEX=start)
        p["SORTBY"] = "cleabs" if typename != "BDTOPO_V3:toponymie" else "cleabs_de_l_objet"
        page = _get(WFS, p).json().get("features", [])
        for f in page:
            pr = f["properties"]
            k = (pr.get("cleabs") or pr.get("cleabs_de_l_objet") or f.get("id"), pr.get("graphie_du_toponyme"))
            if k in vus: continue
            vus.add(k); feats.append(f)
        if len(page) < PAGE:
            return feats
        start += PAGE


def _gdf(feats, colonnes):
    if not feats:
        return gpd.GeoDataFrame({c: [] for c in colonnes}, geometry=[], crs=4326)
    g = gpd.GeoDataFrame([f["properties"] for f in feats], geometry=[shape(f["geometry"]) if f.get("geometry") else None for f in feats],
                         crs=4326)
    for c in colonnes:
        if c not in g: g[c] = None
    return g[colonnes + ["geometry"]]


def tuiles(bounds, pas=1.0):
    x0, y0, x1, y1 = bounds
    nx, ny = max(1, math.ceil((x1 - x0) / pas)), max(1, math.ceil((y1 - y0) / pas))
    dx, dy = (x1 - x0) / nx, (y1 - y0) / ny
    return [(x0 + i * dx, y0 + j * dy, x0 + (i + 1) * dx, y0 + (j + 1) * dy) for i in range(nx) for j in range(ny)]


def acquerir(dep, force=False):
    d = CACHE / dep
    if not force and (d / "acquis.json").exists():
        return json.load(open(d / "acquis.json"))
    d.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    com = _gdf(wfs("BDTOPO_V3:commune", cql=f"code_insee_du_departement='{dep}'"),
               ["code_insee", "nom_officiel", "population", "codes_siren_des_epci"])
    com = com.drop_duplicates("code_insee")
    if com.empty:
        raise RuntimeError(f"aucune commune pour {dep}")
    sirens = sorted({s for v in com.codes_siren_des_epci.dropna() for s in str(v).split("/") if s})
    ep = []
    for i in range(0, len(sirens), 40):
        lot = ",".join(f"'{s}'" for s in sirens[i:i + 40])
        ep += wfs("BDTOPO_V3:epci", cql=f"code_siren IN ({lot})")
    epci = _gdf(ep, ["code_siren", "nom_officiel"]).drop_duplicates("code_siren")
    union = com.geometry.buffer(0).union_all()
    feats = []
    for b in tuiles(union.bounds):
        feats += wfs("BDTOPO_V3:toponymie", bbox=b)
    topo = _gdf(feats, ["graphie_du_toponyme", "classe_de_l_objet", "nature_de_l_objet", "cleabs_de_l_objet"])
    topo = topo[topo.geometry.notna()]
    topo = topo.assign(geometry=topo.geometry.representative_point())
    topo = topo.drop_duplicates(["cleabs_de_l_objet", "graphie_du_toponyme"])
    arbre = STRtree(com.geometry.values)
    dedans = np.unique(arbre.query(topo.geometry.values, predicate="within")[0])
    topo = topo.iloc[dedans].reset_index(drop=True)
    ban = ban_index(dep)
    com.to_crs(2154).to_parquet(d / "communes.parquet"); epci.to_crs(2154).to_parquet(d / "epci.parquet")
    topo.to_crs(2154).to_parquet(d / "toponymie.parquet"); ban.to_parquet(d / "ban.parquet")
    info = {"departement": dep, "acquis_le": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "communes": len(com), "epci": len(epci), "toponymes": len(topo), "tuiles": len(tuiles(union.bounds)),
            "ban_voies": int((ban.type == "voie").sum()), "ban_lieux_dits": int((ban.type == "lieu_dit").sum()),
            "ban_anciennes_communes": int((ban.type == "ancienne_commune").sum()), "duree_s": round(time.time() - t0)}
    json.dump(info, open(d / "acquis.json", "w"), ensure_ascii=False, indent=1)
    return info


MER_MARGE_DEG = 0.3        # elargissement de l'emprise des communes pour lire la toponymie en mer
MER_DISTANCE_M = 25000     # distance maximale a la commune la plus proche (au-dela : haute mer, non rattachee)
_TOUTES = None


def _toutes_communes():
    """Contours de toutes les communes acquises (EPSG:2154) et leur arbre : un toponyme en mer est hors de toutes."""
    global _TOUTES
    if _TOUTES is None:
        c = pd.concat([gpd.read_parquet(f, columns=["code_insee", "geometry"]) for f in sorted(CACHE.glob("*/communes.parquet"))],
                      ignore_index=True).drop_duplicates("code_insee").reset_index(drop=True)
        _TOUTES = (c, STRtree(c.geometry.values))
    return _TOUTES


def acquerir_mer(dep, force=False):
    """Toponymes hors de toute commune (rade, baie, anse, parc marin, ilot) dont la commune la plus proche est du departement,
    a moins de MER_DISTANCE_M : toponymie_mer.parquet (EPSG:2154, colonne insee = commune la plus proche). Complete acquerir(),
    qui ne garde que les toponymes situes dans une commune du departement."""
    d = CACHE / dep
    f = d / "toponymie_mer.parquet"
    if not force and f.exists():
        return {"departement": dep, "toponymes_mer": len(pd.read_parquet(f, columns=["cleabs_de_l_objet"])), "deja": True}
    t0 = time.time()
    com = gpd.read_parquet(d / "communes.parquet").to_crs(4326)
    x0, y0, x1, y1 = com.geometry.buffer(0).union_all().bounds
    m = MER_MARGE_DEG
    feats = []
    for b in tuiles((x0 - m, y0 - m, x1 + m, y1 + m)):
        feats += wfs("BDTOPO_V3:toponymie", bbox=b)
    topo = _gdf(feats, ["graphie_du_toponyme", "classe_de_l_objet", "nature_de_l_objet", "cleabs_de_l_objet"])
    topo = topo[topo.geometry.notna()]
    topo = topo.assign(geometry=topo.geometry.representative_point()).to_crs(2154)
    topo = topo.drop_duplicates(["cleabs_de_l_objet", "graphie_du_toponyme"]).reset_index(drop=True)
    toutes, arbre = _toutes_communes()
    dedans = np.unique(arbre.query(topo.geometry.values, predicate="within")[0])
    hors = topo.drop(index=dedans).reset_index(drop=True)
    if len(hors):
        i_pt, i_com = arbre.query_nearest(hors.geometry.values, max_distance=MER_DISTANCE_M)
        proche = pd.Series(toutes.code_insee.values[i_com], index=i_pt)
        proche = proche[~proche.index.duplicated()]
        hors = hors.iloc[proche.index].assign(insee=proche.values)
        codes = set(pd.read_parquet(d / "communes.parquet", columns=["code_insee"]).code_insee.astype(str))
        hors = hors[hors.insee.astype(str).isin(codes)].reset_index(drop=True)
    else:
        hors = hors.assign(insee=pd.Series(dtype=str))
    hors.to_parquet(f)
    info = {"departement": dep, "toponymes_mer": len(hors), "duree_s": round(time.time() - t0)}
    a = d / "acquis.json"
    if a.exists():
        j = json.load(open(a)); j.update(toponymes_mer=len(hors), mer_acquis_le=datetime.datetime.now(datetime.timezone.utc).isoformat(
            timespec="seconds")); json.dump(j, open(a, "w"), ensure_ascii=False, indent=1)
    return info


def ban_index(dep):
    """Fichier BAN departemental -> index des voies, lieux-dits (position mediane des adresses) et anciennes communes."""
    with tempfile.TemporaryDirectory() as tmp:
        chemin = Path(tmp) / f"ban_{dep}.csv.gz"
        r = _get(BAN.format(dep=dep), flux=True)
        with open(chemin, "wb") as f:
            for bloc in r.iter_content(1 << 20): f.write(bloc)
        df = pd.read_csv(chemin, sep=";", dtype=str, usecols=["nom_voie", "code_insee", "code_insee_ancienne_commune",
                                                                "nom_ancienne_commune", "x", "y", "nom_ld"])
    for c in ("x", "y"): df[c] = df[c].astype(float)
    v = df.dropna(subset=["nom_voie"]).groupby(["code_insee", "nom_voie"], as_index=False).agg(x=("x", "median"), y=("y", "median"),
                                                                                               adresses=("x", "size"))
    v = v.rename(columns={"nom_voie": "nom"}).assign(type="voie")
    ld = df.dropna(subset=["nom_ld"]).groupby(["code_insee", "nom_ld"], as_index=False).agg(x=("x", "median"), y=("y", "median"),
                                                                                            adresses=("x", "size"))
    ld = ld.rename(columns={"nom_ld": "nom"}).assign(type="lieu_dit")
    ac = df.dropna(subset=["nom_ancienne_commune"]).drop_duplicates(["code_insee_ancienne_commune"])
    ac = pd.DataFrame({"code_insee": ac.code_insee_ancienne_commune, "nom": ac.nom_ancienne_commune, "x": np.nan, "y": np.nan,
                       "adresses": 0, "type": "ancienne_commune"})
    return pd.concat([v, ld, ac], ignore_index=True)[["type", "code_insee", "nom", "x", "y", "adresses"]]


def charger(dep):
    d = CACHE / dep
    return {f: (gpd.read_parquet(d / f"{f}.parquet") if f != "ban" else pd.read_parquet(d / f"{f}.parquet")) for f in FICHIERS}


def departements():
    t = pd.read_parquet(REG / "index" / "c.territoires_fr.parquet")
    return sorted(t[t.niveau == "departement"].code.unique())


if __name__ == "__main__":
    args = sys.argv[1:]
    mer = args[:1] == ["mer"]
    if mer: args = args[1:]
    deps = departements() if args[:1] == ["tous"] else args
    for dep in deps:
        try:
            print(json.dumps(acquerir_mer(dep) if mer else acquerir(dep), ensure_ascii=False), flush=True)
        except Exception as e:
            print(json.dumps({"departement": dep, "erreur": str(e)[:300]}, ensure_ascii=False), flush=True)

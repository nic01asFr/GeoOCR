"""Export : rattachement de chaque lieu exporte (feature corpus) aux territoires qui le contiennent.

Sert la choroplethe par territoire du service : combien de documents etudient (ou citent) un lieu
dans chaque commune, EPCI, departement, region. Lit l'export geofacts deja produit
(corpus_features.geojson.gz) ; ne relit pas le corpus.

Regles :
- un territoire lu (commune, EPCI, departement, region) compte pour lui-meme (direct) et pour les
  territoires plus larges qui le contiennent (commune -> EPCI -> departement -> region) ;
- un objet (rue, zone, cours d'eau...) compte pour la commune et l'EPCI qui contiennent son point
  representatif, puis departement et region ; un objet plus etendu que OBJET_COMMUNE_MAX_DEG (un
  fleuve, un parc regional) ne compte pas a l'echelle communale : seulement departement et region ;
- un territoire ne compte jamais pour un territoire plus fin (un document sur la region ne colore
  pas chacune de ses communes).

Sorties (export/geofacts/) :
- corpus_feature_territoires.parquet : feature_id, niveau, code, direct ;
- corpus_territoires.parquet : niveau, code, nom, geometry (GeoJSON simplifie), xmin..ymax.
"""
from .chemins import PAQUET
from . import memoire as ME
import gzip
import json
import time

import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import mapping, shape

from .exporter_geofacts import DEPS, IDX, REG, SORTIE, Geometries
from . import espaces as ES
from . import exporter_geofacts as XG


@ES.a_reinitialiser
def _nouvel_espace():
    global SORTIE
    SORTIE = XG.SORTIE

OBJET_COMMUNE_MAX_DEG = 0.07   # ~5-7 km d'etendue
NIVEAUX = ("commune", "epci", "departement", "region")


def lire_features():
    rows = []
    with gzip.open(SORTIE / "corpus_features.geojson.gz", "rt") as f:
        for l in f:
            l = l.strip().rstrip(",")
            if not l.startswith('{"type": "Feature"'):
                continue
            d = json.loads(l)
            g = d.get("geometry")
            if not g:
                continue
            p = d["properties"]
            rows.append((p["feature_id"], p["entity_key"], p["type"], shape(g)))
    return pd.DataFrame(rows, columns=["feature_id", "entity_key", "type", "geom"])


def main():
    t0 = time.time()
    EX = json.load(open(PAQUET / "declarations" / "regles.json"))["geofacts"]["export"]
    geo = Geometries(EX["simplification_deg"], EX["decimales"], EX["simplification_territoire_deg"])
    print(f"geometries de reference {time.time() - t0:.0f}s", flush=True)
    F = lire_features()
    print(f"features {len(F)}", flush=True)

    TF = ME.parquet(IDX / "c.territoires_fr.parquet")
    TF = TF[TF.niveau == "commune"]
    dep_de = dict(zip(TF.code.astype(str), TF.deps.astype(str)))
    DP = ME.parquet(IDX / "dinum.geoapi.departements.parquet", columns=["code", "nom", "codeRegion"])
    reg_de = dict(zip(DP.code.astype(str), DP.codeRegion.astype(str)))
    dep_commune = lambda c: dep_de.get(c) or (c[:3] if c.startswith("97") else c[:2])

    # points representatifs -> commune et EPCI qui les contiennent
    F["pt"] = [g.representative_point() if g.geom_type != "Point" else g for g in F.geom]
    b = F.geom.apply(lambda g: g.bounds)
    F["etendue"] = [max(x[2] - x[0], x[3] - x[1]) for x in b]
    pts = gpd.GeoDataFrame(F[["feature_id"]], geometry=list(F.pt), crs=4326)
    CO = gpd.GeoDataFrame({"commune": list(geo.communes)}, geometry=list(geo.communes.values()), crs=4326)
    EP = gpd.GeoDataFrame({"epci": list(geo.epci)}, geometry=list(geo.epci.values()), crs=4326)
    sc = gpd.sjoin(pts, CO, predicate="within", how="left").drop_duplicates("feature_id").set_index("feature_id")["commune"]
    se = gpd.sjoin(pts, EP, predicate="within", how="left").drop_duplicates("feature_id").set_index("feature_id")["epci"]
    print(f"jointures spatiales {time.time() - t0:.0f}s", flush=True)

    out = []
    for fid, key, typ, ext in zip(F.feature_id, F.entity_key, F.type, F.etendue):
        code = key.rsplit(":", 1)[-1]
        com = sc.get(fid) if isinstance(sc.get(fid), str) else None
        epc = se.get(fid) if isinstance(se.get(fid), str) else None
        lien = []
        if typ == "region":
            lien = [("region", code, True)]
        elif typ == "departement":
            lien = [("departement", code, True), ("region", reg_de.get(code), False)]
        elif typ == "epci":
            d = dep_commune(com) if com else None
            lien = [("epci", code, True), ("departement", d, False), ("region", reg_de.get(d), False)]
        elif typ == "commune":
            d = dep_commune(code)
            lien = [("commune", code, True), ("epci", epc, False), ("departement", d, False), ("region", reg_de.get(d), False)]
        elif typ == "objet" and com:
            d = dep_commune(com)
            fin = ext <= OBJET_COMMUNE_MAX_DEG
            lien = ([("commune", com, False), ("epci", epc, False)] if fin else []) + \
                   [("departement", d, False), ("region", reg_de.get(d), False)]
        out += [(fid, n, c, dr) for n, c, dr in lien if c]
    FT = pd.DataFrame(out, columns=["feature_id", "niveau", "code", "direct"]).drop_duplicates(["feature_id", "niveau", "code"])
    print(f"rattachements {len(FT)} : {FT.niveau.value_counts().to_dict()}", flush=True)

    # geometries et noms des territoires utilises
    noms_epci = {}
    for f in sorted(DEPS.glob("*/epci.parquet")):
        e = ME.parquet(f, columns=["code_siren", "nom_officiel"])
        noms_epci.update(zip(e.code_siren.astype(str), e.nom_officiel))
    sources = {"commune": (geo.communes, geo.noms["insee:commune"], geo.tol),
               "epci": (geo.epci, noms_epci, geo.tol),
               "departement": (geo.departements, geo.noms["insee:departement"], None),
               "region": (geo.regions, geo.noms["insee:region"], None)}
    terr = []
    for niveau, code in FT[["niveau", "code"]].drop_duplicates().itertuples(index=False):
        gs, noms, tol = sources[niveau]
        g = gs.get(code)
        if g is None:
            continue
        g = geo._contour(g) if tol else shapely.transform(g, lambda c: c.round(geo.dec))
        x0, y0, x1, y1 = g.bounds
        terr.append((niveau, code, noms.get(code) or code, json.dumps(mapping(g)), x0, y0, x1, y1))
    T = pd.DataFrame(terr, columns=["niveau", "code", "nom", "geometry", "xmin", "ymin", "xmax", "ymax"])
    FT = FT.merge(T[["niveau", "code"]], on=["niveau", "code"])   # seulement les territoires dessinables
    FT.to_parquet(SORTIE / "corpus_feature_territoires.parquet", index=False)
    T.to_parquet(SORTIE / "corpus_territoires.parquet", index=False)
    print(f"territoires {T.niveau.value_counts().to_dict()} ; rattachements gardes {len(FT)} ; {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()

"""Index de lecture a distance (essai navigateur) : <nom>.bin = seaux compresses (zlib, JSON par colonnes), <nom>.lon =
longueur de chaque seau (uint32, zlib). Le seau d'une cle est crc32(cle) modulo le nombre de seaux."""
import collections, glob, json, multiprocessing as mp, os, sys, time, zlib
os.environ["GEOOCR_REGISTRE"] = "/tmp/essai_nav/reg"
import duckdb, numpy as np, pandas as pd, pyarrow as pa, pyarrow.parquet as pq
R, S = "/tmp/essai_nav/reg/", "/tmp/essai_nav/nav/"
I = R + "index/"
ETAT = {}


def lot(bornes):
    T, noms, deb = ETAT["t"], ETAT["noms"], ETAT["deb"]
    a, b = bornes
    M = T.slice(int(deb[a]), int(deb[b] - deb[a])).to_pydict()
    base = int(deb[a]); out, lon = [], []
    for s in range(a, b):
        i, j = int(deb[s]) - base, int(deb[s + 1]) - base
        z = b"" if i == j else zlib.compress(json.dumps({n: M[n][i:j] for n in noms}, ensure_ascii=False, separators=(",", ":")).encode(), 9)
        out.append(z); lon.append(len(z))
    return b"".join(out), lon


def seaux(nom, T, cle, n):
    """T : table Arrow ; cle : colonne de la cle ; les lignes d'un seau gardent leur ordre."""
    t0 = time.time()
    u = T[cle].combine_chunks().dictionary_encode()
    h = np.array([zlib.crc32(k.encode()) % n for k in u.dictionary.to_pylist()], dtype=np.int64)[np.asarray(u.indices)]
    ordre = np.argsort(h, kind="stable")
    ETAT.update(t=T.take(pa.array(ordre)).combine_chunks(), noms=T.column_names, deb=np.concatenate([[0], np.cumsum(np.bincount(h, minlength=n))]))
    pas = max(1, n // 256)
    lots = [(a, min(a + pas, n)) for a in range(0, n, pas)]
    lon = []
    with open(S + nom + ".bin", "wb") as f, mp.get_context("fork").Pool(24) as p:
        for z, l in p.imap(lot, lots):
            f.write(z); lon += l
    open(S + nom + ".lon", "wb").write(zlib.compress(np.array(lon, dtype="<u4").tobytes(), 9))
    print(nom, T.num_rows, "lignes", n, "seaux", round(os.path.getsize(S + nom + ".bin") / 1e6, 1), "Mo", "index", os.path.getsize(S + nom + ".lon") // 1000, "ko", round(time.time() - t0), "s", flush=True)


def blob(nom, morceaux):
    lon = []
    with open(S + nom + ".bin", "wb") as f:
        for m in morceaux:
            z = zlib.compress(m, 6); f.write(z); lon.append(len(z))
    print(nom, len(lon), round(sum(lon) / 1e6, 1), "Mo", flush=True)
    return lon


def entrees():
    E = pq.read_table(I + "c.gazetteer.entrees.parquet"); N = pq.read_table(I + "c.gazetteer.parquet")
    json.dump({"entrees": {f.name: str(f.type) for f in E.schema}, "entites": {f.name: str(f.type) for f in N.schema}}, open(S + "schemas.json", "w"))
    noms = E["nom_norm"].to_pylist()
    freq = collections.Counter()
    for m in noms:
        if m: freq.update(set(m.split()))
    cle = [min(m.split(), key=lambda w: (freq[w], w)) if m and m.split() else None for m in noms]
    rang = dict(zip(N["entite_id"].to_pylist(), range(N.num_rows)))
    rn = [rang.get(e) for e in E["entite_id"].to_pylist()]
    X = {"_cle": pa.array(cle, pa.string()), "_re": pa.array(range(E.num_rows)), "_rn": pa.array(rn, pa.int64())}
    X.update({"e_" + c: E[c] for c in E.column_names})
    pris = N.take(pa.array(rn, pa.int64()))
    X.update({"n_" + c: pris[c] for c in N.column_names if c != "entite_id"})
    T = pa.table(X)
    seaux("entrees", T.filter(pa.compute.is_valid(T["_cle"])), "_cle", 65536)
    seaux("entites", N.select(["entite_id", "nom", "categorie", "x", "y"]), "entite_id", 65536)


def services():
    f = glob.glob(R + "cache/services_locaux/*/index.duckdb")[0]
    c = duckdb.connect(f, read_only=True)
    T = c.execute("select k.forme || ':' || k.cle as _cle, t.rang, t.id, t.nom, t.classe, t.nature, t.lon, t.lat, t.insee from cles k "
                  "join toponymes t using (rang) order by _cle, t.rang").fetch_arrow_table()
    seaux("toponymes", T, "_cle", 65536)
    seaux("voies", c.execute("select insee, cle, id, nom from voies order by insee, cle, ordre").fetch_arrow_table(), "insee", 32768)
    d = {"epci": c.execute("select id, nom, mots from epci order by id, nom").fetchall(), "communes": c.execute("select * from communes").fetchall(),
         "departements": c.execute("select * from departements").fetchall()}
    open(S + "services.json.z", "wb").write(zlib.compress(json.dumps(d, ensure_ascii=False).encode(), 9))


def geometries():
    import geopandas as gpd, shapely
    C = pq.read_table(I + "c.gazetteer.communes.parquet").to_pandas()
    lon = blob("communes", C.geometry)
    b = shapely.bounds(shapely.from_wkb(C.geometry.to_numpy()))
    json.dump({"code": C.code_insee.tolist(), "nom": C.nom_officiel.tolist(), "population": [None if pd.isna(p) else int(p) for p in C.population],
               "lon": lon, "bornes": b.round(2).tolist()}, open(S + "communes.json", "w"), ensure_ascii=False)
    from geoocr import exporter_geofacts as X
    P = X._epci_contours(); lon = blob("epci", [shapely.to_wkb(g) for g in P.geometry])
    json.dump({"code": P.code_siren.astype(str).tolist(), "lon": lon}, open(S + "epci.json", "w"))
    lignes = [json.loads(l) for l in open(R + "cache/traces/traces.jsonl")]
    der = {d["cle"]: d["geometrie"] for d in lignes if d.get("geometrie")}
    seaux("traces", pa.table({"cle": list(der), "geometrie": [json.dumps(g) for g in der.values()]}), "cle", 4096)


def contours():
    from geoocr import exporter_geofacts as X
    from geoocr.chemins import PAQUET
    g = json.loads((PAQUET / "declarations" / "regles.json").read_text())
    print({k: v for k, v in g.get("export", g.get("export_geofacts", {})).items() if "simplif" in k})


if __name__ == "__main__":
    for e in sys.argv[1:]: globals()[e]()
    print("TERMINE " + " ".join(sys.argv[1:]), flush=True)

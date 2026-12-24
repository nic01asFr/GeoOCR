"""Index des entrees, mots courants en tete : un mot vu dans au moins 5 documents du corpus a son propre seau, du plus frequent
au moins frequent (df.json : mot -> nombre de documents) ; les autres mots gardent un seau par empreinte. Un document lit donc
des plages voisines. Usage : python entrees2.py dossier_de_sortie"""
import collections, json, sys, zlib
import numpy as np, pyarrow as pa, pyarrow.parquet as pq
import construire as C
C.S = sys.argv[1].rstrip("/") + "/"
E = pq.read_table(C.I + "c.gazetteer.entrees.parquet"); N = pq.read_table(C.I + "c.gazetteer.parquet")
noms = E["nom_norm"].to_pylist(); freq = collections.Counter()
for m in noms:
    if m: freq.update(set(m.split()))
cle = [min(m.split(), key=lambda w: (freq[w], w)) if m and m.split() else None for m in noms]
df = json.load(open("df.json")); presents = set(cle)
tete = [w for w in sorted(df, key=lambda w: (-df[w], w)) if w in presents]
rt = {w: i for i, w in enumerate(tete)}; H, NQ = len(tete), 65536
rang = dict(zip(N["entite_id"].to_pylist(), range(N.num_rows))); rn = [rang.get(e) for e in E["entite_id"].to_pylist()]
X = {"_cle": pa.array(cle, pa.string()), "_re": pa.array(range(E.num_rows)), "_rn": pa.array(rn, pa.int64())}
X.update({"e_" + c: E[c] for c in E.column_names}); pris = N.take(pa.array(rn, pa.int64()))
X.update({"n_" + c: pris[c] for c in N.column_names if c != "entite_id"})
s = np.array([-1 if w is None else rt[w] if w in rt else H + zlib.crc32(w.encode()) % NQ for w in cle])
o = np.argsort(s, kind="stable"); o = o[s[o] >= 0]; n = H + NQ
T = pa.table(X)
C.ETAT.update(t=T.take(pa.array(o)).combine_chunks(), noms=T.column_names, deb=np.concatenate([[0], np.cumsum(np.bincount(s[s >= 0], minlength=n))]))
lon = []
with open(C.S + "entrees.bin", "wb") as f, C.mp.get_context("fork").Pool(32) as p:
    for z, l in p.imap(C.lot, [(a, min(a + 200, n)) for a in range(0, n, 200)]):
        f.write(z); lon += l
open(C.S + "entrees.lon", "wb").write(zlib.compress(np.array(lon, dtype="<u4").tobytes(), 9))
open(C.S + "entrees.tete", "wb").write(zlib.compress("\n".join(tete).encode(), 9))

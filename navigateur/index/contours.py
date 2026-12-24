import json,os
os.environ["GEOOCR_REGISTRE"]="/tmp/essai_nav/reg"
from geoocr import exporter_geofacts as X
from geoocr.chemins import PAQUET
R=json.loads((PAQUET/"declarations"/"regles.json").read_text())["geofacts"]
EX=R["export"]
g=X.Geometries(EX["simplification_deg"],EX["decimales"],EX["simplification_territoire_deg"],None,set())
import multiprocessing as mp
def f(t):
    getattr(g,t[0])[t[1]]
with mp.get_context("fork").Pool(16) as p: p.map(f,[("departements",c) for c in g.departements.cles]+[("regions",c) for c in g.regions.cles],chunksize=1)
print("TERMINE")

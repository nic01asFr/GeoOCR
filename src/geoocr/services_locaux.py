"""Services locaux : les requetes d'identite servies depuis les index deja acquis, au meme format que les services interroges.

Les index acquis par departement (cache/departements/<dep>/) sont compiles en c.gazetteer (national : toponymie BD TOPO avec sa
commune, voies et lieux-dits BAN, communes, EPCI) et c.gazetteer.communes (contours ADMIN EXPRESS). Ces index contiennent ce que
les requetes suivantes iraient chercher aupres des services ; on les y lit au lieu d'interroger le reseau :

  ign.bdtopo.service:resoudre_nom_emprise   toponymie, nom egal sans casse (ILIKE sans joker), point dans l'emprise
  ign.bdtopo.service:emprise_commune        emprise EPSG:4326 du contour de la commune (pas d'arrondissement, comme ADMIN EXPRESS)
  ign.bdtopo.service:emprise_departement    union des emprises des communes du departement
  ban.service:resoudre_lieu                 toponymie France entiere, forme de comparaison egale (le client exige une seule commune)
  ban.service:resoudre_voie                 voies BAN de la commune ou de ses arrondissements, forme de comparaison egale
  dinum.geoapi.service:resoudre_epci        EPCI dont le nom contient au moins un mot du nom cherche, le plus proche d'abord

Ecarts connus avec les services : l'emprise se teste sur le point representatif de l'objet (le service teste sa geometrie) ; la
BAN poi n'indexe peut-etre qu'une partie de la toponymie (ici toute) ; la BAN rend un identifiant de voie, ici la cle du gazetteer
(<insee>|<nom>), qui raccorde la geometrie a l'export. Ce qui n'est pas dans les index (SIRENE) reste interroge.
"""
import collections
import hashlib
import json
import threading
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import geopandas as gpd
import shapely
from pyproj import Transformer

from .chemins import REG, PAQUET
IDX = REG / "index"
DEPS = REG / "cache" / "departements"
L93 = Transformer.from_crs(2154, 4326, always_xy=True)

REQUETES = frozenset({
    ("ign.bdtopo.service", "resoudre_nom_emprise"),
    ("ign.bdtopo.service", "emprise_commune"),
    ("ign.bdtopo.service", "emprise_departement"),
    ("ban.service", "resoudre_lieu"),
    ("ban.service", "resoudre_voie"),
    ("dinum.geoapi.service", "resoudre_epci"),
})


def _lire_topo(f):
    T = pd.read_parquet(f, columns=["graphie_du_toponyme", "classe_de_l_objet", "nature_de_l_objet", "cleabs_de_l_objet", "geometry"]
                        + (["insee"] if f.name == "toponymie_mer.parquet" else []))
    g = shapely.from_wkb(T.pop("geometry").to_numpy())
    T["x"], T["y"] = shapely.get_x(g), shapely.get_y(g)
    if "insee" not in T: T["insee"] = ""
    return T


def departement(insee):
    s = str(insee)
    return s[:3] if s.startswith("97") else s[:2]


def _bas(s):
    return " ".join(str(s).replace("’", "'").lower().split())


def _emprise(x0, y0, x1, y1):
    return f"{x0:.6f},{y0:.6f},{x1:.6f},{y1:.6f}"


class ServicesLocaux:
    def __init__(self, cle, parent=None, requetes=REQUETES):
        """cle : forme de comparaison du client (identites.cle avec ses connecteurs) ; parent : arrondissement -> commune."""
        self.cle = cle
        self.requetes = frozenset(tuple(r) for r in requetes)
        self.enfants = collections.defaultdict(set)
        for a, c in (parent or {}).items(): self.enfants[str(c)].add(str(a))
        G = pd.read_parquet(IDX / "c.gazetteer.parquet", columns=["entite_id", "nom", "nom_norm", "categorie", "insee"])
        # toponymie : fichiers des departements (le gazetteer ecarte des toponymes, ex. le lieu homonyme de sa commune) ;
        # toponymie_mer : objets hors de toute commune (rade, baie, anse), rattaches a la commune la plus proche
        insee_ign = {e.split(":")[1]: c for e, c in zip(G.entite_id[G.categorie.str.startswith("toponymie:")],
                                                         G.insee[G.categorie.str.startswith("toponymie:")])}
        fichiers = sorted(DEPS.glob("*/toponymie.parquet")) + sorted(DEPS.glob("*/toponymie_mer.parquet"))
        with ThreadPoolExecutor(16) as ex:
            T = pd.concat(list(ex.map(_lire_topo, fichiers)), ignore_index=True)
        T = T.drop_duplicates(["cleabs_de_l_objet", "graphie_du_toponyme"])
        lon, lat = L93.transform(T.x.to_numpy(), T.y.to_numpy())
        self.t_id = T.cleabs_de_l_objet.astype(str).tolist()
        self.t_nom = T.graphie_du_toponyme.astype(str).tolist(); self.t_classe = T.classe_de_l_objet.astype(str).tolist()
        self.t_nature = T.nature_de_l_objet.fillna("").astype(str).tolist()
        self.t_lon = lon.tolist(); self.t_lat = lat.tolist()
        self.t_insee = [c if c else insee_ign.get(i, "") for i, c in zip(self.t_id, T.insee.fillna("").astype(str))]
        self.t_bas = collections.defaultdict(list); self.t_cle = collections.defaultdict(list)
        for i, n in enumerate(self.t_nom):
            self.t_bas[_bas(n)].append(i); self.t_cle[self.cle(n)].append(i)
        # voies BAN, par commune (code tel que la BAN le donne : arrondissement pour Paris, Lyon, Marseille)
        V = G[G.categorie == "ban:voie"]
        self.v = collections.defaultdict(lambda: collections.defaultdict(list))
        for e, n, nn, c in zip(V.entite_id, V.nom, V.nom_norm, V.insee.astype(str)):
            self.v[c][self.cle(nn)].append((e[len("ban:voie:"):], n))
        # EPCI
        E = G[G.categorie == "epci"]
        self.epci = [(e.split(":", 1)[1], n, set(self.cle(nn).split())) for e, n, nn in zip(E.entite_id, E.nom, E.nom_norm)]
        del G, T, V, E, insee_ign
        # emprises des communes et des departements
        C = gpd.read_parquet(IDX / "c.gazetteer.communes.parquet", columns=["code_insee", "geometry"])
        C = C.to_crs(4326) if C.crs is not None and C.crs.to_epsg() != 4326 else C
        b = C.geometry.bounds
        self.e_commune = {str(c): (x0, y0, x1, y1) for c, x0, y0, x1, y1 in zip(C.code_insee, b.minx, b.miny, b.maxx, b.maxy)}
        dep = collections.defaultdict(lambda: [180.0, 90.0, -180.0, -90.0])
        for c, (x0, y0, x1, y1) in self.e_commune.items():
            d = dep[departement(c)]; d[0] = min(d[0], x0); d[1] = min(d[1], y0); d[2] = max(d[2], x1); d[3] = max(d[3], y1)
        self.e_dep = dict(dep)
        self.appels = collections.Counter()

    def sert(self, svc, rq):
        return (svc, rq) in self.requetes

    def repondre(self, svc, rq, **p):
        self.appels[f"{svc}:{rq}"] += 1
        return getattr(self, rq)(**p)

    # ---- requetes ------------------------------------------------------------------------------------------------------
    def _topo(self, i):
        return {"nom": self.t_nom[i], "id": self.t_id[i], "classe": self.t_classe[i], "nature": self.t_nature[i], "nature_detaillee": "",
                "lon": self.t_lon[i], "lat": self.t_lat[i], "insee": self.t_insee[i]}

    def resoudre_nom_emprise(self, nom, bbox):
        x0, y0, x1, y1 = (float(v) for v in str(bbox).split(","))
        vus, out = set(), []
        for i in sorted(self.t_bas.get(_bas(nom), ()), key=lambda i: self.t_id[i]):
            if self.t_id[i] in vus or not (x0 <= self.t_lon[i] <= x1 and y0 <= self.t_lat[i] <= y1): continue
            vus.add(self.t_id[i]); out.append(self._topo(i))
        return out[:50]

    def emprise_commune(self, insee):
        e = self.e_commune.get(str(insee))
        return [{"id": str(insee), "nom": "", "emprise": _emprise(*e)}] if e else []

    def emprise_departement(self, code):
        e = self.e_dep.get(str(code))
        return [{"id": str(code), "nom": "", "emprise": _emprise(*e)}] if e else []

    def resoudre_lieu(self, nom, insee=None):
        vus, out = set(), []
        for i in sorted(self.t_cle.get(self.cle(nom), ()), key=lambda i: self.t_id[i]):
            if self.t_id[i] in vus or (insee and self.t_insee[i] != str(insee)): continue
            vus.add(self.t_id[i]); out.append(dict(self._topo(i), score=1.0))
        return out

    def resoudre_voie(self, nom, insee=None, code_postal=None):
        if not insee: return []
        k, out = self.cle(nom), []
        for c in sorted({str(insee)} | self.enfants.get(str(insee), set())):
            out += [{"nom": n, "id": i, "insee": c, "code_postal": None, "score": 1.0} for i, n in self.v.get(c, {}).get(k, ())]
        return out

    def resoudre_epci(self, nom):
        q = set(self.cle(nom).split())
        c = [(len(m - q), n, i) for i, n, m in self.epci if q & m]
        return [{"id": i, "nom": n} for _, n, i in sorted(c)]


# ---- index compiles sur disque, interroges cle par cle -------------------------------------------------------------------
# Une lecture d'un seul document ne demande que quelques noms : charger la toponymie de la France (4,6 millions de cles) pour
# les servir coute deux minutes et plusieurs Go. Les memes structures, compilees une fois par ServicesLocaux, s'ecrivent dans
# une base DuckDB indexee par cle ; ServicesIndexes les lit a la demande. La base porte l'empreinte de ses sources (fichiers
# des departements, gazetteer, contours, ce module) et de la forme de comparaison du client : une source changee, une autre base.

def _sources():
    """Ce dont l'index est fait : les donnees du registre (taille et date), et le code de ce module, par son contenu (une copie
    ou une installation du package change la date du fichier, pas l'index qu'il construit)."""
    fichiers = sorted(DEPS.glob("*/toponymie.parquet")) + sorted(DEPS.glob("*/toponymie_mer.parquet")) + \
        [IDX / "c.gazetteer.parquet", IDX / "c.gazetteer.communes.parquet"]
    code = Path(__file__)
    return [(str(f.relative_to(REG)), f.stat().st_size, int(f.stat().st_mtime)) for f in fichiers] + \
        [("paquet:" + code.name, hashlib.sha256(code.read_bytes()).hexdigest()[:16], 0)]


def empreinte_cle(version_cle):
    return hashlib.sha256(json.dumps(version_cle, sort_keys=True).encode()).hexdigest()[:16]


def chemin_index(version_cle):
    h = hashlib.sha256(json.dumps([_sources(), version_cle], sort_keys=True).encode()).hexdigest()[:16]
    return REG / "cache" / "services_locaux" / h / "index.duckdb"


def index_installe(version_cle):
    """Index des services locaux apporte par un paquet (cle.json a cote) pour cette forme de comparaison, ou None.
    Sur une machine installee, les sources de l'index (toponymie des departements) ne sont pas la : l'index se reconnait a
    la forme de comparaison qu'il sert, pas a ses sources."""
    e = empreinte_cle(version_cle)
    for c in sorted((REG / "cache" / "services_locaux").glob("*/cle.json")):
        d = json.load(open(c))
        if d.get("version_cle") == e and (c.parent / "index.duckdb").exists(): return c.parent / "index.duckdb"
    return None


def _noter_cle(chemin, version_cle):
    """cle.json a cote de l'index : ce qui l'identifie (forme de comparaison, sources) quand ses sources ne sont pas la."""
    c = chemin.parent / "cle.json"
    if not c.exists():
        tmp = c.with_suffix(".tmp")
        json.dump({"version_cle": empreinte_cle(version_cle), "sources": _sources()}, open(tmp, "w"), ensure_ascii=False, indent=1)
        tmp.rename(c)


def ecrire_index(S, chemin):
    """Ecrit les structures d'un ServicesLocaux construit (memes valeurs, meme ordre : rang = indice de la toponymie)."""
    import duckdb
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".tmp")
    if tmp.exists(): tmp.unlink()
    n = len(S.t_id)
    T = pd.DataFrame({"rang": np.arange(n), "id": S.t_id, "nom": S.t_nom, "classe": S.t_classe, "nature": S.t_nature,
                      "lon": S.t_lon, "lat": S.t_lat, "insee": S.t_insee})
    K = pd.DataFrame([(k, i) for k, l in S.t_bas.items() for i in l], columns=["cle", "rang"]).assign(forme="bas")
    K2 = pd.DataFrame([(k, i) for k, l in S.t_cle.items() for i in l], columns=["cle", "rang"]).assign(forme="cle")
    Vo = pd.DataFrame([(c, k, j, i, nm) for c, d in S.v.items() for k, l in d.items() for j, (i, nm) in enumerate(l)],
                      columns=["insee", "cle", "ordre", "id", "nom"])
    E = pd.DataFrame([(i, nm, " ".join(sorted(m))) for i, nm, m in S.epci], columns=["id", "nom", "mots"])
    C = pd.DataFrame([(c, *b) for c, b in S.e_commune.items()], columns=["code", "x0", "y0", "x1", "y1"])
    D = pd.DataFrame([(c, *b) for c, b in S.e_dep.items()], columns=["code", "x0", "y0", "x1", "y1"])
    con = duckdb.connect(str(tmp))
    for nom, df in (("toponymes", T), ("cles", pd.concat([K, K2], ignore_index=True)), ("voies", Vo), ("epci", E),
                    ("communes", C), ("departements", D)):
        con.register("df", df); con.execute(f"create table {nom} as select * from df order by all"); con.unregister("df")
    con.execute("create index cles_cle on cles(forme, cle)")
    con.execute("create index voies_insee on voies(insee)")
    con.close()
    tmp.rename(chemin)


class _Paresseux(dict):
    def __init__(self, calcul):
        super().__init__(); self.calcul = calcul

    def get(self, k, defaut=None):
        if k not in self: self[k] = self.calcul(k)
        return self[k] if self[k] else defaut

    def __missing__(self, k):
        self[k] = self.calcul(k); return self[k]


class ServicesIndexes(ServicesLocaux):
    """Les requetes de ServicesLocaux, servies depuis l'index compile sur disque, lu cle par cle."""

    def __init__(self, cle, chemin, parent=None, requetes=REQUETES):
        import duckdb
        self.cle = cle
        self.requetes = frozenset(tuple(r) for r in requetes)
        self.enfants = collections.defaultdict(set)
        for a, c in (parent or {}).items(): self.enfants[str(c)].add(str(a))
        self.con = duckdb.connect(str(chemin), read_only=True)
        # une connexion DuckDB ne sert pas deux requetes a la fois : les fils de identites.reviser_tout passent un par un
        self._verrou = threading.Lock()
        self.t_id, self.t_nom, self.t_classe, self.t_nature, self.t_lon, self.t_lat, self.t_insee = ({} for _ in range(7))
        self.t_bas = _Paresseux(lambda k: self._rangs("bas", k)); self.t_cle = _Paresseux(lambda k: self._rangs("cle", k))
        self.v = _Paresseux(self._voies)
        self.epci = [(i, n, set(m.split())) for i, n, m in self.con.execute("select id, nom, mots from epci order by id, nom").fetchall()]
        self.e_commune = {c: (x0, y0, x1, y1) for c, x0, y0, x1, y1 in self.con.execute("select * from communes").fetchall()}
        self.e_dep = {c: (x0, y0, x1, y1) for c, x0, y0, x1, y1 in self.con.execute("select * from departements").fetchall()}
        self.appels = collections.Counter()

    def _rangs(self, forme, k):
        with self._verrou:
            rows = self.con.execute("select t.rang, t.id, t.nom, t.classe, t.nature, t.lon, t.lat, t.insee from cles k "
                                    "join toponymes t using (rang) where k.forme = ? and k.cle = ? order by t.rang", [forme, k]).fetchall()
        for r, i, n, c, na, lo, la, ins in rows:
            self.t_id[r], self.t_nom[r], self.t_classe[r], self.t_nature[r] = i, n, c, na
            self.t_lon[r], self.t_lat[r], self.t_insee[r] = lo, la, ins
        return [r[0] for r in rows]

    def _voies(self, c):
        d = collections.defaultdict(list)
        with self._verrou:
            rows = self.con.execute("select cle, id, nom from voies where insee = ? order by cle, ordre", [c]).fetchall()
        for k, i, n in rows:
            d[k].append((i, n))
        return d


def services(cle, version_cle, parent=None, requetes=REQUETES, indexes=False):
    """ServicesLocaux en memoire (corpus entier : beaucoup de requetes), ou ServicesIndexes (indexes=True : peu de requetes),
    l'index etant compile depuis un ServicesLocaux la premiere fois."""
    if not indexes:
        if any(DEPS.glob("*/toponymie.parquet")): return ServicesLocaux(cle, parent, requetes)
        # registre installe depuis les paquets (corpus entier compris) : pas de toponymie des departements, l'index du
        # paquet noyau sert les memes requetes (resultats identiques, mesure L5)
        installe = index_installe(version_cle)
        if installe: return ServicesIndexes(cle, installe, parent, requetes)
        from .donnees import DonneesAbsentes
        raise DonneesAbsentes("services locaux : ni toponymie des departements ni index installe : geoocr donnees installer noyau")
    chemin = chemin_index(version_cle)
    if not chemin.exists():
        if not any(DEPS.glob("*/toponymie.parquet")):
            # machine installee : l'index vient d'un paquet, ses sources ne sont pas la
            installe = index_installe(version_cle)
            if installe: return ServicesIndexes(cle, installe, parent, requetes)
            from .donnees import DonneesAbsentes
            raise DonneesAbsentes("index des services locaux absent, et pas de toponymie pour le compiler : "
                                  "geoocr donnees installer noyau")
        S = ServicesLocaux(cle, parent, requetes); ecrire_index(S, chemin); del S
    _noter_cle(chemin, version_cle)
    return ServicesIndexes(cle, chemin, parent, requetes)

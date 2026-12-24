"""geomind, pilote : compilateur d'ensembles declares (voir CONTRAT.md).

Usage : python geomind_pilote.py etat | compiler | simuler | rapport | journal
- les declarations sont dans declarations/ ; les index compiles dans index/ (reconstructibles) ;
- un ensemble est perime si sa declaration, ses regles, son code de compilation ou l'empreinte d'une entree a change ;
- la base du corpus est ouverte en LECTURE SEULE ; geomind n'en garde que des positions.
"""
import sys
import collections, copy, csv, datetime, glob, hashlib, inspect, io, json, random, re, time, zipfile
import multiprocessing as mp
from pathlib import Path
import numpy as np, pandas as pd, geopandas as gpd, duckdb, ahocorasick, h3
from pyproj import Transformer
from shapely import STRtree
from shapely.geometry import Point
from . import normalisation as V
from . import grammaire as GR

from .chemins import REG, PAQUET
from . import memoire as ME
from . import espaces as ES
from . import donnees as DO
from . import parallele as PA
# IDX route chaque index vers son proprietaire (geomind ou l'espace de lecture courant, GEOMIND_ESPACE) : voir espaces.py
DECL, IDX, SORTIE = PAQUET / "declarations", ES.IDX, ES.SORTIE
RACINE = REG   # racine des chemins relatifs des declarations (cache/, sources/)
# corpus de l'espace courant : sa base DuckDB (tables livrables, chunks) remplace la base par defaut du pilote
RESTRICTIVITE = {"ODbL 1.0": 3, "a determiner par livrable": 2, "ISC": 1, "Licence Ouverte 2.0": 0}
NPROC = 48
L93 = Transformer.from_crs(4326, 2154, always_xy=True)


# =============================================================== empreintes, manifestes, etat
def canon(o): return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
def empreinte(o): return hashlib.sha256(canon(o).encode()).hexdigest()[:16]


def sources_liees(*modules):
    """Texte des modules locaux et de TOUS ceux qu'ils importent (fermeture transitive, hors geomind_pilote, qui entre deja par
    SOCLE et le code du compilateur) : un changement de code dans une dependance rend l'ensemble perime. Peut inclure trop
    (une recompilation de plus, adossee aux caches), jamais trop peu."""
    locaux = {f.stem for f in PAQUET.glob("*.py")}
    vus, pile = set(), list(modules)
    while pile:
        m = pile.pop()
        if m in vus or m not in locaux or m == "geomind_pilote": continue
        vus.add(m)
        src = (PAQUET / f"{m}.py").read_text()
        noms = (re.findall(r"^\s*import\s+([\w ,]+)", src, re.M) + re.findall(r"^\s*from\s+(\w+)\s+import", src, re.M)
                + re.findall(r"^\s*from\s+\.\s+import\s+([\w ,]+)", src, re.M) + re.findall(r"^\s*from\s+\.(\w+)\s+import", src, re.M))
        for groupe in noms:
            for x in re.split(r"\s*,\s*", groupe):
                x = x.split(" as ")[0].strip()
                if x in locaux: pile.append(x)
    return "".join((PAQUET / f"{m}.py").read_text() for m in sorted(vus))


def empreinte_fichier(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()[:16]


def charger():
    ens = {}
    for f in sorted((DECL / "ensembles").glob("*.json")):
        d = json.load(open(f)); ens[d["id"]] = d
    regles = json.load(open(DECL / "regles.json"))
    # espace de lecture : la source de son corpus et sa chaine de lecture ; un ensemble de l'espace remplace le savoir publie
    # du meme nom ; ses regles propres s'ajoutent a celles de geomind
    if ES.ESPACE:
        for f in sorted((ES.ESPACE / "declarations" / "ensembles").glob("*.json")):
            d = json.load(open(f)); ens[d["id"]] = d
        if (ES.ESPACE / "declarations" / "regles.json").exists():
            regles.update(json.load(open(ES.ESPACE / "declarations" / "regles.json")))
    # compilateurs generiques choisis par la declaration : un referentiel nomme, un service interrogeable
    for i, d in ens.items():
        if d.get("composition", {}).get("parametres", {}).get("referentiel_nomme"): COMPILATEURS.setdefault(i, c_referentiel_nomme)
        elif "interrogation" in d: COMPILATEURS.setdefault(i, s_service)
    if ES.ESPACE and ES.corpus_id() in ens: COMPILATEURS.setdefault(ES.corpus_id(), s_corpus)
    return ens, regles, json.load(open(DECL / "predicats.json"))


def entrees(d): return d.get("composition", {}).get("entrees", [])


_memo_source = {}


@ES.a_reinitialiser
def _nouvel_espace():
    global SORTIE
    SORTIE = ES.SORTIE
    _memo_source.clear()
    G.clear()


def empreinte_source(d):
    det, cache = d["source"]["detection"], d["source"]["acces"].get("cache")
    cle = (d["id"], canon(det))
    if cle in _memo_source: return _memo_source[cle]
    if det["type"] == "millesime":
        r = empreinte([det["valeur"], cache])
    elif det["type"] == "empreinte":
        if "motif" in det:
            fichiers = sorted(glob.glob(str(RACINE / det["motif"])))
        else:
            fichiers = [str(RACINE / f) for f in det.get("fichiers", [cache])]
        r = empreinte([[Path(f).name, empreinte_fichier(f) if Path(f).exists() else "absent"] for f in fichiers])
    elif det["type"] == "requete":
        con = duckdb.connect(ES.base_corpus(), read_only=True); r = empreinte(con.execute(det["valeur"]).fetchall()); con.close()
    else:
        raise ValueError(det["type"])
    _memo_source[cle] = r
    return r


def fige(i):
    """Ensemble installe par un paquet, donc fige ; un ensemble de l'espace courant ne l'est jamais (il remplace le savoir
    publie du meme nom et se compile dans l'espace)."""
    return i in DO.ensembles_installes() and not (ES.ESPACE and i in ES.ids_espace())


def manifeste_attendu(id_, ens, regles, preds, memo):
    if id_ in memo: return memo[id_]
    d = ens[id_]
    if fige(id_):
        # installe par un paquet : fige ; ses sources brutes ne sont pas sur la machine, son manifeste installe fait foi
        p = chemin_manifeste(id_)
        memo[id_] = json.load(open(p)) if p.exists() else {"ensemble": id_, "empreinte": "paquet incomplet",
                                                            "licence_resultante": "a determiner par livrable"}
        return memo[id_]
    if d["nature"] == "savoir":
        # savoir publie par un espace de lecture : son manifeste est celui de la publication (geomind ne le recompile pas)
        p = chemin_manifeste(id_)
        # un savoir declare mais pas encore publie (nouveau) : licence inconnue, comptee comme la plus courante
        memo[id_] = json.load(open(p)) if p.exists() else {"ensemble": id_, "empreinte": "savoir non publie",
                                                            "licence_resultante": "a determiner par livrable"}
        return memo[id_]
    m = {"ensemble": id_, "empreinte_declaration": empreinte(d),
         "code": empreinte(inspect.getsource(COMPILATEURS[id_]) + getattr(COMPILATEURS[id_], "source_liee", "") + SOCLE)}
    if d["nature"] == "source":
        m["empreinte_source"] = empreinte_source(d)
        m["licence_resultante"] = d["source"]["licence"]
    else:
        c = d["composition"]
        m["entrees"] = {e: manifeste_attendu(e, ens, regles, preds, memo)["empreinte"] for e in c["entrees"]}
        m["empreinte_regles"] = empreinte({"regles": {k: regles[k] for k in c.get("regles", [])},
                                           "predicats": preds if "predicats" in c.get("registres", []) else None})
        m["licence_resultante"] = max((manifeste_attendu(e, ens, regles, preds, memo)["licence_resultante"] for e in c["entrees"]),
                                      key=lambda l: RESTRICTIVITE.get(l, 2))
    m["empreinte"] = empreinte(m)
    memo[id_] = m
    return m


def ordre(ens):
    vu, res = set(), []
    def visiter(i):
        if i in vu: return
        vu.add(i)
        for e in entrees(ens[i]): visiter(e)
        res.append(i)
    for i in sorted(ens): visiter(i)
    return res


def chemin_manifeste(id_): return IDX / f"{id_}.manifeste.json"


def hors_paquets(ens, cibles=()):
    """Registre installe : ensembles absents qu'aucun paquet n'apporte (voir donnees.hors_paquets)."""
    figes = DO.ensembles_installes()
    if not figes: return set()
    propres = set(ES.ids_espace()) if ES.ESPACE else set()
    return DO.hors_paquets(ens, figes, {i for i in ens if chemin_manifeste(i).exists()}, propres | set(cibles or ()))


def perimes(ens, regles, preds, cibles=()):
    memo, res = {}, []
    hors = hors_paquets(ens, cibles)
    for i in ordre(ens):
        if i in hors: continue
        p = chemin_manifeste(i)
        att = manifeste_attendu(i, ens, regles, preds, memo)
        if not p.exists() or json.load(open(p))["empreinte"] != att["empreinte"]:
            res.append(i)
    return res


# =============================================================== outils
class Ctx:
    def __init__(self, id_, d, regles):
        self.id, self.d = id_, d
        self.regles = {k: regles[k] for k in d.get("composition", {}).get("regles", [])}

    def cache(self): return RACINE / self.d["source"]["acces"]["cache"]


def ecrire(id_, df, suffixe=""):
    """Ecrit un index. Les compositions (c.*) sont triees sur toutes leurs colonnes : un index compile est reproductible a l'identique."""
    p = IDX / f"{id_}{suffixe}.parquet"
    if id_.startswith("c.") and len(df):
        cols = [c for c in df.columns if c != "geometry"]
        cle = df[cols].astype(str)
        df = df.iloc[cle.sort_values(cols, kind="mergesort").index.map(df.index.get_loc)].reset_index(drop=True)
    if isinstance(df, gpd.GeoDataFrame): df.to_parquet(p)
    else: df.to_parquet(p, index=False)


def lire(id_, suffixe="", geo=False):
    p = IDX / f"{id_}{suffixe}.parquet"
    return gpd.read_parquet(p) if geo else pd.read_parquet(p)


def emprise_h3(lon, lat, res=6):
    cells = collections.Counter(h3.latlng_to_cell(la, lo, res) for lo, la in zip(lon, lat) if pd.notna(lo) and pd.notna(la))
    return len(cells)


def significatifs(m): return [w for w in m.split() if w not in V.ARTICLES]


def debut_de_phrase(texte, i):
    j = i - 1
    while j >= 0 and texte[j] in " \t\r\"'«»“”(‘’":
        j -= 1
    return j < 0 or texte[j] in ".!?:;\n•…-–—*|"


# =============================================================== sources
def s_cog_communes(ctx):
    df = pd.read_csv(ctx.cache(), dtype=str)[["TYPECOM", "COM", "DEP", "REG", "LIBELLE", "COMPARENT"]]
    ecrire(ctx.id, df)
    return {"objets": len(df), **df["TYPECOM"].value_counts().to_dict()}


def s_cog_mouvements(ctx):
    df = pd.read_csv(ctx.cache(), dtype=str)
    df = df[(df.COM_AV != df.COM_AP) | (df.LIBELLE_AV.map(V.norm) != df.LIBELLE_AP.map(V.norm))]
    df = df[["MOD", "DATE_EFF", "TYPECOM_AV", "COM_AV", "LIBELLE_AV", "TYPECOM_AP", "COM_AP", "LIBELLE_AP"]]
    ecrire(ctx.id, df)
    return {"liens_succession": len(df)}


def s_geoapi_communes(ctx):
    df = pd.DataFrame(json.load(open(ctx.cache())))
    df = df[[c for c in ("code", "nom", "codeDepartement", "codeRegion", "population") if c in df]]
    ecrire(ctx.id, df)
    return {"objets": len(df)}


def s_geoapi_departements(ctx):
    df = pd.DataFrame(json.load(open(ctx.cache())))[["code", "nom", "codeRegion"]]
    ecrire(ctx.id, df); return {"objets": len(df)}


def s_geoapi_regions(ctx):
    df = pd.DataFrame(json.load(open(ctx.cache())))[["code", "nom"]]
    ecrire(ctx.id, df); return {"objets": len(df)}


def _geo_l93(ctx, colonnes):
    g = gpd.read_parquet(ctx.cache())
    emp = emprise_h3(g.geometry.representative_point().x, g.geometry.representative_point().y)
    g = g[colonnes + ["geometry"]].to_crs(2154)
    ecrire(ctx.id, g)
    return {"objets": len(g), "emprise_cellules_h3_r6": emp}



def _acquisitions():
    from . import sources_departements as SD
    return [json.load(open(p)) for p in sorted(SD.CACHE.glob("*/acquis.json"))]


def s_bdtopo_departements(ctx):
    """Communes, EPCI et toponymie BD TOPO acquis departement par departement (sources_departements.py) : l'index dit lesquels."""
    df = pd.DataFrame([{k: i.get(k, 0) for k in ("departement", "acquis_le", "communes", "epci", "toponymes", "toponymes_mer")}
                       for i in _acquisitions()])
    ecrire(ctx.id, df)
    return {"departements": len(df), "communes": int(df.communes.sum()), "epci": int(df.epci.sum()), "toponymes": int(df.toponymes.sum()),
            "toponymes_mer": int(df.toponymes_mer.sum())}


def _geo_l93_df(ctx, g, colonnes):
    rp = g.geometry.representative_point()
    emp = emprise_h3(rp.x, rp.y)
    g = g[colonnes + ["geometry"]].to_crs(2154)
    ecrire(ctx.id, g)
    return {"objets": len(g), "emprise_cellules_h3_r6": emp}



def s_ban_departements(ctx):
    """Index des voies, lieux-dits et anciennes communes de la BAN, departement par departement (l'adressier brut n'est pas garde)."""
    df = pd.DataFrame([{k: i[k] for k in ("departement", "acquis_le", "ban_voies", "ban_lieux_dits", "ban_anciennes_communes")}
                       for i in _acquisitions()])
    ecrire(ctx.id, df)
    return {"departements": len(df), "voies": int(df.ban_voies.sum()), "lieux_dits": int(df.ban_lieux_dits.sum()),
            "anciennes_communes": int(df.ban_anciennes_communes.sum())}


def s_osm_presets(ctx):
    presets = json.load(open(RACINE / "sources/osm_presets.json"))
    frp = json.load(open(RACINE / "sources/osm_translations_fr.json"))["fr"]["presets"]["presets"]
    lignes = []
    for pid, tr in frp.items():
        p = presets.get(pid, {})
        if p.get("searchable") is False or not tr.get("name"):
            continue
        lignes.append([pid, tr["name"], canon(p.get("tags", {})), ",".join(p.get("geometry", []))])
    df = pd.DataFrame(lignes, columns=["pid", "nom", "tags", "geometries"])
    ecrire(ctx.id, df); return {"objets": len(df)}



def s_bpe(ctx):
    z = zipfile.ZipFile(ctx.cache())
    nom = max((i for i in z.infolist() if i.filename.lower().endswith(".csv")), key=lambda i: i.file_size).filename
    df = pd.read_csv(z.open(nom), sep=";", dtype=str,
                     usecols=["DEPCOM", "DEP", "TYPEQU", "NOMRS", "SIRET", "LAMBERT_X", "LAMBERT_Y", "EPSG", "QUALITE_XY",
                              "TR_DIST_PRECISION", "DCIRIS"])
    ecrire(ctx.id, df)
    return {"objets": len(df), "fichier": nom, "colonnes": list(df.columns)}


def s_bpe_typequ(ctx):
    try:
        df = pd.read_csv(ctx.cache(), sep=";", dtype=str, encoding="utf-8")
    except UnicodeDecodeError:
        df = pd.read_csv(ctx.cache(), sep=";", dtype=str, encoding="latin-1")
    df = df[["TYPEQU", "LIB", "SDOM"]]
    ecrire(ctx.id, df); return {"objets": len(df)}


def s_prenoms(ctx):
    df = pd.read_csv(ctx.cache(), sep=";", dtype={"preusuel": str})
    df = df[~df.preusuel.fillna("_").str.startswith("_")].groupby("preusuel", as_index=False)["nombre"].sum()
    ecrire(ctx.id, df); return {"objets": len(df)}


def s_valeurs_nature(ctx):
    lignes = []
    for f in sorted(glob.glob(str(RACINE / ctx.d["source"]["detection"]["motif"]))):
        couche = Path(f).stem.replace("profil_bdtopo_", "")
        pr = json.load(open(f))
        for attr in ("nature", "nature_detaillee", "categorie", "nature_de_l_objet"):
            for val, n in pr.get("attributs", {}).get(attr, {}).get("valeurs", []):
                if isinstance(val, str):
                    lignes.append([couche, attr, val, n])
    df = pd.DataFrame(lignes, columns=["couche", "attribut", "valeur", "effectif"])
    ecrire(ctx.id, df); return {"objets": len(df), "couches": df.couche.nunique()}


def s_corpus(ctx):
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    # le sujet ecrit par geomind dans corpus (importer_corpus.py, subject_source = geomind) n'est pas relu : pas de boucle
    df = con.execute("select id as livrable_id, titre, cast(case when subject_source is distinct from 'geomind' then subject_code end as varchar) as subject_code, "
                     "cast(commanditaire_code as varchar) as commanditaire_code from livrables").df()
    n = con.execute("select count(*) from chunks").fetchone()[0]; con.close()
    ecrire(ctx.id, df)
    return {"livrables": len(df), "passages": n}


# =============================================================== compositions
def c_communes_france(ctx):
    cog = lire("insee.cog.communes"); cog = cog[cog.TYPECOM.isin(["COM", "ARM", "COMD", "COMA"])]
    api = lire("dinum.geoapi.communes")
    df = cog.merge(api[["code", "population"]], how="left", left_on="COM", right_on="code", indicator=True)
    df.loc[df.TYPECOM != "COM", "population"] = np.nan
    apparies = int(((df._merge == "both") & (df.TYPECOM == "COM")).sum())
    out = pd.DataFrame({"typecom": df.TYPECOM, "code": df.COM, "nom": df.LIBELLE, "nom_norm": df.LIBELLE.map(V.norm),
                        "dep": df.DEP, "reg": df.REG, "parent": df.COMPARENT, "population": df.population})
    ecrire(ctx.id, out)
    return {"objets": len(out), "communes": int((out.typecom == "COM").sum()), "appariees_par_pivot": apparies,
            "api_sans_cog": int(len(set(api.code) - set(cog.COM)))}


def c_territoires_fr(ctx):
    com = lire("c.communes_france"); dep = lire("dinum.geoapi.departements"); reg = lire("dinum.geoapi.regions")
    lmin = ctx.regles["communes_ignorees_territoire"]["longueur_min"]
    lignes = [[V.norm(p), "pays", V.norm(p), ""] for p in ctx.regles["pays"]]
    for r in reg.itertuples():
        lignes.append([V.norm(r.nom), "region", r.code, "|".join(dep[dep.codeRegion == r.code].code)])
    for r in dep.itertuples():
        lignes.append([V.norm(r.nom), "departement", r.code, r.code])
    c = com[(com.typecom == "COM") & (com.nom_norm.str.len() >= lmin)]
    var = ctx.regles["communes_ignorees_territoire"].get("variante_sans_article_initial")
    for r in c.itertuples():
        lignes.append([r.nom_norm, "commune", r.code, r.dep])
        mots = r.nom_norm.split()
        if var and mots[0] in V.ARTICLES and len(mots) - 1 >= var["mots_restants_min"]:
            lignes.append([" ".join(mots[1:]), "commune", r.code, r.dep])
    df = pd.DataFrame(lignes, columns=["forme", "niveau", "code", "deps"]).drop_duplicates()
    ecrire(ctx.id, df)
    return {"formes": int(df.forme.nunique()), **df.niveau.value_counts().to_dict()}


class UF:
    def __init__(self, n): self.p = list(range(n))
    def f(self, i):
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]; i = self.p[i]
        return i
    def u(self, a, b):
        a, b = self.f(a), self.f(b)
        if a != b: self.p[max(a, b)] = min(a, b); return True
        return False


PRIORITE_CAT = ["commune", "arrondissement_municipal", "epci"]



def _gazetteer_dep(dep):
    """Gazetteer d'un departement : communes, anciens noms, EPCI, toponymie, voies et lieux-dits BAN, unis par pivot puis par
    libelle et position. Renvoie (entrees, entites, noms lus en grammaire)."""
    from . import sources_departements as SD
    P = G["gaz_param"]; prec, marge = P["prec"], P["marge"]
    S = SD.charger(dep)
    com = P["com"]; com = com[com.dep == dep]
    poly = S["communes"].set_index("code_insee")
    mvt = P["mvt"]; mvt = mvt[mvt.COM_AP.str.startswith(dep) & mvt.COM_AP.isin(set(com.code))]
    E = []   # source, id_pivot, id_source, nom, categorie, role, x, y, insee, precision
    for r in com.itertuples():
        cat = "commune" if r.typecom == "COM" else "arrondissement_municipal" if r.typecom == "ARM" else "commune_deleguee"
        g = poly.geometry.get(r.code)
        pt = g.representative_point() if g is not None else None
        E.append(("insee.cog.communes", f"insee:{r.code}", f"insee:{r.typecom}:{r.code}", r.nom, cat, "principal",
                  pt.x if pt else np.nan, pt.y if pt else np.nan, r.code, None))
    for r in mvt.itertuples():
        E.append(("insee.cog.mouvements", f"insee:{r.COM_AP}", f"insee:mvt:{r.COM_AV}:{r.DATE_EFF}", r.LIBELLE_AV, "commune", "ancien",
                  np.nan, np.nan, r.COM_AP, None))
    for r in S["epci"].itertuples():
        pt = r.geometry.representative_point()
        E.append(("ign.bdtopo.departements", f"siren:{r.code_siren}", f"siren:{r.code_siren}", r.nom_officiel, "epci", "principal",
                  pt.x, pt.y, None, None))
    gram = []
    # toponymie_mer (rade, baie, anse : hors de toute commune) porte sa commune de rattachement, le point n'en donne aucune
    topo = S["toponymie"].assign(insee=None)
    mer = SD.CACHE / dep / "toponymie_mer.parquet"
    if mer.exists(): topo = pd.concat([topo, gpd.read_parquet(mer)], ignore_index=True)
    for r in topo.itertuples():
        if not isinstance(r.graphie_du_toponyme, str): continue
        E.append(("ign.bdtopo.departements", None, f"ign:{r.cleabs_de_l_objet}:{V.norm(r.graphie_du_toponyme)}", r.graphie_du_toponyme,
                  f"toponymie:{r.classe_de_l_objet}", "principal", r.geometry.x, r.geometry.y, r.insee if isinstance(r.insee, str) else None,
                  prec["ign"]))
        gram.append((r.graphie_du_toponyme, "bdtopo", r.classe_de_l_objet, r.nature_de_l_objet))
    ban = S["ban"]
    for r in ban[ban.type == "voie"].itertuples():
        E.append(("ban.departements", None, f"ban:voie:{r.code_insee}|{r.nom}", r.nom, "ban:voie", "principal", r.x, r.y,
                  r.code_insee, prec["ban"]))
    for r in ban[ban.type == "lieu_dit"].itertuples():
        E.append(("ban.departements", None, f"ban:ld:{r.code_insee}|{r.nom}", r.nom, "ban:lieu_dit", "principal", r.x, r.y,
                  r.code_insee, prec["ban"]))
    for r in ban[ban.type == "ancienne_commune"].itertuples():
        E.append(("ban.departements", f"insee:{r.code_insee}", f"ban:ac:{r.code_insee}", r.nom, "commune", "ancien", np.nan, np.nan,
                  r.code_insee, None))
    gram += [(n, "ban", "Voie", "voie") for n in ban[ban.type == "voie"].nom.unique()]
    gram += [(n, "ban", "Lieu-dit", "lieu-dit") for n in ban[ban.type == "lieu_dit"].nom.unique()]
    df = pd.DataFrame(E, columns=["source", "pivot", "id_source", "nom", "categorie", "role", "x", "y", "insee", "precision_m"])
    df["nom_norm"] = df.nom.map(V.norm)
    df = df[df.nom_norm.str.len() >= 3].reset_index(drop=True)
    uf = UF(len(df)); n_pivot = n_pos = 0
    for _, idx in df.dropna(subset=["pivot"]).groupby("pivot").groups.items():
        idx = list(idx)
        for j in idx[1:]: n_pivot += uf.u(idx[0], j)
    # meme libelle normalise + position (distance <= tolerance, ou point dans le polygone de la commune)
    for _, idx in df.groupby("nom_norm").groups.items():
        idx = list(idx)
        if len(idx) < 2: continue
        sous = df.loc[idx]
        for i in idx:
            ri = df.loc[i]
            if ri.categorie == "commune" and ri.role == "principal" and ri.insee in poly.index:
                g = poly.geometry[ri.insee]
                for j in idx:
                    rj = df.loc[j]
                    if j != i and pd.notna(rj.x) and rj.categorie not in PRIORITE_CAT and g.contains(Point(rj.x, rj.y)):
                        n_pos += uf.u(i, j)
        pts = sous.dropna(subset=["x"])
        pts = pts[~pts.categorie.isin(PRIORITE_CAT)]
        if len(pts) < 2: continue
        xy = pts[["x", "y"]].to_numpy(); pr = pts.precision_m.fillna(0).to_numpy(); ii = pts.index.to_numpy()
        for a in range(len(pts)):
            d = np.hypot(xy[a + 1:, 0] - xy[a, 0], xy[a + 1:, 1] - xy[a, 1])
            tol = np.maximum(pr[a + 1:], pr[a]) + marge
            for b in np.nonzero(d <= tol)[0]:
                n_pos += uf.u(ii[a], ii[a + 1 + b])
    df["groupe"] = [uf.f(i) for i in range(len(df))]
    rang = {c: k for k, c in enumerate(PRIORITE_CAT + ["commune_deleguee", "toponymie", "ban:lieu_dit", "ban:voie"])}
    def r_cat(c): return rang.get(c, rang["toponymie"]) if not c.startswith("toponymie") else rang["toponymie"]
    df["rang"] = df.categorie.map(r_cat) * 2 + (df.role != "principal")
    df = df.sort_values(["groupe", "rang"])
    tete = df.drop_duplicates("groupe").set_index("groupe")
    df["entite_id"] = df.groupe.map(lambda g: tete["pivot"][g] if pd.notna(tete["pivot"][g]) else tete["id_source"][g])
    # commune d'une entite sans code : predicat « dans » sur les limites BD TOPO (famille predicat)
    ent = df.groupby("entite_id").agg(nom=("nom", "first"), nom_norm=("nom_norm", "first"), categorie=("categorie", "first"),
                                      categories=("categorie", lambda s: "|".join(sorted(set(s)))), membres=("id_source", "size"),
                                      sources=("source", lambda s: "|".join(sorted(set(s)))), x=("x", "first"), y=("y", "first"),
                                      insee=("insee", "first")).reset_index()
    ent["insee_famille"] = np.where(ent.insee.notna(), "structure", None)
    manque = ent[ent.insee.isna() & ent.x.notna()]
    arbre = STRtree(poly.geometry.values); codes = poly.index.to_numpy()
    q = arbre.query([Point(a, b) for a, b in zip(manque.x, manque.y)], predicate="within")
    ent.loc[manque.index[q[0]], "insee"] = codes[q[1]]; ent.loc[manque.index[q[0]], "insee_famille"] = "predicat:dans"
    df = df.drop(columns=["groupe", "rang"]).assign(dep=dep); ent = ent.assign(dep=dep)
    gram = pd.DataFrame(gram, columns=["nom", "referentiel", "classe", "nature"]).assign(dep=dep)
    return df, ent, gram, {"fusions_pivot": n_pivot, "fusions_position_libelle": n_pos}


def mouvements_anciens_noms(mvt, com):
    """Mouvements du COG dont le libelle d'avant devient un ancien nom de la commune d'apres. Un libelle qui est encore le nom
    de la commune d'avant, sous son code, designe cette commune vivante : creation par detachement (Saint-Mandrier-sur-Mer,
    detachee de La Seyne-sur-Mer en 1950), retablissement, association ; il n'est pas un ancien nom de la commune d'apres."""
    com = com[com.typecom == "COM"]      # une commune deleguee garde son nom mais renvoie a sa commune nouvelle
    vivantes = {(str(c), str(n).lower()) for c, n in zip(com.code, com.nom)}
    garde = [(str(a), str(n).lower()) not in vivantes or str(a) == str(p) for a, n, p in zip(mvt.COM_AV, mvt.LIBELLE_AV, mvt.COM_AP)]
    return mvt[garde]


def c_gazetteer(ctx):
    """Gazetteer national, compile departement par departement (en parallele) puis uni : une entite presente dans plusieurs
    departements (EPCI interdepartemental) garde un seul identifiant et tous ses departements (colonne deps)."""
    import gc
    from . import sources_departements as SD
    ens, _, _ = charger()
    deps = sorted(lire("ign.bdtopo.departements").departement)
    G["gaz_param"] = {"com": lire("c.communes_france"), "mvt": mouvements_anciens_noms(lire("insee.cog.mouvements"), lire("c.communes_france")),
                      "marge": ctx.regles["identite_position_libelle"]["marge_m"],
                      "prec": {"ign": ens["ign.bdtopo.departements"]["source"]["precision_m"],
                               "ban": ens["ban.departements"]["source"]["precision_m"]}}
    gc.freeze()
    with mp.get_context("fork").Pool(min(NPROC, 32)) as pool:
        res = pool.map(_gazetteer_dep, deps, chunksize=1)
    gc.unfreeze()
    entr = pd.concat([r[0] for r in res], ignore_index=True)
    ent = pd.concat([r[1] for r in res], ignore_index=True)
    gram = pd.concat([r[2] for r in res], ignore_index=True)
    fus = collections.Counter()
    for r in res: fus.update(r[3])
    del res
    dup = ent[ent.entite_id.duplicated(keep=False)]
    deps_e = dict(zip(ent.entite_id, ent.dep))
    deps_e.update(dup.groupby("entite_id").dep.apply(lambda s: "|".join(sorted(set(s)))).to_dict())
    ent = ent.drop_duplicates("entite_id").drop(columns="dep"); ent["deps"] = ent.entite_id.map(deps_e)
    entr = entr.drop_duplicates(["entite_id", "source", "id_source", "nom"]).drop(columns="dep"); entr["deps"] = entr.entite_id.map(deps_e)
    gram = gram.drop_duplicates() if len(gram) else gram
    polys = gpd.GeoDataFrame(pd.concat([gpd.read_parquet(SD.CACHE / d / "communes.parquet") for d in deps], ignore_index=True),
                             crs=2154)[["code_insee", "nom_officiel", "population", "geometry"]].drop_duplicates("code_insee")
    ecrire(ctx.id, entr, ".entrees"); ecrire(ctx.id, ent); ecrire(ctx.id, polys, ".communes"); ecrire(ctx.id, gram, ".noms_grammaire")
    homs = ent.groupby("nom_norm").size()
    return {"departements": len(deps), "entrees": len(entr), "entites": len(ent), **dict(fus),
            "entites_interdepartementales": int(dup.entite_id.nunique()),
            "noms_portes_par_plusieurs_entites": int((homs > 1).sum()),
            "commune_par_structure": int((ent.insee_famille == "structure").sum()),
            "commune_par_predicat": int((ent.insee_famille == "predicat:dans").sum()),
            "communes_avec_limites": len(polys), "noms_lus_en_grammaire": len(gram)}


def c_classes(ctx):
    ex = ctx.regles["classes_exclues"]
    noeuds = []
    for r in lire("osm.id_presets").itertuples():
        if not r.pid.startswith(tuple(ex["prefixes_preset"])) and not r.pid.endswith(("-US-CA", "-DE-NL-BE-LU")):
            noeuds.append([f"osm:{r.pid}", "osm", r.nom])
    vn = lire("ign.bdtopo.valeurs_nature")
    for r in vn.drop_duplicates(["couche", "attribut", "valeur"]).itertuples():
        if V.norm(r.valeur) not in {V.norm(v) for v in ex["valeurs"]}:
            noeuds.append([f"bdtopo:{r.couche}:{r.attribut}={r.valeur}", "bdtopo", r.valeur])
    for r in lire("insee.bpe_typequ").itertuples():
        noeuds.append([f"bpe:{r.TYPEQU}", "bpe", r.LIB.capitalize()])
    n = pd.DataFrame(noeuds, columns=["noeud", "referentiel", "libelle"])
    formes = []
    for r in n.itertuples():
        variantes = {r.libelle} | ({p.strip() for p in re.split(r"[,/]", r.libelle)} if r.referentiel == "bpe" else set())
        for v in variantes:
            for f in V.pluriels(V.norm(v)):
                if len(f) >= 4 and not f.isdigit():
                    formes.append([f, r.noeud, r.referentiel])
    f = pd.DataFrame(formes, columns=["forme", "noeud", "referentiel"]).drop_duplicates()
    base = f.merge(f, on="forme"); base = base[(base.referentiel_x < base.referentiel_y)]
    ar = base[["noeud_x", "noeud_y"]].drop_duplicates().rename(columns={"noeud_x": "a", "noeud_y": "b"})
    ar["relation"] = "equivalent_par_libelle"; ar["statut"] = "a_valider"
    ecrire(ctx.id, n); ecrire(ctx.id, f, ".formes"); ecrire(ctx.id, ar, ".aretes")
    return {"noeuds": len(n), **{f"noeuds_{k}": v for k, v in n.referentiel.value_counts().items()}, "formes": int(f.forme.nunique()),
            "equivalences_par_libelle": len(ar),
            "equivalences_par_paire": {f"{a}-{b}": int(v) for (a, b), v in
                                       base.drop_duplicates(["noeud_x", "noeud_y"]).groupby(["referentiel_x", "referentiel_y"]).size().items()}}


def c_anti_lexique_prenoms(ctx):
    p = lire("insee.prenoms"); s = ctx.regles["prenoms"]["seuil_naissances"]
    df = pd.DataFrame({"forme": sorted({V.norm(x) for x in p[p.nombre >= s].preusuel})})
    ecrire(ctx.id, df); return {"formes": len(df)}


# ---------------------------------------------------------------- lecture : automates partages par fork
G = {}


def _maj(texte, idx, deb, motif):
    """'ok' : majuscule hors debut de phrase ; 'debut' : seulement en debut de phrase ; 'non' : aucune."""
    off, debut = 0, False
    for mot in motif.split(" "):
        if mot not in V.ARTICLES and not mot.isdigit():
            i = idx[deb + off]
            if texte[i].isupper():
                if not debut_de_phrase(texte, i): return "ok"
                debut = True
        off += len(mot) + 1
    return "debut" if debut else "non"


def _maj_hors(texte, idx, deb, motif, a, b):
    """Un mot significatif de motif (place en deb dans le texte normalise), hors de l'etendue [a, b), porte une majuscule
    hors debut de phrase."""
    off = 0
    for mot in motif.split(" "):
        p = deb + off
        if not (a <= p < b) and mot not in V.ARTICLES and not mot.isdigit():
            i = idx[p]
            if texte[i].isupper() and not debut_de_phrase(texte, i): return True
        off += len(mot) + 1
    return False


def _terr_lot(lot):
    A, L = G["A_terr"], G.get("A_loc_terr")
    par_doc = collections.defaultdict(collections.Counter); maj = collections.Counter(); mn = collections.Counter()
    for lid, texte, titre in lot:
        if not texte: continue
        t, idx = V.norm_map(texte)
        hits = [(fin - len(m), fin, m) for fin, m in A.iter(t)]
        longs = [(a, b) for a, b, _m in hits]
        locaux = [(fin - len(x), fin, x) for fin, x in L.iter(t)] if L else []
        for deb, fin, m in hits:
            if any(a <= deb and fin <= b and b - a > fin - deb for a, b in longs): continue  # incluse dans une forme plus longue
            # un nom local n'absorbe la forme que s'il est ecrit comme un nom hors d'elle (« Val de Loire », « Meteo France »),
            # pas une tournure (« en France », « a l'echelle », « en place »)
            if any(a <= deb and fin <= b and b - a > fin - deb and _maj_hors(texte, idx, a, x, deb, fin) for a, b, x in locaux): continue
            e = _maj(texte, idx, deb, m)
            if e == "non": mn[m] += 1; continue
            if e == "ok": maj[m] += 1
            par_doc[lid][m] += 5 if titre else 1
    return dict(par_doc), maj, mn


def automate_territoire(terr, locaux=()):
    """Automate des formes de territoires (pays, regions, departements, communes) ; renseigne G pour _terr_lot.
    locaux : noms locaux du gazetteer. Ceux qui contiennent une forme de territoire plus courte (Croix-Sainte contient Croix)
    forment un second automate : une forme incluse dans un nom plus long lui est rattachee et ne compte pas seule."""
    niv = collections.defaultdict(list)
    for r in terr.itertuples(): niv[r.forme].append((r.niveau, r.code, r.deps))
    A = ahocorasick.Automaton()
    for m in niv: A.add_word(" " + m + " ", m)
    A.make_automaton()
    L = ahocorasick.Automaton(); n = 0
    for nom in sorted(locaux):
        if " " in nom and any(len(m) < len(nom) for _f, m in A.iter(" " + nom + " ")):
            L.add_word(" " + nom + " ", nom); n += 1
    if n: L.make_automaton()
    G["A_terr"], G["niv_terr"], G["A_loc_terr"] = A, niv, (L if n else None)
    return niv


def compter_territoires(lot, nproc=None):
    """lot : [(document, texte, est_titre)] -> mentions de territoires par document, et comptes majuscule / minuscule."""
    res = PA.carte(_terr_lot, [lot[i::nproc] for i in range(nproc)] if nproc else [lot], len(lot))
    par_doc = collections.defaultdict(collections.Counter); cmaj = collections.Counter(); cmin = collections.Counter()
    for d, a, b in res:
        cmaj.update(a); cmin.update(b)
        for k, v in d.items(): par_doc[k].update(v)
    return par_doc, cmaj, cmin



def dep_du_code(code):
    """Departement d'un code de sujet du corpus : commune INSEE (5), etablissement UAI (8 : 0DD.. ou 97D..), commune suffixee."""
    c = str(code or "")
    if not c: return ""
    if len(c) == 8 and c[:3].isdigit(): return c[1:3] if c[0] == "0" else c[:3]
    c = c.split("_")[0]
    if len(c) == 5: return c[:3] if c.startswith("97") else c[:2]
    return ""



def classer_territoires(par_doc, meta, courant, locaux_dep, niv, R, population=None):
    """Statut territorial de chaque document et departements de son territoire. local : un departement porte le document
    (sujet du corpus, part majoritaire, ou titre) ; multi : des departements recoupes, aucun majoritaire ; national : des
    territoires sans departement recoupe, ou le seul pays ; indetermine : trop peu de mentions. meta : {document: (titre, sujet, commanditaire)} ;
    locaux_dep : {forme: departements ou elle nomme aussi un lieu local (non communal)}."""
    plp = R.get("priorite_lecture_locale")
    CS = (R.get("national_et_indetermine") or {}).get("commune_sure")
    corr = R["departements_du_territoire"].get("corroboration")

    def poids(lid, pressenti):
        w = collections.Counter(); pays = 0.0; titre_d = set()
        formes = collections.defaultdict(set); par_commune = set(); communes_sures = set()
        for m, n in sorted(par_doc.get(lid, {}).items()):  # ordre fixe : les sommes flottantes ne dependent plus de l'execution
            if m in courant: continue
            ent = niv[m]
            if pressenti and pressenti in locaux_dep.get(m, ()) and all(pressenti not in e[2].split("|") for e in ent) \
                    and not any(e[0] in ("pays", "region", "departement") for e in ent):
                continue
            if any(e[0] == "pays" for e in ent): pays += n; continue
            if CS and len(ent) == 1 and ent[0][0] == "commune":   # une seule commune de ce nom en France
                pop = (population or {}).get(ent[0][1]) or 0
                if pop >= (CS["population_min_si_nom_local_ailleurs"] if m in locaux_dep else CS["population_min"]):
                    communes_sures.update(d for d in ent[0][2].split("|") if d)
            for niveau, code, deps in ent:
                ds = [d for d in deps.split("|") if d]
                for d in ds:
                    w[d] += n / len(ent) / len(ds); formes[d].add(m)
                    if niveau == "commune": par_commune.add(d)
            if n >= R["poids_titre"]:
                for e in ent: titre_d |= {d for d in e[2].split("|") if d}
        return w, pays, titre_d, formes, par_commune, communes_sures

    def recoupe(d, formes, par_commune):
        """Un departement est recoupe par une commune nommee, ou par deux formes distinctes (« Nord » seul ne suffit pas)."""
        return not corr or (corr["une_commune_suffit"] and d in par_commune) or len(formes[d]) >= corr["formes_distinctes_min"]

    def principal(w): return max(w.items(), key=lambda kv: (kv[1], kv[0]))[0] if w else ""

    lignes = []; n_second = 0
    C, M = R["local"], R["multi"]
    RN = R.get("national_et_indetermine")
    for lid, (titre, subj, comm) in meta.items():
        w, pays, titre_d, formes, par_commune, sures = poids(lid, None)
        tot = sum(w.values()); p = principal(w)
        if plp and tot and w[p] / tot >= plp["part_pressentie_min"]:
            w, pays, titre_d, formes, par_commune, sures = poids(lid, p); n_second += 1
            tot = sum(w.values()); p = principal(w)
        sd = dep_du_code(subj)
        if sd: p = sd
        part = w[p] / tot if tot and p else 0.0
        deps_t = {d for d, x in w.items() if tot and x / tot >= R["departements_du_territoire"]["part_min"] and recoupe(d, formes, par_commune)}
        if sd or (tot >= C["mentions_min"] and part >= C["part_min"]) or (p in titre_d and part >= C["part_min_si_titre"]):
            st = "local"
        elif tot >= M["mentions_min"] and deps_t:
            st = "multi"      # plusieurs departements recoupes, aucun majoritaire : lu dans chacun
        elif tot >= M["mentions_min"] or pays:
            st = "national"   # des territoires, aucun departement recoupe (ou seulement le pays)
        else:
            st = "indetermine"
        if st == "multi" and p not in deps_t: p = max(deps_t, key=lambda d: (w[d], d)); part = w[p] / tot
        if st in ("national", "indetermine") and RN:
            # lu dans les departements de ses communes nommees sans ambiguite (et de son sujet du corpus) : un guide national
            # qui cite Lyon, Marseille et Rouen se lit dans le Rhone, les Bouches-du-Rhone et la Seine-Maritime
            deps_t = set(sures) | ({sd} if sd else set())
        deps_t = sorted(deps_t | ({p} if st == "local" else set()))
        lignes.append([lid, titre, st, p if st in ("local", "multi") else "", round(part, 3), round(tot, 1), round(pays, 1), "|".join(deps_t),
                       " ".join(f"{d}:{round(x, 1)}" for d, x in sorted(w.items(), key=lambda kv: (-kv[1], kv[0]))[:5]), subj, comm])
    df = pd.DataFrame(lignes, columns=["livrable_id", "titre", "statut", "departement_principal", "part", "poids_total", "poids_pays",
                                       "departements_territoire", "departements_principaux", "sujet_corpus", "commanditaire_corpus"])
    return df, n_second



def locaux_du_gazetteer(entr):
    """Noms locaux (non communaux) du gazetteer et leurs departements."""
    e = entr[~entr.categorie.isin(["commune", "arrondissement_municipal"])][["nom_norm", "deps"]].drop_duplicates()
    out = collections.defaultdict(set)
    for m, ds in zip(e.nom_norm, e.deps): out[m].update(ds.split("|"))
    return out


def c_territoire_documents(ctx):
    R = ctx.regles["territoire"]
    locaux_dep = locaux_du_gazetteer(gazetteer(".entrees"))
    niv = automate_territoire(lire("c.territoires_fr"), set(locaux_dep))
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    # sujet du corpus seulement s'il ne vient pas de geomind (sinon geomind relirait sa propre sortie comme une preuve)
    meta = {r[0]: r[1:] for r in con.execute("select id, titre, cast(case when subject_source is distinct from 'geomind' then subject_code end as varchar), cast(commanditaire_code as varchar) "
                                             "from livrables").fetchall()}
    rows = con.execute("select livrable_id, text from chunks").fetchall(); con.close()
    lot = [(l, m[0], True) for l, m in meta.items()] + [(l, t, False) for l, t in rows]
    del rows
    par_doc, cmaj, cmin = compter_territoires(lot, NPROC)
    del lot
    courant = {m for m in set(cmaj) | set(cmin) if cmin[m] > 2 * cmaj[m]}
    if not ES.apprend():  # espace qui n'apprend pas (un document seul) : noms courants publies par geomind
        courant = set(ME.parquet(REG / "index" / "c.territoire_documents.noms_courants.parquet").forme)
    if R.get("prenoms_exclus_pour_un_nom_d_un_mot"):
        prenoms = set(lire("c.anti_lexique_prenoms").forme)
        courant |= {m for m in niv if len(significatifs(m)) == 1 and m.split()[0] not in V.ARTICLES and significatifs(m)[0] in prenoms
                    and not any(e[0] in ("pays", "region", "departement") for e in niv[m])}
    com = lire("c.communes_france"); com = com[com.typecom == "COM"]
    df, n_second = classer_territoires(par_doc, meta, courant, locaux_dep, niv, R,
                                       dict(zip(com.code.astype(str), com.population.fillna(0))))
    ecrire(ctx.id, df)
    # appris sur le corpus et reutilise pour lire un texte isole (lire_texte.py)
    ecrire(ctx.id, pd.DataFrame({"forme": sorted(courant)}), ".noms_courants")
    ex = df.departements_territoire.str.split("|").explode(); ex = ex[ex != ""]
    return {"livrables": len(df), **df.statut.value_counts().to_dict(), "noms_de_territoire_ecartes": len(courant),
            "second_passage_lecture_locale": n_second, "departements_demandes": int(ex.nunique())}


def _stats_lot(lot):
    A, LEX = G["A_lec"], G["LEX"]
    ok = collections.Counter(); debut = collections.Counter(); mn = collections.Counter()
    for _rid, _lid, _p, texte in lot:
        if not texte: continue
        t, idx = V.norm_map(texte)
        for fin, m in A.iter(t):
            if not G["est_nom"][m]: continue
            e = _maj(texte, idx, fin - len(m), m)
            (ok if e == "ok" else debut if e == "debut" else mn)[m] += 1
    return ok, debut, mn


def _mentions_lot(lot):
    """Mentions candidates d'un lot de passages, plus longue forme d'abord. Un nom n'est candidat dans un document que s'il
    nomme quelque chose de son territoire (G["deps_docs"]), une commune (preuve d'un lieu hors territoire) ou un territoire :
    un lieu-dit d'ailleurs (« En France », « avenue Albert Einstein ») ne masque pas la forme plus courte qu'il contient."""
    A, est_nom, est_cl, acc = G["A_lec"], G["est_nom"], G["est_classe"], G["accepte_debut"]
    deps_docs, portee, admis = G.get("deps_docs"), G.get("portee", {}), G.get("admis_partout", set())
    vide = frozenset()
    out = []
    for rid, lid, page, texte in lot:
        if not texte: continue
        t, idx = V.norm_map(texte)
        dd = deps_docs.get(lid, vide) if deps_docs is not None else None
        cand = []
        for fin, m in A.iter(t):
            deb = fin - len(m)
            if est_nom[m] and dd is not None and m not in admis and not (portee.get(m, vide) & dd):
                if est_cl[m]: cand.append((deb, fin, m, "classe", ""))
                continue
            if est_nom[m]:
                e = _maj(texte, idx, deb, m)
                if e == "ok" or (e == "debut" and m in acc):
                    cand.append((deb, fin, m, "nom", e)); continue
            if est_cl[m]:
                cand.append((deb, fin, m, "classe", ""))
        cand.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
        pris = []
        for h in cand:
            if any(not (h[1] <= p[0] or h[0] >= p[1]) for p in pris): continue
            pris.append(h)
        for deb, fin, m, genre, e in pris:
            out.append((rid, lid, page, deb, fin, m, genre, e))
    return out



def lexique_lecture(entr_g, terr, formes_cl):
    """Lexique de lecture (noms du gazetteer national, territoires, formes de classes) et son automate ; renseigne G.
    Un nom porte toutes ses entites : la resolution les restreint au territoire du document."""
    e = entr_g[["nom_norm", "entite_id"]].drop_duplicates().sort_values(["nom_norm", "entite_id"])
    # un nom fait de seules initiales (« a c », « b r g m ») se lit comme un sigle, pas comme un lieu
    e = e[~e.nom_norm.map(lambda m: all(len(w) == 1 for w in m.split()))]
    gaz = {}
    for m, eid in zip(e.nom_norm, e.entite_id): gaz.setdefault(m, []).append(eid)
    tr = collections.defaultdict(list)
    for r in terr[terr.niveau.isin(["pays", "region", "departement"])].itertuples(): tr[r.forme].append((r.niveau, r.code))
    cl = collections.defaultdict(set)
    for r in formes_cl.itertuples(): cl[r.forme].add(r.noeud)
    LEX = {m: {"gaz": tuple(gaz.get(m, ())), "cfr": (), "terr": tr.get(m, []), "cl": cl.get(m, set())} for m in set(gaz) | set(tr) | set(cl)}
    A = ahocorasick.Automaton()
    for m in LEX: A.add_word(" " + m + " ", m)
    A.make_automaton()
    # portee d'un nom : departements de ses entites ; admis partout : territoires, et noms de communes (une commune citee hors du
    # territoire du document est une preuve, rejetee a la resolution)
    memo, portee = {}, collections.defaultdict(set)
    pd_ = entr_g[["nom_norm", "deps"]].drop_duplicates()
    for m, ds in zip(pd_.nom_norm, pd_.deps): portee[m].update(str(ds).split("|"))
    portee = {m: memo.setdefault(frozenset(v), frozenset(v)) for m, v in portee.items()}
    communes = set(entr_g[entr_g.categorie.isin(["commune", "arrondissement_municipal"]) & (entr_g.nom_norm.str.len() >= 4)].nom_norm)
    G.update(A_lec=A, LEX=LEX, est_nom={m: bool(v["gaz"] or v["terr"]) for m, v in LEX.items()},
             est_classe={m: bool(v["cl"]) for m, v in LEX.items()}, portee=portee, admis_partout=communes | set(tr))
    return LEX


def deps_entites(ent):
    """Departements de chaque entite du gazetteer (frozenset), pour restreindre un nom au territoire d'un document."""
    memo = {}
    return {e: memo.setdefault(d, frozenset(str(d).split("|"))) for e, d in zip(ent.index, ent.deps)}



def resoudre_mentions(mentions, terr_doc, LEX, courant, R, com, terr, cat, deps_ent, prenoms, personnes=None):
    """Resolution des mentions dans le territoire de leur document. mentions : sortie de _mentions_lot ;
    terr_doc : c.territoire_documents indexe par document ; deps_ent : departements de chaque entite ; personnes :
    {(passage, debut): indice} (personnes.py), mentions lues dans un nom de personne, rejetees."""
    personnes = personnes or {}
    st = terr_doc.statut.to_dict(); dt = terr_doc.departements_territoire.to_dict()
    grands = {r.forme for r in terr[terr.niveau.isin(["pays", "region", "departement"])].itertuples()}
    seuil = R["homonymes"]["population_ville_dominante"]
    villes = collections.defaultdict(set)
    for r in com[(com.typecom == "COM") & (com.population >= seuil)].itertuples(): villes[r.nom_norm].add(r.dep)
    prefixes = [V.norm(p) for p in R["organismes"]["prefixes"]]
    techniques = {V.norm(w) for w in R["mots_courants"]["termes_techniques"]}
    vide = frozenset(); memo_deps = {}
    lignes = []
    for rid, lid, page, deb, fin, m, genre, e in mentions:
        statut, raison, resol, categ, ncand = "retenu", "", "", "", 0
        if genre == "classe":
            cl = sorted(LEX[m]["cl"]); resol, categ, ncand = "|".join(cl[:5]), "classe", len(cl)
        else:
            x = LEX[m]
            deps_doc = memo_deps.get(lid)
            if deps_doc is None:
                deps_doc = memo_deps[lid] = frozenset(d for d in (dt.get(lid) or "").split("|") if d)
            gaz = [g for g in x["gaz"] if deps_ent.get(g, vide) & deps_doc]
            majeurs = [g for g in gaz if cat[g] in PRIORITE_CAT]; mineurs = [g for g in gaz if g not in majeurs]
            sig = significatifs(m); s = " ".join(sig)
            tx = x["terr"] or (LEX[s]["terr"] if s != m and s in LEX else [])
            if m in courant:
                statut, raison = "rejete", "mot_courant"
            elif m in techniques or s in techniques:
                statut, raison = "rejete", "terme_technique"
            elif (rid, deb) in personnes:
                statut, raison = "rejete", "personne:" + personnes[(rid, deb)]
            elif any(m == p or m.startswith(p + " ") for p in prefixes):
                statut, raison, categ = "retenu", "organisme", "organisme"; resol = "|".join(gaz[:3]); ncand = len(gaz)
            elif tx:
                # « le Var », « la Corse » : l'article ne fait pas d'un territoire un toponyme homonyme
                resol = "|".join(f"{a}:{b}" for a, b in tx); categ = f"territoire:{tx[0][0]}"; ncand = len(tx)
            elif majeurs:
                resol = "|".join(majeurs); ncand = len(majeurs); categ = cat[majeurs[0]]
            elif mineurs:
                if len(sig) == 1 and m.split()[0] not in V.ARTICLES and sig[0] in prenoms and R["prenoms"]["garde_article"]:
                    statut, raison = "rejete", "prenom"
                elif m in grands or s in grands or (villes.get(m, vide) | villes.get(s, vide)) - deps_doc:
                    statut, raison = "rejete", "homonyme_exterieur"
                else:
                    resol, categ, ncand = "|".join(mineurs[:5]), cat[mineurs[0]], len(mineurs)
            elif cv := [g for g in x["gaz"] if cat[g] in ("commune", "arrondissement_municipal")]:
                # une ville dominante au nom unique en France reste un lieu certain hors du territoire du document
                vd = villes.get(m) or villes.get(s) or vide
                if len(cv) == 1 and len(vd) == 1 and R["homonymes"]["ville_dominante_hors_territoire"]:
                    resol, categ, ncand = cv[0], "commune_hors_territoire", 1
                else:
                    statut, raison = "rejete", "commune_hors_territoire"
            else:
                statut, raison = "rejete", "sans_candidat"
        lignes.append([rid, lid, page, deb, fin, m, genre, e, statut, raison, resol, categ, ncand, st.get(lid)])
    return pd.DataFrame(lignes, columns=["passage", "livrable_id", "page", "debut", "fin", "motif", "genre", "majuscule", "statut", "raison",
                                         "resolution", "categorie", "n_candidats", "statut_document"])



LUS = ("local", "multi", "national", "indetermine")   # statuts lus (regle territoire.statuts_lus) : tout le corpus a texte


def documents_lus(terr_doc):
    return [l for l, s in terr_doc.statut.items() if s in LUS]


def c_lecture(ctx):
    import gc
    R = ctx.regles
    terr_doc = lire("c.territoire_documents").set_index("livrable_id")
    ent_g = gazetteer().set_index("entite_id")
    entr_g = gazetteer(".entrees")
    com = lire("c.communes_france"); terr = lire("c.territoires_fr")
    formes_cl = lire("c.classes", ".formes")
    prenoms = set(lire("c.anti_lexique_prenoms").forme)
    LEX = lexique_lecture(entr_g, terr, formes_cl)
    del entr_g
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    rows = con.execute("select c.rowid, c.livrable_id, c.page, c.text from chunks c").fetchall()
    con.close()
    gc.freeze()
    # passe 1 : statistiques majuscule / minuscule sur tout le corpus
    res = PA.carte(_stats_lot, [rows[i::NPROC] for i in range(NPROC)], len(rows))
    ok, debut, mn = collections.Counter(), collections.Counter(), collections.Counter()
    for a, b, c in res: ok.update(a); debut.update(b); mn.update(c)
    ratio, smax = R["mots_courants"]["ratio_minuscule_sur_majuscule"], R["mots_courants"]["mots_significatifs_max"]
    courant = {m for m in set(ok) | set(debut) if mn[m] > ratio * ok[m] and len(significatifs(m)) <= smax}
    G["accepte_debut"] = {m for m in debut if ok[m] > 0 and m not in courant}
    if not ES.apprend():  # espace qui n'apprend pas (un document seul) : mots courants publies par geomind
        mc = ME.parquet(REG / "index" / "c.lecture.mots_courants.parquet")
        courant, G["accepte_debut"] = set(mc[mc.type == "mot_courant"].forme), set(mc[mc.type == "accepte_en_debut_de_phrase"].forme)
    # passe 2 : mentions dans les livrables dont le territoire nomme un departement
    lus = set(documents_lus(terr_doc))
    G["deps_docs"] = {l: frozenset(x for x in (d or "").split("|") if x) for l, d in terr_doc.departements_territoire.items() if l in lus}
    rows2 = [r for r in rows if r[1] in lus]
    del rows
    res = PA.carte(_mentions_lot, [rows2[i::NPROC] for i in range(NPROC)], len(rows2))
    gc.unfreeze()
    mentions = [m for lot in res for m in lot]
    # resolution, dans le territoire du document
    from . import personnes as PE
    X = PE.Personnes(R["personnes"], prenoms, com.nom_norm, terr.forme, lire("c.grammaire_noms").tete)
    pers = X.marquer(mentions, {r[0]: r[3] for r in rows2})
    df = resoudre_mentions(mentions, terr_doc, LEX, courant, R, com, terr, ent_g.categorie.to_dict(), deps_entites(ent_g), prenoms, pers)
    ecrire(ctx.id, df)
    # appris sur le corpus et reutilise pour lire un texte isole (lire_texte.py)
    ecrire(ctx.id, pd.DataFrame({"forme": sorted(courant) + sorted(G["accepte_debut"]),
                                 "type": ["mot_courant"] * len(courant) + ["accepte_en_debut_de_phrase"] * len(G["accepte_debut"])}),
           ".mots_courants")
    noms = df[df.genre == "nom"]
    ret = noms[noms.statut == "retenu"]
    return {"documents_lus": len(lus), "passages_lus": len(rows2), "mentions": len(df), "mentions_classes": int((df.genre == "classe").sum()),
            "noms_retenus": len(ret), "noms_retenus_documents_locaux": int((ret.statut_document == "local").sum()),
            "noms_rejetes_par_raison": noms[noms.statut == "rejete"].raison.value_counts().to_dict(),
            "noms_retenus_par_categorie": ret.categorie.str.split(":").str[0].value_counts().to_dict(),
            "noms_retenus_ambigus": int((ret.n_candidats > 1).sum()), "organismes": int((ret.raison == "organisme").sum()),
            "debut_de_phrase_acceptes": int((ret.majuscule == "debut").sum()), "mots_courants": len(courant)}


def _regex_expression(expr):
    """Partie de l'expression qui precede la case {X}, normalisee ; {N} devient un nombre."""
    prefixe = expr.split("{X}")[0]
    corps = r" (\d+(?: \d+)?) ".join(V.norm(p) for p in prefixe.split("{N}"))
    return re.compile(" " + re.sub(" +", " ", corps).strip() + " ")


def c_predicats_textuels(ctx):
    _, _, preds = charger()
    motifs = []
    for p in preds:
        for ex in p["expressions"]:
            if "{Y}" in ex:
                motifs.append((p["id"], ex, re.compile(r" entre (?P<x>[a-z0-9 ]{2,60}?) et ")))
            else:
                motifs.append((p["id"], ex, _regex_expression(ex)))
    lec = lire("c.lecture"); lec = lec[lec.statut == "retenu"]
    par_passage = {k: g.sort_values("debut")[["debut", "categorie", "motif", "genre"]].to_numpy() for k, g in lec.groupby("passage")}
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    con.execute("create temp table p as select unnest(?) as rid", [sorted(par_passage) + []])
    terr = lire("c.territoire_documents"); ids = documents_lus(terr.set_index("livrable_id"))
    con.execute("create temp table d as select unnest(?) as livrable_id", [ids])
    rows = con.execute("select c.rowid, c.livrable_id, c.text from chunks c join d using(livrable_id)").fetchall(); con.close()
    compte = collections.Counter(); ancres = collections.Counter(); ech = []; rnd = random.Random(5)
    for rid, lid, texte in rows:
        if not texte: continue
        t, idx = V.norm_map(texte)
        ments = par_passage.get(rid, np.empty((0, 4), dtype=object))
        for pid, ex, rx in motifs:
            for mo in rx.finditer(t):
                fin = mo.end() - 1
                suivantes = [m for m in ments if fin - 1 <= m[0] <= fin + 40]
                if pid == "entre":
                    ok = len([m for m in ments if mo.start() <= m[0] <= mo.end() + 40]) >= 2
                    genre = "deux_ancres" if ok else "sans_ancre"
                else:
                    genre = ("ancre_" + ("classe" if suivantes[0][3] == "classe" else "nom")) if suivantes else "sans_ancre"
                compte[(pid, ex)] += 1; ancres[(pid, genre)] += 1
                if rnd.random() < 0.02 and len(ech) < 400:
                    a, b = idx[max(mo.start(), 0)], idx[min(fin + 60, len(idx) - 1)]
                    ech.append([pid, ex, genre, suivantes[0][2] if len(suivantes) else "", lid, " ".join(texte[max(0, a - 60):b].split())])
    C = pd.DataFrame([[p, e, n] for (p, e), n in compte.items()], columns=["predicat", "expression", "occurrences"]).sort_values("occurrences", ascending=False)
    An = pd.DataFrame([[p, g, n] for (p, g), n in ancres.items()], columns=["predicat", "ancre", "occurrences"])
    ecrire(ctx.id, C); ecrire(ctx.id, An, ".ancres")
    pd.DataFrame(ech, columns=["predicat", "expression", "ancre", "motif_ancre", "livrable_id", "contexte"]).to_csv(
        SORTIE / "echantillon_predicats_textuels.csv", sep=";", index=False)
    tot = An.groupby("ancre").occurrences.sum().to_dict()
    return {"passages": len(rows), "occurrences": int(C.occurrences.sum()), "expressions_rencontrees": len(C), "par_ancre": tot,
            "par_predicat": C.groupby("predicat").occurrences.sum().sort_values(ascending=False).to_dict()}


# =============================================================== grammaire des noms et composition (module grammaire.py)
def s_service(ctx):
    """Un service interrogeable n'est pas copie : son index dit comment l'interroger (cles et requetes types)."""
    it = ctx.d["interrogation"]
    rq = pd.DataFrame([{"requete": n, "but": r["but"], "couche_ou_chemin": r.get("couche") or r.get("chemin"), "resultat": r["resultat"],
                        "parametres": canon(r.get("parametres", {})), "champs_lus": canon(r.get("lit", {}).get("champs", {}))}
                       for n, r in it["requetes"].items()])
    cl = pd.DataFrame(it.get("cles", []))
    ecrire(ctx.id, rq); ecrire(ctx.id, cl.astype(str), ".cles")
    return {"requetes": len(rq), "cles": len(cl), "protocole": it["protocole"]}


def c_qualification_services(ctx):
    from . import interroger as IQ
    ens = charger()[0]
    tests, lignes, totaux = ctx.d["composition"]["parametres"]["tests"], [], {}
    for t in tests:
        rep = IQ.executer(ens[t["service"]], t["requete"], cache=False, **t["params"])
        total = rep["total"] if rep["total"] is not None else (len(rep["lignes"]) if rep["http"] == 200 and not rep["erreur"] else None)
        totaux[t["id"]] = total
        a, ok, motifs = t["attendu"], rep["http"] == 200 and not rep["erreur"], []
        noms = [V.norm(str(l.get("nom") or "")) for l in rep["lignes"]]
        if ok and "total_min" in a and not (total is not None and total >= a["total_min"]): ok = False; motifs.append(f"total {total} < {a['total_min']}")
        if ok and "total_max" in a and not (total is not None and total <= a["total_max"]): ok = False; motifs.append(f"total {total} > {a['total_max']}")
        if ok and "contient" in a and not any(V.norm(a["contient"]) in n for n in noms): ok = False; motifs.append(f"aucun nom ne contient {a['contient']!r}")
        if ok and "champ_egal" in a:
            for k, v in a["champ_egal"].items():
                if not any(str(l.get(k)) == v for l in rep["lignes"]): ok = False; motifs.append(f"aucun {k} = {v}")
        if ok and "premier_commence_par" in a:
            for k, v in a["premier_commence_par"].items():
                if not (rep["lignes"] and str(rep["lignes"][0].get(k) or "").startswith(tuple(v))):
                    ok = False; motifs.append(f"premier {k} = {rep['lignes'][0].get(k) if rep['lignes'] else None} ne commence pas par {v}")
        if ok and "compare_a" in a and totaux.get(a["compare_a"]) != total: ok = False; motifs.append(f"total {total} != {a['compare_a']} ({totaux.get(a['compare_a'])})")
        if ok and "different_de" in a and totaux.get(a["different_de"]) == total: ok = False; motifs.append(f"total {total} == {a['different_de']}")
        if a.get("echec_attendu") and rep["http"] == 200:
            ok, motifs = (not ok), (["limite connue reproduite : " + " ; ".join(motifs)] if not ok else ["la limite connue n'apparait plus"])
        lignes.append({"test": t["id"], "service": t["service"], "requete": t["requete"], "qualifie": t["qualifie"], "params": canon(t["params"]),
                       "conforme": ok, "ecart": " ; ".join(motifs) or (rep["erreur"] or ""), "http": rep["http"], "ms": rep["ms"], "total": total,
                       "premiers": " | ".join(str(l.get("nom")) + (f" [{l.get('classe') or l.get('nature') or ''}]" if (l.get('classe') or l.get('nature')) else "")
                                              for l in rep["lignes"][:4])[:400]})
    df = pd.DataFrame(lignes)
    ecrire(ctx.id, df)
    return {"tests": len(df), "conformes": int(df.conforme.sum()), "ecarts": df[~df.conforme].test.tolist()}


def c_grammaire_noms(ctx): return GR.c_grammaire_noms(ctx, lire, ecrire, charger()[0])


def c_grammaire_interrogee(ctx):
    from . import grammaire_interrogee as GI
    ens, _, preds = charger()
    return GI.c_grammaire_interrogee(ctx, lire, ecrire, ens, preds)


def c_descripteurs(ctx):
    from . import descripteurs as DS
    ens = charger()[0]
    lignes = []
    for i in ctx.d["composition"]["entrees"]:
        p = chemin_manifeste(i)
        lig, _ = DS.decrire(ens[i], json.load(open(p)) if p.exists() else {}, IDX / f"{i}.parquet")
        lignes.append(lig)
    df = pd.DataFrame(lignes)
    ecrire(ctx.id, df)
    return {"ensembles": len(df), "exportables": int(df.exportable.sum()),
            "non_exportables": df[~df.exportable].raison.str.split(" :").str[0].value_counts().to_dict(),
            "ecarts_de_declaration": int(df.raison.str.startswith("ecart").sum()), "libelles_devines": int(df.libelle_devine.sum())}


def c_contextes(ctx):
    from . import contextes as CX
    L = lire("c.lecture")
    C = CX.calculer(L, NPROC)
    ecrire(ctx.id, C)
    return {"mentions": len(C), "passages": int(C.passage.nunique()), "livrables": int(C.livrable_id.nunique()),
            "sur_ligne_repetee_3_fois_ou_plus": int((C.repetitions_ligne >= 3).sum())}


def c_composition(ctx): return GR.c_composition(ctx, lire_lecture, ecrire, NPROC, documents_lus)


c_grammaire_noms.source_liee = c_composition.source_liee = inspect.getsource(GR)
c_contextes.source_liee = sources_liees("contextes")
c_descripteurs.source_liee = (PAQUET / "descripteurs.py").read_text() + (PAQUET / "contrats" / "referentiel-table.schema.json").read_text()
c_territoire_documents.source_liee = "".join(inspect.getsource(f) for f in (automate_territoire, compter_territoires, classer_territoires,
                                                                             _terr_lot, _maj, _maj_hors, significatifs, dep_du_code,
                                                                             locaux_du_gazetteer))
c_lecture.source_liee = "".join(inspect.getsource(f) for f in (lexique_lecture, deps_entites, resoudre_mentions, _stats_lot, _mentions_lot,
                                                                _maj, significatifs, debut_de_phrase, documents_lus)) + sources_liees("personnes")
c_gazetteer.source_liee = inspect.getsource(_gazetteer_dep) + (PAQUET / "sources_departements.py").read_text()
s_bdtopo_departements.source_liee = s_ban_departements.source_liee = inspect.getsource(_acquisitions)
c_qualification_services.source_liee = (PAQUET / "interroger.py").read_text()
c_grammaire_interrogee.source_liee = sources_liees("grammaire_interrogee", "interroger")


class GazetteerDuDocument:
    """Vue du gazetteer national restreinte au territoire d'un document : get(forme) -> entites de ses departements."""

    def __init__(self, gaz, deps_ent, deps_docs):
        self.gaz, self.deps_ent, self.deps_docs = gaz, deps_ent, deps_docs

    def __call__(self, lid):
        d = self.deps_docs.get(lid, frozenset()); g, de = self.gaz, self.deps_ent

        class Vue:
            def get(self, m, defaut=()):
                return [e for e in g.get(m, ()) if de.get(e, frozenset()) & d] or list(defaut)
        return Vue()


def vocabulaire_du_corpus():
    """Mots (normalises comme les noms du gazetteer) des passages et des titres du corpus de l'espace."""
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    mots = set()
    for (t,) in con.execute("select text from chunks union all select titre from livrables").fetchall():
        mots.update(V.norm(t or "").split())
    con.close()
    # la lecture peut chercher des mots absents du texte : l'article contracte qu'elle restitue (« crues du Gapeau » -> le gapeau)
    # et la forme developpee d'une abreviation (« St » -> saint)
    R = charger()[1]["cles_de_lecture"]
    mots |= set(R["articles_contractes"].values())
    mots |= {v for a, v in R["abreviations"].items() if a in mots}
    return mots


def gazetteer(suffixe=""):
    """c.gazetteer (ou sa table .entrees) lu par la chaine de lecture. Un espace qui le demande (espace.json : gazetteer = texte ;
    un document lu seul) ne lit que les entrees dont tous les mots figurent dans le texte de son corpus, et leurs entites :
    l'automate de lecture ne trouve que des noms ecrits dans le texte, homonymes de toute la France compris, le resultat est
    donc le meme pour quelques Mo au lieu de 7 Go. Les autres espaces lisent le gazetteer entier."""
    if not ES.index_interroges() or suffixe not in ("", ".entrees"): return lire("c.gazetteer", suffixe)
    if "gazetteer_texte" not in G:
        mots = vocabulaire_du_corpus()
        E = entrees_du_texte(IDX / "c.gazetteer.entrees.parquet", mots)
        N = lignes_des_entites(IDX / "c.gazetteer.parquet", set(E.entite_id.dropna()))
        G["gazetteer_texte"] = {".entrees": E, "": N}
    return G["gazetteer_texte"][suffixe].copy()


def _table_arrow(chemin):
    """Table Arrow d'un index, gardee en memoire par le lecteur (memoire.py) ; relue a chaque appel sinon."""
    import pyarrow.parquet as pq
    return ME.selon([chemin], "table_arrow", lambda: pq.read_table(chemin))


def _mots_des_noms(chemin):
    """Pour la colonne nom_norm d'un index : (mots de tous les noms a plat, rang du nom de chaque mot, noms reguliers). Un
    nom regulier est fait de mots ASCII separes par une espace : son decoupage par l'espace est celui de str.split()."""
    import pyarrow.compute as pc
    def calculer():
        col = _table_arrow(chemin)["nom_norm"]
        regulier = np.asarray(pc.match_substring_regex(col, r"^[\x21-\x7e]+( [\x21-\x7e]+)*$").fill_null(False))
        listes = pc.split_pattern(col, " ")
        return pc.list_flatten(listes), np.asarray(pc.list_parent_indices(listes)), regulier
    return ME.selon([chemin], "mots_des_noms", calculer)


def entrees_du_texte(chemin, mots):
    """Entrees du gazetteer dont tous les mots du nom sont dans mots (le vocabulaire du corpus), dans l'ordre de l'index.
    Filtre vectorise sur les noms reguliers ; un nom irregulier (espaces doubles, blancs en tete) est verifie comme le fait
    str.split(), apres le filtre sur son premier mot."""
    import pyarrow as pa
    import pyarrow.compute as pc
    T = _table_arrow(chemin)
    plat, parents, regulier = _mots_des_noms(chemin)
    hors = np.bincount(parents[~np.asarray(pc.is_in(plat, value_set=pa.array(sorted(mots), pa.string())).fill_null(False))],
                       minlength=T.num_rows)
    garde = regulier & (hors == 0)
    irreguliers = np.flatnonzero(~regulier & np.asarray(pc.is_valid(T["nom_norm"])))
    if len(irreguliers):
        noms = T["nom_norm"].take(pa.array(irreguliers)).to_pylist()
        for k, m in zip(irreguliers, noms):
            garde[k] = m.split(" ", 1)[0] in mots and all(w in mots for w in m.split())
    return T.filter(pa.array(garde)).to_pandas()


def lignes_des_entites(chemin, ids):
    """Lignes de l'index dont entite_id est dans ids, dans l'ordre de l'index."""
    import pyarrow as pa
    import pyarrow.compute as pc
    T = _table_arrow(chemin)
    return T.filter(pc.is_in(T["entite_id"], value_set=pa.array(sorted(ids), pa.string())).fill_null(False)).to_pandas()


def lire_lecture(id_, suffixe="", geo=False):
    """lire() de la chaine de lecture : le gazetteer passe par gazetteer() (restreint au texte quand l'espace le demande)."""
    return gazetteer(suffixe) if id_ == "c.gazetteer" and not geo else lire(id_, suffixe, geo)


def territoires_des_documents():
    t = lire("c.territoire_documents")
    return {l: frozenset(x for x in (d or "").split("|") if x) for l, d in zip(t.livrable_id, t.departements_territoire)}


def gazetteer_utile(M, O, R):
    """Entites du gazetteer que la convergence peut regarder : resolutions des mentions et des objets composes, et candidats
    des mentions rejetees reprises (par leur forme). Renvoie (entites, {forme: entites})."""
    from . import convergence as CV
    entr = gazetteer(".entrees")
    reprises = set(M[(M.statut != "retenu") & M.raison.isin(R["reprise"]["raisons"])].motif)
    e = entr[entr.nom_norm.isin(reprises)][["nom_norm", "entite_id"]].drop_duplicates().sort_values(["nom_norm", "entite_id"])
    gaz = {}
    for m, eid in zip(e.nom_norm, e.entite_id): gaz.setdefault(m, []).append(eid)
    ids = {i for r in M.resolution.dropna() for i in CV.ids_de(r)} | {i for r in O.resolution.dropna() for i in CV.ids_de(r)} | set(e.entite_id)
    ent = gazetteer().set_index("entite_id")
    return ent[ent.index.isin(ids)], gaz


def converger_corpus(ctx, lecture):
    """Convergence du corpus sur un index de lecture (premiere passe c.lecture, seconde passe c.relecture)."""
    from . import convergence as CV
    R = ctx.regles["convergence"]
    M, O = lire(lecture), lire("c.composition")
    ent, gaz = gazetteer_utile(M, O, R)
    lieux = CV.Lieux(ent, lire("c.gazetteer", ".communes", geo=True), R)
    vue = GazetteerDuDocument(gaz, deps_entites(ent), territoires_des_documents())
    A = R["appuis_de_classe"]
    classes = classes_apprises(A) if lecture == "c.relecture" and A.get("actif") else None
    C, T = CV.converger(M, O, lieux, vue, R, nproc=NPROC, classes=classes)
    ecrire(ctx.id, C); ecrire(ctx.id, T, ".territoire_communal")
    return C, T


def classes_apprises(A):
    """Classes apprises a la premiere passe (c.patrons) pour les appuis de classe de la seconde : part de chaque classe trouvee
    par signature de compose sur le corpus (signatures vues dans assez de documents), et observations etablies de chaque
    document (passage, position, signature, classe)."""
    if not (IDX / "c.patrons.parquet").exists():
        raise DO.DonneesAbsentes("c.patrons : seul son manifeste est installe ; appuis_de_classe actif demande ses donnees")
    P = lire("c.patrons")
    P = P[(P.famille == "compose") & (P.documents >= A["documents_min_patron"])]
    prior = {}
    for s, ct in zip(P.signature, P.classes_trouvees):
        n = {}
        for x in str(ct or "").split(" | "):
            k, _, v = x.rpartition(":")
            if k and v.isdigit(): n[k] = int(v)
        tot = sum(n.values())
        if tot: prior[s] = {k: v / tot for k, v in n.items()}
    O = lire("c.patrons", ".observations")
    O = O[(O.famille == "compose") & O.succes.astype(bool) & (O.classe.fillna("") != "")]
    obs = collections.defaultdict(list)
    for d, p, q, s, k in zip(O.document.astype(str), O.passage, O.position, O.signature, O.classe):
        obs[d].append((int(p), int(q), s, k))
    return {"prior": prior, "obs": dict(obs)}


def c_convergence(ctx):
    C, T = converger_corpus(ctx, "c.lecture")
    return {"mentions_evaluees": len(C), **{f"convergence_{k}": int(v) for k, v in C.convergence.value_counts().items()},
            "documents_avec_territoire_communal": int(T.livrable_id.nunique()),
            "iterations_max_atteintes": int(C.iteration.max()) if len(C) else 0}


c_convergence.source_liee = (PAQUET / "convergence.py").read_text() + "".join(inspect.getsource(f) for f in (
    converger_corpus, GazetteerDuDocument, territoires_des_documents, gazetteer_utile, deps_entites, classes_apprises))


def c_relecture(ctx):
    """Seconde passe : la lecture du corpus relue avec les cles apprises du plan de la premiere passe (le cycle
    lecture -> convergence -> patrons -> cles est rompu par la passe, pas cache)."""
    from . import cles_lecture as CL
    R = ctx.regles["cles_de_lecture"]
    M = lire("c.lecture")
    entr = gazetteer(".entrees"); ent = gazetteer().set_index("entite_id")
    com = lire("c.communes_france"); terr = lire("c.territoires_fr")
    LEX = lexique_lecture(entr, terr, lire("c.classes", ".formes"))
    del entr
    REF = CL.Referentiels(LEX, com, ent.categorie.to_dict(), CL.familles_lecture(R), R["formes_courtes_max"], V.ARTICLES, R["population_ville_dominante"],
                          deps_ent=deps_entites(ent), deps_docs=territoires_des_documents())
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    con.execute("create temp table p as select unnest(?) as rid", [sorted({int(p) for p in M.passage})])
    rows = con.execute("select c.rowid, c.livrable_id, c.page, c.text from chunks c join p on c.rowid = p.rid").fetchall()
    con.close()
    tx = {r[0]: (r[1], r[2], r[3], *V.norm_map(r[3])) for r in rows if r[3]}
    M2, J = CL.appliquer(tx, M, lire("c.cles_de_lecture"), REF, _maj, R)
    ecrire(ctx.id, M2); ecrire(ctx.id, J, ".applications")
    return {"mentions": len(M2), "applications": len(J), **{f"cle_{k}": int(v) for k, v in J.effet.value_counts().items()}}


c_relecture.source_liee = (PAQUET / "cles_lecture.py").read_text() + "".join(inspect.getsource(f) for f in (
    lexique_lecture, deps_entites, territoires_des_documents))


def c_convergence_relue(ctx):
    C, T = converger_corpus(ctx, "c.relecture")
    return {"mentions_evaluees": len(C), **{f"convergence_{k}": int(v) for k, v in C.convergence.value_counts().items()},
            "documents_avec_territoire_communal": int(T.livrable_id.nunique())}


c_convergence_relue.source_liee = c_convergence.source_liee


def observations_corpus(X, O, conv, R):
    """Patrons observes dans le corpus : contextes (c.contextes), composes (c.composition), convergence (etabli ou non)."""
    from . import patrons as PT
    X = X.assign(livrable_id=X.livrable_id.astype(str)); O = O.assign(livrable_id=O.livrable_id.astype(str))  # identifiant = texte
    conv = {(int(p), int(d)): v for (p, d), v in conv.items()}
    noms = X[X.strate != "classe"]
    par_doc_o = dict(tuple(O.groupby("livrable_id")))
    par_doc_n = dict(tuple(noms.groupby("livrable_id", sort=False)))   # un regroupement, pas un filtre par document
    obs = []
    for doc in sorted(set(noms.livrable_id) | set(par_doc_o)):
        g = par_doc_n.get(doc, noms.iloc[:0])
        ctxs = [(r.passage, r.debut, r.g2, r.car_avant, r.strate, conv.get((r.passage, r.debut), "")) for r in g.itertuples()]
        gab = [(r.passage, r.debut, r.ligne) for r in g[g.repetitions_ligne >= R["gabarit_repetitions_min"]].itertuples()]
        Od = par_doc_o.get(doc, O.iloc[:0])
        comps = [(r.passage, r.debut, r.fin, r.tete, r.connecteur, r.statut, r.resolution, r.categorie, "", "", "") for r in Od.itertuples()]
        obs += PT.observations(doc, comps, ctxs, gab)
    OBS = pd.DataFrame(obs, columns=PT.COLONNES)
    return pd.concat([OBS, PT.enchainements(OBS)], ignore_index=True)


def objets_etablis(C):
    e = C[C.convergence.isin(["confirme", "departage", "repris"])]
    rows = [(d, o) for d, ch in zip(e.livrable_id, e.choix) for o in str(ch).split(" ; ") if o and not o.startswith("insee:")]
    return pd.DataFrame(rows, columns=["document", "objet"]).astype({"document": str})


def observations_passe(convergence, R):
    """Observations des patrons du corpus, le succes d'un contexte etant lu dans la convergence de la passe donnee."""
    C = lire(convergence)
    conv = dict(zip(zip(C.passage, C.debut), C.convergence))
    OBS = observations_corpus(lire("c.contextes"), lire("c.composition"), conv, R)
    return OBS.sort_values(["document", "passage", "position", "famille", "signature"], kind="stable").reset_index(drop=True), C


def c_patrons(ctx):
    """Premiere passe : plan des patrons dont s'apprennent les cles de lecture (le cycle lecture -> patrons -> cles est rompu
    par la passe : c.convergence n'a pas d'autre lecteur)."""
    from . import patrons as PT
    OBS, _C = observations_passe("c.convergence", ctx.regles["patrons"])
    P = PT.plan(OBS)
    ecrire(ctx.id, P); ecrire(ctx.id, OBS, ".observations")
    return {"documents": int(OBS.document.nunique()), "observations": len(OBS), **{f"observations_{k}": int(v) for k, v in OBS.famille.value_counts().items()},
            "signatures": len(P), "signatures_vues_dans_2_documents_ou_plus": int((P.documents >= 2).sum())}


c_patrons.source_liee = (PAQUET / "patrons.py").read_text() + inspect.getsource(observations_corpus) + inspect.getsource(observations_passe)


def c_empreintes_documents(ctx):
    """Seconde passe : empreinte d'analyse de chaque document et documents lies (objets communs = objets etablis relus)."""
    from . import patrons as PT
    R = ctx.regles["patrons"]
    OBS, C = observations_passe("c.convergence_relue", R)
    E, vect = PT.empreintes(OBS, R)
    L = PT.liens_documents(vect, OBS, objets_etablis(C), R)
    ecrire(ctx.id, E); ecrire(ctx.id, OBS, ".observations"); ecrire(ctx.id, L, ".liens_documents")
    return {"documents": len(E), "observations": len(OBS), "liens_documents": len(L),
            "liens_avec_objets_communs": int((L.objets_communs > 0).sum()) if len(L) else 0}


c_empreintes_documents.source_liee = c_patrons.source_liee + inspect.getsource(objets_etablis)

def c_cles_de_lecture(ctx):
    from . import cles_lecture as CL
    K = CL.deriver(lire("c.patrons"), ctx.regles["cles_de_lecture"])
    ecrire(ctx.id, K)
    return {"cles": len(K), "par_classe": K.classe.value_counts().to_dict(), "tetes": " ".join(K.tete[:30])}


c_cles_de_lecture.source_liee = (PAQUET / "cles_lecture.py").read_text()

def c_propositions(ctx):
    """Corroboration des propositions du journal (journal/propositions.jsonl) ; une proposition corroboree et validee est a
    promouvoir en declaration. Natures sans corroboration automatique : en attente de leur mode (echantillon juge, validation)."""
    from . import propositions as PR
    from . import relations_enoncees as RE
    R = ctx.regles["propositions"]
    J = PR.lire_journal()
    comp = R["proposeurs_compiles"]
    compilee = lambda e: e.get("proposeur", {}).get("type") in comp or e.get("proposeur", {}).get("prompt") in comp
    props = [e for e in J if e.get("type") == "proposition" and not compilee(e)]
    props += [json.loads(x) for x in lire("c.voisinages").entree]
    valid = {e["proposition"]: e["decision"] for e in J if e.get("type") == "validation"}
    L = lire("c.lecture")
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    con.execute("create temp table p as select unnest(?) as rid", [sorted({int(p) for p in L.passage})])
    rows = con.execute("select c.rowid, c.livrable_id, c.text from chunks c join p on c.rowid = p.rid").fetchall()
    con.close()
    par_doc = collections.defaultdict(list)
    for rid, lid, t in rows:
        if t: par_doc[str(lid)].append((rid, t))
    debuts = L.groupby("passage").debut.apply(set).to_dict()
    lignes = PR.corroborer_expressions([p for p in props if p["nature"] == "expression_de_predicat"], par_doc, debuts,
                                       R["expression_de_predicat"])
    declarees = {g[2].pattern for g in RE.gabarits(lire("c.predicats_textuels"), {"verification": {p: "x" for p in lire("c.predicats_textuels").predicat}})}
    for l in lignes:
        g = RE.gabarits(pd.DataFrame([{"predicat": "x", "expression": l["contenu"]}]), {"verification": {"x": "x"}})
        if g and g[0][2].pattern in declarees: l["etat"] = "deja_declaree"
    for p in props:
        if p["nature"] != "expression_de_predicat":
            lignes.append({**PR._ligne(p, canon_json(p["contenu"])), "etat": "en_attente:" + PR.NATURES[p["nature"]]["corroboration"]})
    P = pd.DataFrame(lignes)
    if len(P):
        P["validation"] = P.proposition.map(valid).fillna("")
        P["a_promouvoir"] = (P.etat == "corroboree") & (P.validation == "promouvoir")
    ecrire(ctx.id, P)
    return {"propositions": len(props), "lignes": len(P), **({f"etat_{k}": int(v) for k, v in P.etat.value_counts().items()} if len(P) else {})}


def canon_json(o): return json.dumps(o, sort_keys=True, ensure_ascii=False)


c_propositions.source_liee = sources_liees("propositions", "relations_enoncees") + \
    ((REG / "journal" / "propositions.jsonl").read_text() if (REG / "journal" / "propositions.jsonl").exists() else "")

def c_graphe(ctx):
    """Noeuds : objets des tables declarees par la regle graphe_semantique, avec un texte de description (ce qui sera vectorise).
    Aretes : sous-tables de role arete des ensembles du graphe, lues selon leurs declarations (source, cible, predicat)."""
    R = ctx.regles["graphe_semantique"]
    ens = charger()[0]
    noeuds, exclus = [], collections.Counter()
    for n in R["noeuds"]:
        idt = ens[n["ensemble"]]["identite"]
        n = {**n, "espace": idt["espace"], "cle": idt["cle"].split(",")}
        T = lire(n["ensemble"])
        if n.get("filtre"): T = T.query(n["filtre"])
        for r in T.to_dict("records"):
            texte = n["texte"].format(**{k: ("" if v is None else v) for k, v in r.items()})
            for motif, rempl in R["nettoyage_commun"] + n.get("nettoyage", []): texte = re.sub(motif, rempl, texte)
            texte = " ".join(texte.split())[:R["texte_max"]]
            if not re.search(R["contenu_min"], re.sub(r"\bX\b", "", texte)): exclus[n["ensemble"]] += 1; continue
            noeuds.append({"espace": n["espace"], "cle": "|".join(str(r[c]) for c in n["cle"]), "ensemble": n["ensemble"],
                           "nom": str(r.get(n["nom"]) or ""), "texte": texte, "empreinte_texte": empreinte(texte)})
    N = pd.DataFrame(noeuds)
    aretes = []
    for e in sorted({n["ensemble"] for n in R["noeuds"]}):
        for suffixe, t in (ens[e].get("tables") or {}).items():
            if t.get("role") != "arete": continue
            A = lire(e, suffixe)
            pred = t["predicat"]
            for r in A.to_dict("records"):
                aretes.append({"source": t["source"]["espace"] + ":" + str(r[t["source"]["champ"]]),
                               "cible": t["cible"]["espace"] + ":" + str(r[t["cible"]["champ"]]),
                               "predicat": str(r[pred[6:]]) if pred.startswith("champ:") else pred, "ensemble": e + suffixe})
    A = pd.DataFrame(aretes, columns=["source", "cible", "predicat", "ensemble"])
    ids = set(N.espace + ":" + N.cle)
    A["deux_noeuds"] = A.source.isin(ids) & A.cible.isin(ids)
    ecrire(ctx.id, N); ecrire(ctx.id, A, ".aretes")
    return {"noeuds": len(N), "par_espace": N.espace.value_counts().to_dict(), "aretes": len(A), "aretes_entre_noeuds": int(A.deux_noeuds.sum()),
            "doublons_cle": int(N.duplicated(["espace", "cle"]).sum()),
            "exclus_sans_contenu": dict(exclus), "textes_distincts": int(N.empreinte_texte.nunique())}


def c_vecteurs(ctx):
    """Vecteurs des textes du graphe dans l'espace vectoriel declare. Cache par (espace vectoriel, empreinte du texte) : seuls les
    textes nouveaux sont envoyes au fournisseur. Arret (pas de repli) si le fournisseur echoue."""
    from . import service_llm as AL
    ev = ctx.d["composition"]["parametres"]["espace_vectoriel"]
    F = ctx.regles["fournisseurs_semantiques"][ev["fournisseur"]]
    m = F["interrogation"]["modeles"]["embeddings"]
    if (m["id"], m["dimension"]) != (ev["modele"], ev["dimension"]):
        raise ValueError(f"espace declare {ev} different du modele du fournisseur {m}")
    nom_ev = f"{ev['fournisseur']}:{ev['modele']}:{ev['dimension']}"
    cache = REG / "cache" / "vecteurs" / (nom_ev.replace(":", "_").replace("/", "_") + ".parquet")  # avec les autres caches de fournisseurs
    cache.parent.mkdir(parents=True, exist_ok=True)
    C = pd.read_parquet(cache) if cache.exists() else pd.DataFrame(columns=["empreinte_texte", "vec"])
    connus = set(C.empreinte_texte)
    N = lire("c.graphe")
    a_faire = N.drop_duplicates("empreinte_texte")
    a_faire = a_faire[~a_faire.empreinte_texte.isin(connus)]
    client = AL.ServiceLlm(F)
    lot = 20 * m["lot"]
    for i in range(0, len(a_faire), lot):
        part = a_faire.iloc[i:i + lot]
        vs, _ = client.embeddings(part.texte.tolist())
        C = pd.concat([C, pd.DataFrame({"empreinte_texte": part.empreinte_texte.values, "vec": [np.asarray(v, dtype="float32") for v in vs]})],
                      ignore_index=True)
        C.to_parquet(cache)
        print(f"  vecteurs : {len(C)} en cache ({client.requetes} requetes)", flush=True)
    V_ = N[["espace", "cle", "empreinte_texte"]].merge(C, on="empreinte_texte", how="left")
    manquants = int(V_.vec.isna().sum())
    if manquants: raise RuntimeError(f"{manquants} textes sans vecteur")
    V_["espace_vectoriel"] = nom_ev
    ecrire(ctx.id, V_)
    return {"vecteurs": len(V_), "espace_vectoriel": nom_ev, "nouveaux": len(a_faire), "requetes": client.requetes}


c_vecteurs.source_liee = (PAQUET / "service_llm.py").read_text()

def c_voisinages(ctx):
    """Proposeur sans LLM (semantique.voisinages) : une ligne par predicat, l'entree complete en JSON (meme forme qu'au journal)."""
    from . import chercher as CH, semantique as SM
    G, M, ev = CH.charger()
    props = SM.voisinages(G, M, ev, ctx.regles["propositions"]["voisinage"], json.load(open(chemin_manifeste("c.vecteurs")))["empreinte"])
    D = pd.DataFrame([{"id": p["id"], "predicat": p["cible"]["cle"], "expressions": " ; ".join(p["contenu"]["expressions"]),
                       "entree": canon_json(p)} for p in props], columns=["id", "predicat", "expressions", "entree"])
    ecrire(ctx.id, D)
    return {"propositions": len(D), "expressions": int(sum(len(json.loads(e)["contenu"]["expressions"]) for e in D.entree))}


def c_dossiers(ctx):
    """Dossiers RAG (plan declare) des expressions corroborees."""
    from . import semantique as SM
    ds = SM.dossiers_sens(lire("c.propositions"), json.load(open(PAQUET / "declarations" / "predicats.json")), lire("c.predicats_textuels"))
    D = pd.DataFrame([{"cible": d["cible"]["cle"], "plan": d["plan"]["nom"], "empreinte": d["empreinte"], "trouves": d["trouves"],
                       "documents_trouves": d["documents_trouves"], "items": len(d["items"]), "dossier": canon_json(d)} for d in ds])
    ecrire(ctx.id, D)
    return {"dossiers": len(D), "items": int(D["items"].sum()) if len(D) else 0}


def c_sens_expressions(ctx):
    """Classement en contexte par le LLM declare (parametres), reponses en cache : recompiler ne redemande que le nouveau."""
    from . import semantique as SM
    pa = ctx.d["composition"]["parametres"]
    F = ctx.regles["fournisseurs_semantiques"][pa["fournisseur"]]
    ds = [json.loads(x) for x in lire("c.dossiers").dossier]
    S, K, req = SM.sens(ds, ctx.regles["prompts"][pa["prompt"]], pa["prompt"], F, pa["modele"])
    ecrire(ctx.id, S); ecrire(ctx.id, K, ".classements")
    return {"expressions": len(S), "contextes_classes": len(K), "requetes": req,
            **({f"categorie_{k}": int(v) for k, v in K.categorie.value_counts().items()} if len(K) else {})}


c_voisinages.source_liee = sources_liees("semantique", "chercher")
c_dossiers.source_liee = sources_liees("semantique", "rag")
c_sens_expressions.source_liee = sources_liees("semantique", "service_llm")

def _textes_passages(ids):
    import duckdb
    from . import normalisation as V
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    con.execute("create temp table p as select unnest(?) as rid", [sorted({int(x) for x in ids})])
    T = {int(r): str(t or "") for r, t in con.execute("select c.rowid, c.text from chunks c join p on c.rowid = p.rid").fetchall()}
    con.close()
    return T


def c_roles_passages(ctx):
    """Role de chaque passage (regles declarees) ; l'origine de chaque decision est gardee."""
    from . import roles_passages as RP
    X = RP.compiler(ctx.regles["roles_passages"], journal=lambda x: print(x, flush=True))
    ecrire(ctx.id, X)
    return {"passages": len(X), "documents": int(X.livrable_id.nunique()),
            **{f"genre_{k}": int(v) for k, v in X.drop_duplicates("livrable_id").genre.value_counts().items()},
            **{f"role_{k}": int(v) for k, v in X.role.value_counts().items()}}


def c_controle_roles(ctx):
    """Echantillon stratifie par role classe par le LLM declare : accord regle / LLM (role, famille)."""
    from . import controle_roles as CR
    pa = ctx.d["composition"]["parametres"]
    F = ctx.regles["fournisseurs_semantiques"][pa["fournisseur"]]
    RO = lire("c.roles_passages")
    E = CR.echantillon(RO, pa["par_role"], pa["graine"])
    X, req = CR.controler(RO, _textes_passages([p for p, _r in E]), ctx.regles["prompts"][pa["prompt"]], pa["prompt"], F, pa["modele"],
                          pa["par_role"], pa["graine"], pa["taille_lot"], ctx.regles["roles_passages"]["familles"])
    ecrire(ctx.id, X)
    ok = X[X.role_llm.notna()]
    par_role = {f"accord_{r}": round(float((g.role_regle == g.role_llm).mean()), 2) for r, g in ok.groupby("role_regle")}
    return {"passages": len(X), "classes_par_llm": len(ok), "requetes": req,
            "accord_role": round(float((ok.role_regle == ok.role_llm).mean()), 3) if len(ok) else None,
            "accord_famille": round(float((ok.famille_regle == ok.famille_llm).mean()), 3) if len(ok) else None, **par_role}


def c_transport(ctx):
    """Arrets et lignes de transport en commun lus dans les passages et resolus sur les reseaux GTFS du territoire du document."""
    import duckdb
    from . import transport as TR
    from . import normalisation as V
    R = ctx.regles["transport"]
    CF = lire("c.communes_france")
    TC = lire("c.convergence_relue", ".territoire_communal")
    parents = {c: p for c, p in zip(CF.code.astype(str), CF.parent.astype(str)) if p not in ("", "None", "nan")}
    terr = {}
    for r in TC.itertuples():
        terr.setdefault(str(r.livrable_id), {}).setdefault(r.role, set()).add(parents.get(str(r.commune), str(r.commune)))
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    lignes = con.execute("select rowid, livrable_id, text from chunks where regexp_matches(text, ?)", [R["prefiltre"]]).fetchall()
    con.close()
    par_doc = {}
    for rid, lid, t in lignes:
        if str(lid) in terr: par_doc.setdefault(str(lid), {})[int(rid)] = t or ""
    del lignes
    lec = TR.Lecteur(R)
    TF = lire("c.territoires_fr")
    REF = TR.Referentiel(R, TR.Catalogue(R, CF, TF[TF.niveau.isin(["departement", "region", "pays"])].forme), lec)
    # voies BAN (association « arret X, rue Y ») : lues au premier besoin, par nom normalise
    etat = {"index": None}
    def voies(nom, communes):
        if etat["index"] is None:
            from pyproj import Transformer
            tr = Transformer.from_crs("EPSG:2154", "EPSG:4326", always_xy=True)
            G = lire("c.gazetteer")[["entite_id", "x", "y", "nom_norm"]]
            G = G[G.entite_id.str.startswith("ban:voie:") & G.x.notna()]
            lon, lat = tr.transform(G.x.values, G.y.values)
            idx = {}
            for e, n, a, b in zip(G.entite_id, G.nom_norm, lon, lat):
                idx.setdefault(TR.norm(n), []).append((e.split(":", 2)[2].split("|", 1)[0], float(a), float(b)))
            etat["index"] = idx
        cs = set(communes)
        return [(a, b) for c, a, b in etat["index"].get(TR.norm(nom), []) if c in cs or parents.get(c) in cs]
    faits, docs_lus = [], 0
    for lid, textes in par_doc.items():
        t = terr[lid]
        communes = sorted(t.get("principale") or set().union(*t.values()))
        f = TR.lire_document(lid, textes, communes, REF, voies)
        if f: docs_lus += 1; faits += f
    F = pd.DataFrame(faits, columns=["livrable_id", "passage", "debut", "fin", "forme", "objet", "referentiel", "code", "libelle", "mode",
                                     "reseau", "licence", "niveau", "raison", "ambigu", "lon", "lat"])
    ecrire(ctx.id, F)
    return {"faits": len(F), "documents": docs_lus, "documents_candidats": len(par_doc),
            **{f"objet_{k}": int(v) for k, v in F.objet.value_counts().items()},
            **{f"niveau_{k}": int(v) for k, v in F.niveau.value_counts().items()},
            "associations_ligne": int(F.raison.str.contains("ligne_du_passage").sum()),
            "associations_voie": int(F.raison.str.contains("voie_adjacente").sum()),
            "ambigus": int(F.ambigu.sum()), "reseaux": int(F.code.str.split(":").str[0].nunique()) if len(F) else 0,
            **REF.journal}


c_transport.source_liee = sources_liees("transport")


def c_routes(ctx):
    """Routes numerotees et points de repere lus dans les passages, resolus sur la BD TOPO (departement du passage, puis du document)."""
    import duckdb
    from concurrent.futures import ThreadPoolExecutor
    from . import routes as RT
    from . import normalisation as V
    R = ctx.regles["routes"]
    CF = lire("c.communes_france"); TF = lire("c.territoires_fr")
    dep_de = dict(zip(CF.code.astype(str), CF.dep.astype(str)))
    # departements du document : ceux de ses communes principales, sinon de toutes ses communes
    roles = {}
    for r in lire("c.convergence_relue", ".territoire_communal").itertuples():
        d = dep_de.get(str(r.commune))
        if d: roles.setdefault(str(r.livrable_id), {}).setdefault(r.role, set()).add(d)
    deps_doc = {lid: (t.get("principale") or set().union(*t.values())) for lid, t in roles.items()}
    # departements lus dans chaque passage (communes identifiees, departements nommes)
    C = lire("c.convergence_relue")
    C = C[(C.statut_lecture == "retenu") & C.categorie.isin(["commune", "commune_hors_territoire", "territoire:departement"])]
    TD = TF[TF.niveau == "departement"]
    dep_nom = dict(zip(TD.forme, TD.code.astype(str)))
    deps_p = {}
    for p_, cat, ch, mo in zip(C.passage, C.categorie, C.choix.astype(str), C.motif.astype(str)):
        d = dep_de.get(ch[6:]) if ch.startswith("insee:") else dep_nom.get(mo) if cat == "territoire:departement" else None
        if d: deps_p.setdefault(int(p_), set()).add(d)
    del C
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    docs = {str(l) for (l,) in con.execute("select distinct livrable_id from chunks where regexp_matches(text, ?)",
                                           [R["prefiltre_document"]]).fetchall()}
    par_doc = {}
    for rid, lid, t in con.execute("select rowid, livrable_id, text from chunks where regexp_matches(text, ?)",
                                   [R["prefiltre_passage"]]).fetchall():
        if str(lid) in docs: par_doc.setdefault(str(lid), {})[int(rid)] = t or ""
    con.close()
    # noms des departements (libelles des routes departementales, gestionnaire -> departement)
    pd_ = RT.CACHE / "departements.json"
    if not pd_.exists():
        RT.CACHE.mkdir(parents=True, exist_ok=True)
        import urllib.request
        with urllib.request.urlopen(urllib.request.Request("https://geo.api.gouv.fr/departements?fields=nom,code", headers=RT.UA), timeout=60) as h:
            pd_.write_text(h.read().decode("utf-8"))
    noms_dep = {d["code"]: d["nom"] for d in json.loads(pd_.read_text())}
    REF, lec = RT.Referentiel(R, noms_dep), RT.Lecteur(R)
    # acquisition des routes lues (en parallele, une fois par route)
    nums = {n for textes in par_doc.values() for t in textes.values() for _, _, _, n, f in lec.routes(t) if f != "nue"}
    with ThreadPoolExecutor(R["acquisition"]["processus"]) as ex: list(ex.map(REF.route, sorted(nums)))
    faits, docs_lus = [], 0
    for lid, textes in par_doc.items():
        f = RT.lire_document(lid, textes, deps_doc.get(lid, set()), deps_p, REF, lec, noms_dep)
        if f: docs_lus += 1; faits += f
    # position representative des routes (geometries lues en parallele, gardees en cache pour l'export)
    codes = sorted({f["code"] for f in faits if f["objet"] == "route"})
    objets = {o for c in codes for o in RT.objets_du_code(REF, c)}
    with ThreadPoolExecutor(R["acquisition"]["processus"]) as ex: list(ex.map(REF.geometrie_objet, sorted(objets)))
    pos = {}
    for c in codes:
        g = RT.geometrie(REF, c)
        pos[c] = (round(g.representative_point().x, 6), round(g.representative_point().y, 6)) if g is not None and not g.is_empty else (None, None)
    for f in faits:
        if f["objet"] == "route": f["lon"], f["lat"] = pos.get(f["code"], (None, None))
    F = pd.DataFrame(faits, columns=["livrable_id", "passage", "debut", "fin", "forme", "objet", "referentiel", "code", "libelle", "gestionnaire",
                                     "type_route", "niveau", "raison", "ambigu", "lon", "lat"])
    F = F[F.lon.notna()]
    ecrire(ctx.id, F)
    return {"faits": len(F), "documents": int(F.livrable_id.nunique()), "documents_candidats": len(par_doc),
            "sans_geometrie": sum(1 for v in pos.values() if v[0] is None),
            **{f"objet_{k}": int(v) for k, v in F.objet.value_counts().items()},
            **{f"niveau_{k}": int(v) for k, v in F.niveau.value_counts().items()},
            **{f"raison_{k}": int(v) for k, v in F.raison.value_counts().items()},
            "ambigus": int(F.ambigu.sum()), "routes": int(F.code.str.split("|").str[0].nunique()) if len(F) else 0, **REF.journal}


c_routes.source_liee = sources_liees("routes")


def c_referentiel_nomme(ctx):
    """Referentiel nomme (zonages, masses d'eau...) : objets lus dans les passages par leur code ou par une tete suivie de
    leur nom, selon la regle declaree (parametres.referentiel_nomme) ; homonymes departages par le departement du passage,
    puis du document. Le meme code pour tous : un referentiel de cette forme est une declaration."""
    import duckdb
    from concurrent.futures import ThreadPoolExecutor
    from . import referentiels_nommes as RN
    from . import normalisation as V
    R = ctx.regles[ctx.d["composition"]["parametres"]["referentiel_nomme"]]
    CF = lire("c.communes_france"); TF = lire("c.territoires_fr")
    dep_de = dict(zip(CF.code.astype(str), CF.dep.astype(str)))
    roles = {}
    for r in lire("c.convergence_relue", ".territoire_communal").itertuples():
        d = dep_de.get(str(r.commune))
        if d: roles.setdefault(str(r.livrable_id), {}).setdefault(r.role, set()).add(d)
    deps_doc = {lid: (t.get("principale") or set().union(*t.values())) for lid, t in roles.items()}
    C = lire("c.convergence_relue")
    C = C[(C.statut_lecture == "retenu") & C.categorie.isin(["commune", "commune_hors_territoire", "territoire:departement"])]
    TD = TF[TF.niveau == "departement"]
    dep_nom = dict(zip(TD.forme, TD.code.astype(str)))
    deps_p = {}
    for p_, cat, ch, mo in zip(C.passage, C.categorie, C.choix.astype(str), C.motif.astype(str)):
        d = dep_de.get(ch[6:]) if ch.startswith("insee:") else dep_nom.get(mo) if cat == "territoire:departement" else None
        if d: deps_p.setdefault(int(p_), set()).add(d)
    del C
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    docs = {str(l) for (l,) in con.execute("select distinct livrable_id from chunks where regexp_matches(text, ?)",
                                           [R["prefiltre_document"]]).fetchall()}
    par_doc = {}
    for rid, lid, t in con.execute("select rowid, livrable_id, text from chunks where regexp_matches(text, ?)",
                                   [R["prefiltre_passage"]]).fetchall():
        if str(lid) in docs: par_doc.setdefault(str(lid), {})[int(rid)] = t or ""
    con.close()
    REF, lec = RN.Referentiel(R).charger(), RN.Lecteur(R)
    faits, docs_lus = [], 0
    for lid, textes in par_doc.items():
        f = RN.lire_document(lid, textes, deps_doc.get(lid, set()), deps_p, REF, lec)
        if f: docs_lus += 1; faits += f
    # position representative des objets (geometries lues en parallele, gardees en cache pour l'export)
    zs = {}
    for f in faits:
        c, i = f["code"].split("|", 1)
        zs[f["code"]] = next(z for z in REF.par_code[i] if z["couche"] == c)
    with ThreadPoolExecutor(R["acquisition"]["processus"]) as ex: list(ex.map(REF.geometrie, list(zs.values())))
    pos = {}
    for code, z in zs.items():
        g = REF.geometrie(z)
        pt = g.representative_point() if g is not None and not g.is_empty else None
        pos[code] = (round(pt.x, 6), round(pt.y, 6)) if pt is not None else (None, None)
    for f in faits: f["lon"], f["lat"] = pos.get(f["code"], (None, None))
    F = pd.DataFrame(faits, columns=RN.COLONNES)
    F = F[F.lon.notna()]
    ecrire(ctx.id, F)
    return {"faits": len(F), "documents": int(F.livrable_id.nunique()), "documents_candidats": len(par_doc),
            "objets": int(F.code.nunique()), "sans_geometrie": sum(1 for v in pos.values() if v[0] is None),
            **{f"couche_{k}": int(v) for k, v in F.objet.value_counts().items()},
            **{f"niveau_{k}": int(v) for k, v in F.niveau.value_counts().items()},
            **{f"raison_{k}": int(v) for k, v in F.raison.value_counts().items()},
            "ambigus": int(F.ambigu.sum()), **REF.journal}


c_referentiel_nomme.source_liee = sources_liees("referentiels_nommes")


def c_geofacts(ctx):
    """Geofacts au grain de la mention (identite, preuve, roles, couche, statut) et regroupes par (document, entite)."""
    from . import geofacts as GF
    C = lire("c.convergence_relue"); L = lire("c.lecture"); RO = lire("c.roles_passages")
    TC = lire("c.convergence_relue", ".territoire_communal"); CF = lire("c.communes_france")
    RO = RO[RO.livrable_id.isin(set(C.livrable_id.astype(str)))]
    version = empreinte([(PAQUET / f).read_text() for f in ("geofacts.py", "roles_passages.py", "identites.py")] + [ctx.regles])
    from . import identites as IDM
    from . import personnes as PE
    GN, TF, PR = lire("c.grammaire_noms"), lire("c.territoires_fr"), lire("c.anti_lexique_prenoms").forme
    X = IDM.Identites(ctx.regles["identites"], GN, lire("c.grammaire_interrogee"), CF, TF, PR,
                      PE.Personnes(ctx.regles["personnes"], PR, CF.nom_norm, TF.forme, GN.tete), services_indexes=ES.index_interroges())
    T = lire(ES.corpus_id())
    titres = dict(zip(T[T.columns[0]].astype(str), T["titre"])) if "titre" in T.columns else {}
    GZ = gazetteer()[["entite_id", "x", "y", "nom_norm", "categorie"]]
    GZ = GZ[GZ.entite_id.str.startswith(("ign:", "ban:")) & GZ.x.notna()]
    positions = {e: (x, y, n, c.split(":", 1)[1] if c.startswith("toponymie:") else c)
                 for e, x, y, n, c in zip(GZ.entite_id, GZ.x, GZ.y, GZ.nom_norm, GZ.categorie)}
    del GZ
    TRF, RTF = lire("c.transport"), lire("c.routes")
    # referentiels nommes entres dans c.geofacts (zonages, masses d'eau...) : famille, source de l'identite, faits
    from . import referentiels_nommes as RN
    ens_, regles_ = charger()[:2]
    nommes = []
    for e in ctx.d["composition"]["entrees"]:
        nom = ens_.get(e, {}).get("composition", {}).get("parametres", {}).get("referentiel_nomme")
        if nom: nommes.append((regles_[nom]["famille"], RN.source_identite(regles_[nom]), lire(e)))
    pas_nommes = set().union(*[set(T.passage) for _, _, T in nommes]) if nommes else set()
    from . import codes_communes as CC
    codes, textes_codes = CC.lire_corpus(CF, ES.base_corpus())
    G = GF.construire(C, L, RO, TC, CF, _textes_passages(set(C.passage) | set(TRF.passage) | set(RTF.passage) | pas_nommes) | textes_codes,
                      ctx.regles["geofacts"], version, titres, identites=X, positions=positions,
                      meme_lieu_m=ctx.regles["convergence"]["meme_lieu_m"], transport=TRF, routes=RTF, nommes=nommes, codes=codes)
    D = GF.documents(G, ctx.regles["geofacts"], toutes=ES.toutes_les_mentions())
    ecrire(ctx.id, G); ecrire(ctx.id, D, ".documents")
    return {"geofacts": len(G), "documents": int(G.livrable_id.nunique()), "assertions": len(D), "communes_par_code": len(codes),
            "meme_lieu_geofacts": int((G.facettes != "").sum()), "meme_lieu_assertions": int((D.facettes != "").sum()),
            **{f"statut_{k}": int(v) for k, v in G.statut.value_counts().items()},
            **{f"role_{k}": int(v) for k, v in G.role_lieu.value_counts().items()},
            **{f"couche_{k}": int(v) for k, v in D.couche_carte.value_counts().items()},
            **{f"identite_{k or 'simple'}": int(v) for k, v in G.decision_identite.value_counts().items()},
            "services_appels_distincts": len(X.distincts), "services_erreurs": dict(X.erreurs),
            "services_mode": X.mode, "services_hors_cache": dict(X.hors_cache), "services_locaux": dict(X.locaux)}


c_roles_passages.source_liee = sources_liees("roles_passages")
c_controle_roles.source_liee = sources_liees("controle_roles", "service_llm")
c_geofacts.source_liee = sources_liees("geofacts", "identites", "interroger", "personnes", "codes_communes")


def c_sequences(ctx):
    """Sequences de motifs (sequences.py) : jetons de chaque passage (lieux, expressions de relation, indices de role, motifs
    de passage, marqueurs), forme et fonction de chaque passage (.passages), relations enoncees entre lieux verifiees sur les
    geometries reelles (.relations), parcours de chaque document (.parcours)."""
    import multiprocessing as mp
    from . import relations_enoncees as RE, sequences as SQ
    R = ctx.regles; S = R["sequences"]
    G = lire("c.geofacts")
    RP = lire("c.roles_passages")
    SQ.preparer(G[["passage", "debut", "fin", "referentiel", "categorie", "code", "role_lieu", "statut", "id"]],
                dict(zip(RP.passage.astype(int), RP.role)), RE.gabarits(lire("c.predicats_textuels"), R["relations_enoncees"]), R)
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    rows = con.execute("select livrable_id, rowid, text from chunks order by livrable_id, rowid").fetchall(); con.close()
    docs = sorted({r[0] for r in rows})
    parts, lots = {d: i % NPROC for i, d in enumerate(docs)}, [[] for _ in range(min(NPROC, len(docs)))]
    for r in rows: lots[parts[r[0]]].append(r)
    n_rows = len(rows); del rows
    SQ._ETAT["lots"] = lots                                   # lus par les lots apres fork (le texte n'est pas transmis)
    res = PA.carte(SQ.lire_lot, range(len(lots)), n_rows)
    del SQ._ETAT["lots"], lots
    J, P, REL = (pd.DataFrame([x for r in res for x in r[k]], columns=SQ.COLONNES[n]) for k, n in enumerate(("jetons", "passages", "relations")))
    del res
    # relations : verdict sur les geometries reelles ; identite d'un sujet contredite par le texte (homonymie revelee)
    ids = (set(REL.sujet) | set(REL.objet) | set(REL.objet_2)) - {""}
    CO = lire("c.gazetteer", ".communes", geo=True)[["code_insee", "geometry"]].drop_duplicates("code_insee").set_index("code_insee").geometry
    geom = SQ.geometries(ids, G[["id", "referentiel", "code", "categorie", "lon", "lat"]], CO, lire("c.communes_france"), S)
    v = SQ.verifier_relations(REL, geom, R)
    REL["verdict"], REL["mesure"], REL["representation"] = ([x[i] for x in v] for i in range(3))
    REL["identite_sujet_contredite"] = SQ.identites_contredites(REL, G[["id", "motif", "referentiel"]],
                                                                 SQ.noms_de_cours_d_eau(gazetteer()[["nom_norm", "categorie"]])) if len(REL) else []
    # parcours : fonction de chaque passage, segments par document
    roles = J[J.role_lieu != ""].groupby("passage").role_lieu.apply(list).to_dict()
    P["fonction"] = [SQ.fonction_passage(rp, roles.get(p, []), S["parcours"]) for p, rp in zip(P.passage, P.role_passage)]
    seg = [(lid, k, *x) for lid, g in P.sort_values(["livrable_id", "passage"]).groupby("livrable_id")
           for k, x in enumerate(SQ.parcours(list(zip(g.passage, g.fonction)), S["parcours"]))]
    PC = pd.DataFrame(seg, columns=["livrable_id", "rang", "fonction", "premier_passage", "dernier_passage", "passages"])
    ecrire(ctx.id, J); ecrire(ctx.id, P, ".passages"); ecrire(ctx.id, REL, ".relations"); ecrire(ctx.id, PC, ".parcours")
    vd = REL.verdict.value_counts()
    return {"jetons": len(J), **{f"jetons_{k}": int(n) for k, n in J.jeton.str.split(":").str[0].value_counts().items()},
            "passages": len(P), "documents": int(P.livrable_id.nunique()), "relations": len(REL),
            **{f"relations_{k}": int(n) for k, n in vd.items()}, "identites_contredites": int(REL.identite_sujet_contredite.sum()) if len(REL) else 0,
            "segments_de_parcours": len(PC)}


def c_enchainements(ctx):
    """Savoir : ce qu'annonce chaque enchainement de motifs (n-grammes des formes de passage) et chaque contexte de lieu ;
    roles des lieux qu'il couvre, role des passages qui le portent ; aucun identifiant de document."""
    from . import sequences as SQ
    S = ctx.regles["sequences"]
    J = lire("c.sequences"); P = lire("c.sequences", ".passages")
    rp = dict(zip(P.passage, P.role_passage))
    app = SQ.Apprentissage(S["n_max"]); courant, buf = None, []
    for lid, p, f, roles in SQ.formes_des_jetons(J):
        if lid != courant:
            if buf: app.document(buf)
            courant, buf = lid, []
        buf.append((f, roles, rp.get(p, "corps")))
    if buf: app.document(buf)
    E = pd.DataFrame(app.savoir(S["occurrences_min"], S["documents_min"]))
    E.insert(0, "nature", "enchainement")
    # contextes de lieu : cle de contexte -> role dominant (repli du plus precis au plus large, cles_contexte)
    C = pd.DataFrame(SQ.contextes_lieux(J, S["largeur_contexte"]), columns=["livrable_id", "passage", "geofact", "role", "k0", "k1", "k2", "k3", "k4"])
    lignes = []
    for k in ("k0", "k1", "k2", "k3", "k4"):
        c = C.groupby([k, "role"]).agg(n=("geofact", "size"), d=("livrable_id", "nunique")).reset_index()
        tot = c.groupby(k).agg(n=("n", "sum"), d=("d", "max"))
        c = c.sort_values(["n", "role"], ascending=[False, True]).drop_duplicates(k)
        for r in c.itertuples():
            n, d = int(tot.n[getattr(r, k)]), int(tot.d[getattr(r, k)])
            if n < S["contexte_occurrences_min"] or d < S["documents_min"]: continue
            lignes.append({"nature": "contexte_de_lieu", "enchainement": getattr(r, k), "longueur": int(k[1]), "occurrences": n,
                           "documents": d, "role_lieu_dominant": r.role, "part_role_lieu": round(r.n / n, 4)})
    E = pd.concat([E, pd.DataFrame(lignes)], ignore_index=True).fillna({"roles_lieux": "", "role_passage_dominant": "", "roles_passage": "", "part_role_passage": 0.0})
    ecrire(ctx.id, E)
    return {"enchainements": int((E.nature == "enchainement").sum()), "contextes_de_lieu": int((E.nature == "contexte_de_lieu").sum())}


c_sequences.source_liee = sources_liees("sequences", "relations_enoncees", "familles_lieux")
c_enchainements.source_liee = sources_liees("sequences")


def c_vecteurs_passages(ctx):
    """Passages de corpus vectorises dans l'espace declare ; seuls les textes absents du cache partent chez le fournisseur."""
    from . import service_llm as AL, vecteurs_passages as VP
    ev = ctx.d["composition"]["parametres"]["espace_vectoriel"]
    F = ctx.regles["fournisseurs_semantiques"][ev["fournisseur"]]
    m = F["interrogation"]["modeles"]["embeddings"]
    if (m["id"], m["dimension"]) != (ev["modele"], ev["dimension"]):
        raise ValueError(f"espace declare {ev} different du modele du fournisseur {m}")
    R = ctx.regles["passages_vectorises"]
    nom_ev = f"{ev['fournisseur']}:{ev['modele']}:{ev['dimension']}"
    d = VP.dossier(nom_ev)
    P = VP.passages(R)
    K = VP.connus(d)
    a_faire = {}
    for _rid, _lid, t, e in P:
        if e not in K: a_faire.setdefault(e, t)
    client = AL.ServiceLlm(F)
    VP.calculer(sorted(a_faire.items()), client, d, R["tranche"], F["interrogation"]["limites"]["paralleles"],
                journal=lambda x: print(x, flush=True))
    K = VP.connus(d)
    manquants = sum(1 for p in P if p[3] not in K)
    if manquants: raise RuntimeError(f"{manquants} passages sans vecteur")
    I = pd.DataFrame({"passage": [p[0] for p in P], "livrable_id": [p[1] for p in P], "empreinte_texte": [p[3] for p in P],
                      "tranche": [K[p[3]][0] for p in P], "ligne": [K[p[3]][1] for p in P]})
    ecrire(ctx.id, I)
    return {"passages": len(I), "documents": int(I.livrable_id.nunique()), "textes_distincts": int(I.empreinte_texte.nunique()),
            "nouveaux": len(a_faire), "requetes": client.requetes, "espace_vectoriel": nom_ev}


c_vecteurs_passages.source_liee = sources_liees("vecteurs_passages", "service_llm")

COMPILATEURS = {
    "c.convergence": c_convergence, "c.patrons": c_patrons, "c.empreintes_documents": c_empreintes_documents, "c.cles_de_lecture": c_cles_de_lecture,
    "c.relecture": c_relecture, "c.propositions": c_propositions, "c.graphe": c_graphe, "c.vecteurs_passages": c_vecteurs_passages, "c.roles_passages": c_roles_passages, "c.controle_roles": c_controle_roles,
    "c.geofacts": c_geofacts, "c.sequences": c_sequences, "c.enchainements": c_enchainements, "c.transport": c_transport, "c.routes": c_routes, "c.voisinages": c_voisinages, "c.dossiers": c_dossiers, "c.sens_expressions": c_sens_expressions, "c.vecteurs": c_vecteurs, "c.convergence_relue": c_convergence_relue,
    "c.grammaire_noms": c_grammaire_noms, "c.composition": c_composition,
    "insee.cog.communes": s_cog_communes, "insee.cog.mouvements": s_cog_mouvements, "dinum.geoapi.communes": s_geoapi_communes,
    "dinum.geoapi.departements": s_geoapi_departements, "dinum.geoapi.regions": s_geoapi_regions,
    "ign.bdtopo.departements": s_bdtopo_departements, "ban.departements": s_ban_departements, "osm.id_presets": s_osm_presets,
    "insee.bpe_2025": s_bpe, "insee.bpe_typequ": s_bpe_typequ, "insee.prenoms": s_prenoms,
    "ign.bdtopo.valeurs_nature": s_valeurs_nature, "corpus.documents.source": s_corpus,
    "c.communes_france": c_communes_france, "c.territoires_fr": c_territoires_fr,
    "c.gazetteer": c_gazetteer, "c.classes": c_classes, "c.anti_lexique_prenoms": c_anti_lexique_prenoms,
    "c.territoire_documents": c_territoire_documents, "c.lecture": c_lecture,
    "c.predicats_textuels": c_predicats_textuels, "c.contextes": c_contextes, "c.qualification_services": c_qualification_services, "c.grammaire_interrogee": c_grammaire_interrogee, "c.descripteurs": c_descripteurs,
    **{i: s_service for i in ("ign.bdtopo.service", "ban.service", "dinum.geoapi.service", "insee.sirene.service", "sandre.bassins.service", "transport.gtfs.service", "inpn.patrinat.service")},
}


# code commun a tous les compilateurs : il entre dans l'empreinte de code de chaque ensemble
SOCLE = "".join(inspect.getsource(f) for f in (ecrire, lire, Ctx))


# =============================================================== commandes
def compiler(cibles=None):
    ens, regles, preds = charger()
    a_faire = perimes(ens, regles, preds, cibles)
    if cibles: a_faire = [i for i in a_faire if i in cibles]
    print("perimes :", a_faire, flush=True)
    echecs = set()
    for i in a_faire:
        t0 = time.time()
        if fige(i):
            print(f"SAUTE {i} : installe par le paquet {DO.ensembles_installes()[i]}, manifeste absent "
                  f"(geoocr donnees verifier)", flush=True); continue
        if ens[i]["nature"] == "savoir":
            print(f"SAUTE {i} : savoir, publie par un espace de lecture (geomind_pilote.py publier)", flush=True); continue
        if ES.ESPACE and i not in ES.ids_espace():
            print(f"SAUTE {i} : ensemble de geomind, a compiler hors espace", flush=True); continue
        bloquantes = [e for e in entrees(ens[i]) if e in echecs or not chemin_manifeste(e).exists()]
        if bloquantes:
            echecs.add(i); print(f"SAUTE {i} : entree en echec {bloquantes}", flush=True); continue
        att = manifeste_attendu(i, ens, regles, preds, {})
        try:
            eff = COMPILATEURS[i](Ctx(i, ens[i], regles))
        except Exception as e:
            echecs.add(i); print(f"ECHEC {i} : {type(e).__name__} {e}", flush=True)
            import traceback; traceback.print_exc()
            continue
        m = {**att, "effectifs": eff, "compile_le": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
             "duree_s": round(time.time() - t0, 1)}
        json.dump(m, open(chemin_manifeste(i), "w"), ensure_ascii=False, indent=1, default=str)
        print(f"{i} ({m['duree_s']} s) : {canon(eff)[:600]}", flush=True)
    if a_faire and (ES.JOURNAL / "jugements.jsonl").exists():
        from . import journal as JR
        print("journal rejoue :", JR.rejouer()["etats"], flush=True)


def etat():
    ens, regles, preds = charger()
    p = perimes(ens, regles, preds)
    r = {"ensembles": len(ens), "perimes": p}
    inst = DO.installes()
    if inst:
        r["paquets"] = {n: d["version"] for n, d in sorted(inst.items())}
        r["installes"] = len(DO.ensembles_installes())
        r["hors_paquets"] = len(hors_paquets(ens))
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return p


def simuler():
    """Ce que rendrait perime une modification de declaration, sans rien ecrire."""
    ens, regles, preds = charger()
    res = {"avant": perimes(ens, regles, preds)}
    r2 = copy.deepcopy(regles); r2["prenoms"]["seuil_naissances"] = 500
    res["seuil_prenoms_100_vers_500"] = perimes(ens, r2, preds)
    e2 = copy.deepcopy(ens); e2["insee.cog.communes"]["source"]["detection"]["valeur"] = "2026"; _memo_source.clear()
    res["cog_millesime_2025_vers_2026"] = perimes(e2, regles, preds)
    p2 = copy.deepcopy(preds); p2[0]["expressions"].append("dans l'enceinte de {X}")
    res["ajout_d_une_expression_de_predicat"] = perimes(ens, regles, p2)
    e3 = copy.deepcopy(ens); e3["ban.departements"]["source"]["precision_m"] = 20
    res["precision_ban_10_vers_20_m"] = perimes(e3, regles, preds)
    _memo_source.clear()
    json.dump(res, open(SORTIE / "simulation_mises_a_jour.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))


def rapport():
    ens, _, _ = charger()
    r = {}
    for i in ordre(ens):
        p = chemin_manifeste(i)
        if p.exists():
            m = json.load(open(p)); r[i] = {"licence": m["licence_resultante"], "effectifs": m["effectifs"], "duree_s": m.get("duree_s")}
    json.dump(r, open(SORTIE / "rapport.json", "w"), ensure_ascii=False, indent=1, default=str)
    print(json.dumps(r, ensure_ascii=False, indent=1, default=str)[:12000])


def publier():
    """Publie dans geomind les savoirs produits par l'espace courant : chaque ensemble de geomind de nature savoir dont
    l'espace a l'index est copie (tables declarees) avec son manifeste, marque de l'espace et de la date."""
    import shutil
    assert ES.ESPACE, "publier se lance dans un espace de lecture (GEOMIND_ESPACE)"
    coeur = {}
    for f in sorted((DECL / "ensembles").glob("*.json")):
        d = json.load(open(f))
        if d["nature"] == "savoir": coeur[d["id"]] = d
    nom, res = ES.config().get("nom", ES.ESPACE.name), {}
    for i, d in coeur.items():
        m_espace = ES.ESPACE / "index" / f"{i}.manifeste.json"
        if not m_espace.exists(): res[i] = "absent de l'espace"; continue
        for t in d["savoir"]["tables"]:
            shutil.copy2(ES.ESPACE / "index" / f"{i}{t}.parquet", REG / "index" / f"{i}{t}.parquet")
        m = json.load(open(m_espace))
        m["publication"] = {"espace": nom, "tables": d["savoir"]["tables"],
                            "publie_le": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
        json.dump(m, open(REG / "index" / f"{i}.manifeste.json", "w"), ensure_ascii=False, indent=1, default=str)
        res[i] = m["empreinte"]
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    IDX.mkdir(exist_ok=True); SORTIE.mkdir(exist_ok=True)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "etat"
    {"etat": etat, "compiler": lambda: compiler(sys.argv[2:] or None), "simuler": simuler, "rapport": rapport,
     "journal": lambda: __import__(__package__ + ".journal", fromlist=["rejouer"]).rejouer(), "publier": publier}[cmd]()

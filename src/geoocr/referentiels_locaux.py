"""Referentiels locaux : un fichier de l'utilisateur (objets nommes ou codes, avec leur position) lu comme les referentiels nationaux.

ajouter() lit un fichier (GeoJSON, GeoPackage, Shapefile, CSV, Parquet, base DuckDB) et l'installe dans le registre de
l'instance : <registre>/referentiels/<identifiant>/ (regle.json, catalogue, geometries). La regle suit la forme des referentiels
nommes (referentiels_nommes.py) : source de protocole « fichier », jamais de reseau. Un fichier installe peut donc etre corrige a
la main (motifs, mots, mots vides) sans toucher au code.

lire() lit un document avec les seuls referentiels locaux : aucun paquet de donnees n'est necessaire, dans aucun pays. Un objet
est reconnu par :
- son code, ecrit tel quel. Un code fait de chiffres seuls est aussi un nombre : il n'est lu qu'apres un mot declare, ou suivi
  du nom de son objet (ligne de tableau) ;
- un mot declare suivi de son nom (« captage de la Foux »), ou son nom suivi du mot (« Nakuru County ») ;
- son nom complet, avec ses majuscules, s'il compte au moins deux mots porteurs de sens. Un nom d'un seul mot demande un mot declare.
Deux objets de meme nom sont departages par la zone donnee a la lecture ; sinon la mention est marquee ambigue.
"""
import json
import re
import shutil
import time
from pathlib import Path

from .chemins import REG
from . import referentiels_nommes as RN

MOTS_VIDES = ["de", "du", "des", "la", "le", "les", "l", "d", "et", "en", "sur", "sous", "a", "au", "aux", "the", "of", "and", "at", "on", "in"]
_LIEN = r"(?:\s+(?:de\s+la|de\s+l['’]|du|des|de|d['’]|la|le|les|l['’]|et|of\s+the|of|the|and|del|de\s+los|do|da|van|von|der)\b)*"
LECTURE = {
    "connecteur": r"\s*(?:[:\-–]\s*)?(?:(?:n°|no\.?|#)\s*)?(?:(?:de\s+la|de\s+l['’]|du|des|de|d['’]|of\s+the|of|the)\s*)?",
    "nom": r"[^\W_][\w'’.\-]*(?:" + _LIEN + r"[ \t]+[^\W_][\w'’.\-]*){0,11}",
    "nom_entre_guillemets": r"\s*[«\"“]\s*([^»\"”\n]{2,160}?)\s*[»\"”]",
    "suite_enumeration": r"\s*(?:,|et|ou|and|or)\s+(?P<reste>(?:de\s+la|de\s+l['’]|du|des|de|d['’]|the)\s*)?(?=[^\W\d_a-zà-ÿ])",
    "mots_vides": MOTS_VIDES, "mots_max_nom": 12}
LON, LAT = ("lon", "lng", "long", "longitude", "x"), ("lat", "latitude", "y")
DOSSIER = "referentiels"


class ReferentielInvalide(ValueError):
    """Fichier ou options qui ne donnent pas un referentiel utilisable ; le message dit quoi changer."""


def racine(registre=None): return Path(registre or REG) / DOSSIER


# ------------------------------------------------------------------ lecture du fichier
def _table(fichier, table=None, crs=None):
    """GeoDataFrame en EPSG:4326 d'un fichier geographique, d'un tableau a coordonnees ou d'une table DuckDB."""
    import geopandas as gpd
    import pandas as pd
    f = Path(fichier)
    if not f.exists(): raise ReferentielInvalide(f"fichier absent : {f}")
    s = f.suffix.lower()
    if s in (".csv", ".tsv", ".txt"): D = pd.read_csv(f, sep=None, engine="python", dtype=str, encoding="utf-8-sig")
    elif s in (".duckdb", ".db"):
        import duckdb
        con = duckdb.connect(str(f), read_only=True)
        try:
            noms = [r[0] for r in con.execute("select table_name from information_schema.tables order by 1").fetchall()]
            if table not in noms: raise ReferentielInvalide(f"preciser --table parmi : {', '.join(noms) or 'aucune table'}")
            D = con.execute('select * from "' + table.replace('"', '""') + '"').df()
        finally: con.close()
    elif s == ".parquet":
        try: D = gpd.read_parquet(f)
        except ValueError: D = pd.read_parquet(f)
    else: D = gpd.read_file(f, **({"layer": table} if table else {}))
    if not isinstance(D, gpd.GeoDataFrame):
        bas = {str(c).strip().lower(): c for c in D.columns}
        x, y = next((bas[c] for c in LON if c in bas), None), next((bas[c] for c in LAT if c in bas), None)
        wkt = next((bas[c] for c in ("wkt", "geom", "geometry", "the_geom") if c in bas), None)
        nombre = lambda c: pd.to_numeric(D[c].astype(str).str.strip().str.replace(",", ".", regex=False), errors="coerce")
        if x is not None and y is not None: g = gpd.points_from_xy(nombre(x), nombre(y))
        elif wkt is not None: g = gpd.GeoSeries.from_wkt(D[wkt].where(D[wkt].notna()), on_invalid="ignore").values
        else: raise ReferentielInvalide("aucune position : attendre des colonnes lon et lat, ou une colonne wkt")
        D = gpd.GeoDataFrame(D.drop(columns=[wkt] if wkt else []), geometry=g, crs=crs or 4326)
    elif D.crs is None or crs: D = D.set_crs(crs or 4326, allow_override=True)
    if D.crs.to_epsg() != 4326: D = D.to_crs(4326)
    fini = ~D.geometry.isna() & ~D.geometry.is_empty
    b = D.geometry.bounds
    fini &= b.minx.ge(-180) & b.maxx.le(180) & b.miny.ge(-90) & b.maxy.le(90)
    return D[fini].reset_index(drop=True), int((~fini).sum())


def _colonne(D, voulue, essais, role, obligatoire):
    bas = {str(c).lower(): c for c in D.columns if c != D.geometry.name}
    if voulue:
        if voulue.lower() not in bas: raise ReferentielInvalide(f"colonne {role} « {voulue} » absente ; colonnes : {', '.join(map(str, bas.values()))}")
        return bas[voulue.lower()]
    c = next((bas[e] for e in essais if e in bas), None)
    if c is None and obligatoire: raise ReferentielInvalide(f"preciser la colonne {role} parmi : {', '.join(map(str, bas.values()))}")
    return c


def _texte(v):
    if v is None or v != v: return ""
    if isinstance(v, float) and v.is_integer(): v = int(v)
    return " ".join(str(v).split())


# ------------------------------------------------------------------ installer, lister, retirer
def ajouter(fichier, identifiant=None, libelle=None, nom=None, code=None, mots=(), table=None, crs=None, licence="", remplacer=False,
            registre=None):
    """Installe un fichier comme referentiel de l'instance ; rend son resume (objets lus, ecartes, codes, facons de lire)."""
    import shapely
    from shapely.geometry import mapping
    ident = re.sub(r"[^a-z0-9]+", "_", RN.norm(identifiant or Path(fichier).stem)).strip("_")
    if not ident: raise ReferentielInvalide("identifiant vide : donner --id")
    dossier = racine(registre) / ident
    if dossier.exists() and not remplacer: raise ReferentielInvalide(f"le referentiel {ident} existe deja (--remplacer pour le refaire)")
    D, sans_position = _table(fichier, table, crs)
    cn = _colonne(D, nom, ("nom", "name", "libelle", "label", "title", "titre"), "du nom", True)
    cc = _colonne(D, code, ("code", "id", "ref", "identifiant", "identifier"), "du code", False)
    objets, geoms, doubles = [], {}, 0
    for i, r in enumerate(D[[cn] + ([cc] if cc and cc != cn else [])].itertuples(index=False), 1):
        n, c = _texte(r[0]), _texte(r[-1]) if cc else str(i)
        if not c or not (n or cc): continue
        if c in geoms: doubles += 1; continue
        geoms[c] = D.geometry.iloc[i - 1]; objets.append({"id": c, "nom": n or c})
    if not objets: raise ReferentielInvalide("aucun objet utilisable (nom et position)")
    ecrits = bool(cc) and str(cc).lower() != "id"        # « id » est le plus souvent un numero de ligne : lu seulement s'il est demande
    ecrits = ecrits or bool(code)
    chiffres = sum(o["id"].isdigit() for o in objets) if ecrits else 0
    lib = libelle or ident.replace("_", " ").capitalize()
    regle = {
        "nature_regle": "referentiel_nomme", "referentiel": f"local:{ident}", "famille": ident,
        "source": {"protocole": "fichier", "fichier": Path(fichier).name, "champ_code": "id", "champ_nom": "nom", "champs": {},
                   "catalogue": "complet", "licence": licence, "lu_le": time.strftime("%Y-%m-%d")},
        "couches": {"objet": {"libelle": lib}},
        "acquisition": {"cache": f"../{DOSSIER}/{ident}", "simplification_deg": 0, "processus": 1},
        "lecture": {**LECTURE, "tetes": [{"motif": rf"(?i:\b{_mot(m)}\b)", "couches": ["objet"]} for m in mots],
                    "codes_ecrits": ecrits, "noms_seuls": True},
        "decision": {"homonymes_couches_differentes_max": 1}}
    neuf = dossier.with_name(dossier.name + ".nouveau")
    if neuf.exists(): shutil.rmtree(neuf)
    (neuf / "catalogue").mkdir(parents=True)
    _json(neuf / "regle.json", regle)
    _json(neuf / "catalogue" / "objet.json", {"couche": "objet", "objets": objets})
    _json(neuf / "geometries.json", {c: mapping(shapely.make_valid(g)) for c, g in geoms.items()}, None)
    if dossier.exists(): shutil.rmtree(dossier)
    neuf.rename(dossier)
    seuls = sum(len(_porteurs(o["nom"])) < 2 for o in objets)
    avis = []
    if chiffres and not mots: avis.append(f"{chiffres} codes sont des nombres : lus seulement suivis de leur nom, ou apres un mot declare par --mot")
    if seuls and not mots: avis.append(f"{seuls} noms d'un seul mot : lus seulement avec leur code, ou a cote d'un mot declare par --mot")
    return {"referentiel": ident, "libelle": lib, "objets": len(objets), "sans_position": sans_position, "codes_en_double": doubles,
            "colonne_nom": str(cn), "colonne_code": str(cc) if cc else None, "codes_lus": ecrits, "mots": list(mots),
            "dossier": str(dossier), "avis": avis}


def _mot(m): return r"\s+".join(re.escape(x) for x in m.split()) + "s?"


def _json(p, o, indent=1): p.write_text(json.dumps(o, ensure_ascii=False, indent=indent), encoding="utf-8")


def _porteurs(nom): return [m for m in RN.norm(nom).split() if m not in MOTS_VIDES and (len(m) > 1 or m.isdigit())]


def lister(registre=None):
    from . import donnees as DO
    out, paquets = [], DO.installes(registre)
    for f in sorted(racine(registre).glob("*/regle.json")):
        R = json.loads(f.read_text(encoding="utf-8")); C = json.loads((f.parent / "catalogue" / "objet.json").read_text(encoding="utf-8"))
        out.append({"referentiel": f.parent.name, "libelle": R["couches"]["objet"]["libelle"], "objets": len(C["objets"]),
                    "fichier": R["source"]["fichier"], "lu_le": R["source"]["lu_le"], "licence": R["source"]["licence"],
                    "venu_de": paquets.get(DO.PREFIXE_REFERENTIEL + f.parent.name, {}).get("depot")})
    return out


def publier(identifiant, vers, version="0.1.0", producteur="", registre=None):
    """Ecrit un referentiel comme paquet d'un depot (dossier a deposer tel quel : serveur web, jeu Hugging Face, S3) ; une autre
    instance l'installe par geoocr donnees installer referentiel-<id> --depuis DEPOT. Le depot garde ses autres paquets."""
    from . import __version__, donnees as DO
    d = racine(registre) / identifiant
    fiche = next((r for r in lister(registre) if r["referentiel"] == identifiant), None)
    if not fiche: raise ReferentielInvalide(f"referentiel inconnu : {identifiant}")
    if not fiche["licence"]: raise ReferentielInvalide("licence absente : la donner a l'ajout (--licence, avec --remplacer)")
    if not re.fullmatch(r"\d+(\.\d+)*", version): raise ReferentielInvalide(f"version attendue en nombres (0.1.0) : {version}")
    nom, vers = DO.PREFIXE_REFERENTIEL + identifiant, Path(vers)
    index = vers / "index.json"
    idx = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {"format": DO.FORMAT_DEPOT, "paquets": {}}
    if idx.get("format") != DO.FORMAT_DEPOT: raise ReferentielInvalide(f"{index} n'est pas l'index d'un depot de paquets")
    if version in idx["paquets"].get(nom, []): raise ReferentielInvalide(f"{nom} {version} est deja dans ce depot : donner une autre --version")
    dest, fichiers = vers / nom / version, []
    for f in sorted(x for x in d.rglob("*") if x.is_file()):
        c = f"{DOSSIER}/{identifiant}/{f.relative_to(d).as_posix()}"
        (dest / "fichiers" / c).parent.mkdir(parents=True, exist_ok=True); shutil.copy2(f, dest / "fichiers" / c)
        fichiers.append({"chemin": c, "octets": f.stat().st_size, "sha256": DO.sha256(f)})
    _json(dest / "paquet.json", {
        "format": DO.FORMAT_PAQUET, "nom": nom, "version": version, "titre": fiche["libelle"], "requiert": [],
        "geoocr": {"construit_avec": __version__, "serie": DO.serie(__version__)}, "ensembles": {}, "producteur": producteur,
        "licences": {fiche["licence"]: [identifiant]}, "publication": {"publiable": True, "raisons": []},
        "octets": sum(f["octets"] for f in fichiers), "fichiers": fichiers})
    idx["paquets"].setdefault(nom, []).append(version); _json(index, idx)
    return {"paquet": nom, "version": version, "objets": fiche["objets"], "licence": fiche["licence"], "depot": str(vers),
            "installer": f"geoocr donnees installer {nom} --depuis DEPOT"}


def retirer(identifiant, registre=None):
    d = racine(registre) / identifiant
    if identifiant not in {r["referentiel"] for r in lister(registre)}: raise ReferentielInvalide(f"referentiel inconnu : {identifiant}")
    from . import donnees as DO
    if DO.PREFIXE_REFERENTIEL + identifiant in DO.installes(registre): DO.retirer(DO.PREFIXE_REFERENTIEL + identifiant, registre)
    shutil.rmtree(d, ignore_errors=True)
    return {"retire": identifiant}


# ------------------------------------------------------------------ lecture
class Local(RN.Referentiel):
    """Referentiel de fichier : catalogue et geometries installes, aucun appel de service."""

    def __init__(self, dossier):
        self.dossier = Path(dossier)
        super().__init__(json.loads((self.dossier / "regle.json").read_text(encoding="utf-8")), cache=self.dossier)
        self.charger()
        self._geoms = json.loads((self.dossier / "geometries.json").read_text(encoding="utf-8"))
        L = self.R["lecture"]
        codes = sorted((z["id"] for z in self.par_code_unique()), key=len, reverse=True) if L.get("codes_ecrits") else []
        self.codes_ecrits = set(codes)
        self.premiers = {}          # premier mot du nom -> [(mots du nom, objet)]
        for z in self.par_code_unique():
            mots = tuple(RN.norm(z["nom"]).split())
            if L.get("noms_seuls") and len(_porteurs(z["nom"])) >= 2: self.premiers.setdefault(mots[0], []).append((mots, z))

    def par_code_unique(self): return [L[0] for L in self.par_code.values()]

    def geometrie(self, z):
        from shapely.geometry import shape
        if z["id"] not in self.geoms: self.geoms[z["id"]] = shape(self._geoms[z["id"]])
        return self.geoms[z["id"]]


_CODE = re.compile(r"[^\W_]+(?:[./_\-][^\W_]+)*")
_MOT = re.compile(r"[^\W_]+")
_ENTRE = re.compile(r"[\s|;:,()\[\]–-]*")


def lire_texte(texte, REF, lec, zone=None):
    """[{debut, fin, objet, raison, ambigu}] des objets d'un referentiel lus dans un texte. zone : (ouest, sud, est, nord)."""
    out, pris = [], []
    libre = lambda a, b: not any(x < b and a < y for x, y in pris)

    def retenir(a, b, zs, raison):
        zs = list({z["id"]: z for z in zs}.values())
        if zone and len(zs) > 1:
            import shapely
            zs = [z for z in zs if REF.geometrie(z).intersects(shapely.box(*zone))] or zs
        pris.append((a, b)); out.append({"debut": a, "fin": b, "objet": zs[0], "raison": raison, "ambigu": len(zs) > 1})

    tetes = lec.tetes_du(texte)
    for m in _CODE.finditer(texte):
        if m.group() not in REF.codes_ecrits: continue
        t = next((t for t in tetes if lec.connecteur.fullmatch(texte, t[1], m.start())), None)
        a, b = t[0] if t else m.start(), m.end()
        # le nom du meme objet a la suite du code (ligne de tableau) : les deux se confirment
        s = _ENTRE.match(texte, b).end()
        lg, zs = RN._prefixes(REF, texte[s:s + 200], ["objet"], lec.mots_max)
        confirme = any(z["id"] == m.group() for z in zs)
        if confirme: b = s + lg
        if m.group().isdigit() and t is None and not confirme: continue
        if libre(a, b): retenir(a, b, REF.par_code[m.group()], "code_nom" if confirme else "code")
    for a, b, couches, _ in tetes:
        for i, (na, nb, nom, guillemets) in enumerate(lec.noms_apres(texte, b)):
            lg, zs = RN._prefixes(REF, nom, couches, lec.mots_max)
            debut = a if i == 0 else na
            lg = len(nom[:lg].rstrip(".-'’"))
            if zs and libre(debut, na + lg): retenir(debut, na + lg, zs, "mot_nom")
    mots = [(w, m.start(), m.end()) for m in _MOT.finditer(texte) for w in RN.norm(m.group()).split()]
    # le mot suit le nom (« Nakuru County ») : le plus long nom qui finit juste avant lui, avec sa majuscule
    fins = {b: i for i, (_, _, b) in enumerate(mots)}
    for a, b, couches, _ in tetes:
        i = fins.get(len(texte[:a].rstrip(" \t")))
        if i is None: continue
        for k in range(min(lec.mots_max, i + 1), 0, -1):
            debut, fin = mots[i - k + 1][1], mots[i][2]
            if not texte[debut].isupper(): continue
            tete = mots[i - k + 1][0]
            zs = [z for c in couches for cle in REF.cles(texte[debut:fin]) for z in REF.par_cle.get((c, cle), [])
                  if tete not in REF.vides or RN.norm(z["nom"]).split()[0] == tete]
            if zs:
                if libre(debut, b): retenir(debut, b, zs, "nom_mot")
                break
    for i, (w, a, _) in enumerate(mots):
        if w not in REF.premiers or not (texte[a].isupper() or texte[a].isdigit()): continue
        L_ = [(n, z) for n, z in REF.premiers[w] if tuple(x for x, _, _ in mots[i:i + len(n)]) == n]
        if not L_: continue
        k = max(len(n) for n, _ in L_); b = mots[i + k - 1][2]
        ecrit = [x for x in _MOT.findall(texte[a:b]) if RN.norm(x) not in REF.vides]
        if libre(a, b) and sum(x[0].isupper() or x[0].isdigit() for x in ecrit) >= 2: retenir(a, b, [z for n, z in L_ if len(n) == k], "nom")
    return sorted(out, key=lambda f: f["debut"])


def lire(source, referentiels=None, zone=None, envoi_permis=False, registre=None):
    """Lit un document (tout format de l'ingestion) avec les referentiels locaux ; rend une FeatureCollection : un objet par
    entite, ses mentions (page, texte, positions) dans ses proprietes."""
    from . import ingestion
    from shapely.geometry import mapping
    noms = [r["referentiel"] for r in lister(registre)]
    voulus = list(referentiels or noms)
    inconnus = [r for r in voulus if r not in noms]
    if inconnus or not voulus: raise ReferentielInvalide(f"referentiel inconnu : {', '.join(inconnus)}" if inconnus else "aucun referentiel local : geoocr referentiel ajouter FICHIER")
    X = ingestion.extraire(source, envoi_permis=envoi_permis, vision=False)
    F = {}
    for r in voulus:
        REF = Local(racine(registre) / r); lec = RN.Lecteur(REF.R)
        for p in X["pages"]:
            t = p["texte"] or ""
            for m in lire_texte(t, REF, lec, zone):
                z = m["objet"]
                f = F.setdefault((r, z["id"]), {"type": "Feature", "id": f"local:{r}:{z['id']}", "geometry": mapping(REF.geometrie(z)), "properties": {
                    "referentiel": r, "type": REF.couches["objet"]["libelle"], "code": z["id"], "nom": z["nom"], "ambigu": True, "mentions": []}})
                f["properties"]["ambigu"] &= m["ambigu"]
                f["properties"]["mentions"].append({"page": p["numero"], "debut": m["debut"], "fin": m["fin"], "texte": " ".join(t[m["debut"]:m["fin"]].split()),
                                                    "reconnu_par": m["raison"], "contexte": " ".join(t[max(0, m["debut"] - 60):m["fin"] + 60].split())})
    return {"type": "FeatureCollection", "features": list(F.values()),
            "document": {"titre": X["titre"], "pages": len(X["pages"]), "pages_sans_texte": X["pages_a_extraire"], "referentiels": voulus}}

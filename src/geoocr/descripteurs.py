"""Descripteurs referentiel-table/0.1 des index geomind (contrat du projet Widgets Grist/projects/referentiels).

Un descripteur dit, pour une table exportee vers Grist ou Atlas, quelle colonne est la cle, le libelle, la geometrie (WKT en
EPSG:4326, longitude puis latitude), les identifiants secondaires et d'ou vient la table. Les colonnes gardent leur nom ;
deux colonnes seulement sont ajoutees a l'export, et seulement si besoin :
- cle_geomind : cle composee (plusieurs champs joints par « | ») quand l'identite declaree en a plusieurs ;
- geometrie   : WKT EPSG:4326 calcule depuis la geometrie de l'index (WKB, x/y, LAMBERT_X/LAMBERT_Y).

Tout vient de la declaration (identite, noms, geometrie) et du manifeste (empreinte, licence resultante) : un ecart entre la
declaration et l'index (cle absente ou non unique, systeme de coordonnees different) rend l'ensemble non exportable, avec sa raison.
"""
from .chemins import PAQUET
import json, re
from pathlib import Path

import jsonschema
import pandas as pd
import pyarrow.parquet as pq
import shapely
from pyproj import Transformer

CONTRAT = "referentiel-table/0.1"
SCHEMA = json.load(open(PAQUET / "contrats" / "referentiel-table.schema.json"))
VALIDEUR = jsonschema.Draft202012Validator(SCHEMA)
LIBELLES_CONNUS = ["nom", "libelle", "LIBELLE", "nom_officiel", "graphie_du_toponyme", "NOMRS", "LIB", "titre", "forme", "tete", "expression",
                   "preusuel", "valeur", "test", "requete"]
TYPES = {"string": "string", "large_string": "string", "int64": "integer", "int32": "integer", "double": "number", "float": "number",
         "bool": "boolean", "binary": "string"}
VERS_WGS84 = {2154: Transformer.from_crs(2154, 4326, always_xy=True)}


def nom_de(id_):
    return re.sub(r"[^a-z0-9_-]+", "-", id_.lower()).strip("-")[:64]


def table_de(id_):
    return ("Geomind_" + re.sub(r"[^A-Za-z0-9]+", "_", id_)).strip("_")


def champs_cle(d):
    cle = (d.get("identite") or {}).get("cle")
    if not cle: return None
    return [c.strip() for c in cle.split(",")]


def colonnes_geometrie(cols):
    if "geometry" in cols: return ("wkb", ["geometry"])
    for x, y in (("x", "y"), ("LAMBERT_X", "LAMBERT_Y")):
        if x in cols and y in cols: return ("xy", [x, y])
    return None


def crs_mesure(df, geo):
    """Systeme de coordonnees de l'index, mesure sur les valeurs (et non suppose)."""
    if geo[0] == "wkb":
        g = shapely.from_wkb(df[geo[1][0]].dropna().head(200).values)
        b = shapely.total_bounds(g)
    else:
        v = df[geo[1]].apply(pd.to_numeric, errors="coerce").dropna().head(200)
        b = [v.iloc[:, 0].min(), v.iloc[:, 1].min(), v.iloc[:, 0].max(), v.iloc[:, 1].max()]
    if all(abs(x) <= 180 for x in b): return "EPSG:4326"
    if 0 < b[0] and b[2] < 1.3e6 and 6.0e6 < b[1] and b[3] < 7.2e6: return "EPSG:2154"
    return "inconnu"


def wkt_4326(df, geo, crs):
    if geo[0] == "wkb":
        g = shapely.from_wkb(df[geo[1][0]].values)
    else:
        v = df[geo[1]].apply(pd.to_numeric, errors="coerce")
        g = shapely.points(v.iloc[:, 0].values, v.iloc[:, 1].values)
    if crs == "EPSG:2154":
        g = shapely.transform(g, lambda c: __import__("numpy").column_stack(VERS_WGS84[2154].transform(c[:, 0], c[:, 1])))
    return shapely.to_wkt(g, rounding_precision=7, trim=True)


def source_de(d, manifeste):
    s, src = d.get("source") or {}, {"licence": manifeste.get("licence_resultante") or "", "millesime": f"geomind {manifeste.get('empreinte', '')}"}
    url = ((s.get("acces") or {}).get("url") or "").split()
    if d["nature"] == "source" and url and url[0].startswith("http"):
        src["adresse"] = url[0]
        if "/wfs" in url[0] or (len(url) > 1 and ":" in url[1]):
            src["type"] = "wfs"
            if len(url) > 1: src["couche"] = url[1]
        else:
            src["type"] = "api" if ("api" in url[0] or "geocodage" in url[0]) else "tabulaire"
    elif d["nature"] == "source" and url:
        src.update(type="api", adresse=" ".join(url))
    else:
        src.update(type="tabulaire", adresse=f"geomind:index/{d['id']}.parquet")
    return src


def decrire(d, manifeste, chemin_index):
    """-> (ligne de c.descripteurs, descripteur ou None)."""
    lig = {"ensemble": d["id"], "nom": nom_de(d["id"]), "table": table_de(d["id"]), "exportable": False, "raison": "",
           "cle_unique": None, "libelle_devine": False, "crs_declare": (d.get("geometrie") or {}).get("crs", ""), "crs_mesure": "",
           "descripteur": "", "erreurs_schema": ""}
    if (d.get("source") or {}).get("acces", {}).get("type") == "service":
        lig["raison"] = "service interroge : son index est le catalogue des requetes, pas des objets"; return lig, None
    if not Path(chemin_index).exists():
        lig["raison"] = "index absent"; return lig, None
    cols = pq.read_schema(chemin_index).names
    cle = champs_cle(d)
    if not cle:
        lig["raison"] = "pas de cle declaree (identite.cle)"; return lig, None
    manquants = [c for c in cle if c not in cols]
    if manquants:
        lig["raison"] = f"cle declaree absente de l'index : {', '.join(manquants)}"; return lig, None
    geo = colonnes_geometrie(cols)
    df = pd.read_parquet(chemin_index, columns=sorted(set(cle) | set(geo[1] if geo else [])))
    lig["cle_unique"] = bool(not df.duplicated(subset=cle).any())
    if not lig["cle_unique"]:
        lig["raison"] = f"cle non unique ({int(df.duplicated(subset=cle).sum())} doublons) : le contrat exige une cle qui identifie un objet"
        return lig, None
    desc = {"contrat": CONTRAT, "nom": lig["nom"], "table": lig["table"], "cle": cle[0] if len(cle) == 1 else "cle_geomind"}
    principaux = [n["champ"] for n in d.get("noms") or [] if n.get("role") == "principal" and n.get("champ") in cols]
    lib = principaux[0] if principaux else next((c for c in LIBELLES_CONNUS if c in cols), None)
    if lib:
        desc["libelle"] = lib; lig["libelle_devine"] = not principaux
    if geo:
        lig["crs_mesure"] = crs_mesure(df, geo)
        if lig["crs_mesure"] == "inconnu":
            lig["raison"] = "systeme de coordonnees de l'index non reconnu"; return lig, None
        desc["geometrie"] = {"colonne": "geometrie", "format": "wkt", "crs": "EPSG:4326"}
    pivots = [p for p in (d.get("identite") or {}).get("pivots") or [] if p.get("champ") in cols]
    if pivots:
        desc["identifiants"] = [{"colonne": p["champ"], "referentiel": nom_de(p["espace"])} for p in pivots]
    desc["source"] = source_de(d, manifeste)
    sch = pq.read_schema(chemin_index)
    attributs = [{"name": f.name, "type": TYPES.get(str(f.type), "string")} for f in sch if f.name not in (geo[1] if geo and geo[0] == "wkb" else [])]
    if len(cle) > 1:
        attributs.insert(0, {"name": "cle_geomind", "type": "string", "description": "cle composee : " + " | ".join(cle)})
    if geo:
        attributs.append({"name": "geometrie", "type": "string", "description": "WKT EPSG:4326 (longitude, latitude)"})
    for a in attributs:
        if a["name"] == desc["cle"]: a["constraints"] = {"required": True, "unique": True}
    desc["attributs"] = attributs
    erreurs = [e.message for e in VALIDEUR.iter_errors(desc)]
    lig.update(exportable=not erreurs, descripteur=json.dumps(desc, ensure_ascii=False, sort_keys=True), erreurs_schema=" ; ".join(erreurs))
    if lig["crs_declare"] and lig["crs_mesure"] and lig["crs_declare"] != lig["crs_mesure"]:
        lig["raison"] = f"ecart de declaration : geometrie.crs {lig['crs_declare']} mais l'index est en {lig['crs_mesure']} (export corrige)"
    return lig, (desc if not erreurs else None)


def table_exportee(d, desc, chemin_index, limite=None):
    """La table telle qu'exportee : colonnes de l'index (geometrie binaire remplacee par le WKT), plus cle_geomind si besoin."""
    df = pd.read_parquet(chemin_index)
    if limite: df = df.head(limite)
    cle = champs_cle(d)
    if desc["cle"] == "cle_geomind":
        df.insert(0, "cle_geomind", df[cle].astype(str).agg("|".join, axis=1))
    geo = colonnes_geometrie(list(df.columns))
    if "geometrie" in desc:
        crs = crs_mesure(df, geo)
        df["geometrie"] = wkt_4326(df, geo, crs)
        if geo[0] == "wkb": df = df.drop(columns=geo[1])
    return df

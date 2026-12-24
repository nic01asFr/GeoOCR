"""Execute les requetes declarees dans le bloc `interrogation` d'un service (aucun telechargement en masse).

Une requete declaree :
  {"but": ..., "couche": "BDTOPO_V3:toponymie" ou "BDTOPO_V3:{couche}" (wfs) | "chemin": "/epcis" (rest),
   "parametres": {"CQL_FILTER": "graphie_du_toponyme ILIKE '{tete} %'", ...},   # {x} : parametre d'appel
   "resultat": "compte" | "liste",
   "lit": {"total": "numberMatched" | "total_results" | null, "liste": "features" | "results" | "",
           "champs": {"nom": "properties.graphie_du_toponyme", "id": ..., "classe": ..., "nature": ..., "insee": ..., "score": ...}}}
  Champs calcules : "@emprise" (lon_min,lat_min,lon_max,lat_max de la geometrie), "@geometrie" (geometrie GeoJSON telle quelle).
Les reponses sont gardees dans cache/interrogations/ (cache de requetes : reconstructible, ne fait jamais autorite).
"""
import hashlib, json, re, threading, time
from pathlib import Path

import requests

from .chemins import REG, PAQUET
CACHE = REG / "cache" / "interrogations"
UA = {"User-Agent": "geoocr/0.1"}
_dernier_appel = {}
_verrou = threading.Lock()


class Reponse(dict):
    """total (ou None si le service ne compte pas), lignes (champs lus selon la declaration), ms, http, url, erreur."""


def _cql(v):
    return str(v).replace("'", "''")


def _remplir(gabarit, params, cql):
    def sub(m):
        v = params[m.group(1)]
        return _cql(v) if cql else str(v)
    return re.sub(r"\{(\w+)\}", sub, gabarit)


def _chemin(obj, chemin):
    for p in chemin.split("."):
        if isinstance(obj, list) and p.isdigit():
            obj = obj[int(p)] if len(obj) > int(p) else None; continue
        if isinstance(obj, list):
            obj = obj[0] if obj else None
        if obj is None: return None
        obj = obj.get(p) if isinstance(obj, dict) else None
    if isinstance(obj, list) and len(obj) == 1: obj = obj[0]
    return obj


def _emprise(geom):
    pts = []
    def visiter(c):
        if isinstance(c, list) and c and isinstance(c[0], (int, float)): pts.append(c[:2])
        elif isinstance(c, list):
            for x in c: visiter(x)
    visiter((geom or {}).get("coordinates"))
    if not pts: return None
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    return f"{min(xs):.6f},{min(ys):.6f},{max(xs):.6f},{max(ys):.6f}"


def _attendre(service, debit):
    """Espacement par service, commun a tous les fils : le debit declare n'est jamais depasse."""
    if not debit: return
    with _verrou:
        prochain = max(time.time(), _dernier_appel.get(service, 0) + 1.0 / debit)
        _dernier_appel[service] = prochain
    if prochain > time.time(): time.sleep(prochain - time.time())


def executer(decl, nom_requete, cache=True, essais=4, delai=None, cache_seul=False, **params):
    """delai : plafond de temps par essai (s), sinon celui du service ; un appel borne echoue vite plutot que de bloquer un fil.
    cache_seul : aucune requete reseau ; une requete absente du cache rend erreur « hors_cache » (mesure du volume a interroger)."""
    it = decl["interrogation"]; rq = it["requetes"][nom_requete]
    proto = it["protocole"]
    p = {}
    for k, v in rq.get("parametres", {}).items():
        if isinstance(v, str):
            optionnel = v.startswith("?")
            g = v[1:] if optionnel else v
            noms = re.findall(r"\{(\w+)\}", g)
            if optionnel and any(params.get(n) in (None, "") for n in noms): continue
            p[k] = _remplir(g, params, cql=(proto == "wfs" and k == "CQL_FILTER"))
        else:
            p[k] = v
    if proto == "wfs":
        url = it["url"]
        p = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": _remplir(rq["couche"], params, cql=False),
             **it.get("parametres_communs", {}), **p}
        if rq["resultat"] == "compte": p["RESULTTYPE"] = "hits"; p.pop("OUTPUTFORMAT", None)
    else:
        url = it["url"] + _remplir(rq["chemin"], params, cql=False)
    cle = hashlib.sha256(json.dumps([url, p], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
    f = CACHE / decl["id"] / f"{nom_requete}_{cle}.json"
    if cache and f.exists():
        return Reponse(json.load(open(f)))
    if cache_seul:
        return Reponse(url=url, http=None, ms=0, total=None, lignes=[], erreur="hors_cache")
    r, t0, err = None, time.time(), None
    for i in range(essais):
        _attendre(decl["id"], it.get("debit_par_s"))
        try:
            r = requests.get(url, params=p, headers=UA, timeout=delai or it.get("delai_s", 60))
        except requests.RequestException as e:
            err = f"{type(e).__name__}"; time.sleep(2 ** i); continue
        if r.status_code in (429, 500, 502, 503, 504):
            err = f"HTTP {r.status_code}"; time.sleep(float(r.headers.get("retry-after", 2 ** i))); continue
        break
    rep = Reponse(url=r.url if r is not None else url, http=r.status_code if r is not None else None,
                  ms=round((time.time() - t0) * 1000), total=None, lignes=[], erreur=err)
    if r is not None and r.status_code == 200:
        lit = rq.get("lit", {})
        if rq["resultat"] == "compte" and proto == "wfs":
            m = re.search(r'numberMatched="([^"]+)"', r.text)
            rep["total"] = int(m.group(1)) if m and m.group(1).isdigit() else None
        else:
            try:
                j = r.json()
            except ValueError:
                rep["erreur"] = "reponse non JSON : " + r.text[:200]; j = None
            if j is not None:
                if lit.get("total"):
                    t = _chemin(j, lit["total"])
                    rep["total"] = int(t) if isinstance(t, (int, float)) or (isinstance(t, str) and t.isdigit()) else None
                liste = _chemin(j, lit["liste"]) if lit.get("liste") else j
                if isinstance(liste, dict): liste = [liste]
                for o in (liste or []):
                    rep["lignes"].append({k: (_emprise(o.get("geometry")) if c == "@emprise" else o.get("geometry") if c == "@geometrie"
                                              else _chemin(o, c)) for k, c in lit.get("champs", {}).items()})
                if rq["resultat"] == "compte" and rep["total"] is None and not lit.get("total"):
                    rep["total"] = len(rep["lignes"])
        e = rep.get("erreur") or ""
        rep["erreur"] = e if e.startswith("reponse") else None
    elif r is not None:
        rep["erreur"] = f"HTTP {r.status_code} {r.text[:200]}"
    if rq.get("emprise") == "client" and params.get("bbox"):
        x0, y0, x1, y1 = (float(v) for v in str(params["bbox"]).split(","))
        rep["lignes"] = [l for l in rep["lignes"] if l.get("lon") is not None and x0 <= l["lon"] <= x1 and y0 <= l["lat"] <= y1]
    if cache and rep["http"] == 200 and not rep["erreur"]:
        f.parent.mkdir(parents=True, exist_ok=True); json.dump(rep, open(f, "w"), ensure_ascii=False)
    return rep

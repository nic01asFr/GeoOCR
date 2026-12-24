"""Couches interrogees de decrire : ce que des services publics disent d'un lieu, au contrat fait/0.1 (methode « interroge »).

| Couche     | Predicats                                              | Service                                       |
|------------|--------------------------------------------------------|-----------------------------------------------|
| urbanisme  | zone_urba, document_urbanisme, prescription_urba       | Geoportail de l'urbanisme (WFS Geoplateforme) |
| risques    | risque (un fait par risque connu, code = risque)       | Georisques, rapport de risques                |
| cadastre   | parcelle                                               | PCI Express (WFS Geoplateforme)               |
| topo       | altitude, troncon_route                                | RGE ALTI ; BD TOPO (WFS Geoplateforme)        |
| bati       | batiment, classe_dpe                                   | BDNB (offre ouverte), par l'adresse BAN       |
| immobilier | mutation_dvf                                           | DVF, mutations de la section cadastrale       |
| economie   | etablissement                                          | recherche-entreprises (SIRENE)                |

Chaque service est declare ici (adresse, delai, debit, licence, autorite) et lu par une fonction courte : la reponse d'un
service ne se lit pas par une seule regle (rapport de risques en arbre, mutations par lots, chaine adresse -> batiment).
Les reponses sont gardees dans <registre>/cache/description/interrogations/<service>/, avec leur date d'interrogation, qui
devient le millesime du fait : un service en ligne n'a pas d'autre millesime que l'etat ou il a ete lu.

Invariants : un service qui ne repond pas (delai, erreur HTTP, reponse illisible) laisse sa couche vide et le dit dans
manques, jamais une exception ; reseau=False s'en tient au cache ; aucune personne physique (entrepreneurs individuels,
nature juridique 1xxx) n'est rendue par la couche economie ; DVF n'est jamais garde ailleurs que dans le cache local.
"""
import datetime
import hashlib
import json
import math
import threading
import time

from .chemins import REG

UA = {"User-Agent": "geoocr/0.1"}
WFS = "https://data.geopf.fr/wfs/ows"
LO = "Licence Ouverte 2.0"
SERVICES = {
    "gpu": {"url": WFS, "delai_s": 8, "debit_par_s": 10, "referentiel": "gpu", "autorite": "IGN / DGALN (Geoportail de l'urbanisme)",
            "licence": LO},
    "georisques": {"url": "https://www.georisques.gouv.fr/api/v1/resultats_rapport_risque", "delai_s": 12, "debit_par_s": 5,
                   "referentiel": "georisques", "autorite": "BRGM / MTE (Georisques)", "licence": LO},
    "cadastre": {"url": WFS, "delai_s": 8, "debit_par_s": 10, "referentiel": "cadastre", "autorite": "DGFiP / IGN (PCI Express)",
                 "licence": LO},
    "rge_alti": {"url": "https://data.geopf.fr/altimetrie/1.0/calcul/alti/rest/elevation.json", "delai_s": 8, "debit_par_s": 10,
                 "referentiel": "rge-alti", "autorite": "IGN", "licence": LO},
    "bdtopo": {"url": WFS, "delai_s": 8, "debit_par_s": 10, "referentiel": "ign-bdtopo", "autorite": "IGN", "licence": LO},
    "ban": {"url": "https://data.geopf.fr/geocodage/reverse", "delai_s": 6, "debit_par_s": 20, "referentiel": "ban",
            "autorite": "IGN / DINUM", "licence": LO},
    "bdnb": {"url": "https://api.bdnb.io/v1/bdnb/donnees", "delai_s": 15, "debit_par_s": 2, "referentiel": "bdnb",
             "autorite": "CSTB / ADEME (BDNB)", "licence": LO},
    "dvf": {"url": "https://dvf-api.data.gouv.fr/mutations", "delai_s": 12, "debit_par_s": 5, "referentiel": "dvf",
            "autorite": "DGFiP / DINUM (DVF)", "licence": LO},
    "sirene": {"url": "https://recherche-entreprises.api.gouv.fr/near_point", "delai_s": 10, "debit_par_s": 5,
               "referentiel": "sirene", "autorite": "INSEE / DINUM (recherche-entreprises)", "licence": LO},
}
COUCHES = ("urbanisme", "risques", "cadastre", "topo", "bati", "immobilier", "economie")
POINT_SEUL = {"risques", "bati", "immobilier"}          # couches qui ne decrivent qu'un point
OBJETS_MAX = 200                                      # objets lus par requete sur une surface
RAYON_TRONCON_M = 30
RAYON_ETABLISSEMENT_KM = 0.1
DISTANCE_ADRESSE_BATIMENT_M = 40
MUTATIONS_MAX = 5
RISQUES = {  # cle Georisques -> (nature, libelle)
    "inondation": ("naturel", "Inondation"), "remonteeNappe": ("naturel", "Remontee de nappe"),
    "risqueCotier": ("naturel", "Risque cotier"), "seisme": ("naturel", "Seisme"),
    "mouvementTerrain": ("naturel", "Mouvement de terrain"), "reculTraitCote": ("naturel", "Recul du trait de cote"),
    "retraitGonflementArgile": ("naturel", "Retrait-gonflement des argiles"), "avalanche": ("naturel", "Avalanche"),
    "feuForet": ("naturel", "Feu de foret"), "eruptionVolcanique": ("naturel", "Eruption volcanique"),
    "cyclone": ("naturel", "Cyclone"), "radon": ("naturel", "Radon"),
    "icpe": ("technologique", "Installations classees (ICPE)"), "nucleaire": ("technologique", "Nucleaire"),
    "canalisationsMatieresDangereuses": ("technologique", "Canalisations de matieres dangereuses"),
    "pollutionSols": ("technologique", "Pollution des sols"), "ruptureBarrage": ("technologique", "Rupture de barrage"),
    "risqueMinier": ("technologique", "Risque minier"),
}
STATUTS_MUETS = {"Risque non Connu", "Risque Inconnu", "Risque non Concerne", "Non concerne"}
_dernier = {}
_verrou = threading.Lock()


# ------------------------------------------------------------------ appel d'un service, avec cache date
class Appel(dict):
    """donnees (JSON lu, ou None), http, erreur, url, interroge_le (date ISO), vide (le service dit : rien ici)."""


def _attendre(service):
    debit = SERVICES[service]["debit_par_s"]
    with _verrou:
        prochain = max(time.time(), _dernier.get(service, 0) + 1.0 / debit)
        _dernier[service] = prochain
    if prochain > time.time(): time.sleep(prochain - time.time())


def appeler(service, params, chemin="", reseau=True, vide_si=(404,)):
    """GET sur un service declare. Une reponse lue (200, ou un code de vide_si : le service dit qu'il n'y a rien) est gardee
    en cache avec sa date ; une erreur ne l'est pas. Un seul essai : decrire prefere un resultat partiel a l'attente."""
    import requests
    s = SERVICES[service]
    url = s["url"] + chemin
    cle = hashlib.sha256(json.dumps([url, params], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    f = REG / "cache" / "description" / "interrogations" / service / f"{cle}.json"
    if f.exists():
        try:
            return Appel(json.loads(f.read_text()))
        except ValueError:
            pass
    if not reseau:
        return Appel(donnees=None, http=None, erreur="hors cache (reseau=False)", url=url, interroge_le=None, vide=False)
    _attendre(service)
    try:
        r = requests.get(url, params=params, headers=UA, timeout=s["delai_s"])
    except requests.RequestException as e:
        return Appel(donnees=None, http=None, erreur=type(e).__name__, url=url, interroge_le=None, vide=False)
    a = Appel(donnees=None, http=r.status_code, erreur=None, url=r.url, interroge_le=datetime.date.today().isoformat(),
              vide=r.status_code in vide_si)
    if r.status_code == 200:
        try:
            a["donnees"] = r.json()
        except ValueError:
            a["erreur"] = "reponse non JSON"
    elif not a["vide"]:
        a["erreur"] = f"HTTP {r.status_code}"
    if a["erreur"] is None:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{time.time_ns()}.tmp")
        tmp.write_text(json.dumps(a, ensure_ascii=False)); tmp.replace(f)
    return a


def _wfs(service, couche, filtre, reseau, compte=OBJETS_MAX):
    return appeler(service, {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": couche,
                             "OUTPUTFORMAT": "application/json", "SRSNAME": "EPSG:4326", "COUNT": str(compte),
                             "CQL_FILTER": filtre}, reseau=reseau)


def _filtre_spatial(cible, champ, rayon_m=None):
    """CQL : le point, un voisinage de rayon_m, ou l'emprise de la surface. Mesure du 2026-12-21 sur la Geoplateforme :
    POINT suit l'ordre des axes d'EPSG:4326 (lat lon), BBOX avec son systeme explicite prend lon, lat."""
    if cible.est_point:
        p = cible.geometrie
        if rayon_m: return f"DWITHIN({champ},POINT({p.y:.7f} {p.x:.7f}),{rayon_m},meters)"
        return f"INTERSECTS({champ},POINT({p.y:.7f} {p.x:.7f}))"
    o, s, e, n = cible.geometrie.bounds
    return f"BBOX({champ},{o:.7f},{s:.7f},{e:.7f},{n:.7f},'EPSG:4326')"


def _manque(manques, couche, service, a):
    manques.append({"couche": couche, "raison": f"{service} : {a['erreur']}"})


def _source(service, a):
    s = SERVICES[service]
    return {"referentiel": s["referentiel"], "millesime": a.get("interroge_le") or "inconnu", "autorite": s["autorite"],
            "licence": s["licence"], "adresse": a.get("url")}


def _features(a, cible=None):
    """Objets d'une reponse WFS ; sur une surface, seulement ceux qui l'intersectent vraiment (le filtre est l'emprise)."""
    from shapely.geometry import shape
    out = []
    for x in ((a.get("donnees") or {}).get("features") or []):
        g = None
        try:
            g = shape(x["geometry"]) if x.get("geometry") else None
        except (ValueError, TypeError, KeyError):
            pass
        if cible is not None and not cible.est_point and g is not None and not g.intersects(cible.geometrie): continue
        out.append((x.get("properties") or {}, g, x.get("geometry")))
    return out


def _tronque(a, manques, couche):
    if len(((a.get("donnees") or {}).get("features") or [])) >= OBJETS_MAX:
        manques.append({"couche": couche, "raison": f"plus de {OBJETS_MAX} objets : liste tronquee"})


def _distance_m(cible, g):
    """Distance au point cible (metres, approchee localement), 0 dans une surface ; None sans geometrie."""
    if g is None: return None
    from shapely.ops import nearest_points
    p = cible.geometrie if cible.est_point else cible.geometrie.centroid
    if g.covers(p): return 0.0
    q = nearest_points(g, p)[0]
    dx = (q.x - p.x) * 111320.0 * math.cos(math.radians(p.y))
    return math.hypot(dx, (q.y - p.y) * 110540.0)


# ------------------------------------------------------------------ couches
def urbanisme(cible, ctx):
    from .description import _fait
    a = _wfs("gpu", "wfs_du:zone_urba", _filtre_spatial(cible, "the_geom"), ctx.reseau)
    if a["erreur"]: _manque(ctx.manques, "urbanisme", "gpu", a); return []
    _tronque(a, ctx.manques, "urbanisme")
    src, ci, faits, docs = _source("gpu", a), cible.au_contrat(), [], {}
    for p, g, gj in _features(a, cible):
        lib, idurba = p.get("libelle"), p.get("idurba")
        if not lib: continue
        faits.append(_fait(ci, "zone_urba", lib, p.get("typezone"), src, 1.0, "verifie", "urbanisme", "interroge",
                           {"libelle_long": p.get("libelong"), "type_zone": p.get("typezone"), "document": idurba,
                            "reglement": p.get("nomfic"), "url_reglement": p.get("urlfic"), "approbation": p.get("datappro"),
                            "commune": p.get("insee")}, gj if ctx.geometrie else None))
        if idurba and idurba not in docs:
            docs[idurba] = _fait(ci, "document_urbanisme", p.get("nomfic") or idurba, idurba, src, 1.0, "verifie", "urbanisme",
                                 "interroge", {"type": idurba.split("_")[1] if idurba.count("_") >= 2 else None,
                                               "url_reglement": p.get("urlfic"), "approbation": p.get("datappro"),
                                               "zone": lib})
    faits += docs.values()
    b = _wfs("gpu", "wfs_du:prescription_surf", _filtre_spatial(cible, "the_geom"), ctx.reseau)
    if b["erreur"]: _manque(ctx.manques, "urbanisme", "gpu", b)
    _tronque(b, ctx.manques, "urbanisme")
    # une prescription se repete objet par objet (immeuble protege, espace boise) : un fait par prescription et document,
    # avec le nombre d'objets ; les contours de chaque objet seulement si geometrie=True
    prescriptions = {}
    for p, g, gj in _features(b, cible):
        if not p.get("libelle"): continue
        k = (p["libelle"], p.get("typepsc"), p.get("stypepsc"), p.get("idurba"))
        if k not in prescriptions:
            prescriptions[k] = _fait(ci, "prescription_urba", p["libelle"], p.get("typepsc"), _source("gpu", b), 1.0, "verifie",
                                     "urbanisme", "interroge", {"sous_type": p.get("stypepsc"), "document": p.get("idurba"),
                                                                "texte": p.get("txt"), "objets": 0},
                                     {"type": "GeometryCollection", "geometries": []} if ctx.geometrie else None)
        f = prescriptions[k]
        f["valeur"]["complements"]["objets"] += 1
        if ctx.geometrie and gj: f["geometrie"]["geometries"].append(gj)
    return faits + list(prescriptions.values())


def risques(cible, ctx):
    from .description import _fait
    p = cible.geometrie
    a = appeler("georisques", {"latlon": f"{p.x:.6f},{p.y:.6f}"}, reseau=ctx.reseau)
    if a["erreur"]: _manque(ctx.manques, "risques", "georisques", a); return []
    d = a.get("donnees") or {}
    if a["vide"] or not isinstance(d, dict) or not d.get("commune"): return []
    src, ci, faits = _source("georisques", a), cible.au_contrat(), []
    commune = (d.get("commune") or {}).get("codeInsee")
    for groupe in ("risquesNaturels", "risquesTechnologiques"):
        for k, r in (d.get(groupe) or {}).items():
            if not isinstance(r, dict): continue
            sc, sa = r.get("libelleStatutCommune"), r.get("libelleStatutAdresse")
            if (sc in (None, "") or sc in STATUTS_MUETS) and (sa in (None, "") or sa in STATUTS_MUETS): continue
            a_l_adresse = sa not in (None, "") and sa not in STATUTS_MUETS
            nature, libelle_risque = RISQUES.get(k, ("naturel" if groupe == "risquesNaturels" else "technologique", k))
            c = 1.0 if a_l_adresse else 0.8
            libelle = sc if sc not in (None, "") and sc not in STATUTS_MUETS else sa
            faits.append(_fait(ci, "risque", libelle, k, src, c, "verifie" if a_l_adresse else
                               "presomption_haute", "risques", "interroge",
                               {"risque": r.get("libelle") or libelle_risque, "nature": nature, "statut_commune": sc,
                                "statut_adresse": sa, "portee": "adresse" if a_l_adresse else "commune", "commune": commune,
                                "rapport": d.get("url")}))
    return faits


def cadastre(cible, ctx):
    from .description import _fait
    a = _wfs("cadastre", "CADASTRALPARCELS.PARCELLAIRE_EXPRESS:parcelle", _filtre_spatial(cible, "geom"), ctx.reseau)
    if a["erreur"]: _manque(ctx.manques, "cadastre", "cadastre", a); return []
    _tronque(a, ctx.manques, "cadastre")
    src, ci, faits = _source("cadastre", a), cible.au_contrat(), []
    for p, g, gj in _features(a, cible):
        if not p.get("idu"): continue
        faits.append(_fait(ci, "parcelle", p["idu"], p["idu"], src, 1.0, "verifie", "cadastre", "interroge",
                           {"commune": p.get("code_insee"), "nom_commune": p.get("nom_com"), "arrondissement": p.get("code_arr"),
                            "section": p.get("section"), "numero": p.get("numero"), "feuille": p.get("feuille"),
                            "contenance_m2": p.get("contenance")}, gj if ctx.geometrie else None))
    ctx.parcelles = [f["valeur"]["code"] for f in faits]
    return faits


def topo(cible, ctx):
    from .description import _fait
    faits, ci = [], cible.au_contrat()
    if cible.est_point:
        p = cible.geometrie
        a = appeler("rge_alti", {"lon": f"{p.x:.6f}", "lat": f"{p.y:.6f}", "resource": "ign_rge_alti_wld", "zonly": "true"},
                    reseau=ctx.reseau)
        if a["erreur"]: _manque(ctx.manques, "topo", "rge_alti", a)
        else:
            z = ((a.get("donnees") or {}).get("elevations") or [None])[0]
            if isinstance(z, (int, float)) and z > -1000:
                faits.append(_fait(ci, "altitude", str(round(float(z), 2)), None, _source("rge_alti", a), 1.0, "verifie", "topo", "interroge",
                                   {"altitude_m": round(float(z), 2), "systeme": "NGF-IGN69 (metropole)",
                                    "modele": "RGE ALTI"}))
    a = _wfs("bdtopo", "BDTOPO_V3:troncon_de_route", _filtre_spatial(cible, "geometrie", RAYON_TRONCON_M if cible.est_point
                                                                        else None), ctx.reseau)
    if a["erreur"]: _manque(ctx.manques, "topo", "bdtopo", a); return faits
    _tronque(a, ctx.manques, "topo")
    src, troncons = _source("bdtopo", a), []
    for p, g, gj in _features(a, cible):
        nom = (p.get("nom_collaboratif_gauche") or p.get("nom_voie_ban_gauche") or p.get("nom_collaboratif_droite")
               or p.get("nom_voie_ban_droite") or p.get("cpx_toponyme_route_nommee"))
        numero = p.get("cpx_numero")
        d = _distance_m(cible, g)
        troncons.append((d if d is not None else 1e9, _fait(
            ci, "troncon_route", nom or numero or p.get("nature") or "troncon", p.get("cleabs"), src,
            0.95 if nom or numero else 0.8, "verifie", "topo", "interroge",
            {"nom": nom, "numero": numero, "nature": p.get("nature"), "importance": p.get("importance"),
             "classement": p.get("cpx_classement_administratif"), "gestionnaire": p.get("cpx_gestionnaire"),
             "sens_de_circulation": p.get("sens_de_circulation"), "nombre_de_voies": p.get("nombre_de_voies"),
             "largeur_m": p.get("largeur_de_chaussee"), "communes": sorted({c for c in (p.get("insee_commune_gauche"),
                                                                                       p.get("insee_commune_droite")) if c}),
             "distance_m": round(d, 1) if cible.est_point and d is not None else None}, gj if ctx.geometrie else None)))
    return faits + [f for _, f in sorted(troncons, key=lambda t: (t[0], t[1]["valeur"]["code"] or ""))]


def _adresse_proche(cible, ctx):
    p = cible.geometrie
    a = appeler("ban", {"lon": f"{p.x:.6f}", "lat": f"{p.y:.6f}", "index": "address", "limit": "1"}, reseau=ctx.reseau)
    if a["erreur"]: return None, a
    f = ((a.get("donnees") or {}).get("features") or [None])[0]
    return ((f or {}).get("properties") or None), a


def bati(cible, ctx):
    from .description import _fait
    adr, a = _adresse_proche(cible, ctx)
    if a["erreur"]: _manque(ctx.manques, "bati", "ban", a); return []
    if not adr or float(adr.get("distance") or 1e9) > DISTANCE_ADRESSE_BATIMENT_M: return []
    r = appeler("bdnb", {"cle_interop_adr": f"eq.{adr['id']}", "limit": "5",
                         "select": "batiment_groupe_id,cle_interop_adr,fiabilite,libelle_adresse"},
                chemin="/rel_batiment_groupe_adresse", reseau=ctx.reseau)
    if r["erreur"]: _manque(ctx.manques, "bati", "bdnb", r); return []
    liens = sorted((r.get("donnees") or []), key=lambda x: -(x.get("fiabilite") or 0))
    if not liens: return []
    bg = liens[0]["batiment_groupe_id"]
    b = appeler("bdnb", {"batiment_groupe_id": f"eq.{bg}", "limit": "1",
                         "select": "batiment_groupe_id,usage_niveau_1_txt,annee_construction,s_geom_groupe,hauteur_mean,"
                                   "code_commune_insee,libelle_commune_insee,classe_bilan_dpe,conso_5_usages_ep_m2,"
                                   "emission_ges_5_usages_m2,date_reception_dpe"},
                chemin="/batiment_groupe_complet", reseau=ctx.reseau)
    if b["erreur"]: _manque(ctx.manques, "bati", "bdnb", b); return []
    lignes = b.get("donnees") or []
    if not lignes: return []
    x, src, ci = lignes[0], _source("bdnb", b), cible.au_contrat()
    commun = {"adresse": liens[0].get("libelle_adresse"), "cle_ban": adr.get("id"), "distance_adresse_m": adr.get("distance"),
              "commune": x.get("code_commune_insee")}
    faits = [_fait(ci, "batiment", x.get("usage_niveau_1_txt") or "Batiment", bg, src, 0.9, "presomption_haute", "bati",
                   "interroge", {**commun, "annee_construction": x.get("annee_construction"),
                                 "surface_sol_m2": x.get("s_geom_groupe"), "hauteur_moyenne_m": x.get("hauteur_mean")})]
    if x.get("classe_bilan_dpe"):
        faits.append(_fait(ci, "classe_dpe", x["classe_bilan_dpe"], bg, src, 0.7, "presomption", "bati", "interroge",
                           {**commun, "consommation_kwh_ep_m2": x.get("conso_5_usages_ep_m2"),
                            "emission_kgco2_m2": x.get("emission_ges_5_usages_m2"),
                            "date_dpe": str(x.get("date_reception_dpe") or "")[:10] or None}))
    return faits


def immobilier(cible, ctx):
    """Mutations de la section cadastrale du point (DVF publie par section) : les MUTATIONS_MAX plus recentes, une par
    mutation. La portee est la section, pas le point : presomption, comme dans l'ancien Geomind."""
    from .description import _fait
    parcelles = getattr(ctx, "parcelles", None)
    if parcelles is None:
        a = _wfs("cadastre", "CADASTRALPARCELS.PARCELLAIRE_EXPRESS:parcelle", _filtre_spatial(cible, "geom"), ctx.reseau)
        if a["erreur"]: _manque(ctx.manques, "immobilier", "cadastre", a); return []
        parcelles = [p["idu"] for p, _, _ in _features(a) if p.get("idu")]
    if not parcelles: return []
    idu = parcelles[0]
    a = appeler("dvf", {}, chemin=f"/{idu[:5]}/{idu[5:10]}", reseau=ctx.reseau)
    if a["erreur"]: _manque(ctx.manques, "immobilier", "dvf", a); return []
    mutations = {}
    for r in ((a.get("donnees") or {}).get("data") or []):
        if r.get("valeur_fonciere") in (None, "") or not r.get("id_mutation"): continue
        m = mutations.setdefault(r["id_mutation"], {"lignes": [], "r": r})
        m["lignes"].append(r)
        if r.get("type_local") and not m["r"].get("type_local"): m["r"] = r
    recentes = sorted(mutations.values(), key=lambda m: str(m["r"].get("date_mutation") or ""), reverse=True)[:MUTATIONS_MAX]
    src, ci, faits = _source("dvf", a), cible.au_contrat(), []
    for m in recentes:
        r = m["r"]
        types = sorted({x.get("type_local") for x in m["lignes"] if x.get("type_local")})
        faits.append(_fait(ci, "mutation_dvf", r.get("type_local") or r.get("nature_mutation") or "Mutation", r["id_mutation"],
                           src, 0.6, "presomption", "immobilier", "interroge",
                           {"date": r.get("date_mutation"), "nature": r.get("nature_mutation"),
                            "valeur_fonciere_eur": r.get("valeur_fonciere"), "surface_bati_m2": r.get("surface_reelle_bati"),
                            "pieces": r.get("nombre_pieces_principales"), "types_locaux": types,
                            "parcelle": r.get("id_parcelle"), "code_postal": r.get("code_postal"),
                            "nom_commune": r.get("nom_commune"), "section": idu[:10], "portee": "section cadastrale"},
                           {"type": "Point", "coordinates": [round(r["longitude"], 6), round(r["latitude"], 6)]}
                           if r.get("longitude") is not None and r.get("latitude") is not None else None))
    return faits


def _personne_physique(nature_juridique):
    return str(nature_juridique or "").strip().startswith("1")


def economie(cible, ctx):
    """Etablissements (personnes morales) a 100 m d'un point, du plus proche au plus loin."""
    from .description import _fait
    if not cible.est_point: return []
    p = cible.geometrie
    a = appeler("sirene", {"lat": f"{p.y:.6f}", "long": f"{p.x:.6f}", "radius": str(RAYON_ETABLISSEMENT_KM), "per_page": "10",
                           "page": "1"}, reseau=ctx.reseau)
    if a["erreur"]: _manque(ctx.manques, "economie", "sirene", a); return []
    src, ci, out = _source("sirene", a), cible.au_contrat(), []
    for r in ((a.get("donnees") or {}).get("results") or []):
        if _personne_physique(r.get("nature_juridique")): continue
        e = (r.get("matching_etablissements") or [None])[0] or r.get("siege") or {}
        try:
            lon, lat = float(e.get("longitude")), float(e.get("latitude"))
        except (TypeError, ValueError):
            lon = lat = None
        from .description import haversine_km
        d = haversine_km(p.x, p.y, lon, lat) * 1000 if lon is not None else None
        out.append((d if d is not None else 1e9, _fait(
            ci, "etablissement", r.get("nom_complet") or r.get("nom_raison_sociale"), e.get("siret"), src, 0.9,
            "presomption_haute", "economie", "interroge",
            {"siren": r.get("siren"), "activite_principale": e.get("activite_principale") or r.get("activite_principale"),
             "tranche_effectif": e.get("tranche_effectif_salarie") or r.get("tranche_effectif_salarie"),
             "adresse": e.get("adresse"), "categorie_juridique": r.get("nature_juridique"),
             "date_creation": e.get("date_creation") or r.get("date_creation"), "siege": e.get("est_siege"),
             "distance_m": round(d, 1) if d is not None else None},
            {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]} if lon is not None else None)))
    return [f for _, f in sorted(out, key=lambda t: (t[0], t[1]["valeur"]["code"] or ""))]


LECTEURS = {"urbanisme": urbanisme, "risques": risques, "cadastre": cadastre, "topo": topo, "bati": bati,
            "immobilier": immobilier, "economie": economie}

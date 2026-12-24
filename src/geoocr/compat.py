"""Compatibilite avec les clients de l'ancien Geomind.

Ici, pour un client :
- ses corrections (PATCH /ingest/{doc_id}/corrections) deviennent des jugements de son espace ;
- les lieux lus par GeoOCR (geofact/0.2) deviennent des lignes de sa table geo_facts (faits_geo_facts), une par morceau du
  client qui contient la mention, avec les predicats de l'ancien /v1/anchor (municipality, road_name, road_section) et des
  predicats du meme style pour les familles qu'il ne lisait pas.
Pour les clients de describe : un fait/0.1 de geoocr.decrire devient un Fact de
l'ancien Geomind (fait_vers_fact) : memes predicats (commune, department, region, epci, address, reverse_address, tc_stop,
equipment, plu_zone, plu_doc, parcel, elevation, road_segment, building, building_energy_class, dvf_transactions,
establishment ; les risques de Georisques en flood_risk, clay_shrinkage, seismic_zone, radon, forest_fire_risk, et
risk_<cle> pour les autres), memes referentiels, extras de l'ancien format et extras.centroid pour les faits localises.
detect_profile et chunk_has_geo_mention viendront avec les routes /v1/* (lot L8d).

Une correction du client : {chunk_id, correction_type: point | commune | description, corrected_value, original_text?,
contributor_id?}. Elle porte sur un morceau du client ; GeoOCR la rattache aux geofacts dont ce morceau contient la mention
(ancrage.morceaux_client), et dont la forme se retrouve dans original_text quand il est donne :
- commune : le lieu est juste si sa commune est celle que donne la correction, faux sinon (avec la correction) ;
- point (« lat,lon ») : le lieu est le bon mais sa position est a preciser : partiel, avec le point ([lon, lat]) ;
- description : une annotation libre, pas un jugement ; elle est rendue a part.
"""
import unicodedata


def _norm(t):
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return " ".join("".join(c if c.isalnum() else " " for c in t).split())


def _morceaux(g):
    a = g.get("ancrage") or {}
    return set(a.get("morceaux_client") or ([a["morceau_client"]] if a.get("morceau_client") else []))


def _point(valeur):
    lat, lon = (float(x.strip()) for x in str(valeur).split(",")[:2])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"point hors limites : {valeur}")
    return [lon, lat]


def jugements_de_corrections(corrections, geofacts, doc_id=None, client="client"):
    """Corrections du client -> jugements a passer a Espace.juger. Rend {"jugements": [{lieu, verdict, auteur, correction,
    origine}], "non_rattachees": [{correction, raison}]}."""
    geofacts = list(geofacts)
    out, a_part = [], []
    for c in corrections:
        typ, valeur, chunk = c.get("correction_type", "point"), c.get("corrected_value"), c.get("chunk_id")
        origine = {"client": client, "doc_id": doc_id, "chunk_id": chunk, "correction_type": typ,
                   "contributor_id": c.get("contributor_id")}
        if typ == "description":
            a_part.append({"correction": c, "raison": "description : annotation libre, pas un jugement"}); continue
        if not chunk or not valeur:
            a_part.append({"correction": c, "raison": "chunk_id ou corrected_value manquant"}); continue
        texte = _norm(c.get("original_text"))
        cibles = [g for g in geofacts if chunk in _morceaux(g)]
        if texte:
            cibles = [g for g in cibles if _norm((g.get("mention") or {}).get("forme")) and
                      _norm(g["mention"]["forme"]) in texte]
        if typ == "commune":
            cibles = [g for g in cibles if (g.get("cible") or {}).get("type") == "commune"
                      or str((g.get("cible") or {}).get("referentiel", "")).endswith("commune")]
        if not cibles:
            a_part.append({"correction": c, "raison": "aucun lieu lu dans ce morceau ne correspond"}); continue
        try:
            for g in cibles:
                if typ == "commune":
                    juste = _norm(g["cible"].get("libelle")) == _norm(valeur)
                    out.append({"lieu": g, "verdict": "juste" if juste else "faux", "auteur": c.get("contributor_id") or client,
                                "correction": None if juste else {"commune": str(valeur)}, "origine": origine})
                elif typ == "point":
                    out.append({"lieu": g, "verdict": "partiel", "auteur": c.get("contributor_id") or client,
                                "correction": {"point": _point(valeur)}, "origine": origine})
                else:
                    a_part.append({"correction": c, "raison": f"type de correction inconnu : {typ}"}); break
        except ValueError as e:
            a_part.append({"correction": c, "raison": str(e)})
    return {"jugements": out, "non_rattachees": a_part}


# ------------------------------------------------------------------ geofact/0.2 -> geo_facts du client
# (predicat, precision) selon la famille du lieu ; les precisions sont celles de l'ancien Geomind (GeoPrecision)
PAR_TYPE = {"commune": ("municipality", "commune"), "arrondissement_municipal": ("municipality", "commune"),
            "epci": ("epci", "commune"), "departement": ("department", "department"), "region": ("region", "region"),
            "pays": ("country", "region")}
# nature du lieu (cible.nature) : prefixe -> (predicat, precision), le plus long d'abord
PAR_NATURE = (("ban:voie", ("road_name", "road")), ("ban:ld", ("place", "poi")), ("route:", ("road_section", "road")),
              ("transport:arret", ("transit_stop", "poi")), ("transport:ligne", ("transit_line", "road")),
              ("masse_eau:", ("water_body", "quarter")), ("zonage:", ("protected_area", "quarter")),
              ("toponymie:Cours d'eau", ("water_body", "quarter")), ("toponymie:Plan d'eau", ("water_body", "quarter")),
              ("toponymie:Détail hydrographique", ("water_body", "poi")), ("toponymie:Route", ("road_name", "road")),
              ("toponymie:Zone d'habitation", ("place", "quarter")), ("toponymie:Zone d'activité", ("place", "quarter")),
              ("toponymie:Parc ou réserve", ("protected_area", "quarter")))


def predicat_client(g):
    """(predicat, geo_precision) d'un geofact/0.2 dans le vocabulaire de l'ancien /v1/anchor : municipality, road_name et
    road_section comme lui, et des predicats du meme style pour les familles qu'il ne lisait pas ; place sinon."""
    c = g.get("cible") or {}
    if c.get("type") in PAR_TYPE: return PAR_TYPE[c["type"]]
    nature = str(c.get("nature") or "")
    return next((v for k, v in PAR_NATURE if nature.startswith(k)), ("place", "poi"))


def _wkt(geometrie):
    if not geometrie: return None
    from shapely.geometry import shape
    return shape(geometrie).wkt


def faits_geo_facts(geofacts, geometries=None, avec_trace=("road_section", "road_name", "transit_line", "water_body")):
    """Geofacts (geofact/0.2) -> lignes de la table geo_facts du client, aux noms des arguments de insert_geo_fact (sans
    doc_id, que le client connait) : une ligne par morceau du client qui contient la mention ; un lieu exclu par un jugement,
    ou sans morceau (lu sur une carte), n'en donne pas.
    geometries : {uri: geometrie GeoJSON} (lieux.geojson.gz) ; le trace d'une voie, d'une route ou d'un cours d'eau va dans
    extras.geom_wkt, que le client dessine en ligne."""
    out = []
    for g in geofacts:
        if g.get("statut") == "exclu": continue
        morceaux = sorted(_morceaux(g))
        if not morceaux: continue
        c, a, roles = g.get("cible") or {}, g.get("ancrage") or {}, g.get("roles") or {}
        predicat, precision = predicat_client(g)
        centroide = c.get("centroide") or [None, None]
        extras = {"geo_precision": precision, "uri": c.get("uri"), "referentiel": c.get("referentiel"), "statut": g.get("statut"),
                  "role_lieu": roles.get("role_lieu"), "role_passage": roles.get("role_passage"), "page": a.get("page"),
                  "forme": (g.get("mention") or {}).get("forme"), "geofact": g.get("id"), "assertion": g.get("assertion")}
        if geometries and predicat in avec_trace:
            wkt = _wkt(geometries.get(c.get("uri")))
            if wkt and not wkt.startswith("POINT"): extras["geom_wkt"] = wkt
        for m in morceaux:
            out.append({"chunk_id": m, "predicate": predicat, "label": c.get("libelle") or (g.get("mention") or {}).get("forme") or "",
                        "code": c.get("code"), "geo_precision": precision, "lon": centroide[0], "lat": centroide[1],
                        "confidence": g.get("confiance"), "pipeline_status": g.get("statut"),
                        "pipeline_confidence": (g.get("mention") or {}).get("confiance"), "extraction_profile": None,
                        "extras": extras, "source_referential": c.get("referentiel"),
                        "source_millesime": (g.get("provenance") or {}).get("version"), "source_authority": "GeoOCR",
                        "source_license": None})
    return out


# ------------------------------------------------------------------ format Fact de l'ancien Geomind (describe)
FACT_PREDICAT = {"commune": "commune", "departement": "department", "region": "region", "epci": "epci", "adresse": "address",
                 "adresse_proche": "reverse_address", "arret_tc": "tc_stop", "equipement": "equipment",
                 "zone_urba": "plu_zone", "document_urbanisme": "plu_doc", "prescription_urba": "plu_prescription",
                 "parcelle": "parcel", "altitude": "elevation", "troncon_route": "road_segment", "batiment": "building",
                 "classe_dpe": "building_energy_class", "mutation_dvf": "dvf_transactions", "etablissement": "establishment"}
FACT_RISQUE = {"inondation": "flood_risk", "retraitGonflementArgile": "clay_shrinkage", "seisme": "seismic_zone",
               "radon": "radon", "feuForet": "forest_fire_risk"}
FACT_REFERENTIEL = {"commune": "adminexpress-cog", "departement": "adminexpress-cog", "region": "adminexpress-cog",
                    "epci": "adminexpress-cog", "adresse": "ban", "adresse_proche": "ban", "arret_tc": "gtfs-france",
                    "equipement": "bpe", "zone_urba": "gpu-urbanisme", "document_urbanisme": "gpu-urbanisme",
                    "prescription_urba": "gpu-urbanisme", "risque": "georisques", "parcelle": "cadastre-parcelle",
                    "altitude": "rge-alti", "troncon_route": "bd-topo-voirie", "batiment": "bdnb", "classe_dpe": "bdnb",
                    "mutation_dvf": "dvf", "etablissement": "sirene"}
FACT_EXTRAS = {"population": "population", "code_postal": "postcode", "commune": "citycode", "score": "score", "type": "type",
               "distance_m": "distance", "siret": "siret", "nom": "nom_etablissement", "qualite_xy": "qualite_xy",
               "reseau": "network"}
# noms des extras de l'ancien Geomind, par predicat, quand ils different des noms par defaut
FACT_EXTRAS_PAR = {
    "zone_urba": {"libelle_long": "libelong", "document": "idurba", "reglement": "nomfic", "url_reglement": "urlfic",
                  "approbation": "datappro", "commune": "insee"},
    "document_urbanisme": {"url_reglement": "urlfic", "approbation": "datappro", "zone": "libelle_zone"},
    "parcelle": {"commune": "code_commune", "arrondissement": "code_arrondissement"},
    "troncon_route": {"classement": "classement_admin", "largeur_m": "largeur_chaussee_m", "nombre_de_voies": "nombre_voies"},
    "batiment": {"commune": "code_commune_insee"}, "classe_dpe": {"commune": "code_commune_insee",
                                                                  "consommation_kwh_ep_m2": "consommation_5usages_kwh_ep_m2",
                                                                  "emission_kgco2_m2": "emission_ges_5usages_kgco2_m2"},
    "mutation_dvf": {"date": "date_mutation", "surface_bati_m2": "surface_reelle_bati_m2", "pieces": "nombre_pieces",
                     "parcelle": "code_parcelle", "nature": "nature_mutation", "code_postal": "code_postal"},
    "etablissement": {"tranche_effectif": "tranche_effectifs", "adresse": "adresse"},
    "equipement": {"commune": "code_insee"},
}


def _target(cible):
    t = cible.get("type")
    if t == "point":
        lon, lat = cible["centroide"]
        return {"type": "point", "lon": lon, "lat": lat}
    if t == "adresse": return {"type": "address", "address": cible["code"]}
    if t == "commune": return {"type": "id", "referential": "insee:commune", "id": cible["code"]}
    o, s, e, n = cible["emprise"]          # emprise ou surface : l'ancien format ne garde que l'emprise
    return {"type": "bbox", "min_lon": o, "min_lat": s, "max_lon": e, "max_lat": n}


def _date_millesime(m):
    m = str(m or "")
    if len(m) >= 10 and m[4] == "-": return m[:10]
    if len(m) == 7 and m[4] == "-": return m + "-01"
    if len(m) == 4 and m.isdigit(): return m + "-01-01"
    return None


def fait_vers_fact(fait):
    """fait/0.1 -> Fact de l'ancien Geomind (dict JSON). Le libelle du departement et de la region reste celui du COG ;
    le code INSEE de la commune d'un equipement est rendu sous code_insee, celui d'une adresse sous citycode."""
    p = fait["predicat"]
    v, src = fait["valeur"], fait["source"]
    extras, noms = {}, FACT_EXTRAS_PAR.get(p, {})
    for k, x in (v.get("complements") or {}).items():
        if x is None: continue
        extras[noms.get(k, FACT_EXTRAS.get(k, k))] = x
    g = fait.get("geometrie")
    if g and g.get("type") == "Point":
        extras["centroid"] = {"lon": g["coordinates"][0], "lat": g["coordinates"][1]}
    if p == "equipement": extras["domaine"] = (v.get("code") or "")[:1] or None
    if p == "risque": predicat = FACT_RISQUE.get(v.get("code"), f"risk_{v.get('code')}")
    else: predicat = FACT_PREDICAT.get(p, p)
    return {"target": _target(fait["cible"]), "predicate": predicat,
            "value": {"label": v["libelle"], "code": v.get("code"), "extras": extras},
            "source": {"referential": FACT_REFERENTIEL.get(p, src["referentiel"]), "millesime": str(src.get("millesime")),
                       "authority": src.get("autorite") or "inconnue", "license": src.get("licence") or "non precisee",
                       "license_url": None},
            "validity": {"valid_from": _date_millesime(src.get("millesime")) or (fait.get("validite") or {}).get("debut"),
                         "valid_to": (fait.get("validite") or {}).get("fin"), "confidence": fait["confiance"]}}

"""Couches interrogees de decrire (L8b), sans reseau : chaque lecteur sur une reponse de service doublee.

Les reponses doublees reprennent la forme des vraies (mesurees le 2026-12-21). Les tests d'acceptation contre les services
eux-memes sont dans test_description.py (GEOOCR_TEST_DESCRIPTION=1 et GEOOCR_TEST_RESEAU=1).
"""
import pytest

from geoocr import compat
from geoocr import description as D
from geoocr import description_services as DS
from geoocr import sortie as S

ND = (2.3522, 48.8566)


def _appel(donnees=None, http=200, erreur=None, vide=False):
    return DS.Appel(donnees=donnees, http=http, erreur=erreur, url="https://service.test/x", interroge_le="2026-12-21", vide=vide)


class _Services:
    """Doublure de DS.appeler : une reponse par service (et par chemin pour la BDNB) ; les appels sont notes."""

    def __init__(self, reponses):
        self.reponses, self.appels = reponses, []

    def __call__(self, service, params, chemin="", reseau=True, vide_si=(404,)):
        self.appels.append((service, chemin, params))
        r = self.reponses.get((service, chemin), self.reponses.get(service))
        if callable(r): r = r(params)
        return r if r is not None else _appel(erreur="pas de doublure")


def _ctx(reseau=True, geometrie=False):
    return D.Contexte(reseau, geometrie)


def _wfs(*props, geom=None):
    g = geom or {"type": "Polygon", "coordinates": [[[2.352, 48.856], [2.353, 48.856], [2.353, 48.857], [2.352, 48.857], [2.352, 48.856]]]}
    return _appel({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": p, "geometry": g} for p in props]})


def _decrire(monkeypatch, reponses, cible=ND, couches=None, **k):
    s = _Services(reponses)
    monkeypatch.setattr(DS, "appeler", s)
    return D.decrire(cible, couches=couches, **k), s


def _au_contrat(faits):
    for f in faits:
        assert S.erreurs(f, "fait/0.1") == [], (f["predicat"], S.erreurs(f, "fait/0.1"))
        x = compat.fait_vers_fact(f)
        assert x["value"]["label"] and x["source"]["millesime"] == "2026-12-21" and x["validity"]["valid_from"] == "2026-12-21"


def test_urbanisme_zones_document_et_prescriptions_regroupees(monkeypatch):
    zone = {"libelle": "US", "typezone": "U", "libelong": "Zone urbaine Sauvegardee", "idurba": "75056_PSMV_20131218_A",
            "nomfic": "75056_reglement_20131218_A.pdf", "urlfic": None, "datappro": None}
    psc = {"libelle": "Immeuble protege", "typepsc": "07", "stypepsc": "00", "idurba": "75056_PSMV_20131218_A"}

    def gpu(params):
        return _wfs(zone) if params["TYPENAMES"] == "wfs_du:zone_urba" else _wfs(psc, psc, psc)
    d, s = _decrire(monkeypatch, {"gpu": gpu}, couches=["urbanisme"])
    assert [(f["predicat"], f["valeur"]["libelle"], f["valeur"]["code"]) for f in d] == [
        ("zone_urba", "US", "U"), ("document_urbanisme", "75056_reglement_20131218_A.pdf", "75056_PSMV_20131218_A"),
        ("prescription_urba", "Immeuble protege", "07")]
    assert d[2]["valeur"]["complements"]["objets"] == 3 and "geometrie" not in d[0]
    assert d[1]["valeur"]["uri"] == "gpu:document:75056_PSMV_20131218_A" and d[1]["valeur"]["complements"]["type"] == "PSMV"
    assert "INTERSECTS(the_geom,POINT(48.8566000 2.3522000))" == s.appels[0][2]["CQL_FILTER"]
    _au_contrat(d)
    x = compat.fait_vers_fact(d[0])
    assert x["predicate"] == "plu_zone" and x["value"]["extras"]["idurba"] == "75056_PSMV_20131218_A"
    assert x["source"]["referential"] == "gpu-urbanisme"
    g, _ = _decrire(monkeypatch, {"gpu": gpu}, couches=["urbanisme"], geometrie=True)
    assert g[0]["geometrie"]["type"] == "Polygon" and len(g[2]["geometrie"]["geometries"]) == 3


def test_emprise_filtre_bbox_lon_lat_et_objets_hors_surface(monkeypatch):
    loin = {"type": "Polygon", "coordinates": [[[2.40, 48.90], [2.41, 48.90], [2.41, 48.91], [2.40, 48.90]]]}
    a = _wfs({"idu": "75104000AE0003"})
    a["donnees"]["features"].append({"type": "Feature", "properties": {"idu": "HORS"}, "geometry": loin})
    d, s = _decrire(monkeypatch, {"cadastre": a}, cible=[2.35, 48.85, 2.36, 48.86], couches=["cadastre", "risques"])
    assert [f["valeur"]["code"] for f in d] == ["75104000AE0003"]
    assert s.appels[0][2]["CQL_FILTER"] == "BBOX(geom,2.3500000,48.8500000,2.3600000,48.8600000,'EPSG:4326')"
    assert d.manques == [{"couche": "risques", "raison": "cette couche ne decrit qu'un point"}]


def test_risques_statuts_portee_et_mer(monkeypatch):
    rapport = {"commune": {"codeInsee": "75056"}, "url": "https://georisques.test/r",
               "risquesNaturels": {"seisme": {"libelle": "Seisme", "libelleStatutCommune": "Risque Existant - faible",
                                              "libelleStatutAdresse": "Risque Existant - faible"},
                                   "retraitGonflementArgile": {"libelleStatutCommune": "Risque Existant - important",
                                                               "libelleStatutAdresse": "Risque non Connu"},
                                   "avalanche": {"libelleStatutCommune": None, "libelleStatutAdresse": None}},
               "risquesTechnologiques": {"icpe": {"libelleStatutCommune": "Risque non Concerne",
                                                  "libelleStatutAdresse": "Risque Concerne"}}}
    d, _ = _decrire(monkeypatch, {"georisques": _appel(rapport)}, couches=["risques"])
    par = {f["valeur"]["code"]: f for f in d}
    assert set(par) == {"seisme", "retraitGonflementArgile", "icpe"}
    assert par["seisme"]["statut"] == "verifie" and par["seisme"]["valeur"]["complements"]["portee"] == "adresse"
    assert par["retraitGonflementArgile"]["confiance"] == 0.8 and par["retraitGonflementArgile"]["valeur"]["complements"]["portee"] == "commune"
    assert par["icpe"]["valeur"]["libelle"] == "Risque Concerne" and par["icpe"]["valeur"]["complements"]["nature"] == "technologique"
    assert [compat.fait_vers_fact(par[k])["predicate"] for k in ("seisme", "retraitGonflementArgile", "icpe")] == [
        "seismic_zone", "clay_shrinkage", "risk_icpe"]
    _au_contrat(d)
    mer, _ = _decrire(monkeypatch, {"georisques": _appel(None, http=404, vide=True)}, couches=["risques"])
    assert list(mer) == [] and mer.manques == []


def test_altitude_et_troncons(monkeypatch):
    sans_nom = {"cleabs": "T2", "nature": "Route a 1 chaussee", "importance": "5"}
    nomme = {"cleabs": "T1", "nom_collaboratif_gauche": "PL DE LA CONCORDE", "nature": "Route a 1 chaussee",
             "cpx_classement_administratif": "Voie communale", "insee_commune_gauche": "75108"}
    pres = {"type": "LineString", "coordinates": [[2.3521, 48.8566], [2.3523, 48.8566]]}
    loin = {"type": "LineString", "coordinates": [[2.3524, 48.8568], [2.3526, 48.8568]]}

    def bdtopo(params):
        a = _wfs(sans_nom, geom=loin)
        a["donnees"]["features"].append({"type": "Feature", "properties": nomme, "geometry": pres})
        return a
    d, s = _decrire(monkeypatch, {"rge_alti": _appel({"elevations": [4761.4]}), "bdtopo": bdtopo}, couches=["topo"])
    assert [(f["predicat"], f["valeur"]["libelle"]) for f in d] == [
        ("troncon_route", "PL DE LA CONCORDE"), ("troncon_route", "Route a 1 chaussee"), ("altitude", "4761.4")]
    assert d[0]["valeur"]["uri"] == "ign-bdtopo:objet:T1" and d[0]["valeur"]["complements"]["distance_m"] == 0.0
    assert d[1]["confiance"] == 0.8 and d[1]["valeur"]["complements"]["distance_m"] > 15
    assert s.appels[1][2]["CQL_FILTER"].startswith("DWITHIN(geometrie,POINT(48.8566000 2.3522000),30,meters)")
    assert compat.fait_vers_fact(d[2])["value"]["label"] == "4761.4"
    _au_contrat(d)
    mer, _ = _decrire(monkeypatch, {"rge_alti": _appel({"elevations": [-99999.0]}), "bdtopo": _wfs()}, couches=["topo"])
    assert [f for f in mer if f["predicat"] == "altitude"] == []


def test_bati_par_l_adresse_la_plus_proche(monkeypatch):
    ban = _appel({"features": [{"properties": {"id": "94080_3116_00002_bis", "distance": 12}}]})
    rel = _appel([{"batiment_groupe_id": "bdnb-bg-1", "fiabilite": 10, "libelle_adresse": "2bis Rue de l'Eglise 94300 Vincennes"},
                  {"batiment_groupe_id": "bdnb-bg-2", "fiabilite": 3}])
    bg = _appel([{"batiment_groupe_id": "bdnb-bg-1", "usage_niveau_1_txt": "Résidentiel collectif", "annee_construction": 1900,
                  "classe_bilan_dpe": "E", "code_commune_insee": "94080", "date_reception_dpe": "2026-07-15T08:00:42"}])
    d, s = _decrire(monkeypatch, {"ban": ban, ("bdnb", "/rel_batiment_groupe_adresse"): rel,
                                  ("bdnb", "/batiment_groupe_complet"): bg}, couches=["bati"])
    assert [(f["predicat"], f["valeur"]["libelle"], f["valeur"]["code"]) for f in d] == [
        ("batiment", "Résidentiel collectif", "bdnb-bg-1"), ("classe_dpe", "E", "bdnb-bg-1")]
    assert s.appels[1][2]["cle_interop_adr"] == "eq.94080_3116_00002_bis"
    assert d[1]["valeur"]["complements"]["date_dpe"] == "2026-07-15"
    assert compat.fait_vers_fact(d[0])["predicate"] == "building"
    _au_contrat(d)
    loin = _appel({"features": [{"properties": {"id": "x", "distance": 400}}]})
    rien, s = _decrire(monkeypatch, {"ban": loin}, couches=["bati"])
    assert list(rien) == [] and len(s.appels) == 1


def test_immobilier_une_mutation_par_identifiant_les_plus_recentes(monkeypatch):
    lignes = [{"id_mutation": f"m{i}", "date_mutation": f"2026-01-{i + 1:02d}", "nature_mutation": "Vente",
               "valeur_fonciere": 1000.0 * (i + 1), "type_local": "Appartement" if i % 2 else None,
               "id_parcelle": "75104000AE0002", "longitude": 2.35, "latitude": 48.856} for i in range(8)]
    lignes.append({**lignes[0], "type_local": "Dépendance"})
    lignes.append({"id_mutation": "sans_prix", "date_mutation": "2027-01-01", "valeur_fonciere": None})
    d, s = _decrire(monkeypatch, {"cadastre": _wfs({"idu": "75104000AE0003"}), "dvf": _appel({"data": lignes})},
                    couches=["cadastre", "immobilier"])
    m = [f for f in d if f["predicat"] == "mutation_dvf"]
    assert [f["valeur"]["code"] for f in m] == ["m7", "m6", "m5", "m4", "m3"]
    assert m[0]["valeur"]["libelle"] == "Appartement" and m[1]["valeur"]["libelle"] == "Vente"
    assert m[0]["statut"] == "presomption" and m[0]["valeur"]["complements"]["portee"] == "section cadastrale"
    assert ("dvf", "/75104/000AE", {}) in s.appels
    _au_contrat(d)


def test_etablissements_sans_personnes_physiques(monkeypatch):
    res = {"results": [
        {"nom_complet": "ENTREPRENEUR INDIVIDUEL", "siren": "1", "nature_juridique": "1000",
         "matching_etablissements": [{"siret": "10000000000001", "latitude": "48.8566", "longitude": "2.3522"}]},
        {"nom_complet": "SEPHORA", "siren": "393712286", "nature_juridique": "5710",
         "matching_etablissements": [{"siret": "39371228603544", "latitude": "48.8570", "longitude": "2.3522"}]},
        {"nom_complet": "VILLE DE PARIS", "siren": "217500016", "nature_juridique": "7229",
         "matching_etablissements": [{"siret": "21750001600019", "latitude": "48.85661", "longitude": "2.35221"}]}]}
    d, s = _decrire(monkeypatch, {"sirene": _appel(res)}, couches=["economie"], reseau=True)
    e = [f for f in d if f["predicat"] == "etablissement"]
    assert [f["valeur"]["libelle"] for f in e] == ["VILLE DE PARIS", "SEPHORA"]
    assert e[0]["valeur"]["uri"] == "sirene:etablissement:21750001600019"
    assert s.appels[0][2]["long"] == "2.352200" and s.appels[0][2]["radius"] == "0.1"
    _au_contrat(e)


def test_service_en_echec_couche_partielle(monkeypatch):
    d, _ = _decrire(monkeypatch, {"gpu": _appel(http=None, erreur="ReadTimeout"), "georisques": _appel(http=500, erreur="HTTP 500"),
                                  "cadastre": _wfs({"idu": "75104000AE0003"})}, couches=["urbanisme", "risques", "cadastre"])
    assert [f["predicat"] for f in d] == ["parcelle"]
    assert {(m["couche"], m["raison"]) for m in d.manques} == {("urbanisme", "gpu : ReadTimeout"),
                                                               ("risques", "georisques : HTTP 500")}


def test_appeler_garde_en_cache_et_hors_reseau(tmp_path, monkeypatch):
    import requests
    monkeypatch.setattr(DS, "REG", tmp_path)

    class R:
        status_code, url = 200, "https://x.test/?a=1"

        def json(self):
            return {"ok": 1}
    vus = []
    monkeypatch.setattr(requests, "get", lambda url, params, headers, timeout: vus.append(url) or R())
    a = DS.appeler("rge_alti", {"a": "1"})
    assert a["donnees"] == {"ok": 1} and a["interroge_le"] and not a["erreur"]
    b = DS.appeler("rge_alti", {"a": "1"}, reseau=False)
    assert b["donnees"] == {"ok": 1} and len(vus) == 1
    c = DS.appeler("rge_alti", {"a": "2"}, reseau=False)
    assert c["erreur"].startswith("hors cache") and len(vus) == 1

    class E(R):
        status_code = 503
    monkeypatch.setattr(requests, "get", lambda url, params, headers, timeout: E())
    assert DS.appeler("rge_alti", {"a": "3"})["erreur"] == "HTTP 503"
    assert DS.appeler("rge_alti", {"a": "3"}, reseau=False)["erreur"].startswith("hors cache")     # l'erreur n'est pas gardee

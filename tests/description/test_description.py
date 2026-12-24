"""Tests de la description d'un lieu (L8a) : decrire, geocoder, geocoder_inverse, plus_proches, format Fact.

Sans registre : forme des cibles, budget, faits au contrat fait/0.1, conversion Fact, classement des plus proches et
resultat partiel quand un service ne repond pas.
Sur un registre (GEOOCR_TEST_DESCRIPTION=1 et GEOOCR_REGISTRE) : les tests d'acceptation de l'ancien Geomind
(cas_acceptation.json) sur les referentiels compiles ; avec GEOOCR_TEST_RESEAU=1, aussi ceux qui interrogent un service.
"""
import json
import os
import re
import unicodedata
from pathlib import Path

import pytest

from geoocr import compat
from geoocr import description as D
from geoocr import sortie as S

ICI = Path(__file__).parent
CAS = json.loads((ICI / "cas_acceptation.json").read_text())["cas"]
AVEC_REGISTRE = os.environ.get("GEOOCR_TEST_DESCRIPTION") == "1"
AVEC_RESEAU = os.environ.get("GEOOCR_TEST_RESEAU") == "1"


def _norm(t):
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def _fait(predicat="commune", code="13056", lon=5.05, lat=43.40, couche="admin", methode="compile"):
    c = D.resoudre_cible((5.0, 43.4))
    return D._fait(c, predicat, "Martigues", code, {"referentiel": "adminexpress-cog", "millesime": "2026-12", "autorite": "IGN",
                                                     "licence": "Licence Ouverte 2.0", "adresse": None},
                   1.0, "verifie", couche, methode, {"population": 47000},
                   {"type": "Point", "coordinates": [lon, lat]})


# ------------------------------------------------------------------ sans registre
@pytest.mark.parametrize("cible,type_", [
    ((5.37, 43.29), "point"),
    ([5.3, 43.2, 5.4, 43.3], "emprise"),
    ({"type": "point", "lon": 5.37, "lat": 43.29}, "point"),
    ({"type": "bbox", "min_lon": 5.3, "min_lat": 43.2, "max_lon": 5.4, "max_lat": 43.3}, "emprise"),
    ({"type": "polygon", "coordinates": [[[5.3, 43.2], [5.4, 43.2], [5.35, 43.3], [5.3, 43.2]]]}, "surface"),
    ({"type": "Point", "coordinates": [5.37, 43.29]}, "point"),
])
def test_formes_de_cible(cible, type_):
    c = D.resoudre_cible(cible)
    assert c.type == type_
    assert re.match(r"^[a-z0-9][a-z0-9_.-]*:\S", c.uri)
    au = c.au_contrat()
    assert len(au["centroide"]) == 2 and ("emprise" in au) == (type_ != "point")


@pytest.mark.parametrize("cible", [(200.0, 43.0), [5.4, 43.2, 5.3, 43.3], {"type": "cercle"}, 12, [1, 2, 3]])
def test_cible_invalide(cible):
    with pytest.raises(ValueError):
        D.resoudre_cible(cible)


def test_couche_inconnue_et_espaces():
    with pytest.raises(ValueError, match="couches inconnues"):
        D.decrire((5.37, 43.29), couches=["meteo"])
    with pytest.raises(NotImplementedError):
        D.decrire((5.37, 43.29), espaces=["client_a"])


def test_fait_au_contrat_et_vers_fact():
    f = _fait()
    assert S.erreurs(f, "fait/0.1") == []
    assert f["valeur"]["uri"] == "adminexpress-cog:commune:13056"
    x = compat.fait_vers_fact(f)
    assert x["predicate"] == "commune" and x["value"] == {"label": "Martigues", "code": "13056", "extras": {
        "population": 47000, "centroid": {"lon": 5.05, "lat": 43.40}}}
    assert x["target"] == {"type": "point", "lon": 5.0, "lat": 43.4}
    assert x["source"] == {"referential": "adminexpress-cog", "millesime": "2026-12", "authority": "IGN",
                           "license": "Licence Ouverte 2.0", "license_url": None}
    assert x["validity"] == {"valid_from": "2026-12-01", "valid_to": None, "confidence": 1.0}


def test_vers_fact_predicats_et_cibles():
    f = _fait("equipement", "B313", couche="economie")
    f["valeur"]["complements"] = {"commune": "75104", "nom": "Chez X", "siret": "1"}
    f["cible"] = D.resoudre_cible([2.35, 48.855, 2.355, 48.858]).au_contrat()
    x = compat.fait_vers_fact(f)
    assert x["predicate"] == "equipment" and x["source"]["referential"] == "bpe"
    assert x["value"]["extras"]["code_insee"] == "75104" and x["value"]["extras"]["nom_etablissement"] == "Chez X"
    assert x["value"]["extras"]["domaine"] == "B"
    assert x["target"]["type"] == "bbox" and x["target"]["min_lon"] == 2.35
    for p, ancien in (("adresse_proche", "reverse_address"), ("arret_tc", "tc_stop"), ("departement", "department")):
        assert compat.fait_vers_fact(_fait(p, "x"))["predicate"] == ancien


def test_budget_garde_la_tete():
    faits = [_fait(code=str(i)) for i in range(10)]
    un = D.estimer_jetons(faits[0])
    garde, retires = D.borner(faits, un * 3 + 1)
    assert [f["valeur"]["code"] for f in garde] == ["0", "1", "2"] and retires == 7
    assert D.borner(faits, None) == (faits, 0)
    assert D.borner(faits, 0) == ([], 10)


def test_service_muet_donne_un_resultat_partiel(monkeypatch):
    from geoocr import interroger
    monkeypatch.setattr(D, "_signature_reseaux", lambda: None)
    monkeypatch.setattr(interroger, "executer", lambda *a, **k: {"lignes": [], "erreur": "delai depasse", "url": "u"})
    d = D.decrire((5.37, 43.29), couches=["transport"])
    assert list(d) == [] and d.manques == [{"couche": "transport", "raison": "transport.data.gouv.fr : delai depasse"}]
    manques = []
    assert D.geocoder_inverse(5.37, 43.29, manques=manques) == [] and manques[0]["couche"] == "adresse"


def test_plus_proches_classe_et_borne(monkeypatch):
    faits = [_fait("equipement", c, lon=lon, lat=43.29, couche="economie") for c, lon in
             (("loin", 5.40), ("pres", 5.371), ("hors", 5.50), ("moyen", 5.38))]
    monkeypatch.setattr(D, "decrire", lambda *a, **k: D.Description(faits))
    r = D.plus_proches((5.37, 43.29), "equipement", k=2, rayon_km=5)
    assert [f["valeur"]["code"] for f, _ in r] == ["pres", "moyen"]
    assert r[0][1] < r[1][1] and r[0][0]["cible"]["type"] == "point"
    assert [f["valeur"]["code"] for f, _ in D.plus_proches((5.37, 43.29), "equipement", k=9, rayon_km=3)] == ["pres", "moyen", "loin"]
    with pytest.raises(ValueError):
        D.plus_proches([5.3, 43.2, 5.4, 43.3])


def test_haversine():
    assert D.haversine_km(2.3522, 48.8566, 5.3698, 43.2965) == pytest.approx(661, abs=2)


# ------------------------------------------------------------------ sur un registre : tests d'acceptation
def _verifier(cas, faits):
    du = [f for f in faits if f["predicat"] == cas["predicat"]]
    a = cas["attendu"]
    if a is None:
        assert du == [], [f["valeur"]["libelle"] for f in du]
        return
    assert du, f"aucun fait {cas['predicat']}"
    if "code" in a: assert du[0]["valeur"]["code"] == a["code"]
    if "libelle" in a: assert du[0]["valeur"]["libelle"] == a["libelle"]
    if "codes_inclus" in a: assert set(a["codes_inclus"]) <= {f["valeur"]["code"] for f in du}
    if "libelle_contient" in a:
        lib = _norm(du[0]["valeur"]["libelle"])
        assert all(_norm(x) in lib for x in a["libelle_contient"]), lib
    if "un_libelle_contient" in a:
        assert any(all(_norm(x) in _norm(f["valeur"]["libelle"]) for x in a["un_libelle_contient"]) for f in du)
    if "au_moins" in a: assert len(du) >= a["au_moins"]
    for f in du:
        assert S.erreurs(f, "fait/0.1") == []
        x = compat.fait_vers_fact(f)
        assert x["value"]["label"] and x["source"]["millesime"] and x["validity"]["valid_from"]


@pytest.mark.skipif(not AVEC_REGISTRE, reason="GEOOCR_TEST_DESCRIPTION=1 et un registre (GEOOCR_REGISTRE) demandes")
@pytest.mark.parametrize("cas", CAS, ids=[c["description"][:60] for c in CAS])
def test_acceptation(cas):
    if cas["reseau"] and not AVEC_RESEAU: pytest.skip("interroge un service : GEOOCR_TEST_RESEAU=1")
    if cas.get("geocodage"):
        faits = D.geocoder(cas["cible"]["address"], reseau=True)
    else:
        faits = D.decrire(cas["cible"], couches=cas["couches"], reseau=cas["reseau"])
        assert faits.manques == [], faits.manques
    _verifier(cas, faits)


@pytest.mark.skipif(not AVEC_REGISTRE, reason="GEOOCR_TEST_DESCRIPTION=1 et un registre (GEOOCR_REGISTRE) demandes")
def test_description_complete_sans_reseau():
    # gare Saint-Lazare : un reseau acquis (arrets compiles) et des equipements ; la couche adresse interroge la BAN
    couches = ["admin", "transport", "economie"]
    d = D.decrire((2.3247, 48.8761), couches=couches, reseau=False)
    predicats = [f["predicat"] for f in d]
    assert predicats[:4] == ["commune", "departement", "region", "epci"]
    assert {"arret_tc", "equipement"} <= set(predicats)
    assert all(f["methode"] == "compile" for f in d) and all(S.erreurs(f, "fait/0.1") == [] for f in d)
    petit = D.decrire((2.3247, 48.8761), couches=couches, reseau=False, budget=400)
    assert 0 < len(petit) < len(d) and petit.tronque == len(d) - len(petit)
    assert [f["predicat"] for f in petit] == predicats[:len(petit)]


@pytest.mark.skipif(not AVEC_REGISTRE, reason="GEOOCR_TEST_DESCRIPTION=1 et un registre (GEOOCR_REGISTRE) demandes")
def test_commune_par_identifiant_et_outre_mer():
    d = D.decrire("insee:commune:13056", couches=["admin"], reseau=False)
    assert [(f["predicat"], f["valeur"]["code"]) for f in d][:3] == [("commune", "13056"), ("departement", "13"), ("region", "93")]
    d = D.decrire((-61.0588, 14.6161), couches=["admin"], reseau=False)
    assert d[0]["valeur"]["code"] == "97209" and d[1]["valeur"]["code"] == "972"


@pytest.mark.skipif(not AVEC_REGISTRE, reason="GEOOCR_TEST_DESCRIPTION=1 et un registre (GEOOCR_REGISTRE) demandes")
def test_plus_proches_communes():
    r = D.plus_proches((2.4376, 48.8478), "commune", k=3, rayon_km=3, reseau=False)
    assert [f["valeur"]["code"] for f, _ in r][0] == "94080" and [d for _, d in r] == sorted(d for _, d in r)

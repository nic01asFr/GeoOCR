"""Regle noms_repandus : un nom que portent beaucoup de communes ne designe un lieu que pres du document (sans reseau)."""
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from geoocr import identites as IDM
from geoocr import services_locaux as SL
from geoocr.chemins import PAQUET

REGLES = json.loads((PAQUET / "declarations" / "regles.json").read_text(encoding="utf-8"))["identites"]
HOTEL = "Hôtel de Ville"


class _Local:
    """Toponymie doublee : « Hôtel de Ville » dans douze communes, « Quartier de l'Hôtel de Ville » a Dunkerque seulement."""

    def sert(self, svc, rq): return True

    def repondre(self, svc, rq, nom=None, **p):
        if rq != "resoudre_lieu": return []
        if IDM.norm(nom) == "hotel de ville":
            return [{"nom": HOTEL, "id": f"H{i}", "insee": f"{i:05d}", "lon": 0, "lat": 0} for i in range(12)]
        if IDM.norm(nom) == "quartier de l hotel de ville":
            return [{"nom": "Quartier de l'Hôtel de Ville", "id": "DUNKERQUE", "insee": "59183", "lon": 2.37, "lat": 51.03}]
        if IDM.norm(nom) == "baie de bourgneuf":
            return [{"nom": "Baie de Bourgneuf", "id": "BAIE", "insee": "44131", "lon": -2.0, "lat": 47.0}]
        return []


@pytest.fixture
def X(monkeypatch):
    monkeypatch.setattr(SL, "services", lambda *a, **k: _Local())
    GN = pd.DataFrame([{"tete": t, "classes": json.dumps([{"referentiel": "ign", "n": 1}])} for t in ("quartier", "baie")])
    GI = pd.DataFrame(columns=["tete", "statut", "classe"])
    CF = pd.DataFrame([{"code": c, "nom": n, "nom_norm": IDM.norm(n), "typecom": "COM", "dep": c[:2], "parent": None}
                       for c, n in (("13055", "Marseille"), ("13056", "Martigues"))])
    x = IDM.Identites(REGLES, GN, GI, CF, pd.DataFrame(columns=["forme", "niveau", "code"]), [], None)
    return x


def mention(texte, forme=HOTEL, **k):
    i = texte.index(forme)
    d = dict(referentiel="ign:bdtopo", code="MARSEILLE", communes=["13055"], motif=IDM.norm(forme), debut=i, fin=i + len(forme),
             categorie="toponymie:Zone d'habitation", convergence="faible", appuis="geo:commune_mentionnee")
    return SimpleNamespace(**{**d, **k})


def territoire(principales=("13056",), passage=()):
    return {"proches": None, "larges": None, "communes": sorted(passage) or sorted(principales), "communes_set": {"13055", "13056"},
            "passage": set(passage), "principales": set(principales)}


def test_quartier_au_nom_repandu_n_est_pas_cherche_en_france(X):
    t = "Le quartier de l'Hôtel de Ville sera prolongé."
    r = X.reviser(mention(t), t, territoire())
    assert r["decision"] == "non_etablie" and r["raison"] == "nom_repandu_hors_passage"


def test_nom_repandu_seul_dans_une_ville_citee_ailleurs(X):
    t = "Un positionnement réfléchi autour. Hôtel de Ville"
    assert X.reviser(mention(t), t, territoire())["decision"] == "non_etablie"


@pytest.mark.parametrize("k, terr", [
    ({}, territoire(principales=("13055",))),                                  # la commune principale du document
    ({}, territoire(passage=("13055",))),                                      # la commune du passage
    ({}, territoire(principales=())),                                          # document sans territoire : rien ne contredit
    ({"convergence": "confirme"}, territoire()),                               # un autre appui
    ({"appuis": "geo:commune_mentionnee,geo:commune_voisine"}, territoire()),
    ({"categorie": "toponymie:Cours d'eau"}, territoire()),                    # un cours d'eau s'etend sur plusieurs communes
])
def test_ce_que_la_regle_garde(X, k, terr):
    t = "Un positionnement réfléchi autour. Hôtel de Ville"
    assert X.reviser(mention(t, **k), t, terr).get("decision") != "non_etablie"


def test_tete_naturelle_toujours_cherchee_en_france(X):
    t = "Les marais de la baie de Bourgneuf."
    r = X.reviser(mention(t, "Bourgneuf"), t, territoire())
    assert r["decision"] == "remplace" and r["code"] == "BAIE"

"""Route departementale dont un troncon est passe a une intercommunalite : il garde le numero et prolonge le trace (sans reseau)."""
import json

import pytest

from geoocr import routes as RT
from geoocr.chemins import PAQUET

REGLES = json.loads((PAQUET / "declarations" / "regles.json").read_text(encoding="utf-8"))["routes"]
LIGNES = {"dep": [[5.580, 43.300], [5.610, 43.300]], "metro": [[5.610, 43.300], [5.620, 43.300]], "suite": [[5.620, 43.300], [5.630, 43.300]],
          "homonyme": [[5.580, 43.400], [5.610, 43.400]], "autre": [[4.600, 48.300], [4.610, 48.300]]}


class _Ref:
    def __init__(self, numero, objets):
        self.R, self.r = REGLES, {"numero": numero, "objets": [{"id": i, "gestionnaire": "", "type": "", "deps": d} for i, d in objets.items()], "prs": []}

    def route(self, numero): return self.r if numero == self.r["numero"] else None
    def geometrie_objet(self, i): return [LIGNES[i]]
    def contour_departement(self, d): return None


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(RT, "CACHE", tmp_path)
    return tmp_path


def bornes(g): return [round(v, 3) for v in g.bounds]


def test_troncons_transferes_raccordes_de_proche_en_proche(cache):
    g = RT.geometrie(_Ref("D396", {"dep": ["13"], "metro": [], "suite": [], "autre": ["10"]}), "D396|13")
    assert bornes(g) == [5.58, 43.3, 5.63, 43.3]


def test_objet_sans_departement_eloigne_reste_dehors(cache):
    g = RT.geometrie(_Ref("D396", {"dep": ["13"], "homonyme": []}), "D396|13")
    assert bornes(g) == [5.58, 43.3, 5.61, 43.3]


def test_autoroutes_et_nationales_inchangees(cache):
    g = RT.geometrie(_Ref("A50", {"dep": ["13"], "metro": []}), "A50|13")
    assert bornes(g) == [5.58, 43.3, 5.61, 43.3]


def test_cle_de_cache_inchangee_sans_troncon_transfere(cache):
    RT.geometrie(_Ref("D396", {"dep": ["13"], "autre": ["10"]}), "D396|13")
    sans = {p.name for p in (cache / "codes").iterdir()}
    RT.geometrie(_Ref("D396", {"dep": ["13"], "metro": []}), "D396|13")
    assert len({p.name for p in (cache / "codes").iterdir()} - sans) == 1
    T, P = REGLES["territoire"], REGLES["pr"]
    import hashlib
    regles = [T["marge_departement_m"], T["longueur_min_dans_departement_m"], T["type_de_route_par_lettre"],
              T["gestionnaires_exclus_route_entiere"], P["distance_pr_ligne_max_m"], REGLES["acquisition"]["simplification_deg"]]
    assert sans == {hashlib.sha1(("D396|13" + json.dumps(regles, sort_keys=True)).encode("utf-8")).hexdigest() + ".json"}

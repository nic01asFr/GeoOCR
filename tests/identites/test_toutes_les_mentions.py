"""Un document lu seul garde toutes les mentions d'un lieu ; un corpus n'en garde que quelques preuves."""
import pandas as pd

from geoocr import geofacts as GF

R = {"roles_lieux": {"ordre": ["territoire_etude", "mention"]}}


def _g():
    base = {"livrable_id": "d", "referentiel": "insee:commune", "code": "13056", "englobant": None, "decision_identite": None, "motif": "martigues",
            "communes": "13056", "lon": 5.0, "lat": 43.4, "source_identite": "lecture", "nature_englobant": None, "confiance": 0.8, "citation": "",
            "ambigu": False, "facettes": "", "debut": 0, "statut": "presomption_haute", "role_lieu": "territoire_etude", "couche_carte": "principale"}
    L = [{**base, "id": f"m{i}", "passage": i} for i in range(8)]
    L[6].update(role_lieu="mention", couche_carte="secondaire"); L[7].update(statut="exclu", couche_carte="exclue")
    return pd.DataFrame(L)


def test_corpus_cinq_preuves_document_seul_toutes():
    c, d = GF.documents(_g(), R).iloc[0], GF.documents(_g(), R, toutes=True).iloc[0]
    assert c.preuves == "m0|m1|m2|m3|m4"
    assert d.preuves == "m0|m1|m2|m3|m4|m5|m6"                      # l'autre role compte, l'exclue non
    assert (c.id, c.statut, c.confiance, c.mentions_role) == (d.id, d.statut, d.confiance, d.mentions_role)

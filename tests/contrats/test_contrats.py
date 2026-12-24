"""Contrats de sortie : schemas valides, tronc fait/0.1 recopie a l'identique dans geofact/0.2, enregistrements construits
par sortie.py conformes.

    python3 -m pytest tests/contrats
    GEOOCR_TEST_EXPORT=<export/geofacts> python3 -m pytest tests/contrats    (valide aussi les fichiers d'un export)
"""
import collections
import json
import os
from pathlib import Path

import pytest

from geoocr import sortie as S

Mention = collections.namedtuple("Mention", "id passage debut fin motif forme categorie statut confiance version role_passage genre "
                                            "role_lieu raison_role candidats ambigu convergence appuis source_identite "
                                            "decision_identite raison_identite citation")
Assertion = collections.namedtuple("Assertion", "id confiance statut couche_carte role_lieu")


def _mention(**k):
    d = dict(id="8d9c3142e5bb25ad", passage=953188, debut=832, fin=836, motif="sete", forme="Sète", categorie="commune",
             statut="presomption_haute", confiance=0.8, version="1ed081f7b4a565ff", role_passage="corps", genre="rapport",
             role_lieu="exemple", raison_role="indice_exemple", candidats="insee:commune:34301|ban:voie:34301|Rue de Sète",
             ambigu=False, convergence="commune", appuis="", source_identite="", decision_identite="", raison_identite="",
             citation="...dans les Scot et PLUi...")
    d.update(k)
    return Mention(**d)


def _geofact(**k):
    separer = S.separateur_identites(["insee:commune", "ban", "ign:bdtopo"])
    entite = {"type": "commune", "nature": "", "label": "Sète", "_centroide": [3.65, 43.4], "_emprise": [3.5, 43.3, 3.8, 43.5]}
    cible = S.cible("adminexpress-cog:commune:34301", "insee:commune", "34301", entite, "34301", [])
    return S.geofact(_mention(**k), Assertion("a1", 0.8, "presomption_haute", "secondaire", "exemple"), cible, "mentionne",
                     {"uri": "corpus:document:1032", "id": "1032", "titre": "Un rapport"},
                     {"referentiel": "corpus.documents.source", "millesime": "2019", "autorite": "Editeur", "licence": None, "adresse": None},
                     {"lecture": "texte_geomind", "extraction": {"methode": "client", "service": None, "modele": None},
                      "empreinte_document": None}, 12, "1032#5", separer)


@pytest.mark.parametrize("contrat", sorted(S.CONTRATS))
def test_schema_valide(contrat):
    S.validateur(contrat)


def test_tronc_commun_recopie():
    """geofact/0.2 reprend les definitions de fait/0.1 a l'identique, ses champs obligatoires et ses proprietes."""
    f, g = S.schema("fait/0.1"), S.schema("geofact/0.2")
    assert g["$defs"] == f["$defs"]
    assert set(f["required"]) <= set(g["required"])
    assert set(f["properties"]) <= set(g["properties"])
    for k in ("cible", "valeur", "geometrie", "source", "validite"):
        assert g["properties"][k] == f["properties"][k], k


def test_geofact_conforme():
    g = _geofact()
    assert S.erreurs(g) == []
    assert g["identite"]["candidats"] == ["insee:commune:34301", "ban:voie:34301|Rue de Sète"]
    assert g["predicat"] == "document_mentionne" and g["methode"] == "lu"


def test_geofact_non_conforme():
    g = _geofact()
    g["roles"]["couche_carte"] = "inconnue"
    del g["ancrage"]
    ers = S.erreurs(g)
    assert any("ancrage" in e for e in ers) and any("couche_carte" in e for e in ers)


def test_valeurs_manquantes():
    """NaN et vides deviennent null, jamais une chaine « nan »."""
    g = _geofact(confiance=float("nan"), categorie=None, appuis=float("nan"))
    assert g["mention"]["confiance"] is None and g["mention"]["categorie"] is None and g["identite"]["appuis"] == []
    assert S.erreurs(g) == []


def test_relation_parcours_conformes():
    R = collections.namedtuple("R", "predicat expression phrase verdict mesure representation identite_sujet_contredite passage")
    r = S.relation(R("traverse", "traverse", "Le Gapeau traverse Hyères.", "verifiee", "12.5", "geometries_de_l_export", False, 3),
                   "geoocr:document:9003", "ign-bdtopo:objet:COURDEAU1", "adminexpress-cog:commune:83069", "", 1, "v1")
    assert S.erreurs(r) == [] and r["objet_2"] is None
    p = S.parcours("geoocr:document:9003", [{"fonction": "presentation", "passages": 3, "page_debut": 1, "page_fin": 1}], "v1")
    assert S.erreurs(p) == []


def test_document_normalise():
    """Une page sans texte est a_extraire ; un bloc par passage, au rang du passage."""
    from geoocr import lire_document as LD
    pages = ["Le Gapeau traverse Hyeres.\n\nIl se jette en mer.", ""]
    lignes = LD.lignes_du_corpus("9", pages)
    d = LD.document_normalise("9", "Gapeau", pages, lignes, [("Intro", 1, 1)], "texte", "abc")
    assert S.erreurs(d) == []
    assert [p["methode"] for p in d["pages"]] == ["texte", "a_extraire"]
    assert [b["passage"] for b in d["pages"][0]["blocs"]] == [0, 1]


EXPORT = os.environ.get("GEOOCR_TEST_EXPORT")


@pytest.mark.skipif(not EXPORT, reason="GEOOCR_TEST_EXPORT non defini")
@pytest.mark.parametrize("nom", ["geofacts.jsonl.gz", "relations.jsonl.gz", "parcours.jsonl.gz"])
def test_export_conforme(nom):
    f = Path(EXPORT) / nom
    if not f.exists():
        pytest.skip(f"{nom} absent")
    r = S.valider_fichier(f)
    assert r["non_conformes"] == 0, json.dumps(r["erreurs"][:3], ensure_ascii=False)

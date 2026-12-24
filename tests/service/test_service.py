"""Tests du service HTTP (L7) : lectures, sorties au contrat, morceaux du client, contrats, espaces servis et jeton.

La lecture est doublee (le moteur n'est pas lance) : le service est une couche fine sur le package, dont la lecture a ses
propres tests. Sans registre.
"""
import gzip
import json
from pathlib import Path
import time

import pandas as pd
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from geoocr import espaces as ES  # noqa: E402
from geoocr import lire_document as LD  # noqa: E402
from geoocr import service as SV  # noqa: E402

GEOFACT = {"contrat": "geofact/0.2", "id": "g1", "assertion": "a1", "statut": "presomption",
           "ancrage": {"page": 1, "passage": 10, "debut": 5, "fin": 12, "cadre": None, "morceau_client": None},
           "mention": {"forme": "Toulon", "motif": "toulon", "categorie": "commune", "statut": "presomption", "confiance": 0.8},
           "cible": {"uri": "adminexpress-cog:commune:83137", "referentiel": "insee:commune", "code": "83137", "type": "commune",
                     "libelle": "Toulon"},
           "document": {"uri": "document:1", "id": "1", "titre": "t"}}


def _ecrire_jsonl(f, lignes):
    f.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(f, "wt", encoding="utf-8") as h:
        for x in lignes: h.write(json.dumps(x, ensure_ascii=False) + "\n")


def _lecture_doublee(D, delai=3600, lecteur=None):
    X = D / "export" / "geofacts"
    _ecrire_jsonl(X / "geofacts.jsonl.gz", [GEOFACT])
    _ecrire_jsonl(X / "relations.jsonl.gz", [])
    _ecrire_jsonl(X / "parcours.jsonl.gz", [{"contrat": "parcours/0.1", "document": "document:1", "segments": []}])
    _ecrire_jsonl(X / "geomind_facts_v0.jsonl.gz", [{"target": {"id": "x"}}])
    with gzip.open(X / "lieux.geojson.gz", "wt") as h: h.write(json.dumps({"type": "FeatureCollection", "features": []}))
    (D / "resume.json").write_text(json.dumps({"document": D.name, "lieux": 1, "compilation_s": 0, "export_s": 0}))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(LD, "LECTURES", tmp_path / "lectures")
    monkeypatch.setattr(SV.LD, "lire", _lecture_doublee)
    monkeypatch.setattr(SV, "AVEC_LECTEUR", False)
    monkeypatch.setattr(SV, "ESPACES", None)
    monkeypatch.setattr(SV, "JETON", "")
    return TestClient(SV.app)


def _attendre(c, id_):
    for _ in range(100):
        d = c.get(f"/lectures/{id_}").json()
        if d["etat"] not in ("attente", "en_cours"): return d
        time.sleep(0.05)
    raise AssertionError("lecture pas finie")


def test_lecture_d_un_texte_et_sorties_au_contrat(client):
    r = client.post("/lectures", json={"titre": "Toulon", "texte": "La ville de Toulon."})
    assert r.status_code in (200, 202) and r.json()["geofacts"].endswith("/geofacts")
    id_ = r.json()["id"]
    assert _attendre(client, id_)["etat"] == "fait"
    g = client.get(f"/lectures/{id_}/geofacts").json()
    assert g[0]["contrat"] == "geofact/0.2"
    assert client.get(f"/lectures/{id_}/geofacts", params={"format": "fact-v0"}).json() == [{"target": {"id": "x"}}]
    assert client.get(f"/lectures/{id_}/geofacts", params={"format": "autre"}).status_code == 422
    assert client.get(f"/lectures/{id_}/relations").json() == []
    assert client.get(f"/lectures/{id_}/parcours").json()[0]["contrat"] == "parcours/0.1"
    assert client.get(f"/lectures/{id_}/lieux.geojson").json()["type"] == "FeatureCollection"
    assert client.get(f"/lectures/{id_}/document").json()["titre"] == "Toulon"
    # deja lu : rien n'est relu
    assert client.post("/lectures", json={"titre": "Toulon", "texte": "La ville de Toulon."}).status_code == 200


def test_morceaux_du_client(client):
    t = {"titre": "Toulon", "texte": "La ville de Toulon."}
    a = client.post("/lectures", json=t).json()["id"]
    b = client.post("/lectures", json={**t, "morceaux": [{"id": "m1", "texte": "La ville de Toulon."}]}).json()["id"]
    assert a != b                                              # les morceaux entrent dans l'identifiant de la lecture
    assert client.post("/lectures", json={**t, "morceaux": [{"texte": "x"}]}).status_code == 422
    assert client.post("/lectures", json={**t, "morceaux": "m1"}).status_code == 422


def test_refus_de_depot(client):
    assert client.post("/lectures", json={"titre": "x", "texte": "   "}).status_code == 422
    assert client.post("/lectures", json={"titre": "x"}).status_code == 422
    assert client.get("/lectures/123").status_code == 404
    assert client.get("/lectures/912345678").status_code == 404


def test_contrats_et_sante(client):
    c = client.get("/contrats").json()
    assert {"geofact/0.2", "relation/0.1", "parcours/0.1", "document/0.1", "savoir/0.1"} <= set(c["contrats"])
    assert client.get("/contrats/geofact/0.2").json()["properties"]["contrat"] == {"const": "geofact/0.2"}
    assert client.get("/contrats/inconnu/0.1").status_code == 404
    s = client.get("/sante").json()
    assert s["service"] == "geoocr" and s["espaces"] is False and s["ecriture_espaces"] is False


# ------------------------------------------------------------------ espaces servis
@pytest.fixture
def espaces(tmp_path, monkeypatch, client):
    E = tmp_path / "espaces"; D = E / "essai"
    for sous in ("declarations/ensembles", "index", "journal", "export/geofacts", "out"):
        (D / sous).mkdir(parents=True, exist_ok=True)
    (D / "espace.json").write_text(json.dumps({"nom": "essai", "titre": "Essai", "apprend": True, "base": "/secret/base.duckdb"}))
    (D / "declarations" / "ensembles" / "c.lecture.json").write_text(json.dumps({"id": "c.lecture"}))
    pd.DataFrame([{"passage": 10, "livrable_id": "1", "page": 1, "debut": 5, "fin": 12, "motif": "toulon", "genre": "nom",
                   "majuscule": "oui", "statut": "retenu", "raison": "", "resolution": "insee:83137", "categorie": "commune",
                   "n_candidats": 1, "statut_document": "local"}]).to_parquet(D / "index" / "c.lecture.parquet", index=False)
    (D / "index" / "c.lecture.manifeste.json").write_text(json.dumps({"empreinte": "v1"}))
    _ecrire_jsonl(D / "export" / "geofacts" / "geofacts.jsonl.gz", [GEOFACT, {**GEOFACT, "id": "g2", "document": {**GEOFACT["document"], "id": "2"}}])
    monkeypatch.setattr(SV, "ESPACES", E)
    yield client
    ES.basculer(None)


def test_espaces_en_lecture(espaces):
    c = espaces
    assert c.get("/espaces").json() == {"espaces": [{"nom": "essai", "titre": "Essai"}]}
    d = c.get("/espaces/essai").json()
    assert "base" not in d["config"] and d["config"]["nom"] == "essai"      # le chemin de la base n'est pas publie
    assert c.get("/espaces/autre").status_code == 404
    assert c.get("/espaces/../x").status_code == 404
    p = c.get("/espaces/essai/lieux", params={"nombre": 1}).json()
    assert len(p["lieux"]) == 1 and p["suite"] == 1
    assert [g["id"] for g in c.get("/espaces/essai/lieux", params={"document": "2"}).json()["lieux"]] == ["g2"]
    assert c.get("/espaces/essai/lieux", params={"nombre": 0}).status_code == 422
    assert c.get("/espaces/essai/changements").status_code == 409


def test_ecrire_dans_un_espace_demande_le_jeton(espaces, monkeypatch):
    c = espaces
    j = {"lieu": "g1", "verdict": "juste", "auteur": "alice"}
    assert c.post("/espaces/essai/jugements", json=j).status_code == 403          # aucun jeton configure : lecture seule
    monkeypatch.setattr(SV, "JETON", "s3cret")
    assert c.post("/espaces/essai/jugements", json=j).status_code == 401
    assert c.post("/espaces/essai/jugements", json=j, headers={"Authorization": "Bearer faux"}).status_code == 401
    h = {"Authorization": "Bearer s3cret"}
    r = c.post("/espaces/essai/jugements", json=j, headers=h)
    assert r.status_code == 201 and r.json()["valide_par"] == "alice"
    assert c.post("/espaces/essai/jugements", json=j, headers=h).status_code == 200           # deja inscrit
    assert c.post("/espaces/essai/jugements", json={**j, "verdict": "peut-etre"}, headers=h).status_code == 422
    assert c.post("/espaces/essai/jugements", json={**j, "lieu": "absent"}, headers=h).status_code == 404
    assert c.post("/espaces/essai/jugements", json={"lieu": "g1"}, headers=h).status_code == 422
    assert [x["verdict"] for x in c.get("/espaces/essai/jugements").json()["jugements"]] == ["juste"]
    g = c.get("/espaces/essai/lieux").json()["lieux"][0]
    assert g["statut"] == "verifie" and g["jugements"][0]["auteur"] == "alice"
    r = c.post("/espaces/essai/corrections", json={"corrections": [{"chunk_id": "inconnu", "correction_type": "description",
                                                                    "corrected_value": "x", "original_text": "y"}]}, headers=h)
    assert r.status_code == 200 and r.json()["jugements"] == []


def test_documents_d_un_espace_par_documents(espaces, monkeypatch, tmp_path):
    import geoocr
    from geoocr import api
    c = espaces
    D = SV.ESPACES / "docs"
    geoocr.Espace.creer(D)
    vus = []

    def ajouter(self, documents, lecteur=None, envoi_permis=True, delai=3600, journal=print):
        from geoocr import incremental as INC
        docs = INC.Documents(self.dossier)
        for d in documents:
            vus.append(d)
            _ecrire_jsonl(self.dossier / "documents" / "901" / "export" / "geofacts" / "geofacts.jsonl.gz", [GEOFACT])
            docs.etat["documents"][d["cle"]] = {"id": "901", "empreinte": "e", "version_resultats": 1, "lieux": 1}
            docs._ecrire_etat()
        return {"version": 1, "lus": [d["cle"] for d in documents]}
    monkeypatch.setattr(api.Espace, "ajouter", ajouter)
    monkeypatch.setattr(SV, "JETON", "s3cret")
    h = {"Authorization": "Bearer s3cret"}
    doc = {"cle": "rapport-1", "titre": "Rapport", "texte": "La ville de Toulon.", "morceaux": [{"id": "c1", "texte": "La ville de Toulon."}]}
    assert c.post("/espaces/docs/documents", json=doc).status_code == 401
    assert c.post("/espaces/essai/documents", json=doc, headers=h).status_code == 409        # espace sur un corpus
    assert c.post("/espaces/docs/documents", json={**doc, "cle": "a/b"}, headers=h).status_code == 422
    assert c.post("/espaces/docs/documents", json={"cle": "x"}, headers=h).status_code == 422
    assert c.post("/espaces/docs/documents", json=doc, headers=h).status_code == 202
    for _ in range(100):
        d = c.get("/espaces/docs/documents/rapport-1").json()
        if d["etat"] == "fait": break
        time.sleep(0.05)
    assert d["etat"] == "fait" and d["id"] == "901"
    assert vus[0]["morceaux"] == doc["morceaux"] and vus[0]["pages"] == [doc["texte"]]
    assert c.get("/espaces/docs/documents/rapport-1/geofacts").json()[0]["id"] == "g1"
    assert c.get("/espaces/docs/documents/inconnu").status_code == 404
    assert c.get("/espaces/docs/lieux").json()["lieux"][0]["id"] == "g1"
    # un PDF depose tel quel : garde dans depots/<cle>.pdf, lu par l'espace (ingestion, OCR des pages sans texte)
    import io
    from pypdf import PdfWriter
    w = PdfWriter(); w.add_blank_page(width=200, height=200); b = io.BytesIO(); w.write(b)
    morceaux = '[{"id": "p1", "page": 1, "debut": 0, "fin": 100}]'
    r = c.post("/espaces/docs/documents", data={"cle": "scan-1", "morceaux": morceaux, "envoi_permis": "false"},
               files={"fichier": ("scan.pdf", b.getvalue(), "application/pdf")}, headers=h)
    assert r.status_code == 202
    for _ in range(100):
        if c.get("/espaces/docs/documents/scan-1").json()["etat"] == "fait": break
        time.sleep(0.05)
    assert vus[-1]["source"].endswith("depots/scan-1.pdf") and vus[-1]["envoi_permis"] is False
    assert vus[-1]["morceaux"] == [{"id": "p1", "page": 1, "debut": 0, "fin": 100}] and Path(vus[-1]["source"]).exists()
    texte = {"fichier": ("note.txt", b"du texte", "text/plain")}
    assert c.post("/espaces/docs/documents", data={"cle": "t"}, files=texte, headers=h).status_code == 415
    assert c.post("/espaces/docs/documents", data={"cle": "a/b"}, files=texte, headers=h).status_code == 422
    assert c.post("/espaces/docs/documents", data={"cle": "s2", "morceaux": "[x"},
                  files={"fichier": ("scan.pdf", b.getvalue(), "application/pdf")}, headers=h).status_code == 422
    assert c.get("/espaces/docs/documents/rapport-1/geofacts", params={"format": "geo_facts"}).json() == []   # sans morceau


def test_format_geo_facts_d_un_client(tmp_path):
    # une route lue dans le morceau m1 : une ligne geo_facts par morceau, trace en WKT ; un lieu sans morceau n'en donne pas
    X = tmp_path / "export" / "geofacts"
    route = {**GEOFACT, "id": "g2", "assertion": "a2",
             "ancrage": {**GEOFACT["ancrage"], "morceau_client": "m1", "morceaux_client": ["m1"]},
             "cible": {"uri": "ign-bdtopo:route:A8", "referentiel": "ign-bdtopo:route", "code": "A8", "type": "route",
                       "nature": "route:autoroute", "libelle": "A8", "centroide": [5.9, 43.2]}}
    _ecrire_jsonl(X / "geofacts.jsonl.gz", [GEOFACT, route])
    with gzip.open(X / "lieux.geojson.gz", "wt") as h:
        h.write(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"uri": "ign-bdtopo:route:A8"},
             "geometry": {"type": "LineString", "coordinates": [[5.8, 43.1], [6.0, 43.3]]}}]}))
    lignes = SV._geofacts(X, "geo_facts")
    assert [(l["chunk_id"], l["predicate"], l["label"]) for l in lignes] == [("m1", "road_section", "A8")]
    assert lignes[0]["extras"]["geom_wkt"].startswith("LINESTRING")
    assert lignes[0]["lon"] == 5.9 and lignes[0]["source_authority"] == "GeoOCR"
    assert SV._geofacts(X, "geofact-0.2")[1]["id"] == "g2"
    with pytest.raises(SV.HTTPException): SV._geofacts(X, "autre")

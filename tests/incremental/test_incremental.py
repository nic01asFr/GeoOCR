"""Tests du L5 : repartition en lots, memoire du lecteur, changement d'espace, morceaux du client, espace par documents.

Sans registre : tout sauf la lecture. GEOOCR_TEST_LECTURE=1 (avec GEOOCR_REGISTRE, un registre qui lit) ajoute un espace par
documents lu avec un Lecteur : ajout sans relecture, changements, retrait, export, et lecture identique avec et sans lecteur.
"""
import gzip
import json
import os
from pathlib import Path

import pandas as pd
import pytest

from geoocr import espaces as ES
from geoocr import incremental as INC
from geoocr import lire_document as LD
from geoocr import memoire as ME
from geoocr import parallele as PA


def _somme(lot):
    return sum(lot)


# ------------------------------------------------------------------ parallele
def test_carte_meme_resultat_en_serie_et_en_processus(monkeypatch):
    lots = [list(range(i, 200, 7)) for i in range(7)]
    monkeypatch.setattr(PA, "SEUIL", 10 ** 9)
    serie = PA.carte(_somme, lots, 200)
    monkeypatch.setattr(PA, "SEUIL", 1)
    processus = PA.carte(_somme, lots, 200)
    assert serie == processus == [sum(l) for l in lots]


def test_sans_fork_les_lots_restent_dans_le_processus(monkeypatch):
    monkeypatch.setattr(PA, "SEUIL", 1); monkeypatch.setattr(PA, "FORK", False)
    monkeypatch.setattr(PA.mp, "get_context", lambda *a: (_ for _ in ()).throw(AssertionError("aucun processus attendu")))
    assert PA.carte(_somme, [[1, 2], [3]], 3) == [3, 3]


def test_carte_en_dessous_du_seuil_ne_cree_pas_de_processus(monkeypatch):
    def interdit(*a, **k):
        raise AssertionError("aucun processus attendu")
    monkeypatch.setattr(PA.mp, "get_context", interdit)
    assert PA.carte(_somme, [[1, 2], [3]], 3) == [3, 3]


# ------------------------------------------------------------------ memoire
def test_memoire_garde_une_copie_tant_que_le_fichier_ne_change_pas(tmp_path):
    f = tmp_path / "index" / "t.parquet"
    f.parent.mkdir()
    pd.DataFrame({"a": [1, 2]}).to_parquet(f)
    ME.activer([tmp_path / "index"])
    try:
        x = ME.parquet(f); x.loc[0, "a"] = 99
        y = ME.parquet(f)
        assert list(y.a) == [1, 2], "la table rendue est une copie"
        assert ME.etat()["gardes"] >= 1
        pd.DataFrame({"a": [5, 6, 7]}).to_parquet(f)
        os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 10 ** 9))
        assert list(ME.parquet(f).a) == [5, 6, 7], "un fichier modifie est relu"
    finally:
        ME.desactiver()


def test_memoire_ne_garde_rien_hors_des_racines(tmp_path):
    f = tmp_path / "espace" / "t.parquet"
    f.parent.mkdir()
    pd.DataFrame({"a": [1]}).to_parquet(f)
    ME.activer([tmp_path / "index"])
    try:
        avant = ME.etat()["objets"]
        ME.parquet(f); ME.parquet(f)
        assert ME.etat()["objets"] == avant
    finally:
        ME.desactiver()


def test_memoire_inactive_par_defaut(tmp_path):
    f = tmp_path / "t.parquet"
    pd.DataFrame({"a": [1]}).to_parquet(f)
    assert not ME.active()
    n = {"k": 0}
    def fabrique():
        n["k"] += 1; return n["k"]
    assert ME.selon([f], "x", fabrique) == 1 and ME.selon([f], "x", fabrique) == 2


# ------------------------------------------------------------------ basculer
def test_basculer_change_l_espace_de_tous_les_modules(tmp_path):
    from geoocr import exporter_geofacts as XG, geomind_pilote as GP, journal as J
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        (d / "declarations" / "ensembles").mkdir(parents=True)
        (d / "espace.json").write_text(json.dumps({"nom": d.name}))
    (a / "declarations" / "ensembles" / "c.lecture.json").write_text("{}")
    try:
        ES.basculer(a)
        GP.G["reste"] = 1
        assert ES.ESPACE == a.resolve() and ES.ids_espace() == ["c.lecture"]
        assert str(ES.IDX / "c.lecture.parquet").startswith(str(a.resolve()))
        ES.basculer(b)
        assert ES.ESPACE == b.resolve() and ES.ids_espace() == []
        assert not str(ES.IDX / "c.lecture.parquet").startswith(str(b.resolve())), "c.lecture n'est pas un ensemble de b"
        assert GP.SORTIE == b.resolve() / "out" and XG.SORTIE == b.resolve() / "export" / "geofacts"
        assert J.FICHIER == b.resolve() / "journal" / "jugements.jsonl"
        assert "reste" not in GP.G, "l'etat d'une compilation ne passe pas d'un espace a l'autre"
        assert os.environ["GEOOCR_ESPACE"] == str(b.resolve())
    finally:
        ES.basculer(None)
    assert ES.ESPACE is None and "GEOOCR_ESPACE" not in os.environ


# ------------------------------------------------------------------ morceaux du client
PAGES = ["Le  port de\nMarseille et la gare.\n\nToulon accueille  la flotte.", "Page deux : Hyeres."]


def _lignes():
    return LD.lignes_du_corpus("1", PAGES)


def test_positions_de_la_page_vers_les_passages():
    vers = LD._vers_normalise(PAGES[0])
    assert " ".join(PAGES[0].split())[vers(PAGES[0].index("Marseille")):].startswith("Marseille")
    assert vers(PAGES[0].index("Toulon")) == " ".join(PAGES[0].split()).index("Toulon")


def test_morceaux_par_position_et_par_texte():
    p0 = PAGES[0]
    morceaux = [{"id": "m1", "page": 1, "debut": 0, "fin": p0.index("Toulon")},
                {"id": "m2", "page": 1, "debut": p0.index("la gare"), "fin": len(p0)},
                {"id": "m3", "texte": "Page deux :  Hyeres."}]
    M = LD.morceaux_des_passages(PAGES, _lignes(), morceaux)
    lignes = _lignes()
    k_marseille = next(k for k, l in enumerate(lignes) if "Marseille" in l[4])
    k_toulon = next(k for k, l in enumerate(lignes) if "Toulon" in l[4])
    k_hyeres = next(k for k, l in enumerate(lignes) if "Hyeres" in l[4])
    t = lignes[k_marseille][4]
    d = t.index("Marseille")
    assert LD.morceaux_de_la_mention(M[k_marseille], d, d + len("Marseille")) == ["m1"]
    g = t.index("gare")
    assert LD.morceaux_de_la_mention(M[k_marseille], g, g + 4) == ["m1", "m2"], "deux morceaux qui se recouvrent"
    d = lignes[k_toulon][4].index("Toulon")
    assert LD.morceaux_de_la_mention(M[k_toulon], d, d + 6) == ["m2"]
    d = lignes[k_hyeres][4].index("Hyeres")
    assert LD.morceaux_de_la_mention(M[k_hyeres], d, d + 6) == ["m3"]


def test_morceau_introuvable_ne_rattache_rien():
    M = LD.morceaux_des_passages(PAGES, _lignes(), [{"id": "x", "texte": "absent du document"}])
    assert M == {}


# ------------------------------------------------------------------ espace par documents : briques
def test_empreinte_des_resultats_ignore_la_provenance(tmp_path):
    def ecrire(d, version):
        d.mkdir()
        with gzip.open(d / "geofacts.jsonl.gz", "wt") as f:
            f.write(json.dumps({"id": "g1", "provenance": {"version": version}}) + "\n")
    ecrire(tmp_path / "a", "1"); ecrire(tmp_path / "b", "2")
    assert INC.empreinte_resultats(tmp_path / "a") == INC.empreinte_resultats(tmp_path / "b")


def test_identifiant_et_cle_de_lecture():
    assert INC.identifiant("9002") == "9002"
    assert INC.identifiant("rapport-b") == INC.identifiant("rapport-b") != INC.identifiant("rapport-c")
    assert INC.identifiant("rapport-b").isdigit()
    assert INC.cle_lecture() == INC.cle_lecture()


def test_empreinte_d_un_fichier_sans_l_extraire(tmp_path):
    import hashlib
    f = tmp_path / "note.txt"
    f.write_text("Le port de Toulon.", encoding="utf-8")
    assert INC._empreinte_fichier(f) == INC._empreinte_fichier(str(f)) == hashlib.sha256(f.read_bytes()).hexdigest()
    assert INC._empreinte_fichier("Le port de Toulon.\nLa rade.") is None
    assert INC._empreinte_fichier(tmp_path / "absent.pdf") is None
    assert INC._empreinte_fichier(tmp_path / "note.docx") is None


# ------------------------------------------------------------------ espace par documents : lecture (registre requis)
LECTURE = os.environ.get("GEOOCR_TEST_LECTURE")
TEXTES = {"a": ["Le port de Toulon et la rade de Toulon accueillent la flotte."],
          "b": ["La commune de Hyeres borde la presqu'ile de Giens."],
          "c": ["Le Gapeau traverse Sollies-Pont avant de rejoindre la mer a Hyeres."]}


@pytest.mark.skipif(not LECTURE, reason="GEOOCR_TEST_LECTURE non defini (registre qui lit requis)")
def test_espace_par_documents(tmp_path):
    import geoocr
    E = geoocr.Espace.creer(tmp_path / "e")
    assert E.par_documents
    with geoocr.Lecteur() as L:
        r1 = E.ajouter([{"cle": "a", "pages": TEXTES["a"]}, {"cle": "b", "pages": TEXTES["b"]}], lecteur=L)
        assert r1["lus"] == ["a", "b"] and r1["version"] == 1
        avant = (E.dossier / "documents" / INC.identifiant("a") / "export" / "geofacts" / "geofacts.jsonl.gz").stat().st_mtime_ns
        r2 = E.ajouter([{"cle": "a", "pages": TEXTES["a"]}, {"cle": "c", "pages": TEXTES["c"]}], lecteur=L)
        assert r2["lus"] == ["c"] and r2["inchanges"] == ["a"], "ajout sans relecture"
        apres = (E.dossier / "documents" / INC.identifiant("a") / "export" / "geofacts" / "geofacts.jsonl.gz").stat().st_mtime_ns
        assert avant == apres
        assert E.changements(depuis=1)["modifies"] == ["c"]
        r3 = E.ajouter([{"cle": "b", "pages": TEXTES["b"] + ["La gare de Toulon."]}], lecteur=L)
        assert r3["lus"] == ["b"] and E.changements(depuis=2)["modifies"] == ["b"]
        assert E.compiler(lecteur=L)["lus"] == [], "aucune version n'a change : rien a relire"
    E.retirer(["c"])
    ch = E.changements(depuis=3)
    assert ch["retires"] == ["c"] and ch["modifies"] == []
    m = E.exporter()
    assert m["documents"] == 2
    n = sum(1 for _ in E.lieux())
    attendu = 0
    for cle in ("a", "b"):
        with gzip.open(E.dossier / "documents" / INC.identifiant(cle) / "export" / "geofacts" / "geofacts.jsonl.gz", "rt") as f:
            attendu += sum(1 for l in f if l.strip())
    assert n == attendu == m["lignes"]["geofacts.jsonl.gz"] and n > 0


@pytest.mark.skipif(not LECTURE, reason="GEOOCR_TEST_LECTURE non defini (registre qui lit requis)")
def test_lecteur_et_processus_neufs_donnent_la_meme_lecture(tmp_path):
    import geoocr
    sans = geoocr.lire({"pages": TEXTES["c"]}, id="7001", dossier=tmp_path / "sans")
    with geoocr.Lecteur() as L:
        geoocr.lire({"pages": TEXTES["a"]}, id="7002", dossier=tmp_path / "avec", lecteur=L)
        avec = geoocr.lire({"pages": TEXTES["c"]}, id="7001", dossier=tmp_path / "avec", lecteur=L)
    nettoyer = lambda gs: sorted(json.dumps({k: v for k, v in g.items() if k != "provenance"}, sort_keys=True) for g in gs)
    assert nettoyer(sans.lieux) == nettoyer(avec.lieux) and sans.lieux

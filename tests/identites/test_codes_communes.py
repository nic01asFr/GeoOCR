"""Communes ecrites avec leur code INSEE (sans reseau)."""
import pandas as pd
import pytest

from geoocr.codes_communes import Lecteur

COMMUNES = pd.DataFrame([("13007", "Auriol"), ("33519", "Le Taillan-Médoc"), ("01143", "Divonne-les-Bains"), ("69149", "Oullins-Pierre-Bénite"),
                         ("2A004", "Ajaccio"), ("34157", "Mèze"), ("13100", "Saint-Rémy-de-Provence")], columns=["code", "nom"])


@pytest.fixture(scope="module")
def lec(): return Lecteur(COMMUNES)


@pytest.mark.parametrize("texte, forme, code", [
    ("13007 AURIOL 2006 2010", "AURIOL", "13007"),
    ("33519 LE TAILLAN-MEDOC 2019", "LE TAILLAN-MEDOC", "33519"),
    ("33519 TAILLAN-MEDOC", "TAILLAN-MEDOC", "33519"),
    ("1143 DIVONNE LES BAINS", "DIVONNE LES BAINS", "01143"),
    ("69149 OULLINS-PIERRE-BENITE (1) 2024", "OULLINS-PIERRE-BENITE", "69149"),
    ("| 2A004 | Ajaccio |", "Ajaccio", "2A004"),
    ("la commune d'Auriol (13007) a", "Auriol", "13007"),
    ("13100 ST REMY DE PROVENCE", "ST REMY DE PROVENCE", "13100")])
def test_code_et_nom_concordants(lec, texte, forme, code):
    (a, b, c), = lec.lire(texte)
    assert (texte[a:b], c) == (forme, code)


@pytest.mark.parametrize("texte", ["13100 Aix-en-Provence", "13007 logements", "en 2006 Auriol comptait", "13007", "13007,5 Auriol", "13007 Auriolais"])
def test_rien_sans_concordance(lec, texte): assert lec.lire(texte) == []


def test_lignes_de_tableau(lec):
    t = "13007 AURIOL 2006 2010\n33519 LE TAILLAN-MEDOC 2019 2021\n34157 MEZE 2018 2019"
    assert [c for _, _, c in lec.lire(t)] == ["13007", "33519", "34157"]


def test_code_et_nom_dans_deux_passages(tmp_path):
    duckdb = pytest.importorskip("duckdb")
    from geoocr.codes_communes import lire_corpus
    con = duckdb.connect(str(tmp_path / "c.duckdb"))
    con.execute("create table chunks (livrable_id varchar, text varchar)")
    con.executemany("insert into chunks values (?, ?)", [("a", "34157 MEZE 2018 13007"), ("a", "AURIOL 2006 2010"), ("b", "33519"), ("c", "Le Taillan-Médoc")])
    con.close()
    T, textes = lire_corpus(COMMUNES, str(tmp_path / "c.duckdb"))
    assert [(r.passage, textes[r.passage][r.debut:r.fin], r.code) for r in T.itertuples()] == [(0, "MEZE", "34157"), (1, "AURIOL", "13007")]


def test_passages_coupes_entre_deux_mots():
    from geoocr.lire_document import PASSAGE_MAX, passages
    texte = " ".join(f"{i:05d} COMMUNE-NUMERO-{i}" for i in range(200))
    P = passages(texte)
    assert " ".join(P) == texte and max(map(len, P)) <= PASSAGE_MAX and len(P) > 3
    assert {m for p in P for m in p.split()} == set(texte.split())
    assert "".join(passages("x" * 2000)) == "x" * 2000

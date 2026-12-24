"""services_locaux.services sur un registre installe depuis les paquets (pas de toponymie des departements).

La compilation du corpus entier (indexes=False) prenait la voie en memoire, qui lit la toponymie des departements : sur un
registre installe, elle echouait (« No objects to concatenate », c.geofacts du client, L7). Elle sert desormais l'index
du paquet noyau, qui rend les memes reponses (mesure L5).
"""
import pytest

from geoocr import services_locaux as SL


class _Indexes:
    def __init__(self, cle, chemin, parent, requetes):
        self.chemin = chemin


def test_sans_toponymie_l_index_installe_sert_le_corpus_entier(tmp_path, monkeypatch):
    monkeypatch.setattr(SL, "DEPS", tmp_path / "departements")
    monkeypatch.setattr(SL, "ServicesIndexes", _Indexes)
    monkeypatch.setattr(SL, "ServicesLocaux", lambda *a, **k: pytest.fail("voie en memoire sans toponymie"))
    monkeypatch.setattr(SL, "index_installe", lambda v: tmp_path / "index.duckdb")
    assert SL.services(str.lower, "v1", indexes=False).chemin == tmp_path / "index.duckdb"


def test_sans_toponymie_ni_index_les_donnees_manquent(tmp_path, monkeypatch):
    from geoocr.donnees import DonneesAbsentes
    monkeypatch.setattr(SL, "DEPS", tmp_path / "departements")
    monkeypatch.setattr(SL, "index_installe", lambda v: None)
    with pytest.raises(DonneesAbsentes, match="installer noyau"):
        SL.services(str.lower, "v1", indexes=False)


def test_avec_toponymie_la_voie_en_memoire_reste(tmp_path, monkeypatch):
    (tmp_path / "departements" / "13").mkdir(parents=True)
    (tmp_path / "departements" / "13" / "toponymie.parquet").write_bytes(b"")
    monkeypatch.setattr(SL, "DEPS", tmp_path / "departements")
    monkeypatch.setattr(SL, "ServicesLocaux", lambda cle, parent, requetes: "memoire")
    assert SL.services(str.lower, "v1", indexes=False) == "memoire"

"""Tests des paquets de donnees (L4) : installer depuis un dossier ou un serveur HTTP, verifier, retirer, refus (fichier
corrompu, serie de geoocr, fichiers locaux), ensembles figes, adresses de depot, regle de publication des savoirs.

Sans reseau : le depot est un dossier temporaire, servi au besoin par un serveur HTTP local.
"""
import functools
import hashlib
import http.server
import json
import threading
from pathlib import Path

import pandas as pd
import pytest

from geoocr import __version__
from geoocr import donnees as DO
from geoocr.donnees import construction as CO


def _sha(b): return hashlib.sha256(b).hexdigest()


def depot_fictif(racine, paquets, serie=None):
    """Ecrit un depot : {nom: {chemin: contenu}} ; ensembles : les index/<id>.manifeste.json du paquet."""
    racine = Path(racine)
    idx = {"format": DO.FORMAT_DEPOT, "paquets": {}}
    for nom, fichiers in paquets.items():
        v = "0.1.0"
        liste = []
        for chemin, contenu in fichiers.items():
            p = racine / nom / v / "fichiers" / chemin
            p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(contenu)
            liste.append({"chemin": chemin, "octets": len(contenu), "sha256": _sha(contenu), "mtime": 1700000000})
        ens = sorted(c[len("index/"):-len(".manifeste.json")] for c in fichiers if c.endswith(".manifeste.json"))
        m = {"format": DO.FORMAT_PAQUET, "nom": nom, "version": v, "titre": nom, "requiert": [],
             "geoocr": {"construit_avec": __version__, "serie": serie or DO.serie(__version__)},
             "ensembles": {e: {} for e in ens}, "licences": {"Licence Ouverte 2.0": ens},
             "publication": {"publiable": True, "raisons": []}, "octets": sum(f["octets"] for f in liste), "fichiers": liste}
        (racine / nom / v / "paquet.json").write_text(json.dumps(m))
        idx["paquets"][nom] = [v]
    (racine / "index.json").write_text(json.dumps(idx))
    return racine


NOYAU = {"index/c.a.parquet": b"table a", "index/c.a.manifeste.json": b'{"empreinte": "e1"}', "cache/x/acquis.json": b"{}"}
SAVOIRS = {"index/c.s.parquet": b"savoir", "index/c.s.manifeste.json": b'{"empreinte": "e2"}'}


def test_installer_depuis_un_dossier(tmp_path):
    depot = depot_fictif(tmp_path / "depot", {"noyau": NOYAU, "savoirs": SAVOIRS})
    reg = tmp_path / "reg"
    r = DO.installer(["savoirs"], depot=str(depot), reg=reg, journal=lambda m: None)
    # savoirs requiert noyau : installe d'abord
    assert list(r) == ["noyau", "savoirs"]
    assert (reg / "index/c.a.parquet").read_bytes() == b"table a"
    assert (reg / "index/c.a.parquet").stat().st_mtime == 1700000000
    assert DO.ensembles_installes(reg) == {"c.a": "noyau", "c.s": "savoirs"}
    assert not (reg / ".paquets" / "partiel").exists()
    # reinstaller : rien a prendre
    r = DO.installer(["noyau"], depot=str(depot), reg=reg, journal=lambda m: None)
    assert r["noyau"]["telecharges"] == 0
    assert DO.verifier(reg=reg) == {"noyau": {"version": "0.1.0", "fichiers": 3, "absents": [], "modifies": []},
                                    "savoirs": {"version": "0.1.0", "fichiers": 2, "absents": [], "modifies": []}}


def test_fichier_corrompu_refuse_sans_rien_ecrire(tmp_path):
    depot = depot_fictif(tmp_path / "depot", {"noyau": NOYAU})
    (depot / "noyau/0.1.0/fichiers/index/c.a.parquet").write_bytes(b"table A")
    reg = tmp_path / "reg"
    with pytest.raises(DO.ErreurPaquet, match="sha256"):
        DO.installer(["noyau"], depot=str(depot), reg=reg, journal=lambda m: None)
    assert not (reg / "index/c.a.parquet").exists()
    assert not (reg / "paquets.json").exists()


def test_serie_de_geoocr_differente_refusee(tmp_path):
    depot = depot_fictif(tmp_path / "depot", {"noyau": NOYAU}, serie="9.9")
    with pytest.raises(DO.ErreurPaquet, match="construit pour geoocr 9.9"):
        DO.installer(["noyau"], depot=str(depot), reg=tmp_path / "reg", journal=lambda m: None)


def test_fichier_local_jamais_remplace_sans_accord(tmp_path):
    depot = depot_fictif(tmp_path / "depot", {"noyau": NOYAU})
    reg = tmp_path / "reg"
    (reg / "index").mkdir(parents=True); (reg / "index/c.a.parquet").write_bytes(b"compile ici")
    with pytest.raises(DO.ErreurPaquet, match="--remplacer"):
        DO.installer(["noyau"], depot=str(depot), reg=reg, journal=lambda m: None)
    assert (reg / "index/c.a.parquet").read_bytes() == b"compile ici"
    DO.installer(["noyau"], depot=str(depot), reg=reg, remplacer=True, journal=lambda m: None)
    assert (reg / "index/c.a.parquet").read_bytes() == b"table a"


def test_verifier_et_retirer(tmp_path):
    depot = depot_fictif(tmp_path / "depot", {"noyau": NOYAU, "savoirs": SAVOIRS})
    reg = tmp_path / "reg"
    DO.installer(["savoirs"], depot=str(depot), reg=reg, journal=lambda m: None)
    with pytest.raises(DO.ErreurPaquet, match="requis par"):
        DO.retirer("noyau", reg=reg)
    (reg / "index/c.s.parquet").write_bytes(b"modifie")
    assert DO.verifier(["savoirs"], reg=reg)["savoirs"]["modifies"] == ["index/c.s.parquet"]
    r = DO.retirer("savoirs", reg=reg)
    assert r == {"paquet": "savoirs", "retires": 1, "gardes_modifies": ["index/c.s.parquet"]}
    assert (reg / "index/c.s.parquet").exists() and not (reg / "index/c.s.manifeste.json").exists()
    assert list(DO.installes(reg)) == ["noyau"]


def test_installer_depuis_un_serveur_http(tmp_path):
    depot = depot_fictif(tmp_path / "depot", {"noyau": NOYAU})
    gestion = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(depot))
    gestion.log_message = lambda *a: None
    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gestion)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{serveur.server_address[1]}"
        assert DO.disponibles(url) == {"noyau": ["0.1.0"]}
        DO.installer(["noyau==0.1.0"], depot=url, reg=tmp_path / "reg", journal=lambda m: None)
    finally:
        serveur.shutdown()
    assert (tmp_path / "reg/cache/x/acquis.json").read_bytes() == b"{}"


def test_sans_depot_message_clair(tmp_path, monkeypatch):
    monkeypatch.delenv("GEOOCR_DEPOT_DONNEES", raising=False); monkeypatch.delenv("GEOMIND_DEPOT_DONNEES", raising=False)
    with pytest.raises(DO.ErreurPaquet, match="GEOOCR_DEPOT_DONNEES"):
        DO.installer(["noyau"], reg=tmp_path / "reg")


def test_adresses_de_depot(monkeypatch):
    monkeypatch.delenv("GEOOCR_S3_ENDPOINT", raising=False); monkeypatch.delenv("GEOMIND_S3_ENDPOINT", raising=False)
    assert DO.adresse("hf://org/jeu@v1", "noyau/0.1.0/paquet.json") == \
        "https://huggingface.co/datasets/org/jeu/resolve/v1/noyau/0.1.0/paquet.json"
    assert DO.adresse("hf://org/jeu", "index.json") == "https://huggingface.co/datasets/org/jeu/resolve/main/index.json"
    assert DO.adresse("s3://seau/geoocr", "index.json") == "https://s3.amazonaws.com/seau/geoocr/index.json"
    assert DO.adresse("https://exemple.org/paquets/", "a b.json") == "https://exemple.org/paquets/a%20b.json"
    assert DO.adresse("file:///srv/paquets", "index.json") == "/srv/paquets/index.json"


def test_hors_paquets():
    ens = {"s1": {}, "c.g": {"composition": {"entrees": ["s1"]}}, "c.x": {}, "c.p": {}, "c.e": {}}
    # c.g installe ; c.p compile sur place ; c.e de l'espace courant ; s1 et c.x : aucun paquet ne les apporte
    assert DO.hors_paquets(ens, {"c.g": "noyau"}, {"c.g", "c.p"}, {"c.e"}) == {"s1", "c.x"}
    # registre sans paquet : rien n'est hors paquets
    assert DO.hors_paquets(ens, {}, set()) == set()


def test_regle_de_publication_des_savoirs(tmp_path):
    regle = DO.declarations()["publication_savoirs"]
    bon = tmp_path / "bon.parquet"
    pd.DataFrame({"tete": ["rue", "place"], "documents": [5, 12]}).to_parquet(bon)
    assert CO.controler_savoir(bon, regle) == []
    mauvais = tmp_path / "mauvais.parquet"
    pd.DataFrame({"livrable_id": ["1", "2"], "documents": [1, 7], "texte": ["x" * 200, "court"]}).to_parquet(mauvais)
    raisons = CO.controler_savoir(mauvais, regle)
    assert any("livrable_id" in r for r in raisons)
    assert any("documents < 5" in r for r in raisons)
    assert any("texte de plus de 120" in r for r in raisons)


def test_colonnes_retirees_et_textes_admis(tmp_path):
    regle = DO.declarations()["publication_savoirs"]
    t = tmp_path / "t.parquet"
    pd.DataFrame({"tete": ["rue", "place"], "documents": [5, 12], "exemples": ["x" * 200, "y"],
                  "forme": ["z" * 130, "court"]}).to_parquet(t)
    assert len(CO.controler_savoir(t, regle)) == 2
    assert CO.controler_savoir(t, regle, sans=["exemples"], textes_admis=["forme"]) == []
    # une colonne retiree n'echappe qu'a son propre controle : un compte trop bas reste refuse
    pd.DataFrame({"documents": [1], "exemples": ["x" * 200]}).to_parquet(t)
    assert any("documents < 5" in r for r in CO.controler_savoir(t, regle, sans=["exemples"]))


def test_proprietaire_d_une_table():
    ids = {"c.gazetteer", "c.gazetteer.communes_x", "ban.service", "ban"}
    assert CO.proprietaire("c.gazetteer.communes", ids) == "c.gazetteer"
    assert CO.proprietaire("ban.service.cles", ids) == "ban.service"
    assert CO.proprietaire("c.autre", ids) is None


def test_manquants_nomme_le_paquet(tmp_path):
    (tmp_path / "index").mkdir()
    (tmp_path / "index" / "c.gazetteer.manifeste.json").write_text("{}")
    assert DO.manquants({"c.gazetteer", "c.cles_de_lecture", "c.patrons", "c.inconnu"}, reg=tmp_path) == \
        {"c.cles_de_lecture": "savoirs", "c.inconnu": None, "c.patrons": "savoirs"}


def test_declarations_des_paquets():
    D = DO.declarations()
    assert set(D["paquets"]) >= {"noyau", "savoirs", "routes", "transport", "zonages", "eau"}
    for nom, d in D["paquets"].items():
        assert all(r in D["paquets"] for r in d["requiert"]), nom
    # un savoir appris d'un corpus ne se publie qu'avec une decision datee, qui porte sa licence
    s = D["paquets"]["savoirs"]
    assert s["savoirs"] and s["decision_publication"]["le"] and s["decision_publication"]["licence"]
    # chaque licence « a determiner » des ensembles du paquet est admise avec sa raison
    assert set(s["ensembles"]) | set(s["manifestes_seuls"]) <= set(s["licences_admises"])

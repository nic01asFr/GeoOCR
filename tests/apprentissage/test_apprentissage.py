"""Tests du L6 : jugements, publication des savoirs avec seuil, fusion entre clients, corrections du client.

Sans registre : les espaces, index et publications sont fabriques dans un dossier temporaire.
"""
import gzip
import json
from pathlib import Path

import pandas as pd
import pytest

from geoocr import compat as CP
from geoocr import espaces as ES
from geoocr import journal as JR
from geoocr import savoirs as SV
from geoocr import sortie as S


# ------------------------------------------------------------------ espaces fabriques
def _espace(tmp, nom="essai", apprend=True, ensembles=()):
    D = tmp / nom
    for sous in ("declarations/ensembles", "index", "journal", "export/geofacts", "out"):
        (D / sous).mkdir(parents=True, exist_ok=True)
    (D / "espace.json").write_text(json.dumps({"nom": nom, "apprend": apprend}))
    for e in ensembles:
        (D / "declarations" / "ensembles" / f"{e}.json").write_text(json.dumps({"id": e}))
    return D


def _manifeste(D, ens, empreinte="v1"):
    (D / "index" / f"{ens}.manifeste.json").write_text(json.dumps({"empreinte": empreinte}))


LECTURE = pd.DataFrame([
    {"passage": 10, "livrable_id": "1", "page": 1, "debut": 5, "fin": 12, "motif": "toulon", "genre": "nom", "majuscule": "oui",
     "statut": "retenu", "raison": "", "resolution": "insee:83137", "categorie": "commune", "n_candidats": 1, "statut_document": "local"},
    {"passage": 10, "livrable_id": "1", "page": 1, "debut": 30, "fin": 36, "motif": "hyeres", "genre": "nom", "majuscule": "oui",
     "statut": "retenu", "raison": "", "resolution": "insee:83069", "categorie": "commune", "n_candidats": 1, "statut_document": "local"},
])


def _geofact(passage, debut, fin, motif, forme, libelle, statut="presomption", morceaux=None):
    return {"contrat": "geofact/0.2", "id": f"g{debut}", "statut": statut,
            "ancrage": {"page": 1, "passage": passage, "debut": debut, "fin": fin, "cadre": None,
                        "morceau_client": (morceaux or [None])[0], **({"morceaux_client": morceaux} if morceaux else {})},
            "mention": {"forme": forme, "motif": motif, "categorie": "commune", "statut": statut, "confiance": 0.8},
            "cible": {"uri": f"adminexpress-cog:commune:{libelle}", "referentiel": "insee:commune", "code": "0",
                      "type": "commune", "libelle": libelle},
            "document": {"uri": "document:1", "id": "1", "titre": "t"}}


@pytest.fixture
def espace_lu(tmp_path):
    D = _espace(tmp_path, ensembles=["c.lecture"])
    LECTURE.to_parquet(D / "index" / "c.lecture.parquet", index=False)
    _manifeste(D, "c.lecture")
    gs = [_geofact(10, 5, 12, "toulon", "Toulon", "Toulon"), _geofact(10, 30, 36, "hyeres", "Hyères", "Hyères")]
    with gzip.open(D / "export" / "geofacts" / "geofacts.jsonl.gz", "wt", encoding="utf-8") as f:
        for g in gs: f.write(json.dumps(g, ensure_ascii=False) + "\n")
    ES.basculer(D)
    yield D
    ES.basculer(None)


# ------------------------------------------------------------------ jugements
def test_juger_inscrit_une_fois_et_s_applique_a_l_export(espace_lu):
    D = espace_lu
    e = JR.juger({"passage": 10, "debut": 5, "fin": 12, "motif": "toulon"}, "juste", "alice")
    assert e["valide_par"] == "alice" and e["contexte_objet"]["resolution"] == "insee:83137"
    assert JR.juger({"passage": 10, "debut": 5, "fin": 12, "motif": "toulon"}, "juste", "alice")["deja"]
    JR.juger({"passage": 10, "debut": 30, "fin": 36, "motif": "hyeres"}, "faux", "alice", correction={"commune": "Hyères"})
    assert len(JR.lire_journal()) == 2
    bilan = JR.appliquer_a_l_export(D / "export" / "geofacts")
    assert bilan["geofacts_juges"] == 2 and bilan["par_statut"] == {"verifie": 1, "exclu": 1}
    gs = {g["mention"]["motif"]: g for g in S.lire_fichier(D / "export" / "geofacts" / "geofacts.jsonl.gz")}
    assert gs["toulon"]["statut"] == "verifie" and gs["hyeres"]["statut"] == "exclu"
    assert gs["hyeres"]["jugements"][0]["correction"] == {"commune": "Hyères"}
    from jsonschema import Draft202012Validator
    v = Draft202012Validator(S.schema("geofact/0.2")["properties"]["jugements"])
    assert [e.message for e in v.iter_errors(gs["hyeres"]["jugements"])] == []


def test_jugement_non_valide_ne_change_pas_l_export(espace_lu):
    JR.juger({"passage": 10, "debut": 5, "fin": 12, "motif": "toulon"}, "faux", "proposeur", valide=False)
    bilan = JR.appliquer_a_l_export(espace_lu / "export" / "geofacts")
    assert bilan["jugements_applicables"] == 0
    gs = list(S.lire_fichier(espace_lu / "export" / "geofacts" / "geofacts.jsonl.gz"))
    assert all("jugements" not in g for g in gs)


def test_desaccord_entre_personnes_met_a_verifier(espace_lu):
    o = {"passage": 10, "debut": 5, "fin": 12, "motif": "toulon"}
    JR.juger(o, "juste", "alice"); JR.juger(o, "faux", "bob")
    JR.appliquer_a_l_export(espace_lu / "export" / "geofacts")
    g = next(g for g in S.lire_fichier(espace_lu / "export" / "geofacts" / "geofacts.jsonl.gz") if g["mention"]["motif"] == "toulon")
    assert g["statut"] == "a_verifier" and len(g["jugements"]) == 2


def test_rejeu_orphelin_et_version_changee(espace_lu):
    D = espace_lu
    JR.juger({"passage": 10, "debut": 5, "fin": 12, "motif": "toulon"}, "juste", "alice")
    JR.juger({"passage": 10, "debut": 30, "fin": 36, "motif": "hyeres"}, "juste", "alice")
    L = LECTURE.copy(); L.loc[1, "resolution"] = "insee:00000"; L = L.iloc[[1]]
    L.to_parquet(D / "index" / "c.lecture.parquet", index=False); _manifeste(D, "c.lecture", "v2")
    etats = {e["objet"]["motif"]: st for e, st in JR.etats()}
    assert etats == {"toulon": "orphelin", "hyeres": "a_revoir"}
    assert JR.applicables() == {}


def test_juger_refuse_une_mention_absente_ou_un_verdict_inconnu(espace_lu):
    with pytest.raises(KeyError):
        JR.juger({"passage": 10, "debut": 0, "fin": 3, "motif": "zzz"}, "juste", "alice")
    with pytest.raises(ValueError):
        JR.juger({"passage": 10, "debut": 5, "fin": 12, "motif": "toulon"}, "peut-etre", "alice")
    with pytest.raises(ValueError):
        JR.juger({"passage": 10, "debut": 5, "fin": 12, "motif": "toulon"}, "faux", "alice", correction={"x": 1})


def test_positions_de_l_export_et_de_la_lecture(tmp_path):
    """L'export compte les positions dans le texte brut, c.lecture dans le texte normalise : c.geofacts fait le lien."""
    D = _espace(tmp_path, ensembles=["c.lecture", "c.geofacts"])
    LECTURE.to_parquet(D / "index" / "c.lecture.parquet", index=False); _manifeste(D, "c.lecture")
    pd.DataFrame([{"passage": 10, "debut": 8, "fin": 15, "motif": "toulon", "debut_norm": 5, "fin_norm": 12}]).to_parquet(
        D / "index" / "c.geofacts.parquet", index=False)
    g = _geofact(10, 8, 15, "toulon", "Toulon", "Toulon")
    with gzip.open(D / "export" / "geofacts" / "geofacts.jsonl.gz", "wt", encoding="utf-8") as f:
        f.write(json.dumps(g, ensure_ascii=False) + "\n")
    ES.basculer(D)
    try:
        objet, contexte = JR.objet_du_geofact(g)
        e = JR.juger(objet, "juste", "alice", contexte=contexte)
        assert (e["objet"]["debut"], e["objet"]["fin"]) == (5, 12) and e["contexte"]["geofact"] == "g8"
        assert JR.appliquer_a_l_export(D / "export" / "geofacts")["geofacts_juges"] == 1
    finally:
        ES.basculer(None)
    assert next(S.lire_fichier(D / "export" / "geofacts" / "geofacts.jsonl.gz"))["statut"] == "verifie"


def test_export_sans_journal_reste_identique(tmp_path):
    D = _espace(tmp_path, ensembles=["c.lecture"])
    ES.basculer(D)
    try:
        assert JR.appliquer_a_l_export(D / "export" / "geofacts") is None
    finally:
        ES.basculer(None)


# ------------------------------------------------------------------ publication
CLES = pd.DataFrame([
    {"tete": "ville", "connecteur": "de", "classe": "commune", "documents": 12, "occurrences": 40, "part_succes": 0.8,
     "part_classe": 0.9, "signatures": "ville d NOM | ville de NOM"},
    {"tete": "agence", "connecteur": "de", "classe": "commune", "documents": 3, "occurrences": 5, "part_succes": 0.8,
     "part_classe": 1.0, "signatures": "agence de NOM"},
    {"tete": "zone", "connecteur": "de", "classe": "toponymie", "documents": 9, "occurrences": 20, "part_succes": 0.9,
     "part_classe": 0.7, "signatures": "zone de " + "x" * 130 + " NOM"},
])


def test_publier_applique_le_seuil_et_le_texte_long(tmp_path):
    D = _espace(tmp_path, nom="client_a", ensembles=["c.cles_de_lecture"])
    CLES.to_parquet(D / "index" / "c.cles_de_lecture.parquet", index=False); _manifeste(D, "c.cles_de_lecture")
    m = SV.publier(D)
    e = m["ensembles"]["c.cles_de_lecture"]
    assert e["publies"] == 1 and e["moins_de_documents_min"] == 1 and e["texte_long:signatures"] == 1
    assert m["ensembles"]["c.patrons"] == {"absent": True}
    savoirs, _ = SV.lire_publication(D / "export" / "savoirs")
    assert [s["cle"] for s in savoirs] == [{"tete": "ville", "connecteur": "de"}]
    s = savoirs[0]
    assert s["comptes"] == {"documents": 12, "occurrences": 40, "accords": 0, "desaccords": 0} and s["clients"][0]["client"] == "client_a"
    assert S.erreurs(s, "savoir/0.1") == []
    assert ES.ESPACE is None


def test_publier_refuse_un_espace_qui_n_apprend_pas(tmp_path):
    D = _espace(tmp_path, apprend=False)
    with pytest.raises(RuntimeError):
        SV.publier(D)


def test_publier_ne_prend_pas_les_savoirs_du_registre(tmp_path):
    D = _espace(tmp_path, nom="vide")
    m = SV.publier(D)
    assert all(e == {"absent": True} for e in m["ensembles"].values())


def test_accords_des_cles_viennent_des_jugements(tmp_path):
    D = _espace(tmp_path, nom="client_a", ensembles=["c.cles_de_lecture", "c.lecture", "c.relecture"])
    CLES.iloc[[0]].to_parquet(D / "index" / "c.cles_de_lecture.parquet", index=False); _manifeste(D, "c.cles_de_lecture")
    LECTURE.to_parquet(D / "index" / "c.lecture.parquet", index=False); _manifeste(D, "c.lecture")
    R = LECTURE[["passage", "debut", "fin", "motif"]].assign(cle=["ville de NOM", "ville d NOM"])
    R.to_parquet(D / "index" / "c.relecture.parquet", index=False)
    ES.basculer(D)
    try:
        JR.juger({"passage": 10, "debut": 5, "fin": 12, "motif": "toulon"}, "juste", "alice")
        JR.juger({"passage": 10, "debut": 30, "fin": 36, "motif": "hyeres"}, "faux", "alice")
    finally:
        ES.basculer(None)
    savoirs, m = SV.lire_publication(Path(SV.publier(D) and D / "export" / "savoirs"))
    assert savoirs[0]["comptes"]["accords"] == 1 and savoirs[0]["comptes"]["desaccords"] == 1


# ------------------------------------------------------------------ fusion
def _publication(tmp, client, savoirs, colonnes=None):
    P = tmp / f"pub_{client}"; P.mkdir()
    with gzip.open(P / "savoirs.jsonl.gz", "wt", encoding="utf-8") as f:
        for s in savoirs: f.write(json.dumps(s, ensure_ascii=False) + "\n")
    (P / "manifeste.json").write_text(json.dumps({"contrat": SV.CONTRAT, "client": client, "regle": SV.regle(),
                                                  "ensembles": colonnes or {}}))
    return P


def _savoir(client, ens, cle, valeur, attributs, documents, occurrences, accords=0, desaccords=0):
    comptes = {"documents": documents, "occurrences": occurrences, "accords": accords, "desaccords": desaccords}
    return {"contrat": SV.CONTRAT, "ensemble": ens, "cle": cle, "valeur": valeur, "attributs": attributs, "comptes": comptes,
            "statut": "publie", "clients": [{"client": client, "valeur": valeur, "comptes": comptes}]}


COLS_CLES = {"c.cles_de_lecture": {"colonnes": list(CLES.columns), "types": {c: str(t) for c, t in CLES.dtypes.items()}}}


def _cle(client, tete, classe, documents, occurrences, part, signatures, accords=0, desaccords=0):
    return _savoir(client, "c.cles_de_lecture", {"tete": tete, "connecteur": "de"}, {"classe": classe},
                   {"documents": documents, "occurrences": occurrences, "part_succes": part, "part_classe": 1.0,
                    "signatures": signatures}, documents, occurrences, accords, desaccords)


def test_fusion_additionne_les_comptes_et_ecrit_la_table(tmp_path):
    a = _publication(tmp_path, "client_a", [_cle("client_a", "ville", "commune", 10, 30, 0.8, "ville de NOM")], COLS_CLES)
    b = _publication(tmp_path, "client_b", [_cle("client_b", "ville", "commune", 5, 10, 0.4, "ville d NOM")], COLS_CLES)
    m = SV.fusionner([a, b], tmp_path / "fusion", regles={})
    assert m["clients"] == ["client_a", "client_b"] and m["ensembles"]["c.cles_de_lecture"]["bilan"] == {"fusionne": 1, "communs": 1}
    savoirs, _ = SV.lire_publication(tmp_path / "fusion")
    s = savoirs[0]
    assert s["statut"] == "fusionne" and s["comptes"]["documents"] == 15 and s["comptes"]["occurrences"] == 40
    assert s["attributs"]["part_succes"] == round((0.8 * 30 + 0.4 * 10) / 40, 4)
    assert s["attributs"]["signatures"] == "ville d NOM | ville de NOM"
    assert S.erreurs(s, "savoir/0.1") == []
    T = pd.read_parquet(tmp_path / "fusion" / "index" / "c.cles_de_lecture.parquet")
    assert list(T.columns) == list(CLES.columns) and T.documents.dtype == "int64" and T.documents.tolist() == [15]


def test_fusion_contradiction_a_juger_et_non_appliquee(tmp_path):
    a = _publication(tmp_path, "client_a", [_cle("client_a", "zone", "commune", 10, 30, 0.8, "zone de NOM")], COLS_CLES)
    b = _publication(tmp_path, "client_b", [_cle("client_b", "zone", "toponymie", 6, 9, 0.9, "zone de NOM")], COLS_CLES)
    SV.fusionner([a, b], tmp_path / "fusion", regles={})
    savoirs, _ = SV.lire_publication(tmp_path / "fusion")
    assert savoirs[0]["statut"] == "a_juger" and savoirs[0]["raison"] == "valeurs differentes"
    assert not (tmp_path / "fusion" / "index" / "c.cles_de_lecture.parquet").exists()
    assert len((tmp_path / "fusion" / "a_juger.jsonl").read_text().splitlines()) == 1


def test_fusion_jugements_contraires(tmp_path):
    a = _publication(tmp_path, "client_a", [_cle("client_a", "ville", "commune", 10, 30, 0.8, "ville de NOM", accords=3)], COLS_CLES)
    b = _publication(tmp_path, "client_b", [_cle("client_b", "ville", "commune", 6, 9, 0.9, "ville de NOM", desaccords=2)], COLS_CLES)
    SV.fusionner([a, b], tmp_path / "fusion", regles={})
    s = SV.lire_publication(tmp_path / "fusion")[0][0]
    assert s["statut"] == "a_juger" and s["raison"] == "jugements contraires" and s["comptes"]["accords"] == 3


def test_fusion_decision_tranche(tmp_path):
    a = _publication(tmp_path, "client_a", [_cle("client_a", "zone", "commune", 10, 30, 0.8, "zone de NOM")], COLS_CLES)
    b = _publication(tmp_path, "client_b", [_cle("client_b", "zone", "toponymie", 6, 9, 0.9, "zone de NOM")], COLS_CLES)
    d = [{"ensemble": "c.cles_de_lecture", "cle": {"tete": "zone", "connecteur": "de"}, "valeur": {"classe": "toponymie"}, "par": "alice"}]
    SV.fusionner([a, b], tmp_path / "fusion", regles={}, decisions=d)
    s = SV.lire_publication(tmp_path / "fusion")[0][0]
    assert s["statut"] == "tranche" and s["valeur"] == {"classe": "toponymie"} and "alice" in s["raison"]
    T = pd.read_parquet(tmp_path / "fusion" / "index" / "c.cles_de_lecture.parquet")
    assert T.classe.tolist() == ["toponymie"] and T.documents.tolist() == [6]


def test_fusion_regle_declaree_l_emporte(tmp_path):
    a = _publication(tmp_path, "client_a", [_cle("client_a", "crue", "commune", 10, 30, 0.8, "crue de NOM")], COLS_CLES)
    regles = {"cles_de_lecture": {"cles_declarees": [{"tetes": ["crue"], "connecteur": "de", "classe": "hydro"}]}}
    m = SV.fusionner([a], tmp_path / "fusion", regles=regles)
    assert m["ensembles"]["c.cles_de_lecture"]["bilan"] == {"regle_declaree": 1}


def test_fusion_des_distributions_et_dominants(tmp_path):
    ens, cle = "c.enchainements", {"nature": "enchainement", "enchainement": "L:commune I:exemple"}
    att = lambda dist, occ: {"longueur": 2, "occurrences": occ, "documents": 5, "part_role_lieu": 0.5, "roles_lieux": dist,
                             "role_passage_dominant": "", "part_role_passage": 0.0, "roles_passage": ""}
    a = _publication(tmp_path, "client_a", [_savoir("client_a", ens, cle, {"role_lieu_dominant": "exemple"},
                                                  att("exemple:6 | mention:4", 10), 5, 10)])
    b = _publication(tmp_path, "client_b", [_savoir("client_b", ens, cle, {"role_lieu_dominant": "exemple"},
                                                     att("exemple:3 | citation:2", 5), 5, 5)])
    SV.fusionner([a, b], tmp_path / "fusion", regles={})
    s = SV.lire_publication(tmp_path / "fusion")[0][0]
    assert s["attributs"]["roles_lieux"] == "exemple:9 | mention:4 | citation:2"
    assert s["valeur"] == {"role_lieu_dominant": "exemple"} and s["attributs"]["part_role_lieu"] == round(9 / 15, 4)


def test_distribution_etiquette_avec_deux_points():
    c = SV._distribution("toponymie:Zone d'habitation:3 | toponymie:Zone d'activite:1")
    assert c == {"toponymie:Zone d'habitation": 3, "toponymie:Zone d'activite": 1}


def test_fusion_d_une_fusion_garde_les_clients(tmp_path):
    a = _publication(tmp_path, "client_a", [_cle("client_a", "ville", "commune", 10, 30, 0.8, "ville de NOM")], COLS_CLES)
    b = _publication(tmp_path, "client_b", [_cle("client_b", "ville", "commune", 5, 10, 0.4, "ville d NOM")], COLS_CLES)
    SV.fusionner([a, b], tmp_path / "f1", regles={})
    c = _publication(tmp_path, "strate", [_cle("strate", "ville", "commune", 7, 7, 1.0, "ville de NOM")], COLS_CLES)
    m = SV.fusionner([tmp_path / "f1", c], tmp_path / "f2", regles={})
    s = SV.lire_publication(tmp_path / "f2")[0][0]
    assert m["clients"] == ["client_a", "client_b", "strate"] and s["comptes"]["documents"] == 22 and len(s["clients"]) == 3


# ------------------------------------------------------------------ corrections du client
def test_corrections_client_deviennent_des_jugements():
    gs = [_geofact(10, 5, 12, "toulon", "Toulon", "Toulon", morceaux=["c1"]),
          _geofact(10, 30, 36, "hyeres", "Hyères", "Hyères", morceaux=["c1", "c2"]),
          _geofact(11, 0, 6, "nice", "Nice", "Nice", morceaux=["c3"])]
    corr = [{"chunk_id": "c1", "correction_type": "commune", "corrected_value": "Toulon", "original_text": "le port de Toulon"},
            {"chunk_id": "c2", "correction_type": "commune", "corrected_value": "Carqueiranne", "original_text": "à Hyères"},
            {"chunk_id": "c3", "correction_type": "point", "corrected_value": "43.70,7.26", "original_text": ""},
            {"chunk_id": "c3", "correction_type": "description", "corrected_value": "voir l'annexe"},
            {"chunk_id": "c9", "correction_type": "commune", "corrected_value": "Brest", "original_text": "Brest"}]
    r = CP.jugements_de_corrections(corr, gs, doc_id="d1")
    v = [(j["lieu"]["mention"]["motif"], j["verdict"], j["correction"]) for j in r["jugements"]]
    assert v == [("toulon", "juste", None), ("hyeres", "faux", {"commune": "Carqueiranne"}), ("nice", "partiel", {"point": [7.26, 43.7]})]
    assert r["jugements"][0]["origine"]["client"] == "client" and r["jugements"][0]["origine"]["doc_id"] == "d1"
    assert [x["raison"][:11] for x in r["non_rattachees"]] == ["description", "aucun lieu "]



def test_corrections_d_un_espace_par_documents_restent_dans_leur_document(tmp_path, monkeypatch):
    # deux documents ont chacun un morceau « c0 » ou Merignac est lu : la correction du document b ne juge que b
    import geoocr
    from geoocr import api
    E = geoocr.Espace.creer(tmp_path / "docs")
    etat = {"documents": {}}
    for cle, id_ in (("a", "901"), ("b", "902")):
        g = _geofact(0, 10, 18, "merignac", "Mérignac", "Mérignac", morceaux=["c0"])
        g["document"] = {**g.get("document", {}), "id": id_}
        f = E.dossier / "documents" / id_ / "export" / "geofacts" / "geofacts.jsonl.gz"
        f.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(f, "wt", encoding="utf-8") as h: h.write(json.dumps(g, ensure_ascii=False) + "\n")
        etat["documents"][cle] = {"id": id_, "empreinte": cle, "version_resultats": 1, "lieux": 1}
    monkeypatch.setattr(api.Espace, "documents", lambda self: etat["documents"])
    juges = []
    monkeypatch.setattr(api.Espace, "juger", lambda self, lieu, verdict, auteur, correction=None, origine=None:
                        juges.append((lieu["document"]["id"], verdict)) or {"verdict": verdict})
    corr = [{"chunk_id": "c0", "correction_type": "commune", "corrected_value": "Mérignac", "original_text": "à Mérignac"}]
    r = E.juger_corrections(corr, doc_id="b")
    assert juges == [("902", "juste")] and len(r["jugements"]) == 1
    r = E.juger_corrections(corr, doc_id="z")
    assert r["jugements"] == [] and r["non_rattachees"][0]["raison"] == "document inconnu : z"


# ------------------------------------------------------------------ Espace.juger, contradictions
def test_espace_juger_sur_un_corpus(espace_lu):
    import geoocr
    ES.basculer(None)
    E = geoocr.Espace.ouvrir(espace_lu)
    g = next(g for g in E.lieux() if g["mention"]["motif"] == "hyeres")
    e = E.juger(g["id"], "faux", "alice", correction={"commune": "Carqueiranne"})
    assert e["contexte"]["cible"] == g["cible"]["uri"] and ES.ESPACE is None
    g2 = next(g for g in E.lieux() if g["mention"]["motif"] == "hyeres")
    assert g2["statut"] == "exclu" and [j["verdict"] for j in E.jugements()] == ["faux"]


def test_espace_juger_par_documents_ouvre_une_version(tmp_path):
    import geoocr
    from geoocr import incremental as INC
    D = tmp_path / "docs"; (D / "documents").mkdir(parents=True)
    (D / "espace.json").write_text(json.dumps({"nom": "docs", "mode": INC.MODE, "apprend": False}))
    doc = _espace(D / "documents", nom="901", apprend=False, ensembles=["c.lecture"])
    LECTURE.to_parquet(doc / "index" / "c.lecture.parquet", index=False); _manifeste(doc, "c.lecture")
    g = _geofact(10, 5, 12, "toulon", "Toulon", "Toulon"); g["document"]["id"] = "901"
    with gzip.open(doc / "export" / "geofacts" / "geofacts.jsonl.gz", "wt", encoding="utf-8") as f:
        f.write(json.dumps(g, ensure_ascii=False) + "\n")
    (D / "etat.json").write_text(json.dumps({"version": 1, "documents": {"a": {
        "id": "901", "empreinte_resultats": INC.empreinte_resultats(doc / "export" / "geofacts"), "version_resultats": 1}}}))
    E = geoocr.Espace.ouvrir(D)
    E.juger(g, "juste", "alice")
    assert E.changements(depuis=1) == {"version": 2, "depuis": 1, "modifies": ["a"], "retires": []}
    assert next(S.lire_fichier(doc / "export" / "geofacts" / "geofacts.jsonl.gz"))["statut"] == "verifie"
    assert INC.Documents(D).versions()[-1]["operation"] == "juger"
    E.juger(g, "juste", "alice")                                  # deja inscrit : rien ne change
    assert E.changements(depuis=2)["modifies"] == []


def test_indice_de_contradiction_sur_l_identite(tmp_path):
    from geoocr import exporter_geofacts as X
    f = tmp_path / "geofacts.jsonl.gz"
    gs = [_geofact(10, 5, 12, "loire", "Loire", "Loire"), _geofact(10, 30, 36, "nantes", "Nantes", "Nantes")]
    for g in gs: g["identite"] = {"ambigu": False, "candidats": []}
    with gzip.open(f, "wt", encoding="utf-8") as h:
        for g in gs: h.write(json.dumps(g) + "\n")
    n = X._indices_de_contradiction(f, {"g5": [{"predicat": "traverse", "expression": "traverse", "objet": "x", "phrase": "p",
                                               "mesure": "12000"}]})
    out = list(S.lire_fichier(f))
    assert n == 1 and out[0]["statut"] == "a_verifier" and out[0]["identite"]["contredite_par"][0]["predicat"] == "traverse"
    assert out[1]["statut"] == "presomption" and "contredite_par" not in out[1]["identite"]

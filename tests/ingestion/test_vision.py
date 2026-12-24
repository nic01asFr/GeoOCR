"""Tests de la vision (L3) : selection des pages, textes de figure, refus d'une reponse tronquee, passages de role figure,
provenance par bloc, plafond de statut et controle des codes lus par un service.

Sans reseau ni cle : le modele de vision est remplace par une doublure.
"""
import json

import pandas as pd

from geoocr import geofacts as GF
from geoocr import ingestion
from geoocr import lire_document as LD
from geoocr import sortie as S
from geoocr.ingestion import diagnostic as DG
from geoocr.ingestion import services as SV
from geoocr.ingestion import vision as VI

R = ingestion.regles()
V = R["vision"]
REGLES = json.loads((LD.PAQUET / "declarations" / "regles.json").read_text())
RG = REGLES["geofacts"]


class Vision:
    """Doublure d'un modele de vision : rend un Markdown fixe et sa fin."""

    def __init__(self, reponse, fin="stop"):
        self.nom, self.modele, self.consigne = "doublure", "vision-m", "consigne"
        self.reponse, self.fin, self.appels = reponse, fin, 0

    def __repr__(self):
        return f"{self.nom}/{self.modele}"

    def transcrire(self, image, mime):
        self.appels += 1
        return self.reponse, self.fin, {"completion_tokens": 10}


def _transcripteur(tmp_path, service):
    regles = {**R, "vision": {**V, "essais": 1, "attente_s": 0}}
    return SV.Transcripteur(regles, cache=tmp_path, services=[service], etape="vision")


def _page_ocr(texte, images):
    p = ingestion._page(1, texte, "ocr", 595, 842, None, DG.diagnostiquer(texte, 595, 842, 1.0, R["diagnostic"]))
    p["diagnostic"]["ocr"] = {"images": images}
    return p


# ------------------------------------------------------------------ selection
def test_selection_des_pages():
    S_ = V["selection"]
    assert "signalee" in VI.selection(_page_ocr("texte", 1), V)
    assert VI.selection(_page_ocr("texte", 0), V) is None              # un scan sans image signalee : pas de vision
    p = ingestion._page(1, "x", "couche_texte", 595, 842, None, {"etat": "texte", "couverture_images": S_["couverture_images_min"]})
    assert "images sur" in VI.selection(p, V)
    p["diagnostic"] = {"etat": "texte", "couverture_images": 0.1, "traits": S_["traits_min"]}
    assert "traits" in VI.selection(p, V)
    p["diagnostic"] = {"etat": "texte", "couverture_images": 0.1, "traits": 3}
    assert VI.selection(p, V) is None
    assert VI.selection(ingestion._page(1, "x", "texte"), V) is None   # texte fourni : rien a voir
    assert VI.images_signalees("![image](a.png)\n\ntexte ![carte](b.png)") == 2


def test_lignes_de_figure():
    md = ("Gare de Lavéra\n- RD 50\n\nGare de Lavéra\n" + "texte courant " * 20 + "\nMartigues\n0 500 m\n"
          "(L'image ne contient ni carte, ni plan, ni schéma, ni figure.)\nAucamps")
    garde, ecart = VI.lignes(md, "Le territoire de Martigues.", V)
    assert garde == ["Gare de Lavéra", "RD 50", "0 500 m", "Aucamps"]
    assert ecart == {"longues": 1, "repetees": 1, "dans_la_page": 1, "commentaires": 1}


# ------------------------------------------------------------------ lecture des figures
def test_lire_figures(tmp_path):
    p = _page_ocr("Le territoire de Martigues.", 1)
    s = Vision("Prolongement A55\nGare de Port-de-Bouc\nMartigues")
    bilan = VI.lire_figures([p], "doc", lambda n: (b"img", "image/jpeg"), True, R, _transcripteur(tmp_path, s))
    assert p["figures"] == {"lignes": ["Prolongement A55", "Gare de Port-de-Bouc"], "service": "doublure", "modele": "vision-m"}
    assert p["diagnostic"]["vision"]["fait"] and p["diagnostic"]["vision"]["lignes"] == 2
    assert bilan["vision"] == 1 and bilan["lignes"] == 2 and s.appels == 1
    assert p["texte"] == "Le territoire de Martigues."                 # le texte de la page n'est pas touche


def test_reponse_tronquee_refusee(tmp_path):
    p = _page_ocr("texte", 1)
    s = Vision("Plan National pour la Culture\nPlan National pour le Sport", fin="length")
    bilan = VI.lire_figures([p], "doc", lambda n: (b"img", "image/jpeg"), True, R, _transcripteur(tmp_path, s))
    assert "figures" not in p and not p["diagnostic"]["vision"]["fait"]
    assert "refusee" in p["diagnostic"]["vision"]["raison"] and bilan["refusees"] == 1 and bilan["vision"] == 0


def test_vision_sans_envoi(tmp_path):
    p = _page_ocr("texte", 1)
    s = Vision("Gare")
    bilan = VI.lire_figures([p], "doc", lambda n: (b"img", "image/jpeg"), False, R, _transcripteur(tmp_path, s))
    assert s.appels == 0 and bilan["non_permis"] == 1 and "non permis" in p["diagnostic"]["vision"]["raison"]


def test_cache_distinct_de_l_ocr(tmp_path):
    T = _transcripteur(tmp_path, Vision("Gare"))
    T.transcrire(T.cle("doc", 1), lambda: (b"img", "image/jpeg"))
    autre = Vision("Gare"); autre.consigne = "autre consigne"
    T2 = _transcripteur(tmp_path, autre)
    assert T2.en_cache(T2.cle("doc", 1)) is None                       # meme page, autre consigne : autre entree


# ------------------------------------------------------------------ passages de figure
def test_passages_de_figure():
    lignes = [f"Lieu {i:03d}" for i in range(200)]
    ps = LD.passages_de_figure(lignes, " ; ")
    assert all(len(p) <= LD.PASSAGE_MAX for p in ps)
    assert " ; ".join(ps).split(" ; ") == lignes                       # aucun texte coupe ni perdu


def test_document_avec_figures(tmp_path):
    X = ingestion.depuis_textes(["Martigues borde l'etang de Berre.", "Le port."], "essai")
    X["pages"][0]["figures"] = {"lignes": ["Gare de Lavéra", "RD 50"], "service": "service_llm", "modele": "gemma-4-31b-it"}
    lignes = LD.lignes_du_corpus("1", [p["texte"] for p in X["pages"]], X["pages"])
    assert [(l[2], l[5], l[6]) for l in lignes] == [(1, None, "texte"), (1, "figure", "vision"), (2, None, "texte")]
    assert lignes[1][4] == "Gare de Lavéra" + V["separateur"] + "RD 50"
    doc = LD.document_de_extraction(X, "1")
    assert S.erreurs(doc, "document/0.1") == []
    b = doc["pages"][0]["blocs"][1]
    assert b["type"] == "figure" and b["passage"] == 1 and b["methode"] == "vision" and b["modele"] == "gemma-4-31b-it"
    (tmp_path / "document.json").write_text(json.dumps(doc))
    situes = S.passages_situes(tmp_path / "document.json")
    assert situes[0][0]["methode"] == "texte" and situes[1][0] == {"methode": "vision", "service": "service_llm", "modele": "gemma-4-31b-it"}


# ------------------------------------------------------------------ statut et controle des codes
def _geofacts(lignes):
    cols = ["passage", "referentiel", "code", "nature_englobant", "forme", "lon", "statut", "role_passage"]
    return pd.DataFrame(lignes, columns=cols)


def test_plafond_figure():
    G = _geofacts([(1, "ign:bdtopo", "x", "", "Gare de Lavéra", 5.0, "presomption_haute", "figure"),
                   (2, "ign:bdtopo", "x", "", "Gare de Lavéra", 5.0, "presomption_haute", "corps"),
                   (3, "ign:bdtopo", "x", "", "Lavéra", 5.0, "a_verifier", "figure")])
    assert GF.plafonner(G, RG) == 1
    assert list(G.statut) == ["presomption", "presomption_haute", "a_verifier"]   # un plafond ne releve jamais un statut


def test_controle_des_codes():
    G = _geofacts([(1, "route:bdtopo", "D50|13", "route:route", "RD 50", 5.0, "presomption_haute", "figure"),
                   (1, "route:bdtopo", "D5|13", "route:route", "RD 50", 5.0, "presomption_haute", "figure"),
                   (2, "route:bdtopo", "N568|13", "route:route", "Route nationale 568", 5.0, "presomption_haute", "corps"),
                   (3, "route:bdtopo", "D5|13|12+300", "route:pr", "PR 12+300", 5.0, "presomption_haute", "corps"),
                   (3, "masse_eau:sandre", "FRDG514", "", "FRDG514", 5.0, "presomption_haute", "corps"),
                   (3, "insee:commune", "13056", "", "Martigues", None, "presomption_haute", "corps"),
                   (4, "route:bdtopo", "D50|13", "route:route", "RD 50", 5.0, "presomption_haute", "corps")])
    methodes = {1: "vision", 2: "ocr", 3: "ocr", 4: "couche_texte"}
    assert GF.controler_codes(G, RG, methodes) == 1
    assert list(G.controle_code) == ["ok", "echec:code_different", "ok", "ok", "ok", "", ""]
    assert list(G.statut)[:2] == ["presomption_haute", "a_verifier"]
    assert G.statut.iloc[6] == "presomption_haute"                    # couche texte : ecrit, pas lu, pas controle

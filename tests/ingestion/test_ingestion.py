"""Tests de l'ingestion (L2) : Markdown de l'OCR, diagnostic, alignement des mots, mots des passages, repli et cache.

Sans reseau ni cle : les services sont remplaces par des doublures. GEOOCR_TEST_PDF=<fichier.pdf> ajoute l'extraction d'un
vrai PDF sans envoi (couche texte et positions).
"""
import os

import pytest

from geoocr import ingestion
from geoocr import lire_document as LD
from geoocr import sortie as S
from geoocr.ingestion import couche_texte as CT
from geoocr.ingestion import diagnostic as DG
from geoocr.ingestion import services as SV

R = ingestion.regles()


# ------------------------------------------------------------------ Markdown
def test_markdown_titres_tableaux_images():
    md = ("# Titre de la page\n\nPremier **paragraphe** avec un [lien](http://x).\n\n![image](img.png)\n\n"
          "| Commune | Population |\n|---|---|\n| Martigues | 48 000 |\n\nSommaire........................12")
    t = SV.texte_de_markdown(md)
    assert "Titre de la page" in t and "#" not in t
    assert "Premier paragraphe avec un lien." in t
    assert "image" not in t and "img.png" not in t
    assert "Martigues ; 48 000" in t and "---" not in t
    assert "Sommaire 12" in t
    paragraphes = [p for p in t.split("\n\n") if p.strip()]
    assert paragraphes[0] == "Titre de la page"


def test_markdown_tableau_html():
    md = ('Intro\n<table>\n <thead><tr><th>Intitulé</th><th colspan="3">Échelle</th></tr></thead>\n'
          '<tbody><tr><td>Plan &amp; stratégie</td><td><b>Locale</b></td><td></td></tr></tbody></table>\nFin')
    assert SV.texte_de_markdown(md) == "Intro\n\nIntitulé ; Échelle\n\nPlan & stratégie ; Locale\n\nFin"


def test_markdown_vide():
    assert SV.texte_de_markdown("![image](a.png)") == ""
    assert SV.texte_de_markdown(None) == ""


# ------------------------------------------------------------------ diagnostic
D = R["diagnostic"]


def test_diagnostic_etats():
    assert DG.diagnostiquer("", 595, 842, 0.0, D)["etat"] == "sans_texte"
    court = DG.diagnostiquer("Page 3", 595, 842, 0.0, D)
    assert court["etat"] == "sans_texte" and "trop courte" in court["raison"]
    bon = DG.diagnostiquer("Le territoire de Martigues borde l'etang de Berre. " * 10, 595, 842, 0.1, D)
    assert bon["etat"] == "texte" and bon["raison"] is None and not bon["figuree"]
    bruit = DG.diagnostiquer(" ".join(["(cid:12)", "#", "x", "]["] * 30), 595, 842, 0.0, D)
    assert bruit["etat"] == "sans_texte" and "qualite" in bruit["raison"]
    assert DG.diagnostiquer("", 595, 842, 0.8, D)["figuree"]


def test_diagnostic_surface():
    # une petite page (un quart d'A4) demande moins de caracteres qu'une page A4
    texte = "Commune de Martigues, quartier de l'Ile, 13500 " * 1
    assert DG.diagnostiquer(texte, 297, 421, 0.0, D)["etat"] == "texte"
    assert DG.diagnostiquer(texte, 595, 842, 0.0, D)["etat"] == "sans_texte"


# ------------------------------------------------------------------ alignement
def test_aligner_mots_et_ecarts():
    texte = "Le port de Martigues accueille des navires"
    mp = [("Le", [0, 0, 1, 1]), ("port", [1, 0, 2, 1]), ("de", [2, 0, 3, 1]), ("Marti", [3, 0, 4, 1]),
          ("gues", [4, 0, 5, 1]), ("accueille", [5, 0, 6, 1]), ("navires", [7, 0, 8, 1])]
    mots, cadres = CT.aligner(texte, mp)
    assert mots == texte.split()
    assert cadres[0] == [0, 0, 1, 1]
    assert cadres[3] == [3, 0, 5, 1]                    # mot coupe par pdfminer : union des deux morceaux
    assert cadres[5] is None                            # « des » absent de pdfminer : pas de cadre invente
    assert cadres[6] == [7, 0, 8, 1]


def test_aligner_sans_positions():
    mots, cadres = CT.aligner("deux mots", [])
    assert cadres == [None, None]


# ------------------------------------------------------------------ mots des passages
def test_mots_des_passages_positions():
    texte = "Premier  paragraphe\nsur deux lignes.\n\nSecond paragraphe a Martigues."
    jetons = texte.split()
    mots = [(j, [i, 0, i + 1, 1]) for i, j in enumerate(jetons)]
    passages = LD.passages(texte)
    blocs = LD.mots_des_passages(texte, mots, passages)
    assert len(blocs) == len(passages) == 2
    for p, ms in zip(passages, blocs):
        assert " ".join(m["texte"] for m in ms) == p
        for m in ms:
            assert p[m["debut"]:m["fin"]] == m["texte"]
    assert blocs[1][-1]["cadre"] == [len(jetons) - 1, 0, len(jetons), 1]


def test_mots_des_passages_coupe_longue():
    phrase = "Une phrase sans point qui se repete " * 60
    passages = LD.passages(phrase)
    assert len(passages) > 1
    mots = [(j, [0, 0, 1, 1]) for j in phrase.split()]
    blocs = LD.mots_des_passages(phrase, mots, passages)
    for p, ms in zip(passages, blocs):
        assert ms and all(p[m["debut"]:m["fin"]] == m["texte"] for m in ms)


def test_cadre_mention():
    mots = [{"texte": "port", "cadre": [1, 1, 2, 2], "debut": 3, "fin": 7},
            {"texte": "de", "cadre": None, "debut": 8, "fin": 10},
            {"texte": "Martigues", "cadre": [3, 1, 6, 2], "debut": 11, "fin": 20}]
    assert S.cadre_mention(mots, 11, 20) == [3, 1, 6, 2]
    assert S.cadre_mention(mots, 3, 20) == [1, 1, 6, 2]
    assert S.cadre_mention(mots, 8, 10) is None


# ------------------------------------------------------------------ repli et cache
class Doublure:
    def __init__(self, nom, comportement):
        self.nom, self.modele, self.consigne, self.comportement, self.appels = nom, nom + "-m", None, comportement, 0

    def __repr__(self):
        return f"{self.nom}/{self.modele}"

    def transcrire(self, image, mime):
        self.appels += 1
        c = self.comportement
        if c == "definitive": raise SV.ErreurDefinitive("HTTP 401")
        if c == "passagere": raise SV.ErreurPassagere("HTTP 503")
        return "# Page lue\n\nTexte de " + self.nom, "stop", {"completion_tokens": 5}


def _transcripteur(tmp_path, services):
    regles = {**R, "ocr": {**R["ocr"], "essais": 2, "attente_s": 0}}
    return SV.Transcripteur(regles, cache=tmp_path, services=services)


def test_repli_et_ecartement(tmp_path):
    a, b, c = Doublure("a", "definitive"), Doublure("b", "passagere"), Doublure("c", "ok")
    T = _transcripteur(tmp_path, [a, b, c])
    r1 = T.transcrire(T.cle("doc", 1), lambda: (b"img", "image/jpeg"))
    assert r1["service"] == "c" and not r1["depuis_cache"]
    assert "a/a-m" in T.ecartes and "b/b-m" not in T.ecartes
    assert b.appels == 2                                 # erreur passagere : reessayee, puis repli
    assert len(r1["replis"]) == 2 and "HTTP 401" in r1["replis"][0]
    r2 = T.transcrire(T.cle("doc", 2), lambda: (b"img", "image/jpeg"))
    assert r2["service"] == "c" and a.appels == 1        # service ecarte : plus appele pour le document


def test_cache(tmp_path):
    c = Doublure("c", "ok")
    T = _transcripteur(tmp_path, [c])
    T.transcrire(T.cle("doc", 1), lambda: (b"img", "image/jpeg"))
    rendu = []
    r = T.transcrire(T.cle("doc", 1), lambda: rendu.append(1) or (b"img", "image/jpeg"))
    assert r["depuis_cache"] and c.appels == 1 and not rendu   # ni appel ni rendu : la page n'est jamais payee deux fois
    T2 = _transcripteur(tmp_path, [Doublure("autre", "ok"), c])
    assert T2.en_cache(T2.cle("doc", 1))["service"] == "c"      # le texte garde par un autre service reste servi


def test_aucun_service(tmp_path):
    T = _transcripteur(tmp_path, [Doublure("a", "definitive")])
    r = T.transcrire(T.cle("doc", 1), lambda: (b"img", "image/jpeg"))
    assert "erreur" in r and "HTTP 401" in r["erreur"]


def test_pages_sans_service_restent_a_extraire(tmp_path):
    pages = [ingestion._page(1, "", "couche_texte", 595, 842, None, DG.diagnostiquer("", 595, 842, 0, D)),
             ingestion._page(2, "Texte suffisant pour une page entiere. " * 10, "couche_texte", 595, 842, None,
                             DG.diagnostiquer("Texte suffisant pour une page entiere. " * 10, 595, 842, 0, D))]
    T = _transcripteur(tmp_path, [Doublure("a", "definitive")])
    bilan = ingestion._ocr(pages, "doc", lambda n: (b"img", "image/jpeg"), True, R, T, None)
    assert pages[0]["a_extraire"] and "OCR indisponible" in pages[0]["raison"] and not pages[1]["a_extraire"]
    assert bilan["a_extraire"] == 1
    pages[0]["a_extraire"] = False
    bilan = ingestion._ocr(pages, "doc", lambda n: (b"img", "image/jpeg"), False, R, T, None)
    assert pages[0]["a_extraire"] and "non permis" in pages[0]["raison"] and bilan["non_permis"] == 1


def test_page_ocr(tmp_path):
    pages = [ingestion._page(1, "", "couche_texte", 595, 842, None, DG.diagnostiquer("", 595, 842, 0, D))]
    T = _transcripteur(tmp_path, [Doublure("c", "ok")])
    ingestion._ocr(pages, "doc", lambda n: (b"img", "image/jpeg"), True, R, T, None)
    p = pages[0]
    assert p["methode"] == "ocr" and p["service"] == "c" and p["modele"] == "c-m" and p["texte"].startswith("Page lue")


# ------------------------------------------------------------------ document normalise
def test_document_de_extraction_conforme():
    X = ingestion.depuis_textes(["Martigues borde l'etang de Berre.\n\nLe port de Lavera.", ""], "essai")
    X["pages"][0]["mots"] = [(j, [i, 0, i + 1, 1]) for i, j in enumerate(X["pages"][0]["texte"].split())]
    doc = LD.document_de_extraction(X, "1")
    assert S.erreurs(doc, "document/0.1") == []
    p1, p2 = doc["pages"]
    assert p1["methode"] == "texte" and p1["blocs"][0]["mots"][0]["cadre"] == [0, 0, 1, 1]
    assert p2["methode"] == "a_extraire" and p2["a_extraire"]


@pytest.mark.skipif(not os.environ.get("GEOOCR_TEST_PDF"), reason="GEOOCR_TEST_PDF non donne")
def test_pdf_sans_envoi():
    f = os.environ["GEOOCR_TEST_PDF"]
    X = ingestion.extraire(f, envoi_permis=False)
    assert [p["texte"] for p in X["pages"]] == CT.textes(f)          # le texte reste celui de pypdf
    assert all(p["methode"] == "couche_texte" for p in X["pages"])
    situes = [p["diagnostic"].get("mots_situes") for p in X["pages"] if p["mots"]]
    assert situes and sum(situes) / len(situes) > 0.8
    doc = LD.document_de_extraction(X, "1")
    assert S.erreurs(doc, "document/0.1") == []


def test_aligner_un_tableau_lu_par_colonnes():
    """pypdf lit les lignes, pdfminer les colonnes : chaque code et chaque nom retrouvent leur cadre."""
    from geoocr.ingestion.couche_texte import aligner
    lignes = [("13007", "AURIOL", "2010"), ("34157", "MEZE", "2011"), ("11206", "LIMOUX", "2010"), ("29058", "FOUESNANT", "2012")]
    cadre = lambda i, j: [100 * j, 20 * i, 100 * j + 50, 20 * i + 10]
    mots, cadres = aligner("\n".join(" ".join(l) for l in lignes), [(lignes[i][j], cadre(i, j)) for j in range(3) for i in range(4)])
    assert mots == [m for l in lignes for m in l]
    assert [cadres[3 * i + j] for i in range(4) for j in (0, 1)] == [cadre(i, j) for i in range(4) for j in (0, 1)]

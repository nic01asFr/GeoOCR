"""Ingestion documentaire : d'un fichier (PDF avec ou sans couche texte, image, texte) aux pages que le moteur lit.

Aiguillage par page :
1. la couche texte fait foi quand elle existe : texte de pypdf, position des mots par pdfminer.six (couche_texte.py) ;
2. diagnostic : page sans texte (vide, trop courte pour sa surface, de mauvaise qualite) ou figuree (diagnostic.py) ;
3. une page sans texte part a l'OCR par service, si l'envoi est permis (services.py : repli, cache) ; son texte remplace
   alors la couche texte ;
4. sans service, ou sans envoi permis, la page garde sa couche texte (meme vide) et reste a extraire : le document est
   lu sur ce qu'il a, et sera complete au passage suivant (le cache garde ce qui a deja ete extrait).
5. vision : une page qui porte une carte, un plan ou une figure (image signalee par l'OCR, images ou traits sur la page) part
   a un modele de vision, qui en transcrit les textes, un par ligne (vision.py) ; ils forment des passages de role figure,
   que le moteur lit comme le reste, et un lieu qui en sort ne depasse pas le statut presomption.

    from geoocr import ingestion
    x = ingestion.extraire("rapport.pdf", envoi_permis=True)
    x["pages"][0] -> {numero, largeur, hauteur, texte, methode, service, modele, confiance, mots, diagnostic, a_extraire, raison,
                      figures (si la vision y a lu des textes : {lignes, service, modele})}

Les regles (seuils du diagnostic, rendu des pages, services) sont celles de regles.json, cle « ingestion ».
"""
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..chemins import PAQUET
from . import couche_texte as CT
from . import diagnostic as DG
from . import services as SV
from . import vision as VI

SUFFIXES_IMAGE = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp")
SUFFIXES = (".pdf", ".txt", ".md", ".json") + SUFFIXES_IMAGE


def regles():
    return json.loads((PAQUET / "declarations" / "regles.json").read_text())["ingestion"]


def _page(numero, texte, methode, largeur=None, hauteur=None, mots=None, diagnostic=None):
    return {"numero": numero, "largeur": largeur, "hauteur": hauteur, "texte": texte, "methode": methode, "service": None,
            "modele": None, "confiance": None, "mots": mots, "diagnostic": diagnostic, "a_extraire": False, "raison": None}


def _ocr(pages, empreinte, image_de, envoi_permis, R, transcripteur, journal):
    """OCR des pages sans texte ; image_de(numero) -> (octets, mime), appelee dans ce fil (pypdfium2 n'est pas sur entre fils)."""
    besoin = [p for p in pages if p["diagnostic"]["etat"] == "sans_texte"]
    if not besoin:
        return {"pages": 0}
    if not envoi_permis:
        for p in besoin:
            p["a_extraire"], p["raison"] = True, "envoi a un service non permis pour ce document"
        return {"pages": len(besoin), "non_permis": len(besoin)}
    T = transcripteur or SV.Transcripteur(R)
    taches, t0 = [], time.time()
    with ThreadPoolExecutor(max_workers=R["ocr"]["paralleles"]) as ex:
        for p in besoin:
            cle = T.cle(empreinte, p["numero"])
            deja = T.en_cache(cle)
            if deja is not None:
                taches.append((p, deja))
                continue
            image = image_de(p["numero"])
            taches.append((p, ex.submit(T.transcrire, cle, lambda image=image: image)))
        resultats = [(p, r if isinstance(r, dict) else r.result()) for p, r in taches]
    for p, r in resultats:
        if "erreur" in r:
            p["a_extraire"], p["raison"] = True, f"OCR indisponible : {r['erreur']}"
            continue
        p["texte"] = SV.texte_de_markdown(r["texte_markdown"])
        p.update(methode="ocr", service=r["service"], modele=r["modele"], mots=None)
        p["diagnostic"]["ocr"] = {"fin": r.get("fin"), "duree_s": r.get("duree_s"), "depuis_cache": r["depuis_cache"],
                                  "replis": r.get("replis") or [], "images": VI.images_signalees(r["texte_markdown"])}
    bilan = {"pages": len(besoin), "ocr": sum(1 for p, r in resultats if "erreur" not in r),
             "depuis_cache": sum(1 for p, r in resultats if r.get("depuis_cache")), "appels": T.appels,
             "a_extraire": sum(1 for p, _ in resultats if p["a_extraire"]), "ecartes": dict(T.ecartes),
             "replis": sum(1 for p, r in resultats if r.get("replis")),
             "duree_s": round(time.time() - t0, 1)}
    if journal: journal(f"ocr : {json.dumps(bilan, ensure_ascii=False)}")
    return bilan


def _pdf(f, empreinte, envoi_permis, R, transcripteur, journal, vision=True):
    textes, dims = CT.textes(f), CT.dimensions(f)
    mise = CT.mise_en_page(f)
    if mise is not None and len(mise) != len(textes):
        mise = None
    pages = []
    for n, texte in enumerate(textes, start=1):
        m = mise[n - 1] if mise else None
        largeur, hauteur = (m["largeur"], m["hauteur"]) if m else dims[n - 1]
        mots = None
        if m and texte.strip():
            jetons, cadres = CT.aligner(texte, m["mots"])
            mots = list(zip(jetons, cadres))
        d = DG.diagnostiquer(texte, largeur, hauteur, m["couverture_images"] if m else None, R["diagnostic"])
        if m: d["traits"] = m["traits"]
        if mots: d["mots_situes"] = round(sum(1 for _, c in mots if c) / len(mots), 3)
        pages.append(_page(n, texte, "couche_texte", largeur, hauteur, mots, d))

    def image_de(numero):
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(f))
        try:
            return SV.rendre(doc[numero - 1], R["rendu"])
        finally:
            doc.close()

    bilan = _ocr(pages, empreinte, image_de, envoi_permis, R, transcripteur, journal)
    bilan_v = VI.lire_figures(pages, empreinte, image_de, envoi_permis, R, journal=journal) if vision else {"pages": 0}
    return pages, CT.sections(f), bilan, bilan_v


def _image(f, empreinte, envoi_permis, R, transcripteur, journal, vision=True):
    from PIL import Image
    im = Image.open(f)
    largeur, hauteur = im.size
    p = _page(1, "", "couche_texte", float(largeur), float(hauteur), None,
              {"etat": "sans_texte", "raison": "image", "caracteres": 0, "part_mots": 0.0, "couverture_images": 1.0,
               "figuree": True})
    image_de = lambda _n: SV.encoder(im, R["rendu"])
    bilan = _ocr([p], empreinte, image_de, envoi_permis, R, transcripteur, journal)
    bilan_v = VI.lire_figures([p], empreinte, image_de, envoi_permis, R, journal=journal) if vision else {"pages": 0}
    return [p], [], bilan, bilan_v


def methode_dominante(pages):
    """Methode d'extraction la plus frequente parmi les pages qui ont du texte (celle de l'espace du document)."""
    vues = {}
    for p in pages:
        if p["texte"].strip(): vues[p["methode"]] = vues.get(p["methode"], 0) + 1
    return max(vues, key=vues.get) if vues else (pages[0]["methode"] if pages else "texte")


def depuis_textes(pages, titre=None):
    """Extraction d'un texte deja fourni (liste de pages) : meme forme que extraire(), methode texte, sans fichier."""
    pages = list(pages)
    titre = titre or "document"
    empreinte = hashlib.sha256(json.dumps([titre, pages], ensure_ascii=False).encode()).hexdigest()
    ps = [_page(n, t, "texte") for n, t in enumerate(pages, start=1)]
    for p in ps:
        if not p["texte"].strip(): p["a_extraire"], p["raison"] = True, "page vide"
    return {"titre": titre, "empreinte": empreinte, "extraction": "texte", "sections": [], "pages": ps,
            "pages_a_extraire": [p["numero"] for p in ps if p["a_extraire"]], "ocr": {"pages": 0}, "vision": {"pages": 0}}


def extraire(source, titre=None, envoi_permis=True, regles_=None, transcripteur=None, journal=None, vision=True):
    """Extraction d'un fichier : {titre, empreinte, extraction, sections, pages, pages_a_extraire, ocr, vision}.

    source : chemin d'un .pdf, d'une image, d'un .txt / .md (pages separees par un saut de page) ou d'un .json
    ({titre, pages | texte}) ; envoi_permis : une page peut-elle partir a un service d'OCR (sinon couche texte seule) ;
    transcripteur : services.Transcripteur a utiliser (essais) ; journal : fonction qui recoit les lignes de bilan ;
    vision : lire les textes des cartes et figures des pages selectionnees (regle ingestion.vision ; page["figures"])."""
    R = regles_ or regles()
    f = Path(source)
    empreinte = hashlib.sha256(f.read_bytes()).hexdigest()
    suffixe = f.suffix.lower()
    bilan, bilan_v, sections = {"pages": 0}, {"pages": 0}, []
    if suffixe == ".pdf":
        pages, sections, bilan, bilan_v = _pdf(f, empreinte, envoi_permis, R, transcripteur, journal, vision)
    elif suffixe in SUFFIXES_IMAGE:
        pages, sections, bilan, bilan_v = _image(f, empreinte, envoi_permis, R, transcripteur, journal, vision)
    elif suffixe == ".json":
        d = json.loads(f.read_text())
        titre = titre or d.get("titre")
        pages = [_page(n, t, "texte") for n, t in enumerate(d.get("pages") or [d["texte"]], start=1)]
    else:
        pages = [_page(n, t, "texte") for n, t in enumerate(f.read_text().split("\f"), start=1)]
    for p in pages:
        if p["methode"] == "texte" and not p["texte"].strip():
            p["a_extraire"], p["raison"] = True, "page vide"
    return {"titre": titre or f.stem, "empreinte": empreinte, "extraction": methode_dominante(pages), "sections": sections,
            "pages": pages, "pages_a_extraire": [p["numero"] for p in pages if p["a_extraire"]], "ocr": bilan, "vision": bilan_v}

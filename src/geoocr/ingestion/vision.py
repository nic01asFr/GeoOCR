"""Vision : textes des cartes, plans et figures d'une page, transcrits par un modele de vision (regle ingestion.vision).

Le modele de vision ne decide jamais d'un lieu : il rend des textes, un par ligne, que le moteur lit comme le reste. Ces textes
forment des passages de role figure ; un lieu qui en sort ne depasse pas le statut presomption (regle geofacts.plafonds) et
n'existe que s'il se resout dans un referentiel.

Selection d'une page (regle ingestion.vision.selection) :
- page passee a l'OCR : le modele d'OCR y a signale une image qu'il n'a pas transcrite (« ![image] ») ; la couverture d'images
  d'un scan vaut toujours 1 et ne dit rien ;
- page a couche texte : ses images couvrent une part de la page, ou ses traits vectoriels dessinent un plan.
"""
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

from . import services as SV

IMAGE_MARKDOWN = re.compile(r"!\[[^\]]*\]")


def images_signalees(markdown):
    """Nombre d'images que le modele d'OCR a signalees sans les transcrire."""
    return len(IMAGE_MARKDOWN.findall(markdown or ""))


def selection(page, regles):
    """Raison de passer la page a la vision, ou None."""
    S = regles["selection"]
    d = page.get("diagnostic") or {}
    if page.get("methode") == "ocr":
        n = (d.get("ocr") or {}).get("images", 0)
        return f"{n} image(s) signalee(s) par l'OCR" if n >= S["images_signalees_par_ocr"] else None
    if page.get("methode") != "couche_texte":
        return None
    if (d.get("couverture_images") or 0) >= S["couverture_images_min"]:
        return f"images sur {d['couverture_images']:.0%} de la page"
    if (d.get("traits") or 0) >= S["traits_min"]:
        return f"{d['traits']} traits vectoriels"
    return None


def _norme(s):
    """Forme de comparaison : NFKC, casse ignoree, ponctuation et espaces reduits a une espace."""
    return " ".join(re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", s).casefold()).split())


def lignes(markdown, texte_page, regles):
    """Textes de figure d'une reponse : une ligne par texte, sans les lignes vides, les commentaires du modele, les lignes
    trop longues (texte courant recopie), repetees, ou deja dans le texte de la page (le moteur les lit deja).
    -> (lignes gardees, compte des ecartees)."""
    vu, garde = set(), []
    ecart = {"longues": 0, "repetees": 0, "dans_la_page": 0, "commentaires": 0}
    commentaires = [re.compile(m) for m in (regles.get("commentaires") or {}).get("motifs", [])]
    page = f" {_norme(texte_page or '')} "
    for brute in SV.texte_de_markdown(markdown or "").split("\n"):
        ligne = " ".join(brute.split()).strip(" ;,.-")
        if not ligne:
            continue
        if any(c.search(ligne) for c in commentaires):
            ecart["commentaires"] += 1; continue
        if len(ligne) > regles["longueur_max_ligne"]:
            ecart["longues"] += 1; continue
        n = _norme(ligne)
        if n in vu:
            ecart["repetees"] += 1; continue
        vu.add(n)
        if f" {n} " in page:
            ecart["dans_la_page"] += 1; continue
        garde.append(ligne)
    return garde, ecart


def lire_figures(pages, empreinte, image_de, envoi_permis, R, transcripteur=None, journal=None):
    """Vision sur les pages selectionnees ; ecrit page["figures"] = {lignes, service, modele} et page["diagnostic"]["vision"].
    image_de(numero) -> (octets, mime), appelee dans ce fil. -> bilan."""
    V = R["vision"]
    choisies = [(p, r) for p in pages for r in [selection(p, V)] if r and not p.get("a_extraire")]
    if not choisies:
        return {"pages": 0}
    if not envoi_permis:
        for p, r in choisies:
            p["diagnostic"]["vision"] = {"selection": r, "fait": False, "raison": "envoi a un service non permis pour ce document"}
        return {"pages": len(choisies), "non_permis": len(choisies)}
    T = transcripteur or SV.Transcripteur(R, etape="vision")
    taches, t0 = [], time.time()
    with ThreadPoolExecutor(max_workers=V["paralleles"]) as ex:
        for p, r in choisies:
            cle = T.cle(empreinte, p["numero"])
            deja = T.en_cache(cle)
            if deja is not None:
                taches.append((p, r, deja)); continue
            image = image_de(p["numero"])
            taches.append((p, r, ex.submit(T.transcrire, cle, lambda image=image: image)))
        resultats = [(p, r, x if isinstance(x, dict) else x.result()) for p, r, x in taches]
    n_lignes, refusees = 0, 0
    for p, r, x in resultats:
        if "erreur" in x:
            p["diagnostic"]["vision"] = {"selection": r, "fait": False, "raison": f"vision indisponible : {x['erreur']}"}
            continue
        if x.get("fin") in V["fins_refusees"]["fins"]:
            # reponse coupee par la limite de jetons : generation en boucle probable, rien n'en est garde
            p["diagnostic"]["vision"] = {"selection": r, "fait": False, "fin": x.get("fin"), "depuis_cache": x["depuis_cache"],
                                         "raison": f"reponse refusee (fin {x.get('fin')}) : generation en boucle probable"}
            refusees += 1
            continue
        garde, ecart = lignes(x["texte_markdown"], p.get("texte"), V)
        n_lignes += len(garde)
        if garde:
            p["figures"] = {"lignes": garde, "service": x["service"], "modele": x["modele"]}
        p["diagnostic"]["vision"] = {"selection": r, "fait": True, "lignes": len(garde), "ecartees": ecart, "fin": x.get("fin"),
                                     "duree_s": x.get("duree_s"), "depuis_cache": x["depuis_cache"],
                                     "replis": x.get("replis") or []}
    bilan = {"pages": len(choisies), "vision": sum(1 for p, _r, _x in resultats if p["diagnostic"]["vision"].get("fait")), "lignes": n_lignes,
             "depuis_cache": sum(1 for _p, _r, x in resultats if x.get("depuis_cache")), "appels": T.appels,
             "echecs": sum(1 for _p, _r, x in resultats if "erreur" in x), "ecartes": dict(T.ecartes),
             "refusees": refusees,
             "duree_s": round(time.time() - t0, 1)}
    if journal: journal(f"vision : {bilan}")
    return bilan

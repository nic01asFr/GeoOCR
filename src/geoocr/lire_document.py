"""Lire un document seul avec la chaine de lecture du corpus, et rendre ses geofacts et une scene Atlas.

Un document lu seul est un espace de lecture ephemere (espaces.py) dont le corpus ne contient que lui :
- corpus.duckdb : tables livrables (une ligne) et chunks (ses passages), au contrat du corpus d'un espace ; chunks porte
  en plus, pour chaque passage, son role quand l'ingestion le connait (figure : textes d'une carte lus par la vision) et la
  methode qui a extrait son texte (couche_texte, ocr, vision, texte), que la chaine de lecture honore ;
- espace.json : apprend = false, le document est lu avec les savoirs publies de geomind (mots et noms courants, patrons,
  cles de lecture, grammaire interrogee), jamais avec des savoirs appris sur lui seul ; gazetteer = texte, seules les
  entrees du gazetteer dont les mots sont ecrits dans le document sont lues (geomind_pilote.gazetteer) ;
- declarations/ensembles : la source du corpus et la chaine de lecture jusqu'aux sequences de motifs (geofacts compris) (ecrire_declarations.lecture_pour),
  compilee par le MEME code que celle d'un corpus entier ;
- export/geofacts : l'export de l'espace (exporter_geofacts.py), dont les fichiers au contrat geofact/0.2 ;
  document.json : le document normalise (document/0.1) ; scene.json : la scene Atlas (Scene Manifest 0.2.2).
Un fichier passe d'abord par l'ingestion (ingestion/) : couche texte et position des mots, OCR par service des pages sans
texte, vision des cartes et figures (leurs textes, un par ligne, forment des passages de role figure, apres ceux de la page). Une page que rien n'a extraite est marquee a extraire ; un document dont aucune page n'a de texte n'est pas compile :
sa lecture est vide.

    python3 lire_document.py <fichier .pdf | image | .txt | .json> [--titre T] [--id N] [--dossier D] [--sans-envoi]
    (json : {"titre", "pages": [texte, ...]} ; sortie : <dossier>/<id>/, par defaut GEOOCR_LECTURES ou <registre>/lectures)

API : entree(fichier) -> extraction ; preparer_extraction(extraction) ou preparer(pages, titre, ...) -> dossier ;
lire(dossier) -> resume ; scene_atlas(dossier) -> scene.
"""
import argparse, bisect, collections
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .chemins import REG, PAQUET, variable
from . import memoire as ME
LECTURES = Path(variable("LECTURES") or REG / "lectures")
CORPUS = "document.corpus"
CIBLE = "c.sequences"                       # geofacts, puis sequences de motifs (relations, parcours)
URI_DOCUMENT = "geoocr:document:{code}"
PASSAGE_MAX = 900          # caracteres par passage (les chunks du corpus font 570 en moyenne)


# ------------------------------------------------------------------ entree
def passages(page):
    """Decoupe une page en passages : paragraphes, puis phrases quand un paragraphe depasse PASSAGE_MAX."""
    out = []
    for para in re.split(r"\n\s*\n", page):
        para = " ".join(para.split())
        while len(para) > PASSAGE_MAX:
            coupe = max(para.rfind(". ", 0, PASSAGE_MAX), para.rfind("; ", 0, PASSAGE_MAX))
            # sans fin de phrase (tableau, liste) : au dernier espace, jamais au milieu d'un mot
            coupe = coupe + 1 if coupe > PASSAGE_MAX // 3 else para.rfind(" ", 1, PASSAGE_MAX + 1)
            if coupe <= 0: coupe = PASSAGE_MAX
            out.append(para[:coupe].strip()); para = para[coupe:].strip()
        if para: out.append(para)
    return out


def identifiant(pages, titre):
    """Identifiant numerique stable du document (la chaine traite les identifiants de livrable comme des nombres)."""
    h = hashlib.sha256(json.dumps([titre, pages], ensure_ascii=False).encode()).hexdigest()
    return str(900000000 + int(h[:12], 16) % 99999999)


# ------------------------------------------------------------------ espace du document
def preparer(pages, titre, id_=None, dossier=None, source_url=None, millesime=None, sections=(), extraction="texte",
             empreinte=None, metadonnees=None, pages_extraites=None, morceaux=None):
    """Ecrit l'espace de lecture du document (corpus, espace.json, declarations, document.json) ; rend son dossier.
    sections : [(titre, page_debut, niveau)] (signets d'un PDF ; les roles des passages s'en servent) ;
    extraction : methode dominante (couche_texte, ocr, texte) ; empreinte : SHA-256 du fichier lu ;
    pages_extraites : les pages de l'ingestion (methode, service, modele, mots, diagnostic), pour document.json ;
    morceaux : les morceaux du client (morceaux_des_passages), ecrits dans morceaux.json pour l'export."""
    import duckdb
    from . import ecrire_declarations as ED
    id_ = str(id_ or identifiant(pages, titre))
    empreinte = empreinte or hashlib.sha256(json.dumps([titre, pages], ensure_ascii=False).encode()).hexdigest()
    D = Path(dossier or LECTURES).resolve() / id_        # absolu : la lecture tourne dans un processus dont le dossier courant est D
    for sous in ("declarations/ensembles", "index", "journal", "export", "out"): (D / sous).mkdir(parents=True, exist_ok=True)
    base = D / "corpus.duckdb"
    if base.exists(): base.unlink()
    con = duckdb.connect(str(base))
    con.execute("create table livrables (id varchar, titre varchar, millesime integer, source_url varchar, subject_code varchar, "
                "subject_source varchar, commanditaire_code varchar)")
    con.execute("insert into livrables values (?, ?, ?, ?, null, null, null)", [id_, titre, millesime, source_url])
    con.execute("create table chunks (chunk_id varchar, livrable_id varchar, page integer, section varchar, text varchar, "
                "role varchar, methode varchar)")
    lignes = lignes_du_corpus(id_, pages, pages_extraites)
    if lignes: con.executemany("insert into chunks values (?, ?, ?, ?, ?, ?, ?)", lignes)
    con.execute("create table sections (section_id varchar, livrable_id varchar, titre varchar, page_debut integer, page_fin integer, "
                "niveau integer, ordre integer)")
    if sections:
        con.executemany("insert into sections values (?, ?, ?, ?, ?, ?, ?)",
                        [(f"{id_}#s{k}", id_, t, p, p, n, k) for k, (t, p, n) in enumerate(sections, start=1)])
    con.close()
    (D / "espace.json").write_text(json.dumps({"nom": f"document {id_}", "titre": titre, "geomind": str(REG), "corpus": CORPUS,
                                               "base": "corpus.duckdb", "apprend": False,
                                               "gazetteer": "texte", "mentions": "toutes", "uri_document": URI_DOCUMENT,
                                               "extraction": {"methode": extraction, "service": None, "modele": None},
                                               "empreinte_document": empreinte}, ensure_ascii=False, indent=1))
    json.dump(document_normalise(id_, titre, pages, lignes, sections, extraction, empreinte, metadonnees, pages_extraites),
              open(D / "document.json", "w"), ensure_ascii=False)
    if morceaux is not None:
        json.dump(morceaux_des_passages(pages, lignes, morceaux), open(D / "morceaux.json", "w"), ensure_ascii=False)
    elif (D / "morceaux.json").exists():
        (D / "morceaux.json").unlink()
    source = ED.source(CORPUS, f"document lu seul : {titre}", "depot", "base corpus.duckdb de l'espace (lecture seule)", None,
                       "a determiner par livrable", "ponctuel",
                       {"type": "requete", "valeur": "select count(*), max(livrable_id), string_agg(md5(text), '') from chunks"},
                       {"cle": "livrable_id", "espace": "geomind:document", "pivots": [], "validite": {}}, ED.AUCUNE,
                       operations=("decrire", "relier", "chercher"), note="un document lu seul : espace ephemere (lire_document.py)")
    source["noms"] = [{"champ": "titre", "role": "principal"}]
    E = D / "declarations" / "ensembles"
    for f in E.glob("*.json"): f.unlink()
    for e in [source] + ED.lecture_pour(CORPUS, CIBLE):
        json.dump(e, open(E / f"{e['id']}.json", "w"), ensure_ascii=False, indent=1)
    return D


def mots_des_passages(texte, mots, passages_):
    """Mots de chaque passage d'une page, avec leur position dans le passage : [[{texte, cadre, debut, fin}]].

    Un passage est un morceau de « " ".join(texte.split()) » (passages()) : on le retrouve dans cette chaine, dans l'ordre, et
    chaque mot de la page qui le recouvre lui est rattache (un mot coupe entre deux passages l'est aux deux)."""
    jetons = texte.split()
    if mots is None or len(mots) != len(jetons):
        return [[] for _ in passages_]
    bornes, k = [], 0
    for j in jetons:
        bornes.append((k, k + len(j))); k += len(j) + 1
    page = " ".join(jetons)
    out, curseur, i = [], 0, 0
    for p in passages_:
        d = page.find(p, curseur)
        if d < 0:
            out.append([]); continue
        f = d + len(p)
        while i < len(bornes) and bornes[i][1] <= d: i += 1
        liste, j = [], i
        while j < len(bornes) and bornes[j][0] < f:
            a, b = max(bornes[j][0], d), min(bornes[j][1], f)
            liste.append({"texte": page[a:b], "cadre": mots[j][1], "debut": a - d, "fin": b - d}); j += 1
        out.append(liste)
        curseur = f
    return out


def _vers_normalise(page):
    """Position dans « " ".join(page.split()) » (le texte des passages) d'une position du texte de la page : un caractere
    d'un mot garde sa place dans le mot ; une position dans un blanc va a la fin du mot qui precede."""
    bruts, normalises, longueurs, n = [], [], [], 0
    for m in re.finditer(r"\S+", page):
        bruts.append(m.start()); normalises.append(n); longueurs.append(m.end() - m.start()); n += m.end() - m.start() + 1
    def vers(r):
        i = bisect.bisect_right(bruts, r) - 1
        return 0 if i < 0 else normalises[i] + min(r - bruts[i], longueurs[i])
    return vers


def morceaux_des_passages(pages, lignes, morceaux):
    """Morceaux du client dans les passages de lecture : {passage: [[id, debut, fin], ...]}, positions dans le passage.

    Un morceau est {id, page, debut, fin} (positions dans le texte de la page, fin exclue) ou {id, texte, page?} : son texte
    est cherche dans la page (dans tout le document sans page), espaces ramenes a un seul. Un morceau qui couvre plusieurs
    passages est inscrit dans chacun ; deux morceaux qui se recouvrent le sont tous les deux. Un passage de figure (textes lus
    par la vision) n'a pas de position dans la page : il n'est rattache a aucun morceau."""
    normalisees = [" ".join(p.split()) for p in pages]
    places, curseurs = {}, {}
    for k, (_cid, _lid, page, _sec, texte, role, _methode) in enumerate(lignes):
        if role == "figure":
            continue
        d = normalisees[page - 1].find(texte, curseurs.get(page, 0))
        if d < 0:
            continue
        places.setdefault(page, []).append((k, d, d + len(texte)))
        curseurs[page] = d + len(texte)
    sortie = {}
    for m in morceaux:
        mid = str(m["id"])
        if m.get("debut") is not None:
            page = int(m["page"])
            vers = _vers_normalise(pages[page - 1])
            etendues = [(page, vers(int(m["debut"])), vers(int(m["fin"])))]
        else:
            cherche = " ".join(str(m["texte"]).split())
            etendues = []
            for page in ([int(m["page"])] if m.get("page") else range(1, len(pages) + 1)):
                d = normalisees[page - 1].find(cherche)
                if d >= 0:
                    etendues = [(page, d, d + len(cherche))]
                    break
        for page, a, b in etendues:
            for k, d, f in places.get(page, []):
                if a < f and d < b:
                    sortie.setdefault(k, []).append([mid, max(a, d) - d, min(b, f) - d])
    return sortie


def morceaux_de_la_mention(entrees, debut, fin):
    """Morceaux du client qui contiennent la mention [debut, fin) de leur passage ; a defaut, ceux qui la recouvrent."""
    contiennent = [m for m, a, b in entrees if a <= debut and fin <= b]
    return contiennent or [m for m, a, b in entrees if a < fin and debut < b]


def document_normalise(id_, titre, pages, lignes, sections, extraction, empreinte, metadonnees=None, pages_extraites=None):
    """Document normalise (document/0.1) : une page par page, un bloc par passage de lecture (rang = passage) : paragraphe,
    ou figure pour les textes d'une carte lus par la vision (avec sa methode, son service et son modele).
    Avec les pages de l'ingestion : methode, service et modele de chaque page, ses dimensions, son diagnostic, et les mots
    de chaque bloc paragraphe avec leur cadre quand la couche texte le donne."""
    blocs = {}
    for k, (_cid, _lid, page, _sec, texte, role, _methode) in enumerate(lignes):
        b = {"type": "figure" if role == "figure" else "paragraphe", "passage": k, "texte": texte}
        if role == "figure":
            fx = (pages_extraites[page - 1].get("figures") or {}) if pages_extraites else {}
            b.update(methode="vision", service=fx.get("service"), modele=fx.get("modele"))
        blocs.setdefault(page, []).append(b)
    sorties = []
    for n in range(1, len(pages) + 1):
        px = pages_extraites[n - 1] if pages_extraites else None
        b = blocs.get(n, [])
        if px and px.get("mots"):
            paras = [x for x in b if x["type"] == "paragraphe"]
            for bloc, mots in zip(paras, mots_des_passages(pages[n - 1], px["mots"], [x["texte"] for x in paras])):
                bloc["mots"] = mots
        x = px or {}
        # une page lue par l'OCR sans texte (page blanche, figure sans texte lisible) est extraite : elle n'a rien a lire
        methode = x.get("methode", extraction) if b or x.get("methode") == "ocr" else "a_extraire"
        raison = x.get("raison") or (None if b else "aucun texte lu par l'OCR" if methode == "ocr" else "aucun texte")
        page = {"numero": n, "largeur": x.get("largeur"), "hauteur": x.get("hauteur"), "methode": methode,
                "service": x.get("service"), "modele": x.get("modele"), "confiance": x.get("confiance"),
                "a_extraire": bool(x.get("a_extraire")) or methode == "a_extraire", "raison": raison, "blocs": b}
        if px and px.get("diagnostic"): page["diagnostic"] = px["diagnostic"]
        sorties.append(page)
    return {"contrat": "document/0.1", "id": id_, "uri": URI_DOCUMENT.format(code=id_), "empreinte": empreinte, "titre": titre,
            "pages": sorties,
            "sections": [{"titre": t, "page_debut": int(pg), "niveau": int(nv)} for t, pg, nv in sections],
            "metadonnees": metadonnees or {}}


def passages_de_figure(lignes, separateur):
    """Textes d'une figure (un par ligne) -> passages d'au plus PASSAGE_MAX caracteres, sans couper un texte : le separateur
    (regle ingestion.vision) garde deux textes voisins de la carte pour deux noms distincts."""
    out, cur = [], ""
    for ligne in lignes:
        if cur and len(cur) + len(separateur) + len(ligne) > PASSAGE_MAX:
            out.append(cur); cur = ""
        cur = f"{cur}{separateur}{ligne}" if cur else ligne
    if cur: out.append(cur)
    return out


def lignes_du_corpus(id_, pages, extraites=None):
    """Lignes de la table chunks : (chunk_id, livrable_id, page, section, texte, role, methode), un passage par ligne, dans
    l'ordre ; les passages de figure d'une page (textes lus par la vision) suivent ceux de son texte."""
    from . import ingestion
    sep = ingestion.regles()["vision"]["separateur"] if extraites and any(x.get("figures") for x in extraites) else None
    lignes, k = [], 0
    for p, page in enumerate(pages, start=1):
        x = extraites[p - 1] if extraites else {}
        for t in passages(page):
            lignes.append((f"{id_}#{k}", id_, p, None, t, None, x.get("methode"))); k += 1
        for t in passages_de_figure((x.get("figures") or {}).get("lignes") or [], sep or " · "):
            lignes.append((f"{id_}#{k}", id_, p, None, t, "figure", "vision")); k += 1
    return lignes


def document_de_extraction(X, id_=None, metadonnees=None):
    """Document normalise (document/0.1) d'une extraction, sans la lire (geoocr ingerer)."""
    pages = [p["texte"] for p in X["pages"]]
    id_ = str(id_ or identifiant(pages, X["titre"]))
    return document_normalise(id_, X["titre"], pages, lignes_du_corpus(id_, pages, X["pages"]), X["sections"], X["extraction"],
                              X["empreinte"], {**(metadonnees or {}), "ocr": X.get("ocr"), "vision": X.get("vision")}, X["pages"])


def preparer_extraction(X, id_=None, dossier=None, metadonnees=None, source_url=None, millesime=None, morceaux=None):
    """preparer() depuis une extraction de l'ingestion (ingestion.extraire)."""
    pages = [p["texte"] for p in X["pages"]]
    meta = {**(metadonnees or {}), "ocr": X.get("ocr"), "vision": X.get("vision")}
    return preparer(pages, X["titre"], id_, dossier, source_url=source_url, millesime=millesime, sections=X["sections"],
                    extraction=X["extraction"], empreinte=X["empreinte"], metadonnees=meta, pages_extraites=X["pages"],
                    morceaux=morceaux)


def _dans_espace(D, code, delai):
    """Execute du code python dans le contexte de l'espace D (GEOMIND_ESPACE), depuis geomind."""
    env = dict(os.environ, GEOOCR_ESPACE=str(D), GEOMIND_ESPACE=str(D),
               PYTHONPATH=os.pathsep.join(p for p in (str(PAQUET.parent), os.environ.get("PYTHONPATH", "")) if p))
    r = subprocess.run([sys.executable, "-c", code], cwd=str(D), env=env, capture_output=True, text=True, timeout=delai)
    return r.returncode, r.stdout, r.stderr


def verifier_donnees(D):
    """Les ensembles de geomind que la chaine de lecture prend en entree sont dans le registre (compiles ou installes)."""
    from . import donnees as DO
    ens = [json.loads(f.read_text()) for f in sorted((Path(D) / "declarations" / "ensembles").glob("*.json"))]
    propres = {e["id"] for e in ens}
    m = DO.manquants({x for e in ens for x in e.get("composition", {}).get("entrees", []) if x not in propres})
    if m:
        paquets = sorted({p for p in m.values() if p})
        raise DO.DonneesAbsentes(f"la lecture demande {sorted(m)}, absents du registre {DO.REG} : "
                                 + (f"geoocr donnees installer {' '.join(paquets)}" if paquets else "les compiler"))


def lire(D, delai=3600, lecteur=None):
    """Compile la chaine de lecture de l'espace du document, exporte ses geofacts et ecrit sa scene Atlas ; rend un resume.
    lecteur : un Lecteur (lecteur.py) qui garde le moteur et les index en memoire ; sinon deux processus neufs."""
    D = Path(D); t0 = time.time(); journal = D / "lecture.log"
    doc = json.loads((D / "document.json").read_text()) if (D / "document.json").exists() else None
    a_extraire = [p["numero"] for p in doc["pages"] if p.get("a_extraire") or p["methode"] == "a_extraire"] if doc else []
    if doc is not None and not any(p["blocs"] for p in doc["pages"]):
        # aucune page n'a de texte : rien a lire tant que l'ingestion (OCR par service) ne les a pas extraites
        resume = {"document": D.name, "titre": doc["titre"], "lieux": 0, "pages_a_extraire": a_extraire, "compilation_s": 0,
                  "export_s": 0, "scene": None}
        json.dump(resume, open(D / "resume.json", "w"), ensure_ascii=False, indent=1)
        return resume
    verifier_donnees(D)
    if lecteur is not None:
        durees = lecteur.lire_espace(D, delai=delai)["durees"]
        t1 = t0 + durees["compiler"]
    else:
        rc, out, err = _dans_espace(D, "from geoocr import geomind_pilote as G; G.compiler()", delai)
        journal.write_text(out + err)
        if rc != 0 or "ECHEC" in out + err: raise RuntimeError(f"compilation en echec ({rc}) : voir {journal}")
        t1 = time.time()
        rc, out, err = _dans_espace(D, "from geoocr import exporter_geofacts as X; X.main()", delai)
        (D / "export.log").write_text(out + err)
        if rc != 0: raise RuntimeError(f"export en echec ({rc}) : voir {D / 'export.log'}")
    scene = scene_atlas(D)
    json.dump(scene, open(D / "scene.json", "w"), ensure_ascii=False)
    n = sum(len(c["geojson"]["features"]) for c in scene["layers"])
    resume = {"document": D.name, "titre": scene["title"], "lieux": n, "pages_a_extraire": a_extraire, "compilation_s": round(t1 - t0, 1),
              "export_s": round(time.time() - t1, 1), "scene": str(D / "scene.json")}
    json.dump(resume, open(D / "resume.json", "w"), ensure_ascii=False, indent=1)
    return resume


# ------------------------------------------------------------------ scene Atlas
# familles, libelles et couleurs des lieux : familles_lieux 
VERDICTS = {"verifiee": "vérifiée sur la carte", "contredite": "contredite par la carte", "non_verifiable": "non vérifiable"}
LIBELLES_ROLE = {"territoire_etude": "territoire étudié", "site_etude": "site étudié", "exemple": "exemple", "mention": "mention",
                 "citation": "citation", "acteur": "acteur"}


# opacite des surfaces : les territoires englobants en fond, les territoires etudies et les objets lisibles par-dessus
OPACITE = {"region": 0.06, "dept": 0.06, "epci": 0.2, "commune": 0.25}
RANG = {"region": 0, "dept": 1, "epci": 2, "commune": 3}


def _forme(g):
    t = (g or {}).get("type", "")
    return "polygon" if "Polygon" in t else "line" if "LineString" in t else "point"


def _bbox(features):
    xs, ys = [], []
    def parcourir(c):
        if isinstance(c[0], (int, float)): xs.append(c[0]); ys.append(c[1])
        else:
            for x in c: parcourir(x)
    for f in features:
        if f.get("geometry"): parcourir(f["geometry"]["coordinates"])
    return [min(xs), min(ys), max(xs), max(ys)] if xs else None


def _camera(bbox):
    import math
    if not bbox: return {"center": [2.5, 46.6], "zoom": 5}
    lon, lat = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    etendue = max(bbox[2] - bbox[0], (bbox[3] - bbox[1]) * 1.4, 0.005)
    return {"center": [round(lon, 5), round(lat, 5)], "zoom": round(max(4.5, min(16.5, math.log2(360 / etendue) - 0.6)), 2),
            "pitch": 0, "bearing": 0}


def scene_atlas(D):
    """Scene Atlas (Scene Manifest 0.2.2) des lieux d'un document lu : une couche par forme de geometrie (surfaces, lignes,
    points), couleur par type de lieu, fiche au clic (role, statut, passage qui le cite) ; recit : la scene du document puis
    une etape par secteur (regle scenes de geomind)."""
    D = Path(D); X = D / "export" / "geofacts"
    with gzip.open(X / "corpus_features.geojson.gz", "rt", encoding="utf-8") as f:
        fc = json.load(f)
    extraits, faits = {}, collections.defaultdict(set)
    if (X / "corpus_edge_a.jsonl.gz").exists():
        with gzip.open(X / "corpus_edge_a.jsonl.gz", "rt", encoding="utf-8") as f:
            for l in f:
                e = json.loads(l); extraits.setdefault(e["feature_id"], (e.get("page"), e.get("excerpt", "")))
                faits[e["feature_id"]].add(e.get("geofact_id"))
    # objet nomme non identifie, localise par sa commune (identites : localite approchee) : la fiche le dit
    approche = {}
    if (D / "index" / "c.geofacts.parquet").exists():
        import pandas as pd
        GF = ME.parquet(D / "index" / "c.geofacts.parquet", columns=["id", "englobant", "raison_identite"])
        GF = GF[GF.raison_identite.fillna("").str.startswith("objet_non_resolu:localite_approchee")]
        approche = dict(zip(GF.id, GF.englobant))
    # relations enoncees entre lieux (c.sequences) : chaque lieu les porte dans sa fiche, avec leur verdict sur la carte
    relations = collections.defaultdict(list)
    if (X / "geomind_relations.jsonl.gz").exists():
        with gzip.open(X / "geomind_relations.jsonl.gz", "rt", encoding="utf-8") as f:
            for l in f:
                r = json.loads(l)
                txt = f"« {r['phrase']} » ({VERDICTS.get(r['verdict'], r['verdict'])}" + (", identité à revoir" if r.get("identite_sujet_contredite") else "") + ")"
                for k in {r["sujet"], r["objet"], r.get("objet_2") or r["objet"]}: relations[k].append(txt)
    from . import familles_lieux as FL
    titre = json.loads((D / "espace.json").read_text()).get("titre", D.name)
    par_forme = {"polygon": [], "line": [], "point": []}
    for ft in fc["features"]:
        p = ft["properties"]; page, extrait = extraits.get(p["feature_id"], (None, ""))
        fam = FL.famille(p)
        englobants = sorted({approche[g] for g in faits.get(p["feature_id"], ()) if g in approche})
        props = {"nom": p.get("label", ""), "type": FL.libelle(fam), "famille": fam, "role": LIBELLES_ROLE.get(p.get("role"), p.get("role", "")),
                 "statut": p.get("statut", ""), "couche": p.get("couche_carte", ""), "identite": p.get("entity_key", ""),
                 "page": page, "extrait": extrait, "feature_id": p["feature_id"],
                 "approche": (f"Lieu non identifié : « {englobants[0]} », localisé par {p.get('label', '')}." if englobants else ""),
                 "relations": ("Relations : " + " ; ".join(sorted(set(relations[p.get("entity_key", "")])))) if relations.get(p.get("entity_key", "")) else ""}
        forme = _forme(ft.get("geometry"))
        if forme == "polygon": props["_fill_opacity"] = OPACITE.get(fam, 0.45)      # opacite par entite, lue par Atlas
        par_forme[forme].append({"type": "Feature", "properties": props, "geometry": ft.get("geometry")})
    noms = {"polygon": "Territoires et zones", "line": "Lignes (rues, routes, cours d'eau)", "point": "Lieux ponctuels"}
    layers = []
    for ordre, forme in enumerate(("polygon", "line", "point")):
        fs = sorted(par_forme[forme], key=lambda f: RANG.get(f["properties"]["famille"], 9))   # englobants dessines d'abord
        if not fs: continue
        familles = sorted({f["properties"]["famille"] for f in fs}, key=lambda x: (RANG.get(x, 9), x))
        types = [FL.libelle(x) for x in familles]
        layers.append({
            "id": f"geomind-{forme}", "name": noms[forme], "order": ordre, "geometry_type": forme, "visible": True,
            "visibility": {"defaultVisible": True},
            "style": {**({"polygonMode": "flat"} if forme == "polygon" else {}),
                      "declarative": {"kind": "categorized", "field": "type",
                                      "stops": [{"value": FL.libelle(x), "label": FL.libelle(x), "color": FL.couleur(x),
                                                 "opacity": OPACITE.get(x, 0.45) if forme == "polygon" else 1} for x in familles],
                                      "fallback": "#888888"}},
            "source": {"type": "geojson", "classe": "externe"},
            "geojson": {"type": "FeatureCollection", "features": fs},
            "bbox": _bbox(fs), "featureCount": len(fs), "crs": "EPSG:4326",
            "controls": [{"field": "role", "type": "select", "label": "Rôle dans le document", "active": True,
                          "values": sorted({f["properties"]["role"] for f in fs})},
                         {"field": "type", "type": "select", "label": "Type de lieu", "active": True, "values": types}],
            "popup_template": "<b>{nom}</b><br>{type} · {role} · {statut}<br>{approche}<br>{relations}<br><i>p. {page}</i> {extrait}",
            "fields": [{"name": n, "gType": "Text"} for n in ("nom", "type", "famille", "role", "statut", "couche", "identite", "approche", "relations", "extrait")]
                      + [{"name": "page", "gType": "Int"}]})
    tout = [f for c in layers for f in c["geojson"]["features"]]
    etapes = []
    if (X / "corpus_scenes.jsonl.gz").exists():
        with gzip.open(X / "corpus_scenes.jsonl.gz", "rt", encoding="utf-8") as f:
            scenes = [json.loads(l) for l in f if l.strip()]
        # les secteurs sont des scenes du fichier (secteur: true) ; la liste interne d'une scene ne sert qu'a defaut
        secteurs_en_lignes = any(s["scene"].get("secteur") for s in scenes)
        for s in scenes:
            sc = s["scene"]
            etapes.append({"id": f"{'secteur' if sc.get('secteur') else 'scene'}-{s['idx']}", "title": sc.get("title", ""),
                           "description": sc.get("rationale", ""),
                           "state": {"camera": _camera(sc.get("bbox")), "basemap": "positron", "labels": True}})
            for sec in ([] if secteurs_en_lignes else sc.get("secteurs", [])):
                etapes.append({"id": f"secteur-{sec['idx']}", "title": sec.get("titre", ""),
                               "description": f"{sec.get('count', 0)} lieu(x) dans ce secteur.",
                               "state": {"camera": _camera(sec.get("bbox")), "basemap": "positron", "labels": True}})
    scene = {"version": "0.2.2", "title": titre, "subtitle": "Lieux lus par geomind (Geo.OCR)",
             "settings": {"basemap": "positron", "labels": True}, "camera": _camera(_bbox(tout)), "layers": layers}
    if etapes: scene["story"] = {"version": "0.2.1", "steps": etapes}
    return scene


def entree(f, titre=None, envoi_permis=True, journal=None):
    """Extraction d'un fichier par l'ingestion : .pdf (couche texte, OCR des pages sans texte), image (OCR), .json
    ({titre, pages | texte}), texte (pages separees par un saut de page). Rend le dict d'ingestion.extraire."""
    from . import ingestion
    return ingestion.extraire(f, titre=titre, envoi_permis=envoi_permis, journal=journal)


# ------------------------------------------------------------------ ligne de commande
def main(argv):
    a = argparse.ArgumentParser(description="Lire un document seul avec geomind et rendre sa scene Atlas")
    a.add_argument("fichier"); a.add_argument("--titre"); a.add_argument("--id"); a.add_argument("--dossier")
    a.add_argument("--sans-envoi", action="store_true", help="ne transmettre aucune page a un service d'OCR")
    o = a.parse_args(argv)
    X = entree(Path(o.fichier), o.titre, envoi_permis=not o.sans_envoi, journal=lambda t: print(t, file=sys.stderr))
    D = preparer_extraction(X, o.id, o.dossier, metadonnees={"envoi_permis": not o.sans_envoi})
    print(json.dumps(lire(D), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])

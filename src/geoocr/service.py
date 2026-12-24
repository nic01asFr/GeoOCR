"""Service HTTP de GeoOCR : une couche fine sur le package, pour un client qui n'est pas en Python.

Lire un document
  POST /lectures                       document : JSON {titre, texte | pages, morceaux?} ou fichier (PDF, image, .txt) ;
                                       champ envoi_permis=false : aucune page n'est transmise a un service d'OCR
                                       -> {id, etat} (202 tant que la lecture n'est pas faite)
  GET  /lectures/{id}                  etat de la lecture (attente, en_cours, fait, echec) et son resume
  GET  /lectures/{id}/geofacts         lieux lus, au contrat geofact/0.2 (?format=fact-v0 : ancien format Fact ; ?format=geo_facts : lignes du client)
  GET  /lectures/{id}/relations        relation/0.1          GET /lectures/{id}/parcours   parcours/0.1
  GET  /lectures/{id}/document         document/0.1          GET /lectures/{id}/lieux.geojson  geometries des lieux
  GET  /lectures/{id}/scene.json       scene Atlas (Scene Manifest 0.2.2)
  GET  /lectures/{id}/carte.geojson    lieux du document et leur geometrie, pour une carte

Espaces servis (GEOOCR_SERVICE_ESPACES : un dossier, un sous-dossier par espace de lecture)
  GET  /espaces                        espaces servis
  GET  /espaces/{nom}                  configuration publique et manifeste du dernier export
  GET  /espaces/{nom}/lieux            geofacts de l'export (?document=, ?debut=, ?nombre=)
  GET  /espaces/{nom}/jugements        journal des jugements et leur etat
  GET  /espaces/{nom}/changements      espace par documents : documents changes depuis une version (?depuis=)
  POST /espaces/{nom}/jugements        {lieu, verdict, auteur, correction?, valide?, commentaire?}       jeton exige
  POST /espaces/{nom}/corrections      {corrections: [...], doc_id?, client?} (format du client)       jeton exige
  POST /espaces/{nom}/documents        espace par documents : {cle, titre?, texte | pages, morceaux?} ou fichier (PDF, image ;
                                       champs cle, titre, morceaux, envoi_permis) -> lu dans la file (202)
  GET  /espaces/{nom}/documents/{cle}  etat du document ; .../geofacts : ses lieux (?format=) ; POST .../retirer        jeton exige

Le service
  GET  /contrats, /contrats/{nom}      schemas des contrats de sortie
  GET  /sante                          version, registre (paquets installes), lectures en file
  GET  /                               page de depot

Chaque document est lu dans son espace ephemere (lire_document.py) ; le fil de travail garde un Lecteur (moteur et index
du registre en memoire, GEOOCR_SERVICE_LECTEUR=0 pour deux processus neufs par document). Une lecture a la fois (file
d'attente) ; un document deja lu (meme titre, meme fichier ou meme texte, memes morceaux) n'est pas relu.
Ecrire dans un espace demande l'en-tete Authorization: Bearer <GEOOCR_SERVICE_JETON> ; sans jeton configure, les espaces
sont servis en lecture seule. CORS ouvert en lecture (Atlas lit la scene depuis une autre origine).

  geoocr servir --port 8790            (ou uvicorn geoocr.service:app ; GEOOCR_ATLAS : adresse d'index_v7.html)
"""
import gzip, hashlib, hmac, itertools, json, os, queue, re, threading, time, traceback
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response

from . import __version__, ingestion
from . import lire_document as LD
from . import sortie as S
from .chemins import variable


ATLAS = variable("ATLAS") or ""
TAILLE_MAX = int(variable("TAILLE_MAX") or 50 * 1024 * 1024)     # octets d'un fichier depose
PAGES_MAX = int(variable("PAGES_MAX") or 400)
MORCEAUX_MAX = 20000
ESPACES = Path(os.environ["GEOOCR_SERVICE_ESPACES"]).resolve() if os.environ.get("GEOOCR_SERVICE_ESPACES") else None
JETON = os.environ.get("GEOOCR_SERVICE_JETON", "")
AVEC_LECTEUR = os.environ.get("GEOOCR_SERVICE_LECTEUR", "1") not in ("0", "non", "false")
ID = re.compile(r"^\d{9}$")
NOM = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")

app = FastAPI(title="GeoOCR", version=__version__,
              description="Lecture geographique de documents : lieux, identites, roles et relations, aux contrats de GeoOCR")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"])

FILE = queue.Queue()
ETATS = {}                      # id -> {"etat", "depuis", "erreur"} des lectures de ce processus
VERROU = threading.Lock()


def _dossier(id_):
    if not ID.match(id_): raise HTTPException(404, "identifiant inconnu")
    return LD.LECTURES / id_


def _etat(id_):
    D = _dossier(id_)
    with VERROU: e = dict(ETATS.get(id_, {}))
    if (D / "resume.json").exists() and e.get("etat") not in ("attente", "en_cours"):
        r = json.load(open(D / "resume.json")); r.pop("scene", None)          # chemin du serveur : pas a publier
        return {"id": id_, "etat": "fait", **r}
    if not e: raise HTTPException(404, "lecture inconnue")
    return {"id": id_, **e}


LECTEUR = None


def _lecteur():
    """Lecteur du fil de travail, ouvert a la premiere lecture ; None si GEOOCR_SERVICE_LECTEUR=0."""
    global LECTEUR
    if AVEC_LECTEUR and LECTEUR is None:
        from .lecteur import Lecteur
        LECTEUR = Lecteur()
    return LECTEUR


def _travailleur():
    """Une tache a la fois : lecture d'un document seul, ou ajout d'un document a un espace par documents."""
    while True:
        cle, tache = FILE.get()
        with VERROU: ETATS[cle] = {"etat": "en_cours", "depuis": time.time()}
        try:
            tache()
            with VERROU: ETATS.pop(cle, None)
        except Exception as e:
            traceback.print_exc()
            with VERROU: ETATS[cle] = {"etat": "echec", "erreur": str(e)}
        finally:
            FILE.task_done()


threading.Thread(target=_travailleur, daemon=True).start()


def _en_file(id_, D, preparer):
    """Met la lecture en file, sauf si elle y est deja ou si elle est faite ; rend la reponse de depot.
    La reponse se construit hors du verrou : _etat le reprend, et il n'est pas reentrant."""
    with VERROU:
        nouvelle = ETATS.get(id_, {}).get("etat") not in ("attente", "en_cours") and not (D / "resume.json").exists()
        if nouvelle: ETATS[id_] = {"etat": "attente", "depuis": time.time()}
    if nouvelle: FILE.put((id_, lambda: (preparer(), LD.lire(D, lecteur=_lecteur()))))
    return _reponse_depot(id_)


def _morceaux(m):
    """Morceaux du client : [{id, page, debut, fin} | {id, texte, page?}] ; None s'il n'en donne pas."""
    if m is None: return None
    if not isinstance(m, list) or len(m) > MORCEAUX_MAX or not all(isinstance(x, dict) and "id" in x for x in m):
        raise HTTPException(422, f"morceaux : liste d'au plus {MORCEAUX_MAX} objets avec un id")
    return m


def _deposer_texte(pages, titre, morceaux=None):
    if not any(p.strip() for p in pages): raise HTTPException(422, "texte vide")
    if len(pages) > PAGES_MAX: raise HTTPException(413, f"plus de {PAGES_MAX} pages")
    id_ = LD.identifiant(pages + ([json.dumps(morceaux, sort_keys=True, ensure_ascii=False)] if morceaux else []), titre)
    D = LD.LECTURES / id_
    return _en_file(id_, D, lambda: LD.preparer_extraction(ingestion.depuis_textes(pages, titre), id_, morceaux=morceaux))


def _deposer_fichier(contenu, suffixe, titre, envoi_permis):
    """Le fichier est garde dans le dossier de sa lecture (source<suffixe>) ; l'ingestion se fait dans le fil de travail.
    Identifiant : empreinte du fichier et titre (le texte n'est connu qu'apres l'ingestion)."""
    empreinte = hashlib.sha256(contenu).hexdigest()
    id_ = LD.identifiant([empreinte, str(bool(envoi_permis))], titre)
    D = LD.LECTURES / id_
    D.mkdir(parents=True, exist_ok=True)
    source = D / f"source{suffixe}"
    if not source.exists(): source.write_bytes(contenu)
    if suffixe == ".pdf":
        try:
            from pypdf import PdfReader
            n = len(PdfReader(str(source)).pages)
        except Exception:
            raise HTTPException(422, "PDF illisible")
        if n > PAGES_MAX: raise HTTPException(413, f"plus de {PAGES_MAX} pages")

    def preparer():
        X = LD.entree(source, titre, envoi_permis=envoi_permis)
        LD.preparer_extraction(X, id_, metadonnees={"envoi_permis": bool(envoi_permis)})
    return _en_file(id_, D, preparer)


def _reponse_depot(id_):
    e = _etat(id_)
    liens = {k: f"/lectures/{id_}/{k}" for k in ("geofacts", "relations", "parcours", "document", "lieux.geojson")}
    return JSONResponse({**e, "scene": f"/lectures/{id_}/scene.json", **liens}, status_code=200 if e["etat"] == "fait" else 202)


@app.post("/lectures")
async def deposer(request: Request):
    if request.headers.get("content-type", "").startswith("application/json"):
        d = await request.json()
        titre = str(d.get("titre") or "document").strip()[:300]
        pages = d.get("pages") or ([d["texte"]] if d.get("texte") else None)
        if not isinstance(pages, list) or not all(isinstance(p, str) for p in pages): raise HTTPException(422, "texte ou pages attendus")
        return _deposer_texte(pages, titre, _morceaux(d.get("morceaux")))
    forme = await request.form()
    f = forme.get("fichier")
    if f is None or not hasattr(f, "read"): raise HTTPException(422, "champ fichier attendu")
    contenu = await f.read()
    if len(contenu) > TAILLE_MAX: raise HTTPException(413, "fichier trop gros")
    nom = Path(f.filename or "document").name
    titre = str(forme.get("titre") or Path(nom).stem).strip()[:300]
    envoi_permis = str(forme.get("envoi_permis") or "true").strip().lower() not in ("false", "0", "non", "no")
    if contenu[:5] == b"%PDF-":
        return _deposer_fichier(contenu, ".pdf", titre, envoi_permis)
    suffixe = Path(nom).suffix.lower()
    if suffixe in ingestion.SUFFIXES_IMAGE and _est_image(contenu):
        return _deposer_fichier(contenu, suffixe, titre, envoi_permis)
    try: texte = contenu.decode("utf-8")
    except UnicodeDecodeError: raise HTTPException(415, "PDF, image ou texte UTF-8 attendu")
    return _deposer_texte(texte.split("\f"), titre)


def _est_image(contenu):
    try:
        from PIL import Image
        import io
        Image.open(io.BytesIO(contenu)).verify()
        return True
    except Exception:
        return False


@app.get("/lectures/{id_}")
def etat(id_: str):
    return _etat(id_)


def _fait(id_, chemin):
    if _etat(id_)["etat"] != "fait": raise HTTPException(409, "lecture pas encore faite")
    f = _dossier(id_) / chemin
    if not f.exists(): raise HTTPException(404, "absent")
    return f


@app.get("/lectures/{id_}/scene.json")
def scene(id_: str):
    return Response(_fait(id_, "scene.json").read_bytes(), media_type="application/json")


@app.get("/lectures/{id_}/carte.geojson")
def carte(id_: str):
    return Response(gzip.decompress(_fait(id_, "export/geofacts/carte.geojson.gz").read_bytes()), media_type="application/geo+json")


def _jsonl(f):
    return [json.loads(l) for l in gzip.decompress(f.read_bytes()).decode().splitlines() if l.strip()]


FORMATS_GEOFACTS = ("geofact/0.2", "fact-v0", "geo_facts")


def _geofacts(export, format):
    """Geofacts d'un export (dossier export/geofacts) dans le format demande : geofact/0.2 (contrat), fact-v0 (ancien format
    Fact des clients) ou geo_facts (lignes de la table geo_facts du client, une par morceau du client, traces compris)."""
    if format == "geofact-0.2": format = "geofact/0.2"
    if format not in FORMATS_GEOFACTS: raise HTTPException(422, "format : " + ", ".join(FORMATS_GEOFACTS))
    if format == "fact-v0":
        f = export / "geomind_facts_v0.jsonl.gz"
        return _jsonl(f) if f.exists() else []
    f = export / "geofacts.jsonl.gz"
    gs = _jsonl(f) if f.exists() else []
    if format == "geofact/0.2": return gs
    from . import compat
    fl = export / "lieux.geojson.gz"
    lieux = json.loads(gzip.decompress(fl.read_bytes())) if fl.exists() else {"features": []}
    geometries = {x["properties"].get("uri"): x.get("geometry") for x in lieux["features"]}
    return compat.faits_geo_facts(gs, geometries)


@app.get("/lectures/{id_}/geofacts")
def geofacts(id_: str, format: str = "geofact/0.2"):
    return JSONResponse(_geofacts(_fait(id_, "export/geofacts/geofacts.jsonl.gz").parent, format))


@app.get("/lectures/{id_}/relations")
def relations(id_: str):
    return JSONResponse(_jsonl(_fait(id_, "export/geofacts/relations.jsonl.gz")))


@app.get("/lectures/{id_}/parcours")
def parcours(id_: str):
    return JSONResponse(_jsonl(_fait(id_, "export/geofacts/parcours.jsonl.gz")))


@app.get("/lectures/{id_}/document")
def document(id_: str):
    return Response(_fait(id_, "document.json").read_bytes(), media_type="application/json")


@app.get("/lectures/{id_}/lieux.geojson")
def lieux_geojson(id_: str):
    return Response(gzip.decompress(_fait(id_, "export/geofacts/lieux.geojson.gz").read_bytes()), media_type="application/geo+json")


# ------------------------------------------------------------------ contrats, sante
@app.get("/contrats")
def contrats():
    return {"contrats": sorted(S.CONTRATS), "fichiers": S.FICHIERS}


@app.get("/contrats/{nom:path}")
def contrat(nom: str):
    if nom not in S.CONTRATS: raise HTTPException(404, "contrat inconnu")
    return JSONResponse(S.schema(nom))


@app.get("/sante")
def sante():
    from . import donnees as DO
    try: paquets = {n: d.get("version") for n, d in DO.installes().items()}
    except Exception: paquets = None
    with VERROU: en_file = sum(1 for e in ETATS.values() if e.get("etat") in ("attente", "en_cours"))
    return {"service": "geoocr", "version": __version__, "registre": {"paquets": paquets}, "lectures_en_file": en_file,
            "lecteur": AVEC_LECTEUR, "espaces": ESPACES is not None, "ecriture_espaces": bool(JETON)}


# ------------------------------------------------------------------ espaces servis
VERROU_ESPACES = threading.Lock()        # un jugement a la fois : le journal est en ajout seul, l'export est reecrit


def _espaces():
    if ESPACES is None: return {}
    return {d.name: d for d in sorted(ESPACES.iterdir()) if d.is_dir() and (d / "espace.json").exists()}


def _espace(nom):
    from .api import Espace
    if not NOM.match(nom) or nom not in _espaces(): raise HTTPException(404, "espace inconnu")
    return Espace.ouvrir(_espaces()[nom])


def _autoriser(request):
    """Ecriture dans un espace : jeton du service (en-tete Authorization: Bearer ...), compare en temps constant."""
    if not JETON: raise HTTPException(403, "ecriture fermee : GEOOCR_SERVICE_JETON n'est pas configure")
    donne = request.headers.get("authorization", "")
    if not donne.startswith("Bearer ") or not hmac.compare_digest(donne[7:].encode(), JETON.encode()):
        raise HTTPException(401, "jeton absent ou refuse")


PUBLIC = ("nom", "titre", "corpus", "mode", "apprend", "uri_document", "source")


@app.get("/espaces")
def espaces():
    return {"espaces": [{"nom": n, **{k: v for k, v in _espace(n).config.items() if k in ("titre", "mode")}} for n in _espaces()]}


@app.get("/espaces/{nom}")
def espace(nom: str):
    E = _espace(nom)
    return {"nom": nom, "config": {k: v for k, v in E.config.items() if k in PUBLIC}, "manifeste": E.manifeste()}


@app.get("/espaces/{nom}/lieux")
def espace_lieux(nom: str, document: str = None, debut: int = 0, nombre: int = 1000):
    E = _espace(nom)
    if nombre < 1 or nombre > 10000 or debut < 0: raise HTTPException(422, "nombre de 1 a 10000, debut positif")
    if E.par_documents:
        exports = [E.dossier / "documents" / e["id"] / "export" / "geofacts" for e in E.documents().values()
                   if document is None or e["id"] == document]
        lieux = (g for x in exports if (x / "geofacts.jsonl.gz").exists() for g in S.lire_fichier(x / "geofacts.jsonl.gz"))
    else:
        if not (E.export / "geofacts.jsonl.gz").exists(): raise HTTPException(409, "espace pas encore exporte")
        lieux = (g for g in E.lieux() if document is None or g["document"]["id"] == document)
    page = list(itertools.islice(lieux, debut, debut + nombre + 1))
    return {"lieux": page[:nombre], "debut": debut, "suite": debut + nombre if len(page) > nombre else None}


@app.get("/espaces/{nom}/jugements")
def espace_jugements(nom: str):
    return {"jugements": _espace(nom).jugements()}


@app.get("/espaces/{nom}/changements")
def espace_changements(nom: str, depuis: int = 0):
    E = _espace(nom)
    if not E.par_documents: raise HTTPException(409, "changements : espace par documents seulement")
    return E.changements(depuis=depuis)


@app.post("/espaces/{nom}/jugements")
async def espace_juger(nom: str, request: Request):
    _autoriser(request)
    E = _espace(nom); d = await request.json()
    if not isinstance(d, dict) or not d.get("lieu") or not d.get("verdict") or not d.get("auteur"):
        raise HTTPException(422, "lieu, verdict et auteur attendus")
    with VERROU_ESPACES:
        try:
            e = E.juger(d["lieu"], d["verdict"], str(d["auteur"]), correction=d.get("correction"), valide=bool(d.get("valide", True)),
                        commentaire=str(d.get("commentaire") or ""), origine=d.get("origine"))
        except KeyError as x: raise HTTPException(404, str(x))
        except ValueError as x: raise HTTPException(422, str(x))
    return JSONResponse(e, status_code=200 if e.get("deja") else 201)


def _document_depose(d):
    """Document d'un espace par documents : {cle, titre?, texte | pages, morceaux?, envoi_permis?}."""
    if not isinstance(d, dict) or not NOM.match(str(d.get("cle") or "")): raise HTTPException(422, "cle attendue (lettres, chiffres, _ . -)")
    pages = d.get("pages") or ([d["texte"]] if d.get("texte") else None)
    if not isinstance(pages, list) or not all(isinstance(x, str) for x in pages) or not any(x.strip() for x in pages):
        raise HTTPException(422, "texte ou pages attendus")
    if len(pages) > PAGES_MAX: raise HTTPException(413, f"plus de {PAGES_MAX} pages")
    return {"cle": d["cle"], "pages": pages, "titre": str(d.get("titre") or d["cle"])[:300], "morceaux": _morceaux(d.get("morceaux")),
            "envoi_permis": bool(d.get("envoi_permis", True))}


async def _fichier_depose(E, forme):
    """Fichier d'un espace par documents (PDF ou image ; un texte se depose en JSON) : champs fichier, cle, titre?,
    morceaux? (JSON), envoi_permis?. Le fichier est garde dans <espace>/depots/<cle><suffixe> : l'espace le relit s'il change."""
    cle = str(forme.get("cle") or "")
    if not NOM.match(cle): raise HTTPException(422, "cle attendue (lettres, chiffres, _ . -)")
    f = forme.get("fichier")
    if f is None or not hasattr(f, "read"): raise HTTPException(422, "champ fichier attendu")
    contenu = await f.read()
    if len(contenu) > TAILLE_MAX: raise HTTPException(413, "fichier trop gros")
    suffixe = Path(f.filename or "").suffix.lower()
    if contenu[:5] == b"%PDF-": suffixe = ".pdf"
    elif not (suffixe in ingestion.SUFFIXES_IMAGE and _est_image(contenu)):
        raise HTTPException(415, "PDF ou image attendu (un texte se depose en JSON)")
    try: morceaux = _morceaux(json.loads(forme["morceaux"])) if forme.get("morceaux") else None
    except json.JSONDecodeError: raise HTTPException(422, "morceaux : JSON attendu")
    source = E.dossier / "depots" / f"{cle}{suffixe}"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(contenu)
    if suffixe == ".pdf":
        try:
            from pypdf import PdfReader
            n = len(PdfReader(str(source)).pages)
        except Exception:
            source.unlink(); raise HTTPException(422, "PDF illisible")
        if n > PAGES_MAX: source.unlink(); raise HTTPException(413, f"plus de {PAGES_MAX} pages")
    envoi_permis = str(forme.get("envoi_permis") or "true").strip().lower() not in ("false", "0", "non", "no")
    titre = str(forme.get("titre") or "").strip()[:300] or None
    return {"cle": cle, "source": str(source), "titre": titre, "morceaux": morceaux, "envoi_permis": envoi_permis}


@app.post("/espaces/{nom}/documents")
async def espace_ajouter(nom: str, request: Request):
    """Ajoute ou met a jour un document dans un espace par documents ; il est lu dans la file (202), relu seulement s'il change."""
    _autoriser(request)
    E = _espace(nom)
    if not E.par_documents: raise HTTPException(409, "documents : espace par documents seulement")
    if request.headers.get("content-type", "").startswith("application/json"):
        doc = _document_depose(await request.json())
    else:
        forme = await request.form()
        with VERROU:      # un fichier en cours de lecture n'est pas remplace
            e = ETATS.get(f"{nom}/{forme.get('cle')}", {})
            if e.get("etat") in ("attente", "en_cours"): return JSONResponse({"cle": forme.get("cle"), **e}, status_code=202)
        doc = await _fichier_depose(E, forme)
    cle = f"{nom}/{doc['cle']}"
    with VERROU:
        if ETATS.get(cle, {}).get("etat") in ("attente", "en_cours"): return JSONResponse({"cle": doc["cle"], **ETATS[cle]}, status_code=202)
        ETATS[cle] = {"etat": "attente", "depuis": time.time()}

    def tache():
        with VERROU_ESPACES:
            E.ajouter([doc], lecteur=_lecteur(), envoi_permis=doc["envoi_permis"], journal=lambda *a, **k: None)
    FILE.put((cle, tache))
    return JSONResponse({"cle": doc["cle"], "etat": "attente", "document": f"/espaces/{nom}/documents/{doc['cle']}"}, status_code=202)


@app.get("/espaces/{nom}/documents/{cle}")
def espace_document(nom: str, cle: str):
    E = _espace(nom)
    if not E.par_documents: raise HTTPException(409, "documents : espace par documents seulement")
    with VERROU: e = dict(ETATS.get(f"{nom}/{cle}", {}))
    if e.get("etat") in ("attente", "en_cours", "echec"): return {"cle": cle, **e}
    d = E.documents().get(cle)
    if d is None: raise HTTPException(404, "document inconnu")
    return {"cle": cle, "etat": "fait", **d, "geofacts": f"/espaces/{nom}/documents/{cle}/geofacts"}


@app.get("/espaces/{nom}/documents/{cle}/geofacts")
def espace_document_geofacts(nom: str, cle: str, format: str = "geofact/0.2"):
    d = espace_document(nom, cle)
    if d["etat"] != "fait": raise HTTPException(409, "document pas encore lu")
    return JSONResponse(_geofacts(_espace(nom).dossier / "documents" / d["id"] / "export" / "geofacts", format))


@app.post("/espaces/{nom}/documents/{cle}/retirer")
def espace_retirer(nom: str, cle: str, request: Request):
    _autoriser(request)
    E = _espace(nom)
    if not E.par_documents: raise HTTPException(409, "documents : espace par documents seulement")
    if cle not in E.documents(): raise HTTPException(404, "document inconnu")
    with VERROU_ESPACES: return E.retirer([cle])


@app.post("/espaces/{nom}/corrections")
async def espace_corrections(nom: str, request: Request):
    _autoriser(request)
    E = _espace(nom); d = await request.json()
    if not isinstance(d, dict) or not isinstance(d.get("corrections"), list): raise HTTPException(422, "corrections attendues")
    with VERROU_ESPACES:
        return E.juger_corrections(d["corrections"], doc_id=d.get("doc_id"), client=str(d.get("client") or "client"))



PAGE = """<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>GeoOCR : lire un document</title>
<style>body{font-family:Marianne,Arial,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#000}
h1{color:#292574;font-size:1.4rem}label{display:block;margin:.8rem 0 .3rem;font-weight:bold}textarea,input{width:100%;box-sizing:border-box}
textarea{height:12rem}button{margin-top:1rem;background:#ef7757;color:#000;border:0;padding:.6rem 1.2rem;font-weight:bold;cursor:pointer}
#etat{margin-top:1.2rem;white-space:pre-wrap}a{color:#292574}</style></head><body>
<h1>GeoOCR : lire un document</h1>
<p>Un texte, un PDF (avec ou sans couche texte) ou une image : GeoOCR y lit les lieux, leur identite et leur role, et rend une scene Atlas. Les pages sans texte sont lues par un service d'OCR.</p>
<form id="f"><label for="titre">Titre</label><input id="titre" name="titre">
<label for="fichier">Fichier (PDF, image ou .txt)</label><input id="fichier" name="fichier" type="file" accept=".pdf,.txt,.png,.jpg,.jpeg,.tif,.tiff,.webp">
<label for="texte">ou texte</label><textarea id="texte" name="texte"></textarea><button type="submit">Lire</button></form>
<div id="etat" role="status" aria-live="polite"></div>
<script>
const ATLAS = __ATLAS__;
const etat = document.getElementById("etat");
document.getElementById("f").onsubmit = async (ev) => {
  ev.preventDefault();
  const fic = document.getElementById("fichier").files[0], titre = document.getElementById("titre").value;
  let r;
  if (fic) { const fd = new FormData(); fd.append("fichier", fic); fd.append("titre", titre); r = await fetch("lectures", {method: "POST", body: fd}); }
  else r = await fetch("lectures", {method: "POST", headers: {"content-type": "application/json"},
                                    body: JSON.stringify({titre, texte: document.getElementById("texte").value})});
  let d = await r.json();
  if (!r.ok && r.status !== 202) { etat.textContent = "Erreur : " + (d.detail || r.status); return; }
  while (d.etat === "attente" || d.etat === "en_cours") {
    etat.textContent = "Lecture " + d.etat.replace("_", " ") + "...";
    await new Promise(t => setTimeout(t, 3000)); d = await (await fetch("lectures/" + d.id)).json();
  }
  if (d.etat !== "fait") { etat.textContent = "Echec de la lecture : " + (d.erreur || ""); return; }
  const scene = new URL("lectures/" + d.id + "/scene.json", location.href).href;
  etat.innerHTML = "";
  const p = document.createElement("p"); p.textContent = d.lieux + " lieux lus en " + Math.round(d.compilation_s + d.export_s) + " s. ";
  const a = document.createElement("a"); a.href = ATLAS ? ATLAS + "?scene=" + encodeURIComponent(scene) : scene;
  a.textContent = ATLAS ? "Ouvrir la carte dans Atlas" : "Scene Atlas (JSON)"; a.target = "_blank"; p.appendChild(a);
  const g = document.createElement("a"); g.href = "lectures/" + d.id + "/geofacts"; g.textContent = " Geofacts"; g.target = "_blank";
  p.appendChild(document.createTextNode(" | ")); p.appendChild(g); etat.appendChild(p);
};
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def accueil():
    return PAGE.replace("__ATLAS__", json.dumps(ATLAS))

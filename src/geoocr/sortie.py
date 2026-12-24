"""Contrats de sortie de GeoOCR : construire et valider les enregistrements.

Contrats (contrats/*.schema.json, JSON Schema 2020-12) :
  fait/0.1       tronc commun de decrire et de lire (= Fact de l'ancien Geomind)
  geofact/0.2    un fait lu dans un document : fait/0.1 + document, ancrage, mention, roles, identite, citation
  relation/0.1   relation entre lieux enoncee dans un document, verifiee sur les geometries
  parcours/0.1   plan d'un document lu dans l'enchainement de ses motifs
  document/0.1   document normalise (pages, blocs, mots situes)

Fichiers d'un export au contrat (export/geofacts/) :
  geofacts.jsonl.gz     geofact/0.2, une ligne par mention ; geometrie rangee une fois par lieu dans lieux.geojson.gz
  lieux.geojson.gz      un Feature par lieu, id = cible.uri
  relations.jsonl.gz    relation/0.1
  parcours.jsonl.gz     parcours/0.1
  document.json         document/0.1 (document lu seul)
"""
import functools
import gzip
import json
import math
import re
from pathlib import Path

from . import __version__
from .chemins import PAQUET

MOTEUR = f"geoocr {__version__}"
CONTRATS = {"fait/0.1": "fait-0.1", "geofact/0.2": "geofact-0.2", "relation/0.1": "relation-0.1",
            "parcours/0.1": "parcours-0.1", "document/0.1": "document-0.1", "savoir/0.1": "savoir-0.1"}
FICHIERS = {"geofacts.jsonl.gz": "geofact/0.2", "relations.jsonl.gz": "relation/0.1", "parcours.jsonl.gz": "parcours/0.1",
            "document.json": "document/0.1", "savoirs.jsonl.gz": "savoir/0.1"}
URI_DOCUMENT_DEFAUT = "document:{code}"


@functools.cache
def schema(contrat):
    """Schema JSON d'un contrat (fait/0.1, geofact/0.2...)."""
    return json.loads((PAQUET / "contrats" / f"{CONTRATS[contrat]}.schema.json").read_text())


@functools.cache
def validateur(contrat):
    from jsonschema import Draft202012Validator
    s = schema(contrat)
    Draft202012Validator.check_schema(s)
    return Draft202012Validator(s)


def erreurs(enregistrement, contrat=None):
    """Ecarts d'un enregistrement a son contrat (celui qu'il declare, a defaut) : [] s'il est conforme."""
    contrat = contrat or enregistrement.get("contrat")
    if contrat not in CONTRATS:
        return [f"contrat inconnu : {contrat!r}"]
    return [f"{'/'.join(map(str, e.absolute_path)) or '.'} : {e.message}" for e in validateur(contrat).iter_errors(enregistrement)]


def lire_fichier(chemin):
    """Enregistrements d'un fichier de sortie : jsonl(.gz) ligne a ligne, json entier (un objet ou une liste)."""
    chemin = Path(chemin)
    ouvrir = (lambda: gzip.open(chemin, "rt", encoding="utf-8")) if chemin.suffix == ".gz" else (lambda: open(chemin, encoding="utf-8"))
    with ouvrir() as h:
        if chemin.name.endswith((".jsonl", ".jsonl.gz")):
            for l in h:
                if l.strip():
                    yield json.loads(l)
        else:
            o = json.load(h)
            yield from (o if isinstance(o, list) else [o])


def valider_fichier(chemin, contrat=None, max_erreurs=20):
    """{"enregistrements", "non_conformes", "erreurs": [...]} pour un fichier de sortie."""
    chemin = Path(chemin)
    contrat = contrat or FICHIERS.get(chemin.name)
    n = nc = 0
    exemples = []
    for e in lire_fichier(chemin):
        n += 1
        ers = erreurs(e, contrat)
        if ers:
            nc += 1
            if len(exemples) < max_erreurs:
                exemples.append({"rang": n, "erreurs": ers[:5]})
    return {"fichier": chemin.name, "contrat": contrat, "enregistrements": n, "non_conformes": nc, "erreurs": exemples}


# ------------------------------------------------------------------ construction
def _nombre(x):
    """float ou None (NaN et absent -> None)."""
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) else x


def _texte(x):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    s = str(x)
    return s or None


def separateur_identites(referentiels):
    """Decoupe d'une liste « ref:code|ref:code » : un code BAN contient lui-meme « | » (ban:voie:<insee>|<nom>), on ne coupe
    que devant un referentiel connu."""
    alt = "|".join(re.escape(r) for r in sorted(referentiels, key=len, reverse=True))
    rx = re.compile(rf"\|(?=(?:{alt}):)")
    return lambda s: [x for x in rx.split(str(s or "")) if x] if s and str(s) != "nan" else []


def cible(uri, referentiel, code, entite, communes, facettes):
    """Cible d'un geofact : le lieu, avec son centroide et son emprise (la geometrie est rangee a part)."""
    return {"uri": uri, "referentiel": referentiel, "code": str(code), "type": entite.get("type"), "nature": entite.get("nature") or None,
            "libelle": entite.get("label"), "centroide": entite.get("_centroide"), "emprise": entite.get("_emprise"),
            "communes": [c for c in str(communes or "").split("|") if c and c != "nan"], "facettes": list(facettes)}


def geofact(mention, assertion, cible_, relation, document, source, provenance, page, morceau_client, separer, cadre=None,
            extraction=None, morceaux_client=None):
    """Un geofact/0.2 depuis une mention (ligne de c.geofacts) et son assertion (ligne de c.geofacts.documents).

    relation : relation de l'assertion (etudie, localise, mentionne...) -> predicat document_<relation> ;
    document : {uri, id, titre} ; source : {referentiel, millesime, autorite, licence, adresse} ;
    provenance : {lecture, extraction, empreinte_document} (moteur et version ajoutes ici) ;
    cadre : cadre de la mention dans sa page, quand la couche texte le donne ; extraction : celle de sa page, qui l'emporte
    sur celle de l'espace ; morceaux_client : tous les morceaux du client qui contiennent la mention, quand le client a donne
    les siens (morceau_client est alors le premier)."""
    m, a = mention, assertion
    return {
        "contrat": "geofact/0.2", "id": str(m.id), "assertion": str(a.id),
        "cible": cible_,
        "predicat": f"document_{relation}",
        "valeur": {"libelle": document.get("titre") or document["id"], "code": document["id"], "uri": document["uri"]},
        "source": source,
        "validite": {"debut": None, "fin": None},
        "confiance": _nombre(a.confiance), "statut": str(a.statut), "couche": _texte(a.couche_carte), "methode": "lu",
        **({"mentions_assertion": int(a.mentions_role)} if getattr(a, "mentions_role", None) is not None else {}),
        "provenance": {"moteur": MOTEUR, "version": _texte(m.version), **provenance,
                       **({"extraction": extraction} if extraction else {})},
        "document": document,
        "ancrage": {"page": int(page) if page is not None else None, "passage": int(m.passage), "debut": int(m.debut), "fin": int(m.fin),
                    "cadre": cadre, "morceau_client": _texte(morceau_client),
                    **({"morceaux_client": list(morceaux_client)} if morceaux_client is not None else {})},
        "mention": {"forme": _texte(getattr(m, "forme", None)), "motif": str(m.motif), "categorie": _texte(m.categorie),
                    "statut": _texte(m.statut), "confiance": _nombre(m.confiance)},
        "roles": {"role_passage": str(m.role_passage), "genre": _texte(m.genre), "role_lieu": str(a.role_lieu),
                  "role_mention": _texte(m.role_lieu), "raison_role": _texte(m.raison_role), "couche_carte": str(a.couche_carte)},
        "identite": {"candidats": separer(m.candidats), "ambigu": bool(m.ambigu), "convergence": _texte(m.convergence),
                     "appuis": [x for x in str(m.appuis or "").split("|") if x and x != "nan"],
                     "source": _texte(getattr(m, "source_identite", None)) or "lecture",
                     "decision": _texte(getattr(m, "decision_identite", None)), "raison": _texte(getattr(m, "raison_identite", None)),
                     **({"controle_code": str(m.controle_code)} if _texte(getattr(m, "controle_code", None)) else {})},
        "citation": str(m.citation or ""),
    }


def passages_situes(chemin):
    """passage -> (extraction de sa page {methode, service, modele}, mots du passage) depuis un document normalise
    (document/0.1) ; {} si le fichier n'existe pas (espace d'un corpus, dont le client fait l'extraction)."""
    chemin = Path(chemin)
    if not chemin.exists():
        return {}
    doc = json.loads(chemin.read_text())
    out = {}
    for p in doc.get("pages", []):
        if p.get("methode") not in ("couche_texte", "ocr", "vision", "texte"):
            continue
        ex = {"methode": p["methode"], "service": p.get("service"), "modele": p.get("modele")}
        for b in p.get("blocs", []):
            if b.get("passage") is not None:
                # un bloc qui a sa propre provenance (figure lue par la vision) la garde
                exb = {"methode": b["methode"], "service": b.get("service"), "modele": b.get("modele")} if b.get("methode") else ex
                out[int(b["passage"])] = (exb, b.get("mots") or [])
    return out


def cadre_mention(mots, debut, fin):
    """Union des cadres des mots que recouvre [debut, fin) ; None si aucun de ces mots n'a de cadre."""
    c = None
    for m in mots:
        if m["fin"] > debut and m["debut"] < fin and m.get("cadre"):
            x = m["cadre"]
            c = list(x) if c is None else [min(c[0], x[0]), min(c[1], x[1]), max(c[2], x[2]), max(c[3], x[3])]
    return c


def relation(r, document_uri, sujet, objet, objet_2, page, version):
    """Une relation/0.1 depuis une ligne de c.sequences.relations (apres verification sur les geometries de l'export)."""
    return {"contrat": "relation/0.1", "document": document_uri, "sujet": sujet, "predicat": str(r.predicat), "objet": objet,
            "objet_2": objet_2 or None, "expression": str(r.expression), "phrase": str(r.phrase), "verdict": str(r.verdict),
            "mesure": _texte(r.mesure), "representation": _texte(r.representation),
            "identite_sujet_contredite": bool(r.identite_sujet_contredite),
            "ancrage": {"page": int(page) if page is not None else None, "passage": int(r.passage)},
            "provenance": {"moteur": MOTEUR, "version": version}}


def parcours(document_uri, segments, version):
    """Un parcours/0.1 : segments = [{fonction, passages, page_debut, page_fin}] dans l'ordre du document."""
    return {"contrat": "parcours/0.1", "document": document_uri, "segments": segments, "provenance": {"moteur": MOTEUR, "version": version}}


def lieu(entite, geometrie_geojson):
    """Feature de lieux.geojson.gz : un lieu, sa geometrie (ou null), id = uri."""
    return {"type": "Feature", "id": entite["id"], "geometry": json.loads(geometrie_geojson) if geometrie_geojson else None,
            "properties": {"uri": entite["id"], "libelle": entite.get("label"), "type": entite.get("type"),
                           "nature": entite.get("nature") or None, "code": str(entite.get("code"))}}

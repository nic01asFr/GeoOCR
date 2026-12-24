"""Commande geoocr.

    geoocr lire FICHIER [--titre T] [--id N] [--dossier D] [--sortie S] [--formats jsonl geojson atlas] [--sans-envoi]
    geoocr ingerer FICHIER [--titre T] [--id N] [--sortie document.json] [--sans-envoi]
    geoocr espace creer DOSSIER --base BASE --corpus ID [--nom N] [--uri-document MODELE] [--sans-apprentissage] [--petit-corpus]
    geoocr espace creer DOSSIER [--nom N]                 (espace par documents : chacun lu seul, relu s'il change)
    geoocr espace etat|compiler|exporter DOSSIER [--cibles ...]
    geoocr espace ajouter DOSSIER FICHIER... [--sans-envoi] | retirer DOSSIER CLE... | changements DOSSIER [--depuis V]
    geoocr espace creer DOSSIER --base BASE --corpus ID --savoirs   (l'espace apprend aussi ses savoirs publiables)
    geoocr espace juger DOSSIER GEOFACT --verdict juste|partiel|ambigu|faux --auteur A [--correction JSON] [--non-valide]
    geoocr espace jugements DOSSIER | publier DOSSIER [--vers D] [--client C]
    geoocr savoirs fusionner PUBLICATION... --vers D [--decisions FICHIER]
    geoocr registre etat|compiler [CIBLES ...]
    geoocr donnees installer PAQUET[==VERSION]... [--depuis DEPOT] [--remplacer]
    geoocr donnees lister [--depuis DEPOT] | verifier [PAQUET...] | retirer PAQUET
    geoocr donnees construire PAQUET... --vers DOSSIER [--version V]
    geoocr referentiel ajouter FICHIER [--id ID] [--nom COLONNE] [--code COLONNE] [--mot MOT]... [--table T] [--crs EPSG:N]
    geoocr referentiel lister | retirer ID | lire DOCUMENT [--avec ID]... [--zone O,S,E,N] [--sortie S.geojson]
    geoocr referentiel publier ID --vers DEPOT [--version V] [--producteur P]   (a installer ailleurs : donnees installer)
                                                          (fichiers de l'utilisateur ; aucun paquet de donnees requis)
    geoocr valider FICHIER... [--contrat geofact/0.2]
    geoocr contrats
    geoocr servir [--hote H] [--port P] [--espaces DOSSIER]   (service HTTP ; extra service : pip install geoocr[service])

Sortie : un resume JSON sur la sortie standard ; code retour 1 si une validation trouve un enregistrement non conforme, si
un paquet installe a des fichiers absents ou modifies, ou si une commande donnees echoue (message sur la sortie d'erreur).
DEPOT : un dossier, http(s)://..., hf://<organisation>/<jeu>[@revision], s3://<seau>/<prefixe> ; par defaut
GEOOCR_DEPOT_DONNEES.
"""
import argparse
import collections
import json
import subprocess
import sys

from . import __version__


def _imprimer(o):
    print(json.dumps(o, ensure_ascii=False, indent=1, default=str))


def _lire(o):
    from .api import lire
    from .donnees import DonneesAbsentes
    try:
        lecture = lire(o.fichier, titre=o.titre, id=o.id, dossier=o.dossier, envoi_permis=not o.sans_envoi)
    except DonneesAbsentes as e:
        print(f"geoocr lire : {e}", file=sys.stderr)
        return 1
    ecrits = lecture.ecrire(o.sortie, o.formats) if o.sortie else []
    _imprimer({**lecture.resume, "geofacts": len(lecture.lieux), "relations": len(lecture.relations),
               "parcours": len(lecture.parcours), "dossier": str(lecture.dossier), "ecrits": [str(f) for f in ecrits]})
    return 0


def _ingerer(o):
    from .api import ingerer
    doc = ingerer(o.fichier, titre=o.titre, id=o.id, envoi_permis=not o.sans_envoi)
    if o.sortie:
        with open(o.sortie, "w") as f:
            json.dump(doc, f, ensure_ascii=False)
    pages = doc["pages"]
    _imprimer({"document": doc["id"], "titre": doc["titre"], "pages": len(pages),
               "methodes": {m: sum(1 for p in pages if p["methode"] == m) for m in sorted({p["methode"] for p in pages})},
               "pages_a_extraire": [p["numero"] for p in pages if p.get("a_extraire")],
               "ocr": doc["metadonnees"].get("ocr"), "vision": doc["metadonnees"].get("vision"), "sortie": o.sortie})
    return 0


def _espace(o):
    from .api import Espace
    from .lecteur import Lecteur
    if o.action == "creer":
        e = Espace.creer(o.dossier, base=o.base, corpus=o.corpus, nom=o.nom, apprend=not o.sans_apprentissage,
                         uri_document=o.uri_document, gazetteer="texte" if o.petit_corpus else None, savoirs=o.savoirs)
        _imprimer({"espace": str(e.dossier), "config": e.config})
        return 0
    e = Espace.ouvrir(o.dossier)
    journal = lambda m: print(m, file=sys.stderr)
    if o.action == "etat":
        if e.par_documents:
            _imprimer({"version": e.changements()["version"], "documents": e.documents()})
        else:
            print(e.etat())
    elif o.action == "compiler":
        if e.par_documents:
            with Lecteur() as L:
                _imprimer(e._documents("compiler").compiler(lecteur=L, journal=journal))
        else:
            print(e.compiler(o.cibles or None)[-4000:])
    elif o.action == "exporter":
        r = e.exporter()
        _imprimer(r if e.par_documents else
                  {k: v for k, v in (e.manifeste() or {}).items() if k in ("documents", "assertions", "geofacts_0_2", "contrats", "fichiers_octets")})
    elif o.action == "ajouter":
        with Lecteur() as L:
            _imprimer(e.ajouter(o.elements, lecteur=L, envoi_permis=not o.sans_envoi, journal=journal))
    elif o.action == "retirer":
        _imprimer(e.retirer(o.elements))
    elif o.action == "changements":
        _imprimer(e.changements(o.depuis or 0))
    elif o.action == "juger":
        r = e.juger(o.elements[0], o.verdict, o.auteur, correction=json.loads(o.correction) if o.correction else None,
                    valide=not o.non_valide, commentaire=o.commentaire or "")
        _imprimer({k: r.get(k) for k in ("id", "verdict", "auteur", "valide_par", "objet", "correction", "deja")})
    elif o.action == "jugements":
        J = e.jugements()
        _imprimer({"jugements": len(J), "par_etat": dict(collections.Counter(x["etat"] for x in J)),
                   "par_verdict": dict(collections.Counter(x["verdict"] for x in J))})
    elif o.action == "publier":
        m = e.publier(vers=o.vers, client=o.client)
        _imprimer({"client": m["client"], "ensembles": {k: {x: y for x, y in v.items() if x not in ("colonnes", "types")}
                                                         for k, v in m["ensembles"].items()}})
    return 0


def _savoirs(o):
    from . import savoirs as SV
    m = SV.fusionner(o.publications, o.vers, decisions=SV.lire_decisions(o.decisions) if o.decisions else None)
    _imprimer({"clients": m["clients"], "bilan": {k: v["bilan"] for k, v in m["ensembles"].items()}, "tables": m["tables"]})
    return 0


def _registre(o):
    return subprocess.call([sys.executable, "-m", "geoocr.geomind_pilote", o.action, *o.cibles])


def _donnees(o):
    from . import donnees as DO
    try:
        if o.action == "installer":
            _imprimer(DO.installer(o.paquets, depot=o.depuis, remplacer=o.remplacer, journal=lambda m: print(m, file=sys.stderr)))
        elif o.action == "lister":
            r = {"registre": str(DO.REG), "installes": {n: {k: d[k] for k in ("version", "octets", "licences", "publiable", "installe_le")}
                                                         for n, d in DO.installes().items()}}
            depot = o.depuis or DO.variable("DEPOT_DONNEES")
            if depot: r["disponibles"] = DO.disponibles(depot)
            _imprimer(r)
        elif o.action == "verifier":
            r = DO.verifier(o.paquets or None)
            _imprimer(r)
            return 1 if any(x["absents"] or x["modifies"] for x in r.values()) else 0
        elif o.action == "retirer":
            if len(o.paquets) != 1: raise DO.ErreurPaquet("retirer : un paquet a la fois")
            _imprimer(DO.retirer(o.paquets[0]))
        elif o.action == "construire":
            if not o.vers: raise DO.ErreurPaquet("construire demande --vers DOSSIER")
            _imprimer(DO.construire(o.paquets, o.vers, version=o.version, journal=lambda m: print(m, file=sys.stderr)))
    except DO.ErreurPaquet as e:
        print(f"geoocr donnees {o.action} : {e}", file=sys.stderr)
        return 1
    return 0


def _valider(o):
    from . import sortie as S
    rapports = [S.valider_fichier(f, o.contrat) for f in o.fichiers]
    _imprimer(rapports)
    return 1 if any(r["non_conformes"] or not r["contrat"] for r in rapports) else 0


def _servir(o):
    import os
    try:
        import uvicorn
    except ImportError:
        print("geoocr servir : le service demande l'extra service (pip install 'geoocr[service]')", file=sys.stderr)
        return 1
    if o.espaces: os.environ["GEOOCR_SERVICE_ESPACES"] = o.espaces
    uvicorn.run("geoocr.service:app", host=o.hote, port=o.port, workers=1)
    return 0


def _cible_cli(texte):
    """« lon,lat », « ouest,sud,est,nord », un identifiant (insee:commune:13056) ou une adresse."""
    morceaux = texte.split(",")
    try:
        nombres = [float(x) for x in morceaux]
    except ValueError:
        return texte
    return tuple(nombres) if len(nombres) == 2 else nombres if len(nombres) == 4 else texte


def _decrire(o):
    from . import compat, description as D
    try:
        if o.commande == "decrire":
            d = D.decrire(_cible_cli(o.cible), couches=o.couches, budget=o.budget, reseau=not o.sans_reseau,
                          geometrie=o.geometrie)
            faits, extra = list(d), {"manques": list(d.manques), "tronques": d.tronque}
        elif o.commande == "geocoder":
            faits, extra = D.geocoder(o.cible, limite=o.limite, reseau=not o.sans_reseau), {}
        else:
            c = _cible_cli(o.cible)
            classes = D.plus_proches(c, o.predicat, k=o.k, rayon_km=o.rayon_km, reseau=not o.sans_reseau)
            faits, extra = [f for f, _ in classes], {"distances_km": [d for _, d in classes]}
    except ValueError as e:
        print(f"geoocr {o.commande} : {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        print(f"geoocr {o.commande} : {e} (geoocr donnees installer noyau)", file=sys.stderr)
        return 1
    if o.format == "fact": faits = [compat.fait_vers_fact(f) for f in faits]
    _imprimer({"faits": faits, **extra})
    return 0


def _referentiel(o):
    from . import referentiels_locaux as RL
    try:
        if o.action == "lister": r = RL.lister()
        elif o.action == "retirer": r = RL.retirer(o.cible)
        elif o.action == "publier": r = RL.publier(o.cible, o.vers, o.version, o.producteur)
        elif o.action == "ajouter":
            r = RL.ajouter(o.cible, o.id, o.libelle, o.nom, o.code, o.mot, o.table, o.crs, o.licence, o.remplacer)
        else:
            zone = tuple(float(x) for x in o.zone.split(",")) if o.zone else None
            d = RL.lire(o.cible, o.avec, zone, o.envoi)
            if o.sortie:
                with open(o.sortie, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
            r = {**d["document"], "objets": len(d["features"]), "mentions": sum(len(f["properties"]["mentions"]) for f in d["features"]),
                 "ambigus": sum(f["properties"]["ambigu"] for f in d["features"]), "ecrit": o.sortie,
                 "exemples": [f'p. {m["page"]} : {m["texte"]} -> {f["properties"]["nom"]} ({m["reconnu_par"]})'
                              for f in d["features"] for m in f["properties"]["mentions"][:1]][:15]}
    except RL.ReferentielInvalide as e:
        print(f"geoocr referentiel : {e}", file=sys.stderr)
        return 1
    _imprimer(r)
    return 0


def _contrats(_o):
    from . import sortie as S
    _imprimer({c: S.schema(c).get("title") for c in S.CONTRATS})
    return 0


def main(argv=None):
    a = argparse.ArgumentParser(prog="geoocr", description="Lire les lieux d'un document et les identifier dans les referentiels publics")
    a.add_argument("--version", action="version", version=f"geoocr {__version__}")
    sp = a.add_subparsers(dest="commande", required=True)

    p = sp.add_parser("lire", help="lire un document seul")
    p.add_argument("fichier"); p.add_argument("--titre"); p.add_argument("--id"); p.add_argument("--dossier")
    p.add_argument("--sortie", help="dossier ou copier la lecture")
    p.add_argument("--formats", nargs="+", default=["jsonl", "geojson", "atlas"], choices=["jsonl", "geojson", "atlas"])
    p.add_argument("--sans-envoi", action="store_true", help="ne transmettre aucune page a un service d'OCR")
    p.set_defaults(f=_lire)

    p = sp.add_parser("ingerer", help="extraire un document (document/0.1) sans le lire")
    p.add_argument("fichier"); p.add_argument("--titre"); p.add_argument("--id")
    p.add_argument("--sortie", help="fichier document.json a ecrire")
    p.add_argument("--sans-envoi", action="store_true", help="ne transmettre aucune page a un service d'OCR")
    p.set_defaults(f=_ingerer)

    p = sp.add_parser("espace", help="espace de lecture d'un corpus, ou par documents")
    p.add_argument("action", choices=["creer", "etat", "compiler", "exporter", "ajouter", "retirer", "changements", "juger",
                                      "jugements", "publier"])
    p.add_argument("dossier"); p.add_argument("elements", nargs="*", help="ajouter : fichiers ; retirer : cles ; juger : geofact")
    p.add_argument("--savoirs", action="store_true", help="creer : l'espace apprend aussi ses savoirs publiables")
    p.add_argument("--verdict", choices=["juste", "partiel", "ambigu", "faux"]); p.add_argument("--auteur")
    p.add_argument("--correction", help="juger : JSON {uri | point: [lon, lat] | commune | description}")
    p.add_argument("--non-valide", action="store_true", help="juger : jugement d'un proposeur automatique (sans effet sur l'export)")
    p.add_argument("--commentaire"); p.add_argument("--vers", help="publier : dossier de la publication")
    p.add_argument("--client", help="publier : nom du client (defaut : nom de l'espace)")
    p.add_argument("--depuis", help="changements : depuis cette version"); p.add_argument("--sans-envoi", action="store_true")
    p.add_argument("--base"); p.add_argument("--corpus"); p.add_argument("--nom"); p.add_argument("--uri-document")
    p.add_argument("--sans-apprentissage", action="store_true"); p.add_argument("--cibles", nargs="*")
    p.add_argument("--petit-corpus", action="store_true", help="index interroges cle par cle (gazetteer texte)")
    p.set_defaults(f=_espace)

    p = sp.add_parser("savoirs", help="savoirs publies par des clients : fusion")
    p.add_argument("action", choices=["fusionner"]); p.add_argument("publications", nargs="+")
    p.add_argument("--vers", required=True); p.add_argument("--decisions", help="decisions sur des savoirs a juger (JSONL)")
    p.set_defaults(f=_savoirs)

    p = sp.add_parser("registre", help="registre de GeoOCR (GEOOCR_REGISTRE)")
    p.add_argument("action", choices=["etat", "compiler"]); p.add_argument("cibles", nargs="*")
    p.set_defaults(f=_registre)

    p = sp.add_parser("donnees", help="paquets de donnees du registre (installer, lister, verifier, retirer, construire)")
    p.add_argument("action", choices=["installer", "lister", "verifier", "retirer", "construire"])
    p.add_argument("paquets", nargs="*"); p.add_argument("--depuis", help="depot de paquets")
    p.add_argument("--remplacer", action="store_true", help="remplacer des fichiers du registre qui n'appartiennent a aucun paquet")
    p.add_argument("--vers", help="construire : dossier du depot ecrit"); p.add_argument("--version")
    p.set_defaults(f=_donnees)

    p = sp.add_parser("referentiel", help="referentiels de l'utilisateur : ajouter un fichier, lire un document avec")
    p.add_argument("action", choices=["ajouter", "lister", "retirer", "lire", "publier"])
    p.add_argument("cible", nargs="?", help="ajouter : fichier ; retirer : identifiant ; lire : document")
    p.add_argument("--id", help="identifiant (defaut : nom du fichier)"); p.add_argument("--libelle", help="type d'objet affiche")
    p.add_argument("--nom", help="colonne du nom"); p.add_argument("--code", help="colonne du code ecrit dans les documents")
    p.add_argument("--mot", action="append", default=[], help="mot ecrit a cote du nom, ou avant le code, dans les textes (repetable)")
    p.add_argument("--table", help="table (DuckDB) ou couche (GeoPackage)"); p.add_argument("--crs", help="projection si le fichier ne la dit pas")
    p.add_argument("--licence", default=""); p.add_argument("--remplacer", action="store_true")
    p.add_argument("--avec", action="append", help="lire : referentiel a utiliser (repetable ; defaut : tous)")
    p.add_argument("--zone", help="lire : ouest,sud,est,nord, pour departager les homonymes"); p.add_argument("--sortie", help="lire : fichier GeoJSON")
    p.add_argument("--envoi", action="store_true", help="lire : permettre l'envoi des pages sans texte au service d'OCR")
    p.add_argument("--vers", help="publier : dossier du depot"); p.add_argument("--version", default="0.1.0")
    p.add_argument("--producteur", default="", help="publier : qui produit ces donnees")
    p.set_defaults(f=_referentiel)

    p = sp.add_parser("decrire", help="ce qu'il y a en un lieu (fait/0.1)")
    p.add_argument("cible", help="lon,lat ; ouest,sud,est,nord ; insee:commune:CODE ; ou une adresse")
    p.add_argument("--couches", nargs="+", choices=["admin", "adresse", "cadastre", "urbanisme", "risques", "topo", "bati",
                                                    "immobilier", "transport", "economie"])
    p.add_argument("--geometrie", action="store_true", help="contours et traces des objets interroges")
    p.add_argument("--budget", type=int, help="taille maximale de la reponse, en jetons estimes")
    p.add_argument("--sans-reseau", action="store_true", help="referentiels compiles et cache seulement")
    p.add_argument("--format", choices=["fait", "fact"], default="fait", help="fact : format de l'ancien Geomind")
    p.set_defaults(f=_decrire)

    p = sp.add_parser("geocoder", help="adresse -> faits adresse (Base Adresse Nationale)")
    p.add_argument("cible", metavar="adresse"); p.add_argument("--limite", type=int, default=1)
    p.add_argument("--sans-reseau", action="store_true"); p.add_argument("--format", choices=["fait", "fact"], default="fait")
    p.set_defaults(f=_decrire)

    p = sp.add_parser("plus-proches", help="les faits les plus proches d'un point")
    p.add_argument("cible", help="lon,lat ou une adresse"); p.add_argument("--predicat", choices=sorted(
        ["commune", "departement", "region", "epci", "arret_tc", "equipement", "parcelle", "troncon_route", "zone_urba"]))
    p.add_argument("-k", type=int, default=5); p.add_argument("--rayon-km", type=float, default=5.0)
    p.add_argument("--sans-reseau", action="store_true"); p.add_argument("--format", choices=["fait", "fact"], default="fait")
    p.set_defaults(f=_decrire)

    p = sp.add_parser("valider", help="valider des fichiers de sortie contre leur contrat")
    p.add_argument("fichiers", nargs="+"); p.add_argument("--contrat")
    p.set_defaults(f=_valider)

    p = sp.add_parser("contrats", help="lister les contrats")
    p.set_defaults(f=_contrats)

    p = sp.add_parser("servir", help="service HTTP (lectures, espaces servis, contrats)")
    p.add_argument("--hote", default="127.0.0.1"); p.add_argument("--port", type=int, default=8790)
    p.add_argument("--espaces", help="dossier des espaces servis (un sous-dossier par espace)")
    p.set_defaults(f=_servir)

    o = a.parse_args(argv)
    if o.commande == "espace" and o.action == "creer" and bool(o.base) != bool(o.corpus):
        a.error("espace creer : --base et --corpus vont ensemble (sans les deux : espace par documents)")
    if o.commande == "espace" and o.action in ("ajouter", "retirer") and not o.elements:
        a.error(f"espace {o.action} demande au moins un element")
    if o.commande == "espace" and o.action == "juger" and (len(o.elements) != 1 or not o.verdict or not o.auteur):
        a.error("espace juger demande un geofact, --verdict et --auteur")
    if o.commande == "referentiel" and o.action != "lister" and not o.cible:
        a.error(f"referentiel {o.action} demande une cible")
    if o.commande == "referentiel" and o.action == "publier" and not o.vers:
        a.error("referentiel publier demande --vers")
    if o.commande == "donnees" and o.action in ("installer", "construire", "retirer") and not o.paquets:
        a.error(f"donnees {o.action} demande au moins un paquet")
    return o.f(o)


if __name__ == "__main__":
    sys.exit(main())

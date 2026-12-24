"""Espace par documents : chaque document est lu seul, garde avec son empreinte, et n'est relu que si lui ou les versions changent.

Un espace « par documents » (espace.json : mode = documents) ne compile pas un corpus entier : chaque document est lu seul
(lire_document.py), dans documents/<id>/, avec les savoirs figes du registre (apprend = false). Ses resultats ne dependent que
de lui et des versions : ajouter un document ne relit pas les autres. Les savoirs se reapprennent par lot, a part (§ 11 du
cadrage) ; entre deux lots, les documents sont lus avec la version figee publiee dans le registre.

Versions (cle_lecture) : la version de GeoOCR, le contenu de son code, de ses declarations et de ses contrats, les paquets
installes et les manifestes des index du registre. Un document dont l'empreinte et la cle n'ont pas change n'est pas relu ;
apres un changement de version, compiler() relit les documents et changements() dit lesquels ont des resultats differents.

Fichiers de l'espace :
- etat.json : {version, documents: {cle: {id, empreinte, cle_lecture, empreinte_resultats, version_lecture,
  version_resultats, titre, lieux}}} ; cle = identifiant du document chez le client ;
- versions.jsonl : une ligne par version, en ajout seul (operation, documents lus, modifies, retires) ;
- documents/<id>/ : l'espace du document (lire_document.preparer) et extraction.json.gz, son extraction (relue sans OCR) ;
- export/geofacts/ : les resultats de tous les documents reunis (exporter).
"""
import datetime
import gzip
import hashlib
import json
import os
import shutil
from pathlib import Path

from .chemins import PAQUET, REG

MODE = "documents"
FICHIERS_RESULTATS = ("geofacts.jsonl.gz", "relations.jsonl.gz", "parcours.jsonl.gz")
_memo_code = {}


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _empreinte_code():
    """Empreinte du contenu du package (code, declarations, contrats), recalculee seulement si un fichier a change de date."""
    fichiers = sorted(f for f in PAQUET.rglob("*") if f.is_file() and f.suffix in (".py", ".json") and "__pycache__" not in f.parts)
    sig = tuple((str(f), f.stat().st_mtime_ns, f.stat().st_size) for f in fichiers)
    if _memo_code.get("sig") != sig:
        h = hashlib.sha256()
        for f in fichiers:
            h.update(str(f.relative_to(PAQUET)).encode()); h.update(_sha(f.read_bytes()).encode())
        _memo_code.update(sig=sig, empreinte=h.hexdigest())
    return _memo_code["empreinte"]


def cle_lecture(registre=None):
    """Cle des versions dont depend la lecture d'un document : GeoOCR (version et contenu), paquets installes, manifestes des
    index du registre. Deux lectures d'un meme document sous la meme cle donnent les memes resultats."""
    from . import __version__
    reg = Path(registre or REG)
    manifestes = sorted((f.name, json.loads(f.read_text()).get("empreinte")) for f in (reg / "index").glob("*.manifeste.json"))
    paquets = (reg / "paquets.json").read_text() if (reg / "paquets.json").exists() else None
    return _sha(json.dumps([__version__, _empreinte_code(), paquets, manifestes]).encode())[:16]


def empreinte_resultats(export):
    """Empreinte des resultats d'une lecture : geofacts, relations et parcours, sans leur provenance (version du code, qui
    change sans que les resultats changent) ; lignes triees."""
    h = hashlib.sha256()
    for n in FICHIERS_RESULTATS:
        f = Path(export) / n
        lignes = []
        if f.exists():
            with gzip.open(f, "rt", encoding="utf-8") as e:
                for l in e:
                    if l.strip():
                        o = json.loads(l); o.pop("provenance", None)
                        lignes.append(json.dumps(o, sort_keys=True, ensure_ascii=False))
        h.update(n.encode())
        for l in sorted(lignes):
            h.update(l.encode()); h.update(b"\n")
    return h.hexdigest()[:16]


def identifiant(cle):
    """Identifiant du document pour la chaine de lecture (un nombre) : la cle du client si elle en est un, sinon un nombre
    tire de son empreinte."""
    cle = str(cle)
    return cle if cle.isdigit() else str(900000000 + int(_sha(cle.encode())[:12], 16) % 99999999)


def _empreinte_fichier(source):
    """SHA-256 d'un fichier source (l'empreinte que l'ingestion lui donne), None pour un texte ou des pages."""
    from .ingestion import SUFFIXES
    if isinstance(source, os.PathLike) or (isinstance(source, str) and "\n" not in source):
        p = Path(source)
        if p.suffix.lower() in SUFFIXES and p.is_file():
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for bloc in iter(lambda: f.read(1 << 20), b""):
                    h.update(bloc)
            return h.hexdigest()
    return None


def _empreinte_morceaux(morceaux):
    return None if morceaux is None else _sha(json.dumps(morceaux, sort_keys=True, ensure_ascii=False).encode())[:16]


def _maintenant():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


class Documents:
    """Un espace par documents ouvert : son etat, ses documents, ses versions."""

    def __init__(self, dossier):
        self.dossier = Path(dossier)
        f = self.dossier / "etat.json"
        self.etat = json.loads(f.read_text()) if f.exists() else {"version": 0, "documents": {}}

    # -------------------------------------------------------------- etat
    def _ecrire_etat(self):
        tmp = self.dossier / f"etat.json.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(self.etat, ensure_ascii=False, indent=1))
        os.replace(tmp, self.dossier / "etat.json")

    def _nouvelle_version(self, operation, lus, modifies, retires, inchanges):
        if not (lus or retires or modifies):
            return self.etat["version"]
        self.etat["version"] += 1
        with open(self.dossier / "versions.jsonl", "a") as f:
            f.write(json.dumps({"version": self.etat["version"], "date": _maintenant(), "operation": operation,
                                "cle_lecture": cle_lecture(), "lus": lus, "modifies": modifies, "retires": retires,
                                "inchanges": len(inchanges)}, ensure_ascii=False) + "\n")
        return self.etat["version"]

    def versions(self):
        f = self.dossier / "versions.jsonl"
        return [json.loads(l) for l in open(f)] if f.exists() else []

    def dossier_document(self, cle):
        return self.dossier / "documents" / self.etat["documents"][cle]["id"]

    # -------------------------------------------------------------- lecture
    def _lire(self, cle, extraction, metadonnees, morceaux, lecteur, delai, version):
        """Lit un document (extraction de l'ingestion) dans documents/<id>/ et met son etat a jour ; rend True si ses
        resultats ont change."""
        from . import lire_document as LD
        id_ = identifiant(cle)
        D = self.dossier / "documents" / id_
        if D.exists() and not (D / "document.json").exists():
            shutil.rmtree(D)
        LD.preparer_extraction(extraction, id_, self.dossier / "documents", metadonnees=metadonnees, morceaux=morceaux)
        with gzip.open(D / "extraction.json.gz", "wt", encoding="utf-8") as f:
            json.dump({"extraction": extraction, "metadonnees": metadonnees, "morceaux": morceaux}, f, ensure_ascii=False)
        resume = LD.lire(D, delai=delai, lecteur=lecteur)
        avant = self.etat["documents"].get(cle, {})
        resultats = empreinte_resultats(D / "export" / "geofacts")
        modifie = resultats != avant.get("empreinte_resultats")
        self.etat["documents"][cle] = {
            "id": id_, "empreinte": extraction["empreinte"], "cle_lecture": cle_lecture(), "empreinte_resultats": resultats,
            "version_lecture": version, "version_resultats": version if modifie else avant.get("version_resultats", version),
            "titre": extraction["titre"], "lieux": resume.get("lieux", 0), "morceaux": _empreinte_morceaux(morceaux),
            "envoi_permis": bool((metadonnees or {}).get("envoi_permis", True)),
            "titre_demande": avant.get("titre_demande"), "lu_le": _maintenant()}
        return modifie

    def ajouter(self, documents, lecteur=None, envoi_permis=True, delai=3600, journal=print):
        """Ajoute ou met a jour des documents. Chacun est un chemin, ou {cle | id, source | pages | texte, titre, morceaux,
        envoi_permis}. Un document deja lu, d'empreinte et de cle de lecture inchangees, n'est pas relu."""
        from .api import _entree
        version = self.etat["version"] + 1
        cle_courante = cle_lecture()
        lus, modifies, inchanges = [], [], []
        for doc in documents:
            d = doc if isinstance(doc, dict) else {"source": doc}
            source = d.get("source") or {k: d[k] for k in ("pages", "texte", "titre") if k in d}
            permis = bool(d.get("envoi_permis", envoi_permis))
            # un fichier se reconnait a son empreinte (celle que l'ingestion lui donne) sans etre extrait
            empreinte = _empreinte_fichier(source)
            extraction = None if empreinte else _entree(source, d.get("titre"), permis)
            empreinte = empreinte or extraction["empreinte"]
            cle = str(d.get("cle") or d.get("id") or empreinte[:16])
            connu = self.etat["documents"].get(cle)
            if connu and connu["empreinte"] == empreinte and connu["cle_lecture"] == cle_courante \
                    and connu.get("morceaux") == _empreinte_morceaux(d.get("morceaux")) \
                    and connu.get("envoi_permis", True) == permis and connu.get("titre_demande") == d.get("titre") \
                    and (self.dossier_document(cle) / "export" / "geofacts").exists():
                inchanges.append(cle); journal(f"{cle} : inchange, non relu")
                continue
            extraction = extraction or _entree(source, d.get("titre"), permis)
            modifie = self._lire(cle, extraction, {"envoi_permis": permis}, d.get("morceaux"), lecteur, delai, version)
            self.etat["documents"][cle]["titre_demande"] = d.get("titre")
            lus.append(cle)
            if modifie:
                modifies.append(cle)
            journal(f"{cle} : lu ({self.etat['documents'][cle]['lieux']} lieux{', resultats modifies' if modifie else ''})")
            self._ecrire_etat()
        v = self._nouvelle_version("ajouter", lus, modifies, [], inchanges)
        self._ecrire_etat()
        return {"version": v, "lus": lus, "modifies": modifies, "inchanges": inchanges}

    def retirer(self, cles):
        """Retire des documents de l'espace (leur dossier et leur etat) ; une cle inconnue est ignoree."""
        retires = []
        for cle in map(str, cles):
            if cle in self.etat["documents"]:
                shutil.rmtree(self.dossier_document(cle), ignore_errors=True)
                del self.etat["documents"][cle]
                retires.append(cle)
        v = self._nouvelle_version("retirer", [], [], retires, [])
        self._ecrire_etat()
        return {"version": v, "retires": retires}

    def compiler(self, lecteur=None, delai=3600, journal=print):
        """Relit les documents lus sous une autre cle de lecture (code, declarations ou registre changes), depuis leur
        extraction gardee (sans OCR) ; les autres ne sont pas relus."""
        version = self.etat["version"] + 1
        cle_courante = cle_lecture()
        lus, modifies, inchanges = [], [], []
        for cle, e in sorted(self.etat["documents"].items()):
            if e["cle_lecture"] == cle_courante:
                inchanges.append(cle); continue
            with gzip.open(self.dossier_document(cle) / "extraction.json.gz", "rt", encoding="utf-8") as f:
                x = json.load(f)
            if self._lire(cle, x["extraction"], x["metadonnees"], x["morceaux"], lecteur, delai, version):
                modifies.append(cle)
            lus.append(cle)
            journal(f"{cle} : relu{', resultats modifies' if cle in modifies else ''}")
            self._ecrire_etat()
        v = self._nouvelle_version("compiler", lus, modifies, [], inchanges)
        self._ecrire_etat()
        return {"version": v, "lus": lus, "modifies": modifies, "inchanges": inchanges}

    def cle_du_document(self, id_):
        """Cle d'un document de l'espace, depuis son identifiant (document.id d'un geofact)."""
        for cle, e in self.etat["documents"].items():
            if e["id"] == str(id_): return cle
        raise KeyError(f"document {id_} absent de l'espace")

    def juger(self, cle, objet, verdict, auteur, correction=None, valide=True, commentaire="", origine=None, contexte=None):
        """Inscrit un jugement dans le journal du document (documents/<id>/journal), l'applique a son export, et ouvre une
        version « juger » si ses resultats en changent (changements le cite alors). Rend l'entree du journal."""
        from . import espaces as ES, journal as JR
        precedent = ES.ESPACE
        D = self.dossier_document(cle)
        ES.basculer(D)
        try:
            e = JR.juger(objet, verdict, auteur, correction=correction, valide=valide, commentaire=commentaire,
                         origine=origine, contexte=contexte)
            JR.reappliquer(D / "export" / "geofacts")
        finally:
            ES.basculer(precedent)
        resultats = empreinte_resultats(D / "export" / "geofacts")
        if resultats != self.etat["documents"][cle]["empreinte_resultats"]:
            v = self._nouvelle_version("juger", [], [cle], [], [])
            self.etat["documents"][cle].update({"empreinte_resultats": resultats, "version_resultats": v})
            self._ecrire_etat()
        return e

    def changements(self, depuis=0):
        """Documents dont les resultats ont change apres la version depuis (modifies : ajoutes compris), et ceux retires
        depuis : ce qu'un client reindexe."""
        depuis = int(str(depuis).lstrip("v") or 0)
        modifies = sorted(c for c, e in self.etat["documents"].items() if e["version_resultats"] > depuis)
        retires = sorted({c for v in self.versions() if v["version"] > depuis for c in v["retires"]} - set(self.etat["documents"]))
        return {"version": self.etat["version"], "depuis": depuis, "modifies": modifies, "retires": retires}

    # -------------------------------------------------------------- export
    def exporter(self):
        """Reunit les resultats de tous les documents dans export/geofacts : geofacts, relations et parcours (par document,
        dans l'ordre des cles), lieux (un par identifiant), manifeste."""
        X = self.dossier / "export" / "geofacts"
        tmp = X.parent / (X.name + ".nouveau")
        shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
        comptes = {n: 0 for n in FICHIERS_RESULTATS}
        lieux = {}
        for n in FICHIERS_RESULTATS:
            with gzip.open(tmp / n, "wt", encoding="utf-8") as sortie:
                for cle in sorted(self.etat["documents"]):
                    f = self.dossier_document(cle) / "export" / "geofacts" / n
                    if f.exists():
                        with gzip.open(f, "rt", encoding="utf-8") as e:
                            for l in e:
                                if l.strip():
                                    sortie.write(l if l.endswith("\n") else l + "\n"); comptes[n] += 1
        for cle in sorted(self.etat["documents"]):
            f = self.dossier_document(cle) / "export" / "geofacts" / "lieux.geojson.gz"
            if f.exists():
                with gzip.open(f, "rt", encoding="utf-8") as e:
                    for ft in json.load(e)["features"]:
                        lieux.setdefault(ft["id"], ft)
        with gzip.open(tmp / "lieux.geojson.gz", "wt", encoding="utf-8") as s:
            json.dump({"type": "FeatureCollection", "features": [lieux[k] for k in sorted(lieux)]}, s, ensure_ascii=False)
        manifeste = {"mode": MODE, "version": self.etat["version"], "documents": len(self.etat["documents"]),
                     "lieux": len(lieux), "lignes": comptes, "exporte_le": _maintenant()}
        (tmp / "manifeste.json").write_text(json.dumps(manifeste, ensure_ascii=False, indent=1))
        shutil.rmtree(X, ignore_errors=True)
        tmp.rename(X)
        return manifeste

"""API publique de GeoOCR : lire un document, ouvrir un espace de lecture.

    import geoocr
    lecture = geoocr.lire("rapport.pdf")                 # ou un texte, une liste de pages, {"titre", "pages"}
    lecture.lieux, lecture.relations, lecture.parcours, lecture.document, lecture.pages_a_extraire
    lecture.ecrire("sortie/", formats=["jsonl", "geojson", "atlas"])

    espace = geoocr.Espace.ouvrir("mon_espace/")       # ou Espace.creer(dossier, base=..., corpus=...)
    espace.compiler(); espace.exporter()
    for g in espace.lieux(): ...                         # geofact/0.2

    espace = geoocr.Espace.creer("mes_documents/")      # espace par documents (incremental.py)
    with geoocr.Lecteur() as L:
        espace.ajouter(["a.pdf", {"cle": "b", "source": "b.pdf", "morceaux": [...]}], lecteur=L)   # seuls les nouveaux sont lus
    espace.changements(depuis=3); espace.retirer(["b"]); espace.exporter()

La lecture et la compilation tournent dans un processus a part, dans le contexte de l'espace (GEOOCR_ESPACE) : le contexte
d'un espace est fixe a l'import des modules du moteur, et un programme peut ainsi ouvrir plusieurs espaces.
Un fichier passe par l'ingestion (couche texte, OCR par service des pages sans texte) ; envoi_permis=False garde le
document sur la machine : seule sa couche texte est lue. geoocr.ingerer(fichier) rend le document normalise sans le lire.
Un Lecteur (lecteur.py) garde le moteur et les index du registre en memoire d'un document a l'autre. Un espace juge ses
lieux (juger, juger_corrections) et publie ses savoirs (publier) ; fusionner_savoirs reunit les publications des clients.
Le service HTTP (service.py, geoocr servir) donne le meme acces a un client qui n'est pas ecrit en Python.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import sortie as S
from .chemins import PAQUET, REG

from .ingestion import SUFFIXES
from .lecteur import Lecteur


def _lignes(chemin):
    if not Path(chemin).exists():
        return []
    return list(S.lire_fichier(chemin))


def _executer(dossier, code, delai):
    """Execute du code python du moteur dans le contexte de l'espace dossier ; rend (code retour, sortie)."""
    env = dict(os.environ, GEOOCR_ESPACE=str(dossier), GEOMIND_ESPACE=str(dossier),
               PYTHONPATH=os.pathsep.join(p for p in (str(PAQUET.parent), os.environ.get("PYTHONPATH", "")) if p))
    r = subprocess.run([sys.executable, "-c", code], cwd=str(dossier), env=env, capture_output=True, text=True, timeout=delai)
    return r.returncode, r.stdout + r.stderr


class Lecture:
    """Resultat de la lecture d'un document : geofacts (geofact/0.2), relations (relation/0.1), parcours (parcours/0.1),
    document normalise (document/0.1), pages a extraire, scene Atlas."""

    def __init__(self, dossier):
        self.dossier = Path(dossier)
        X = self.dossier / "export" / "geofacts"
        self.document = json.loads((self.dossier / "document.json").read_text()) if (self.dossier / "document.json").exists() else None
        self.lieux = _lignes(X / "geofacts.jsonl.gz")
        self.relations = _lignes(X / "relations.jsonl.gz")
        self.parcours = _lignes(X / "parcours.jsonl.gz")
        r = self.dossier / "resume.json"
        self.resume = json.loads(r.read_text()) if r.exists() else {}
        self.pages_a_extraire = self.resume.get("pages_a_extraire") or [
            p["numero"] for p in (self.document or {}).get("pages", []) if p["methode"] == "a_extraire"]

    def __repr__(self):
        titre = (self.document or {}).get("titre", self.dossier.name)
        return f"Lecture({titre!r}, lieux={len(self.lieux)}, relations={len(self.relations)}, pages_a_extraire={len(self.pages_a_extraire)})"

    @property
    def scene(self):
        """Scene Atlas (Scene Manifest 0.2.2), None si le document n'a pas ete lu (aucune page de texte)."""
        f = self.dossier / "scene.json"
        return json.loads(f.read_text()) if f.exists() else None

    def ecrire(self, dossier, formats=("jsonl", "geojson", "atlas")):
        """Copie la lecture dans dossier : jsonl (geofacts, relations, parcours, document), geojson (lieux), atlas (scene) ;
        rend la liste des fichiers ecrits."""
        dossier = Path(dossier); dossier.mkdir(parents=True, exist_ok=True)
        X = self.dossier / "export" / "geofacts"
        voulus = {"jsonl": ["geofacts.jsonl.gz", "relations.jsonl.gz", "parcours.jsonl.gz"], "geojson": ["lieux.geojson.gz"]}
        ecrits = []
        for fmt in formats:
            if fmt not in ("jsonl", "geojson", "atlas"):
                raise ValueError(f"format inconnu : {fmt!r} (jsonl, geojson, atlas)")
            for n in voulus.get(fmt, []):
                if (X / n).exists():
                    shutil.copyfile(X / n, dossier / n); ecrits.append(dossier / n)
            if fmt == "jsonl" and self.document is not None:
                (dossier / "document.json").write_text(json.dumps(self.document, ensure_ascii=False)); ecrits.append(dossier / "document.json")
            if fmt == "atlas" and (self.dossier / "scene.json").exists():
                shutil.copyfile(self.dossier / "scene.json", dossier / "scene.json"); ecrits.append(dossier / "scene.json")
        return ecrits


def _entree(source, titre, envoi_permis=True):
    """Extraction d'une source : chemin de fichier (ingestion), texte, liste de pages ou {titre, pages | texte}."""
    from . import ingestion
    from . import lire_document as LD
    if isinstance(source, os.PathLike) or (isinstance(source, str) and "\n" not in source and Path(source).suffix.lower() in SUFFIXES):
        f = Path(source)
        if not f.exists():
            raise FileNotFoundError(f)
        return LD.entree(f, titre, envoi_permis=envoi_permis)
    if isinstance(source, dict):
        return ingestion.depuis_textes(source.get("pages") or [source["texte"]], titre or source.get("titre"))
    if isinstance(source, (list, tuple)) and all(isinstance(p, str) for p in source):
        return ingestion.depuis_textes(source, titre)
    if isinstance(source, str):
        return ingestion.depuis_textes(source.split("\f"), titre)
    raise TypeError("source attendue : chemin de fichier (.pdf, image, .txt, .json), texte, liste de pages ou {titre, pages}")


def fusionner_savoirs(publications, vers, decisions=None):
    """Fusionne les savoirs publies par plusieurs clients (savoirs.py) : comptes additionnes, contradictions a juger, regles
    declarees gardees. Rend le manifeste de la fusion."""
    from . import savoirs as SV
    return SV.fusionner(publications, vers, decisions=decisions)


def ingerer(source, titre=None, id=None, envoi_permis=True):
    """Document normalise (document/0.1) d'une source, sans la lire : pages, methode de chaque page, mots situes."""
    from . import lire_document as LD
    return LD.document_de_extraction(_entree(source, titre, envoi_permis), id, {"envoi_permis": bool(envoi_permis)})


def lire(source, titre=None, id=None, dossier=None, envoi_permis=True, delai=3600, lecteur=None, morceaux=None):
    """Lit un document seul et rend sa Lecture.

    source : chemin (.pdf, image, .txt, .json {titre, pages | texte}), texte, liste de pages ou dict ;
    id : identifiant du document chez le client (sinon empreinte du texte) ; dossier : ou garder la lecture (GEOOCR_LECTURES) ;
    envoi_permis : une page sans texte peut-elle partir a un service d'OCR (sinon elle reste a extraire) ;
    lecteur : un Lecteur ouvert, qui garde le moteur et les index en memoire d'un document a l'autre ;
    morceaux : les morceaux du client ([{id, page, debut, fin} | {id, texte, page?}]) : chaque lieu est rattache aux morceaux
    qui le contiennent (ancrage.morceau_client, ancrage.morceaux_client)."""
    from . import lire_document as LD
    X = _entree(source, titre, envoi_permis)
    D = LD.preparer_extraction(X, id, dossier, metadonnees={"envoi_permis": bool(envoi_permis)}, morceaux=morceaux)
    LD.lire(D, delai=delai, lecteur=lecteur)
    return Lecture(D)


class Espace:
    """Espace de lecture d'un corpus : un dossier (espace.json, declarations, index, journal, export)."""

    def __init__(self, dossier):
        self.dossier = Path(dossier).resolve()
        if not (self.dossier / "espace.json").exists():
            raise FileNotFoundError(f"pas d'espace de lecture dans {self.dossier} (espace.json absent)")

    def __repr__(self):
        return f"Espace({self.config.get('nom', self.dossier.name)!r}, {self.dossier})"

    @classmethod
    def ouvrir(cls, dossier):
        return cls(dossier)

    @classmethod
    def creer(cls, dossier, base=None, corpus=None, nom=None, titre=None, apprend=True, uri_document=None, source=None,
              extraction=None, gazetteer=None, savoirs=False):
        """Cree un espace sur un corpus (base DuckDB : tables livrables et chunks, contrat des espaces de lecture) et ecrit sa
        chaine de lecture jusqu'aux sequences de motifs. source : {autorite, licence} ; extraction : {methode, service, modele} ;
        gazetteer=\"texte\" pour un petit corpus (index interroges cle par cle au lieu d'etre charges) ; savoirs=True :
        l'espace apprend aussi les savoirs qu'il peut publier (cles de lecture, patrons, grammaire interrogee, enchainements ;
        savoirs.py), au lieu de lire ceux du registre.
        Sans base ni corpus : un espace par documents (incremental.py), ou chaque document est lu seul avec les savoirs figes
        du registre et n'est relu que si lui ou les versions changent."""
        from . import ecrire_declarations as ED
        D = Path(dossier).resolve()
        if (D / "espace.json").exists():
            raise FileExistsError(f"un espace existe deja dans {D}")
        if base is None and corpus is None:
            from . import incremental as INC
            for sous in ("documents", "export", "out"):
                (D / sous).mkdir(parents=True, exist_ok=True)
            (D / "espace.json").write_text(json.dumps({"nom": nom or D.name, "titre": titre or nom or D.name, "mode": INC.MODE,
                                                       "geomind": str(REG), "apprend": False}, ensure_ascii=False, indent=1))
            return cls(D)
        if base is None or corpus is None:
            raise ValueError("un espace sur un corpus demande base et corpus ; sans les deux, l'espace est par documents")
        if savoirs and not apprend:
            raise ValueError("savoirs=True demande un espace qui apprend (apprend=True)")
        for sous in ("declarations/ensembles", "index", "journal", "export", "out"):
            (D / sous).mkdir(parents=True, exist_ok=True)
        cfg = {"nom": nom or D.name, "titre": titre or nom or D.name, "geomind": str(REG), "corpus": corpus, "base": str(base),
               "apprend": bool(apprend)}
        if uri_document: cfg["uri_document"] = uri_document
        if source: cfg["source"] = source
        if extraction: cfg["extraction"] = extraction
        if gazetteer: cfg["gazetteer"] = gazetteer
        (D / "espace.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=1))
        decl = ED.source(corpus, titre or f"corpus {corpus}", "depot", f"base {base} (lecture seule)", None,
                         (source or {}).get("licence") or "a determiner par document", "ponctuel",
                         {"type": "requete", "valeur": "select count(*), max(livrable_id), string_agg(md5(text), '') from chunks"},
                         {"cle": "livrable_id", "espace": "geomind:document", "pivots": [], "validite": {}}, ED.AUCUNE,
                         operations=("decrire", "relier", "chercher"), note="corpus d'un espace de lecture (geoocr.Espace.creer)")
        decl["noms"] = [{"champ": "titre", "role": "principal"}]
        from .lire_document import CIBLE
        from . import savoirs as SV
        for e in [decl] + ED.lecture_pour(corpus, [CIBLE] + (list(SV.DEFINITIONS) if savoirs else [])):
            (D / "declarations" / "ensembles" / f"{e['id']}.json").write_text(json.dumps(e, ensure_ascii=False, indent=1))
        return cls(D)

    @property
    def config(self):
        return json.loads((self.dossier / "espace.json").read_text())

    @property
    def par_documents(self):
        return self.config.get("mode") == "documents"

    def _documents(self, operation):
        from . import incremental as INC
        if not self.par_documents:
            raise NotImplementedError(f"{operation} : espace sur un corpus (base DuckDB) ; ajouter, retirer et changements "
                                      "valent pour un espace par documents (Espace.creer sans base)")
        return INC.Documents(self.dossier)

    def ajouter(self, documents, lecteur=None, envoi_permis=True, delai=3600, journal=print):
        """Ajoute ou met a jour des documents (chemins, ou {cle, source | pages | texte, titre, morceaux, envoi_permis}) ; seuls
        les nouveaux et les modifies sont lus. Rend {version, lus, modifies, inchanges}."""
        return self._documents("ajouter").ajouter(documents, lecteur, envoi_permis, delai, journal)

    def retirer(self, cles):
        return self._documents("retirer").retirer(cles)

    def changements(self, depuis=0):
        """Documents dont les resultats ont change apres la version depuis, et documents retires depuis."""
        return self._documents("changements").changements(depuis)

    def juger(self, lieu, verdict, auteur, correction=None, valide=True, commentaire="", origine=None):
        """Jugement d'une personne (ou d'un proposeur automatique, valide=False) sur un lieu lu : un geofact/0.2 ou son
        identifiant dans l'export. verdict : juste, partiel, ambigu ou faux ; correction : {uri | point: [lon, lat] | commune |
        description}. Le jugement entre au journal de l'espace (ajout seul), s'applique a l'export (statut verifie, exclu ou
        a_verifier ; le geofact porte ses jugements) et compte pour les savoirs publies (accords, desaccords). Rend l'entree."""
        from . import espaces as ES, journal as JR
        g = lieu if isinstance(lieu, dict) else self._geofact(str(lieu))
        objet, contexte = JR.objet_du_geofact(g)
        if self.par_documents:
            docs = self._documents("juger")
            return docs.juger(docs.cle_du_document(g["document"]["id"]), objet, verdict, auteur, correction=correction,
                              valide=valide, commentaire=commentaire, origine=origine, contexte=contexte)
        precedent = ES.ESPACE
        ES.basculer(self.dossier)
        try:
            e = JR.juger(objet, verdict, auteur, correction=correction, valide=valide, commentaire=commentaire,
                         origine=origine, contexte=contexte)
            if (self.export / "geofacts.jsonl.gz").exists(): JR.reappliquer(self.export)
            return e
        finally:
            ES.basculer(precedent)

    def juger_corrections(self, corrections, doc_id=None, client="client"):
        """Corrections d'un client au format du client (compat.jugements_de_corrections) jugees dans l'espace. Une correction
        de commune qui ne se rattache a aucun lieu exporte vise un lieu manque : dans un espace sur un corpus, elle juge la
        mention de c.lecture du morceau (chunk_id) dont le motif est cette commune (rejetee a tort : faux, avec la correction).
        Dans un espace par documents, doc_id (la cle du document) limite le rattachement a ce document.
        Rend {jugements, mentions_rejetees, non_rattachees}."""
        from . import compat as CP, espaces as ES, journal as JR, normalisation as V
        if not self.par_documents:
            lieux = list(self.lieux())
        else:
            # espace par documents : les morceaux d'un client ne sont uniques que dans leur document (doc_id = cle)
            docs = self.documents()
            if doc_id is not None and str(doc_id) not in docs:
                return {"jugements": [], "mentions_rejetees": [],
                        "non_rattachees": [{"correction": c, "raison": f"document inconnu : {doc_id}"} for c in corrections]}
            choisis = [docs[str(doc_id)]] if doc_id is not None else list(docs.values())
            lieux = [g for e in choisis
                     for g in S.lire_fichier(self.dossier / "documents" / e["id"] / "export" / "geofacts" / "geofacts.jsonl.gz")]
        r = CP.jugements_de_corrections(corrections, lieux, doc_id=doc_id, client=client)
        faits = [self.juger(j["lieu"], j["verdict"], j["auteur"], correction=j["correction"], origine=j["origine"])
                 for j in r["jugements"]]
        manques, restent = [], []
        for x in r["non_rattachees"]:
            c = x["correction"]
            if self.par_documents or c.get("correction_type") != "commune" or not x["raison"].startswith("aucun lieu"):
                restent.append(x); continue
            import duckdb
            precedent = ES.ESPACE
            ES.basculer(self.dossier)
            try:
                con = duckdb.connect(ES.base_corpus(), read_only=True)
                passages = [p for (p,) in con.execute("select rowid from chunks where chunk_id = ?", [c["chunk_id"]]).fetchall()]
                con.close()
                motif = V.norm(c["corrected_value"])
                L = JR.lecture(passages)
                L = L[(L.motif == motif) & (L.statut != "retenu")]
                if not len(L):
                    restent.append(x); continue
                for m in L.itertuples():
                    manques.append(JR.juger({"passage": m.passage, "debut": m.debut, "fin": m.fin, "motif": m.motif}, "faux",
                                            c.get("contributor_id") or client, correction={"commune": str(c["corrected_value"])},
                                            origine={"client": client, "doc_id": doc_id, "chunk_id": c["chunk_id"],
                                                     "correction_type": "commune", "contributor_id": c.get("contributor_id")},
                                            commentaire=f"lieu manque : mention {m.statut} ({m.raison})"))
            finally:
                ES.basculer(precedent)
        return {"jugements": faits, "mentions_rejetees": manques, "non_rattachees": restent}

    def _geofact(self, id_):
        exports = [self.export] if not self.par_documents else \
            [self.dossier / "documents" / e["id"] / "export" / "geofacts" for e in self.documents().values()]
        for x in exports:
            if (x / "geofacts.jsonl.gz").exists():
                for g in S.lire_fichier(x / "geofacts.jsonl.gz"):
                    if g["id"] == id_: return g
        raise KeyError(f"geofact {id_} absent de l'export")

    def jugements(self):
        """Entrees du journal des jugements de l'espace, avec leur etat (valide, rejoue, a_revoir, orphelin)."""
        from . import espaces as ES, journal as JR
        dossiers = [self.dossier] if not self.par_documents else \
            [self.dossier / "documents" / e["id"] for e in self.documents().values()]
        precedent, out = ES.ESPACE, []
        try:
            for D in dossiers:
                ES.basculer(D)
                if JR.FICHIER.exists(): out += [{**e, "etat": st} for e, st in JR.etats()]
        finally:
            ES.basculer(precedent)
        return out

    def publier(self, vers=None, client=None):
        """Publie les savoirs de l'espace (savoir/0.1, au moins 5 documents par savoir, sans identifiant de document) dans
        vers (defaut export/savoirs). Rend le manifeste."""
        from . import savoirs as SV
        if self.par_documents:
            raise NotImplementedError("publier : un espace par documents lit avec les savoirs du registre, il n'en apprend pas")
        return SV.publier(self.dossier, vers=vers, client=client)

    def documents(self):
        """Etat des documents d'un espace par documents : {cle: {id, empreinte, version_resultats, lieux, ...}}."""
        return self._documents("documents").etat["documents"]

    def _lancer(self, code, journal, delai):
        rc, sortie = _executer(self.dossier, code, delai)
        (self.dossier / "out").mkdir(exist_ok=True)
        (self.dossier / "out" / journal).write_text(sortie)
        if rc != 0:
            raise RuntimeError(f"{code} : echec ({rc}), voir {self.dossier / 'out' / journal}")
        return sortie

    def etat(self, delai=600):
        """Etat des ensembles de l'espace (a jour, perimes, absents), tel que l'affiche geomind_pilote etat."""
        return self._lancer("from geoocr import geomind_pilote as G; G.etat()", "etat.log", delai)

    def compiler(self, cibles=None, delai=6 * 3600, lecteur=None):
        """Compile les ensembles perimes de l'espace, puis rejoue le journal. cibles : seulement ces ensembles, s'ils sont
        perimes ; leurs entrees doivent etre a jour. Erreur si un ensemble echoue ou est saute faute d'entree.
        Espace par documents : relit les documents lus sous d'autres versions, et eux seuls."""
        if self.par_documents:
            return self._documents("compiler").compiler(lecteur=lecteur, delai=delai)
        sortie = self._lancer(f"from geoocr import geomind_pilote as G; G.compiler({list(cibles) if cibles else None!r})",
                              "compiler.log", delai)
        echecs = [l for l in sortie.splitlines() if l.startswith("ECHEC ") or "entree en echec" in l]
        if echecs:
            raise RuntimeError(f"compilation incomplete ({len(echecs)}) : {echecs[0]} ; voir {self.dossier / 'out' / 'compiler.log'}")
        return sortie

    def exporter(self, territoires=True, delai=6 * 3600):
        """Ecrit export/geofacts : formats de l'ecosysteme et fichiers au contrat (geofact/0.2, relation/0.1, parcours/0.1) ;
        territoires : puis le rattachement des lieux aux territoires qui les contiennent (exporter_territoires), que l'export
        remplace avec le reste du dossier."""
        if self.par_documents:
            return self._documents("exporter").exporter()
        sortie = self._lancer("from geoocr import exporter_geofacts as X; X.main()", "exporter.log", delai)
        if territoires:
            sortie += self._lancer("from geoocr import exporter_territoires as T; T.main()", "exporter_territoires.log", delai)
        return sortie

    @property
    def export(self):
        return self.dossier / "export" / "geofacts"

    def lieux(self):
        """Geofacts (geofact/0.2) du dernier export, un par mention."""
        return S.lire_fichier(self.export / "geofacts.jsonl.gz")

    def relations(self):
        return S.lire_fichier(self.export / "relations.jsonl.gz")

    def parcours(self):
        return S.lire_fichier(self.export / "parcours.jsonl.gz")

    def manifeste(self):
        f = self.export / "manifeste.json"
        return json.loads(f.read_text()) if f.exists() else None

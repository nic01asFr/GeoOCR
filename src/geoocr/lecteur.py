"""Lecteur : un processus qui garde le moteur et les index du registre en memoire, et lit des documents successifs.

Lire un document seul compile sa chaine de lecture puis l'exporte, chacun dans un processus neuf qui recharge les index du
registre : le temps d'un document part surtout la. Un Lecteur les charge une fois, pour tous les documents qu'il lit :

    with geoocr.Lecteur() as L:
        for f in fichiers:
            geoocr.lire(f, lecteur=L)

Le processus du lecteur change d'espace a chaque document (espaces.basculer) et garde en memoire les fichiers du registre
(memoire.py), tant qu'ils ne changent pas ; ses resultats sont ceux d'une lecture en processus neufs, a l'identique
(tests/incremental). Un lecteur lit un document a la fois ; il se relance seul s'il s'est arrete.

    python3 -m geoocr.lecteur        processus du lecteur : une requete JSON par ligne sur l'entree, une reponse par ligne
"""
import contextlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from .chemins import PAQUET

ETAPES = {"compiler": ("from geoocr import geomind_pilote as G; G.compiler()", "lecture.log"),
          "exporter": ("from geoocr import exporter_geofacts as X; X.main()", "export.log")}


class ErreurLecteur(RuntimeError):
    pass


class Lecteur:
    """Client d'un processus lecteur. registre : celui du lecteur (GEOOCR_REGISTRE par defaut) ; journal : fichier ou le
    processus ecrit ce qui ne revient pas a un document (chargement, erreurs), sinon rien n'est garde."""

    def __init__(self, registre=None, journal=None):
        self.registre, self.journal = registre, journal
        self._p, self._reponses = None, None
        self.documents = 0

    def __enter__(self):
        self._demarrer()
        return self

    def __exit__(self, *exc):
        self.fermer()

    def __repr__(self):
        return f"Lecteur({'actif' if self.actif else 'arrete'}, documents={self.documents})"

    @property
    def actif(self):
        return self._p is not None and self._p.poll() is None

    def _demarrer(self, delai=600):
        if self.actif:
            return
        env = {k: v for k, v in os.environ.items() if k not in ("GEOOCR_ESPACE", "GEOMIND_ESPACE")}
        if self.registre:
            env["GEOOCR_REGISTRE"] = str(self.registre)
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(PAQUET.parent), env.get("PYTHONPATH", "")) if p)
        err = open(self.journal, "a") if self.journal else subprocess.DEVNULL
        self._p = subprocess.Popen([sys.executable, "-m", "geoocr.lecteur"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=err, text=True, env=env)
        if self.journal:
            err.close()
        self._reponses = queue.Queue()
        threading.Thread(target=self._ecouter, args=(self._p, self._reponses), daemon=True).start()
        pret = self._recevoir(delai)
        if not pret.get("pret"):
            raise ErreurLecteur(f"le lecteur n'a pas demarre : {pret}")

    @staticmethod
    def _ecouter(p, reponses):
        for ligne in p.stdout:
            reponses.put(json.loads(ligne))
        reponses.put(None)

    def _recevoir(self, delai):
        try:
            r = self._reponses.get(timeout=delai)
        except queue.Empty:
            self._arreter()
            raise ErreurLecteur(f"le lecteur n'a pas repondu en {delai} s : arrete")
        if r is None:
            self._arreter()
            raise ErreurLecteur("le processus du lecteur s'est arrete" + (f", voir {self.journal}" if self.journal else ""))
        return r

    def _arreter(self):
        if self._p is not None:
            if self._p.poll() is None:
                self._p.kill()
            self._p.wait()
        self._p = None

    def lire_espace(self, dossier, etapes=("compiler", "exporter"), delai=3600):
        """Compile puis exporte l'espace d'un document (lire_document.preparer) ; journaux dans <dossier>/lecture.log et
        export.log, comme une lecture en processus neufs. Rend {etape: duree en s, memoire: {...}}."""
        self._demarrer()
        self._p.stdin.write(json.dumps({"dossier": str(Path(dossier).resolve()), "etapes": list(etapes)}) + "\n")
        self._p.stdin.flush()
        r = self._recevoir(delai)
        if "erreur" in r:
            raise ErreurLecteur(r["erreur"])
        self.documents += 1
        return r

    def etat(self, delai=60):
        """Memoire du processus du lecteur : objets gardes, lectures depuis le disque et depuis la memoire, taille."""
        self._demarrer()
        self._p.stdin.write(json.dumps({"etat": True}) + "\n")
        self._p.stdin.flush()
        return self._recevoir(delai)

    def fermer(self):
        if self.actif:
            try:
                self._p.stdin.write(json.dumps({"fin": True}) + "\n")
                self._p.stdin.flush()
                self._p.wait(timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self._arreter()


# ------------------------------------------------------------------ processus du lecteur
@contextlib.contextmanager
def _vers(fichier):
    """Tout ce que le moteur ecrit (sorties standard et d'erreur, processus fils compris) va dans fichier."""
    sys.stdout.flush(); sys.stderr.flush()
    sauve = os.dup(1), os.dup(2)
    with open(fichier, "w") as f:
        os.dup2(f.fileno(), 1); os.dup2(f.fileno(), 2)
        try:
            yield
        finally:
            sys.stdout.flush(); sys.stderr.flush()
            os.dup2(sauve[0], 1); os.dup2(sauve[1], 2)
            os.close(sauve[0]); os.close(sauve[1])


def _taille_memoire():
    try:
        for l in open("/proc/self/status"):
            if l.startswith("VmRSS:"):
                return int(l.split()[1]) // 1024
    except OSError:
        return None


def _traiter(requete):
    from . import espaces as ES
    from . import memoire as ME
    if requete.get("etat"):
        return {**ME.etat(), "memoire_mo": _taille_memoire()}
    D = Path(requete["dossier"])
    ES.basculer(D)
    os.chdir(D)
    durees = {}
    try:
        for etape in requete["etapes"]:
            code, journal = ETAPES[etape]
            t = time.time()
            with _vers(D / journal):
                try:
                    exec(code, {})
                except SystemExit as e:
                    if e.code not in (None, 0):
                        raise ErreurLecteur(f"{etape} en echec ({e.code}) : voir {D / journal}")
                except Exception:
                    traceback.print_exc()
                    raise ErreurLecteur(f"{etape} en echec : voir {D / journal}")
            if etape == "compiler" and "ECHEC" in (D / journal).read_text():
                raise ErreurLecteur(f"compilation en echec : voir {D / journal}")
            durees[etape] = round(time.time() - t, 2)
    finally:
        ES.basculer(None)
    return {"durees": durees, "memoire": {**ME.etat(), "memoire_mo": _taille_memoire()}}


def _lire_garde(pilote):
    """geomind_pilote.lire, dont la table est gardee en memoire (memoire.py) quand elle est un index du registre. La fonction
    d'origine reste le texte dont les ensembles prennent l'empreinte (SOCLE) : le lecteur ne change aucun manifeste."""
    from . import memoire as ME

    def lire(id_, suffixe="", geo=False):
        p = pilote.IDX / f"{id_}{suffixe}.parquet"
        return ME.parquet_geo(p) if geo else ME.parquet(p)
    return lire


def main():
    # la sortie standard porte les reponses ; ce que le moteur ecrit hors d'un document va sur la sortie d'erreur
    reponses = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    from .chemins import REG
    from . import memoire as ME
    from . import geomind_pilote, exporter_geofacts  # noqa: F401 (le moteur, charge une fois)
    geomind_pilote.lire = _lire_garde(geomind_pilote)
    ME.activer([REG / "index", REG / "cache"])
    # la chaine compile plusieurs milliers de motifs (cles de lecture, referentiels nommes) : le cache de re (512 motifs)
    # les recompilerait a chaque document
    if hasattr(re, "_MAXCACHE"):
        re._MAXCACHE = max(re._MAXCACHE, 1 << 16)
    reponses.write(json.dumps({"pret": True, "registre": str(REG), "pid": os.getpid()}) + "\n")
    for ligne in sys.stdin:
        requete = json.loads(ligne)
        if requete.get("fin"):
            break
        try:
            r = _traiter(requete)
        except Exception as e:
            r = {"erreur": f"{type(e).__name__}: {e}"}
        reponses.write(json.dumps(r, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()

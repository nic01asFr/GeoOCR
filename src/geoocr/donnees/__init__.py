"""Paquets de donnees : construire depuis un registre compile, installer sur une machine, verifier, retirer.

Un depot de paquets est un dossier servi tel quel (dossier local, serveur HTTP, jeu de donnees Hugging Face, seau S3) :

    index.json                               {"format": "geoocr-depot/0.1", "paquets": {"noyau": ["0.1.0"], ...}}
    <nom>/<version>/paquet.json              manifeste du paquet
    <nom>/<version>/fichiers/<chemin>        fichiers, au chemin qu'ils ont dans le registre

Adresse d'un depot (--depuis, ou la variable GEOOCR_DEPOT_DONNEES) : un dossier, file://..., http(s)://...,
hf://<organisation>/<jeu>[@revision] (https://huggingface.co/datasets/...), s3://<seau>/<prefixe> (lu en HTTPS anonyme sur
GEOOCR_S3_ENDPOINT, par defaut https://s3.amazonaws.com).

Installer : le manifeste dit chaque fichier (octets, sha256) ; un fichier est telecharge dans <registre>/.paquets/partiel/,
verifie, puis mis en place ; une erreur ne laisse aucun fichier faux dans le registre, et une reprise garde ce qui est deja
verifie. Un fichier du registre qui differe et n'appartient a aucun paquet installe n'est jamais remplace sans --remplacer.
Le registre garde la liste des paquets installes (<registre>/paquets.json) et leurs manifestes (<registre>/.paquets/).

Ensembles installes : figes. Leurs sources brutes ne sont pas sur la machine ; geomind_pilote prend leur manifeste installe
pour attendu (comme un savoir publie). Un registre installe ne compile pas ce qu'aucun paquet n'apporte (hors_paquets), sauf
les ensembles de l'espace de lecture courant et ceux qu'on lui nomme.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .. import __version__
from ..chemins import PAQUET, REG, variable

FORMAT_PAQUET = "geoocr-paquet/0.1"
FORMAT_DEPOT = "geoocr-depot/0.1"
S3_ENDPOINT = "https://s3.amazonaws.com"
BLOC = 1 << 20


class ErreurPaquet(Exception):
    """Paquet introuvable, incompatible, corrompu, ou installation qui ecraserait des donnees locales."""


class DonneesAbsentes(ErreurPaquet):
    """Une donnee que la lecture demande n'est ni compilee ni installee."""


# ------------------------------------------------------------------ declarations, versions
def declarations():
    return json.load(open(PAQUET / "declarations" / "paquets.json"))


def serie(version):
    """Serie de compatibilite d'une version de geoocr : majeure.mineure (0.1.0.dev0 -> 0.1)."""
    return ".".join(re.findall(r"\d+", version)[:2])


def sha256(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(BLOC), b""):
            h.update(bloc)
    return h.hexdigest()


def _maintenant():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _ecrire_json(chemin, o):
    chemin = Path(chemin); chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(chemin.name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(o, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, chemin)


# ------------------------------------------------------------------ registre : paquets installes
def installes(reg=None):
    """{nom: {version, installe_le, depot, ensembles, octets, fichiers}} des paquets installes dans le registre."""
    p = Path(reg or REG) / "paquets.json"
    return json.load(open(p))["paquets"] if p.exists() else {}


_memo_ens = {}


def ensembles_installes(reg=None):
    """{ensemble: paquet} des ensembles figes par un paquet installe (lu une fois par etat du fichier)."""
    p = Path(reg or REG) / "paquets.json"
    if not p.exists(): return {}
    cle = (str(p), p.stat().st_mtime_ns)
    if cle not in _memo_ens:
        _memo_ens.clear()
        _memo_ens[cle] = {e: nom for nom, d in installes(reg).items() for e in d["ensembles"]}
    return _memo_ens[cle]


def hors_paquets(ens, figes, presents, propres=()):
    """Registre installe : ensembles qu'aucun paquet n'apporte et qui n'y sont pas compiles. Ils ne sont pas perimes : leurs
    sources ne sont pas sur la machine, et ce que les paquets servent n'en depend pas (les ensembles installes sont figes).
    propres : ensembles de l'espace de lecture courant, qui se compilent toujours ; un ensemble nomme a la compilation aussi
    (geomind_pilote compiler CIBLES)."""
    if not figes: return set()
    return {i for i in ens if i not in figes and i not in presents and i not in propres}


def manquants(ids, reg=None):
    """{ensemble: paquet qui l'apporte (ou None)} des ensembles dont le registre n'a pas le manifeste."""
    reg = Path(reg or REG)
    porte = {}
    for nom, d in declarations()["paquets"].items():
        for e in list(d["ensembles"]) + list(d.get("manifestes_seuls", {})): porte.setdefault(e, nom)
    return {i: porte.get(i) for i in sorted(ids) if not (reg / "index" / f"{i}.manifeste.json").exists()}


# ------------------------------------------------------------------ depot : adresses et lecture
def adresse(depot, chemin):
    """URL ou chemin local d'un fichier du depot."""
    depot = str(depot).rstrip("/")
    q = urllib.parse.quote(chemin)
    if depot.startswith("hf://"):
        jeu, _, rev = depot[len("hf://"):].partition("@")
        return f"https://huggingface.co/datasets/{jeu}/resolve/{rev or 'main'}/{q}"
    if depot.startswith("s3://"):
        return f"{(variable('S3_ENDPOINT') or S3_ENDPOINT).rstrip('/')}/{depot[len('s3://'):]}/{q}"
    if depot.startswith(("http://", "https://")):
        return f"{depot}/{q}"
    if depot.startswith("file://"):
        return str(Path(urllib.parse.unquote(urllib.parse.urlparse(depot).path)) / chemin)
    return str(Path(depot) / chemin)


def _distant(a): return a.startswith(("http://", "https://"))


def _ouvrir(a, delai=120):
    req = urllib.request.Request(a, headers={"User-Agent": f"geoocr/{__version__}"})
    return urllib.request.urlopen(req, timeout=delai)


def lire_json(depot, chemin):
    a = adresse(depot, chemin)
    try:
        if _distant(a):
            with _ouvrir(a) as r: return json.loads(r.read())
        return json.load(open(a))
    except (OSError, ValueError) as e:
        raise ErreurPaquet(f"{chemin} illisible dans le depot {depot} : {type(e).__name__} {e}") from e


def telecharger(depot, chemin, dest, octets, empreinte, essais=3):
    """Copie un fichier du depot vers dest en verifiant taille et sha256 ; dest n'existe qu'une fois verifie."""
    dest = Path(dest); dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".telechargement")
    a, derniere = adresse(depot, chemin), None
    for essai in range(essais):
        try:
            h, n = hashlib.sha256(), 0
            source = _ouvrir(a, delai=300) if _distant(a) else open(a, "rb")
            with source as r, open(tmp, "wb") as f:
                for bloc in iter(lambda: r.read(BLOC), b""):
                    h.update(bloc); f.write(bloc); n += len(bloc)
            if n != octets or h.hexdigest() != empreinte:
                raise ErreurPaquet(f"{chemin} : {n} octets, sha256 {h.hexdigest()[:16]} ; attendu {octets} octets, "
                                   f"sha256 {empreinte[:16]}")
            os.replace(tmp, dest)
            return
        except (OSError, ErreurPaquet) as e:
            derniere = e
            if tmp.exists(): tmp.unlink()
            if not _distant(a): break   # un fichier local ne change pas d'un essai a l'autre
            time.sleep(2 * (essai + 1))
    raise ErreurPaquet(f"{chemin} non telecharge depuis {depot} : {type(derniere).__name__} {derniere}")


def _resoudre(demandes, depot, catalogue):
    """[(nom, version)] dans l'ordre d'installation (paquets requis d'abord) ; nom ou nom==version."""
    idx = lire_json(depot, "index.json")
    if idx.get("format") != FORMAT_DEPOT:
        raise ErreurPaquet(f"depot {depot} : format {idx.get('format')!r}, attendu {FORMAT_DEPOT}")
    voulu, ordre = {}, []
    def ajouter(nom, version=None):
        if nom in voulu:
            if version and voulu[nom] != version: raise ErreurPaquet(f"{nom} demande en {voulu[nom]} et en {version}")
            return
        versions = idx["paquets"].get(nom)
        if not versions: raise ErreurPaquet(f"paquet {nom} absent du depot {depot} (disponibles : {sorted(idx['paquets'])})")
        v = version or max(versions, key=lambda x: [int(n) for n in re.findall(r"\d+", x)])
        if v not in versions: raise ErreurPaquet(f"{nom} {v} absent du depot (versions : {versions})")
        voulu[nom] = v
        for r in catalogue.get(nom, {}).get("requiert", []): ajouter(r)
        ordre.append((nom, v))
    for d in demandes:
        nom, _, v = d.partition("==")
        ajouter(nom, v or None)
    return ordre


PREFIXE_REFERENTIEL = "referentiel-"


def controler_chemins(nom, fichiers):
    """Un paquet n'ecrit que dans le registre ; un referentiel partage, que dans son propre dossier (referentiels/<id>/)."""
    permis = f"referentiels/{nom[len(PREFIXE_REFERENTIEL):]}/" if nom.startswith(PREFIXE_REFERENTIEL) else ""
    for f in fichiers:
        c = f["chemin"]
        if c.startswith("/") or "\\" in c or ":" in c or ".." in c.split("/") or not c.startswith(permis):
            raise ErreurPaquet(f"{nom} : chemin refuse ({c!r})")


# ------------------------------------------------------------------ installer, verifier, retirer
def installer(demandes, depot=None, reg=None, remplacer=False, journal=print):
    """Installe des paquets (et ceux qu'ils requierent) depuis un depot. Rend {nom: {version, fichiers, telecharges, octets}}."""
    depot = depot or variable("DEPOT_DONNEES")
    if not depot:
        raise ErreurPaquet("aucun depot de paquets : donner --depuis ou la variable GEOOCR_DEPOT_DONNEES")
    reg = Path(reg or REG); reg.mkdir(parents=True, exist_ok=True)
    catalogue = declarations()["paquets"]
    res = {}
    for nom, version in _resoudre(demandes, depot, catalogue):
        m = lire_json(depot, f"{nom}/{version}/paquet.json")
        if m.get("format") != FORMAT_PAQUET or m.get("nom") != nom or m.get("version") != version:
            raise ErreurPaquet(f"{nom} {version} : manifeste inattendu ({m.get('format')}, {m.get('nom')} {m.get('version')})")
        if m["geoocr"]["serie"] != serie(__version__):
            raise ErreurPaquet(f"{nom} {version} est construit pour geoocr {m['geoocr']['serie']} ; installe : {__version__}")
        controler_chemins(nom, m["fichiers"])
        deja = installes(reg)
        possedes = {f: n for n, d in deja.items() if n != nom for f in d["fichiers"]}
        a_prendre, conflits = [], []
        for f in m["fichiers"]:
            dest = reg / f["chemin"]
            if dest.exists():
                if dest.stat().st_size == f["octets"] and sha256(dest) == f["sha256"]: continue
                proprietaire = possedes.get(f["chemin"]) or (nom if nom in deja and f["chemin"] in deja[nom]["fichiers"] else None)
                if not proprietaire and not remplacer: conflits.append(f["chemin"])
            a_prendre.append(f)
        if conflits:
            raise ErreurPaquet(f"{nom} {version} remplacerait {len(conflits)} fichiers du registre qui n'appartiennent a aucun "
                               f"paquet (ex. {conflits[:3]}) : --remplacer pour les remplacer")
        partiel = reg / ".paquets" / "partiel" / f"{nom}-{version}"
        octets = sum(f["octets"] for f in a_prendre)
        journal(f"{nom} {version} : {len(a_prendre)} fichiers a prendre sur {len(m['fichiers'])}, {octets / 1e6:.1f} Mo")
        t0, faits = time.time(), 0
        for f in a_prendre:
            tmp = partiel / f["chemin"]
            if not (tmp.exists() and tmp.stat().st_size == f["octets"] and sha256(tmp) == f["sha256"]):
                telecharger(depot, f"{nom}/{version}/fichiers/{f['chemin']}", tmp, f["octets"], f["sha256"])
            faits += f["octets"]
            if faits and time.time() - t0 > 30:
                journal(f"  {faits / 1e6:.0f} / {octets / 1e6:.0f} Mo"); t0 = time.time()
        # tous verifies : mise en place (meme systeme de fichiers, renommage)
        for f in a_prendre:
            dest = reg / f["chemin"]; dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(partiel / f["chemin"], dest)
            if f.get("mtime"): os.utime(dest, (time.time(), f["mtime"]))
        shutil.rmtree(partiel, ignore_errors=True)
        _ecrire_json(reg / ".paquets" / f"{nom}.json", m)
        deja = installes(reg)
        deja[nom] = {"version": version, "installe_le": _maintenant(), "depot": str(depot), "ensembles": sorted(m["ensembles"]),
                     "octets": m["octets"], "fichiers": sorted(f["chemin"] for f in m["fichiers"]),
                     "licences": sorted(m["licences"]), "publiable": m["publication"]["publiable"]}
        _ecrire_json(reg / "paquets.json", {"format": "geoocr-registre-paquets/0.1", "paquets": deja})
        res[nom] = {"version": version, "fichiers": len(m["fichiers"]), "telecharges": len(a_prendre), "octets": octets}
    p = reg / ".paquets" / "partiel"
    if p.exists() and not any(p.iterdir()): p.rmdir()
    return res


def verifier(noms=None, reg=None, empreintes=True):
    """{nom: {version, fichiers, absents, modifies}} : chaque fichier installe compare a son manifeste."""
    reg = Path(reg or REG); res = {}
    for nom, d in installes(reg).items():
        if noms and nom not in noms: continue
        m = json.load(open(reg / ".paquets" / f"{nom}.json"))
        absents, modifies = [], []
        for f in m["fichiers"]:
            p = reg / f["chemin"]
            if not p.exists(): absents.append(f["chemin"])
            elif p.stat().st_size != f["octets"] or (empreintes and sha256(p) != f["sha256"]): modifies.append(f["chemin"])
        res[nom] = {"version": d["version"], "fichiers": len(m["fichiers"]), "absents": absents, "modifies": modifies}
    return res


def retirer(nom, reg=None):
    """Retire un paquet : ses fichiers (sauf ceux d'un autre paquet installe, et ceux modifies depuis, gardes et nommes)."""
    reg = Path(reg or REG); deja = installes(reg)
    if nom not in deja: raise ErreurPaquet(f"paquet {nom} non installe")
    catalogue = declarations()["paquets"]
    dependants = [n for n in deja if n != nom and nom in catalogue.get(n, {}).get("requiert", [])]
    if dependants: raise ErreurPaquet(f"{nom} est requis par {dependants} : les retirer d'abord")
    m = json.load(open(reg / ".paquets" / f"{nom}.json"))
    autres = {f for n, d in deja.items() if n != nom for f in d["fichiers"]}
    retires, gardes = 0, []
    for f in m["fichiers"]:
        p = reg / f["chemin"]
        if f["chemin"] in autres or not p.exists(): continue
        if p.stat().st_size != f["octets"] or sha256(p) != f["sha256"]: gardes.append(f["chemin"]); continue
        p.unlink(); retires += 1
    del deja[nom]
    _ecrire_json(reg / "paquets.json", {"format": "geoocr-registre-paquets/0.1", "paquets": deja})
    (reg / ".paquets" / f"{nom}.json").unlink()
    return {"paquet": nom, "retires": retires, "gardes_modifies": gardes}


def disponibles(depot):
    """{nom: [versions]} d'un depot."""
    idx = lire_json(depot, "index.json")
    return idx["paquets"]


from .construction import construire  # noqa: E402  (cote mainteneur, depuis un registre compile)

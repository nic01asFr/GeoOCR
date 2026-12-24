"""OCR par service : une image de page envoyee a un service compatible OpenAI (/chat/completions), son texte en retour.

- Les services sont declares dans regles.json (cle ingestion.ocr.services) : nom, adresse, variable qui porte la cle,
  modele, consigne (aucune pour un modele d'OCR, une consigne de transcription pour un modele de vision), limites.
- Repli : les services sont essayes dans l'ordre declare. Une erreur passagere (429, 5xx, delai depasse, reseau) est
  reessayee, puis la page passe au service suivant ; une erreur definitive (cle absente ou refusee, modele inconnu,
  requete refusee) ecarte le service pour tout le document. Sans service disponible, la page reste a extraire.
- Cache : le texte d'une page est garde par empreinte du document, numero de page, rendu et modele : une page n'est jamais
  payee deux fois. Le cache se range sous le registre (cache/ingestion/pages), ou sous GEOOCR_CACHE_INGESTION.
- La cle est lue dans l'environnement, jamais ecrite ni affichee.
- Le texte rendu (Markdown) est ramene a du texte : titres, emphases, images et tableaux mis a plat (texte_de_markdown).
"""
import base64
import hashlib
import html
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from ..chemins import REG, variable

AGENT = "geoocr/0.1"
CACHE = Path(variable("CACHE_INGESTION") or REG / "cache" / "ingestion" / "pages")


class ErreurDefinitive(RuntimeError):
    """Le service ne rendra rien pour ce document (cle, modele, requete refusee)."""


class ErreurPassagere(RuntimeError):
    """Le service peut repondre plus tard (quota, surcharge, reseau)."""


# ------------------------------------------------------------------ rendu
def rendre(page_pdfium, rendu):
    """Image d'une page PDF (pypdfium2) : (octets, type MIME)."""
    image = page_pdfium.render(scale=rendu["dpi"] / 72).to_pil()
    return encoder(image, rendu)


def encoder(image, rendu):
    """Image PIL -> (octets, type MIME) au format du rendu declare."""
    b = io.BytesIO()
    if rendu["format"] == "png":
        image.save(b, "PNG")
        return b.getvalue(), "image/png"
    image.convert("RGB").save(b, "JPEG", quality=rendu["qualite"])
    return b.getvalue(), "image/jpeg"


# ------------------------------------------------------------------ Markdown -> texte
_IMAGE = re.compile(r"!\[[^\]]*\](?:\([^)]*\))?")
_LIEN = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_TITRE = re.compile(r"^\s{0,3}#{1,6}\s*")
_PUCE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_EMPHASE = re.compile(r"(\*\*|__|\*|_)(?=\S)(.+?)(?<=\S)\1")
_POINTILLES = re.compile(r"\s*[.·…_]{4,}\s*")
_BALISE = re.compile(r"</?(?:br|p|div|span|sup|sub|b|i|u|em|strong)\b[^>]*>", re.I)
_SEPARATEUR = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")
_TABLE_HTML = re.compile(r"<table\b.*?</table>", re.I | re.S)
_RANGEE_HTML = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.I | re.S)
_CELLULE_HTML = re.compile(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", re.I | re.S)
_BALISE_QUELCONQUE = re.compile(r"<[^>]+>")


def _table_html(m):
    """Tableau HTML (certains modeles d'OCR en rendent) : une rangee par paragraphe, cellules non vides separees par « ; »."""
    rangees = []
    for r in _RANGEE_HTML.findall(m.group(0)):
        cellules = [" ".join(_BALISE_QUELCONQUE.sub(" ", c).split()) for c in _CELLULE_HTML.findall(r)]
        cellules = [c for c in cellules if c]
        if cellules: rangees.append(" ; ".join(cellules))
    return "\n\n" + "\n\n".join(rangees) + "\n\n"


def texte_de_markdown(md):
    """Texte d'une page rendue en Markdown : un paragraphe par bloc, titres et puces comme paragraphes, tableaux mis a plat
    (une ligne par rangee, cellules separees par « ; »), images et liens reduits a leur texte, pointilles de sommaire
    retires ; un tableau HTML est mis a plat de meme. Rien n'est ajoute au texte lu."""
    md = _TABLE_HTML.sub(_table_html, (md or "").replace("\r", ""))
    md = html.unescape(md)
    lignes = []
    for ligne in md.split("\n"):
        ligne = _BALISE.sub(" ", _IMAGE.sub(" ", ligne))
        if _SEPARATEUR.match(ligne):
            continue
        tableau = ligne.strip().startswith("|")
        if tableau:
            ligne = " ; ".join(c.strip() for c in ligne.strip().strip("|").split("|") if c.strip())
        titre = bool(_TITRE.match(ligne))
        ligne = _PUCE.sub("", _TITRE.sub("", ligne))
        ligne = _LIEN.sub(r"\1", ligne)
        for _ in range(2):
            ligne = _EMPHASE.sub(r"\2", ligne)
        ligne = _POINTILLES.sub(" ", ligne).strip()
        if titre or tableau:
            lignes.extend(["", ligne, ""])           # un titre, une rangee de tableau : un paragraphe a part
        else:
            lignes.append(ligne)
    texte = "\n".join(lignes)
    return re.sub(r"\n{3,}", "\n\n", texte).strip()


# ------------------------------------------------------------------ services
class Service:
    def __init__(self, d):
        self.nom, self.base, self.cle_env, self.modele = d["nom"], (os.environ.get(d.get("base_env") or "") or d["base"]).rstrip("/"), d["cle_env"], d["modele"]
        self.consigne, self.jetons_max = d.get("consigne"), d.get("jetons_max", 4096)
        self.delai_s, self.par_minute = d.get("delai_s", 120), d.get("par_minute", 60)
        self._dernier, self._verrou = 0.0, threading.Lock()

    def __repr__(self):
        return f"{self.nom}/{self.modele}"

    def _attendre(self):
        with self._verrou:
            attente = 60.0 / self.par_minute - (time.time() - self._dernier)
            if attente > 0: time.sleep(attente)
            self._dernier = time.time()

    def transcrire(self, image, mime):
        """Texte (Markdown) de l'image ; ErreurDefinitive ou ErreurPassagere sinon."""
        cle = os.environ.get(self.cle_env)
        if not cle:
            raise ErreurDefinitive(f"variable {self.cle_env} absente")
        if not self.base:
            raise ErreurDefinitive("adresse du service absente")
        contenu = [{"type": "image_url", "image_url": {"url": f"data:{mime};base64," + base64.b64encode(image).decode()}}]
        if self.consigne:
            contenu.insert(0, {"type": "text", "text": self.consigne})
        corps = {"model": self.modele, "max_tokens": self.jetons_max, "temperature": 0,
                 "messages": [{"role": "user", "content": contenu}]}
        self._attendre()
        req = urllib.request.Request(self.base + "/chat/completions", data=json.dumps(corps).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + cle, "Content-Type": "application/json",
                                              "User-Agent": AGENT})
        try:
            with urllib.request.urlopen(req, timeout=self.delai_s) as r:
                rep = json.load(r)
        except urllib.error.HTTPError as e:
            motif = f"HTTP {e.code}"
            if e.code in (408, 409, 425, 429) or e.code >= 500:
                raise ErreurPassagere(motif) from None
            raise ErreurDefinitive(motif) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ErreurPassagere(type(e).__name__) from None
        try:
            choix = rep["choices"][0]
            return choix["message"]["content"] or "", choix.get("finish_reason"), rep.get("usage") or {}
        except (KeyError, IndexError, TypeError):
            raise ErreurPassagere("reponse sans texte") from None


def _slug(t):
    return re.sub(r"[^A-Za-z0-9.-]+", "_", t)


class Transcripteur:
    """Transcription des pages d'un document (etape ocr ou vision de la regle ingestion) : services dans l'ordre declare,
    repli, cache ; un service ecarte l'est pour le document. Le cache distingue modele et consigne : la meme page lue par
    l'OCR et par la vision a deux entrees."""

    def __init__(self, regles, cache=None, services=None, etape="ocr"):
        self.etape = etape
        self.regles, self.rendu = regles[etape], regles["rendu"]
        self.services = services if services is not None else [Service(d) for d in self.regles["services"]]
        self.cache = Path(cache) if cache else CACHE
        self.ecartes, self._verrou = {}, threading.Lock()
        self.appels = 0

    def cle(self, empreinte, numero):
        r = self.rendu
        return hashlib.sha256(f"{empreinte}:{numero}:{r['dpi']}:{r['format']}:{r.get('qualite')}".encode()).hexdigest()

    def _fichier(self, cle, service):
        return self.cache / cle[:2] / f"{cle}.{_slug(service.modele)}.{hashlib.sha256((service.consigne or '').encode()).hexdigest()[:8]}.json"

    def en_cache(self, cle):
        for s in self.services:
            f = self._fichier(cle, s)
            if f.exists():
                return {**json.loads(f.read_text()), "depuis_cache": True}
        return None

    def transcrire(self, cle, image_fn):
        """{texte, service, modele, fin, duree_s, depuis_cache} ou {erreur} si aucun service n'a rendu la page.
        image_fn : rend (octets, mime) de la page, appelee seulement si la page n'est pas en cache."""
        deja = self.en_cache(cle)
        if deja is not None:
            return deja
        image = None
        erreurs = []
        for s in self.services:
            with self._verrou:
                if repr(s) in self.ecartes:
                    erreurs.append(f"{s!r} : {self.ecartes[repr(s)]}"); continue
            if image is None:
                image = image_fn()
            for essai in range(self.regles["essais"]):
                t = time.time()
                try:
                    md, fin, usage = s.transcrire(*image)
                    with self._verrou: self.appels += 1
                    r = {"texte_markdown": md, "service": s.nom, "modele": s.modele, "fin": fin,
                         "duree_s": round(time.time() - t, 2), "jetons": usage.get("completion_tokens"),
                         "date": time.strftime("%Y-%m-%d"), "replis": list(erreurs)}
                    f = self._fichier(cle, s)
                    f.parent.mkdir(parents=True, exist_ok=True)
                    tmp = f.with_suffix(".tmp")
                    tmp.write_text(json.dumps(r, ensure_ascii=False))
                    tmp.replace(f)
                    return {**r, "depuis_cache": False}
                except ErreurDefinitive as e:
                    with self._verrou: self.ecartes[repr(s)] = str(e)
                    erreurs.append(f"{s!r} : {e}"); break
                except ErreurPassagere as e:
                    if essai == self.regles["essais"] - 1:
                        erreurs.append(f"{s!r} : {e}")
                    else:
                        time.sleep(self.regles["attente_s"] * (essai + 1))
        return {"erreur": " ; ".join(erreurs) or "aucun service declare"}

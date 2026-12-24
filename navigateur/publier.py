"""Construit la page publiable, en francais et en anglais.

python publier.py <dossier> --site https://exemple.org --index ADRESSE --positions positions.json --depot ADRESSE [--theme ds/maison.css]

Ecrit <dossier>/geoocr/ (page francaise, moteur, configuration) et <dossier>/en/geoocr/index.html (page anglaise, memes fichiers).
--theme : feuille de theme deja servie par le site, relative a sa racine ; sinon la page porte la sienne.
Refuse une adresse signee, un secret et tout terme interdit (termes.local.json, hors depot)."""
import argparse, json, re, shutil
from pathlib import Path

import moteur_public

ICI = Path(__file__).resolve().parent
SECRET = re.compile(r"X-Amz-|eyJhbGci|github_pat_|ghp_|glpat-|AKIA|\bhf_[A-Za-z0-9]{20}|sk-[A-Za-z0-9]{20}|resultats/|config\.local")
FICHIERS = ("carte.css", "lecteur.js", "worker.js", "navigateur.py", "ahocorasick.py", "exemple.txt", "textes.en.json", "apercu.png", "apercu-sombre.png")


def _tetes(site, langue, titre, desc):
    a = {"fr": f"{site}/geoocr/", "en": f"{site}/en/geoocr/"}
    ld = {"@context": "https://schema.org", "@type": "WebApplication", "name": "GeoOCR", "description": desc, "url": a[langue], "inLanguage": langue,
          "applicationCategory": "UtilitiesApplication", "operatingSystem": "Chrome, Edge", "isAccessibleForFree": True, "license": "https://joinup.ec.europa.eu/collection/eupl/eupl-text-eupl-12"}
    return "\n".join([f'<link rel="canonical" href="{a[langue]}">', *(f'<link rel="alternate" hreflang="{l}" href="{u}">' for l, u in a.items()), f'<link rel="alternate" hreflang="x-default" href="{a["fr"]}">',
                      '<meta property="og:type" content="website">', f'<meta property="og:title" content="{titre}">', f'<meta property="og:description" content="{desc}">',
                      f'<meta property="og:url" content="{a[langue]}">', f'<meta property="og:image" content="{site}/geoocr/apercu.png">',
                      f'<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>'])


def _page(langue, site, theme, textes):
    h = (ICI / "carte.html").read_text(encoding="utf-8")
    if langue == "en":
        for fr, en in sorted(textes["html"], key=lambda x: -len(x[0])):
            if fr not in h: raise SystemExit("texte a traduire absent de la page : " + fr)
            h = h.replace(fr, en)
        h = h.replace('<html lang="fr"', '<html lang="en"')
        h = re.sub(r'(href|src|srcset)="(?=(?:carte|maison|apercu|LICENSE))', r'\1="../../geoocr/', h)
    titre, desc = re.search(r"<title>(.*?)</title>", h)[1], re.search(r'name="description" content="(.*?)"', h)[1]
    if theme: h = re.sub(r'href="[^"]*maison/maison\.css"', f'href="{"../" if langue == "fr" else "../../"}{theme}"', h)
    h = h.replace("<!-- publication -->", _tetes(site, langue, titre, desc))
    autre = '<a href="../en/geoocr/" hreflang="en" lang="en">English</a>' if langue == "fr" else '<a href="../../geoocr/" hreflang="fr" lang="fr">Français</a>'
    return h.replace("<!-- liens -->", f'<a href="../">{"Tous les projets" if langue == "fr" else "All projects"}</a>{autre}')


def construire(o):
    if "?" in o.index: raise SystemExit("adresse d'index signee : l'index publie se lit sans signature")
    S, G = Path(o.dossier), Path(o.dossier) / "geoocr"
    if S.exists() and any(S.iterdir()): raise SystemExit(f"{S} n'est pas vide")
    (S / "en" / "geoocr").mkdir(parents=True); G.mkdir()
    termes, textes = (json.loads((ICI / n).read_text(encoding="utf-8")) for n in ("termes.local.json", "textes.en.json"))
    for f in FICHIERS: shutil.copy(ICI / f, G / f)
    shutil.copy(ICI.parent / "LICENSE", G / "LICENSE.txt")
    (G / "maison").mkdir()
    for f in ["composants.js"] if o.theme else [x.name for x in (ICI / "maison").iterdir()]: shutil.copy(ICI / "maison" / f, G / "maison" / f)
    ecrire = lambda p, t: p.write_text(t, encoding="utf-8", newline="\n")
    ecrire(G / "index.html", _page("fr", o.site, o.theme, textes)); ecrire(S / "en" / "geoocr" / "index.html", _page("en", o.site, o.theme, textes))
    t = (ICI / "carte.js").read_text(encoding="utf-8").replace("config.local.json", "config.json")
    a, b = t.index("/* ---- Mise au point"), t.index("else if (COMPATIBLE)")      # reprise d'un resultat : en local seulement
    ecrire(G / "carte.js", t[:a] + t[b + 5:t.index("window.__page")])
    ecrire(G / "config.json", json.dumps({"index": o.index, "depot": o.depot, "positions": json.loads(Path(o.positions).read_text(encoding="utf-8"))}))
    (G / "geoocr.zip").write_bytes(moteur_public.construire(ICI.parent / "src" / "geoocr", termes))
    interdits = re.compile(termes["interdits"], re.I)
    for f in S.rglob("*"):
        if f.is_file() and f.suffix in (".js", ".json", ".html", ".css", ".py", ".txt"):
            t = f.read_text(encoding="utf-8"); m = SECRET.search(t) or interdits.search(t)
            if m: raise SystemExit(f"{f} : {m.group(0)} ne doit pas etre publie")
    print(S, sum(f.stat().st_size for f in S.rglob("*") if f.is_file()), "octets")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dossier")
    for n in ("site", "index", "positions", "depot"): p.add_argument("--" + n, required=True)
    p.add_argument("--theme", default="")
    construire(p.parse_args())

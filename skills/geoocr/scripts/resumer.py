"""Résume une lecture de GeoOCR : une ligne par lieu, avec ses pages et une citation. Bibliothèque standard seulement.

    python resumer.py SORTIE [--role ROLE ...] [--page N ...] [--statut STATUT ...] [--max N] [--csv FICHIER]
    python resumer.py SORTIE --lieu NOM        toutes les citations d'un lieu
    python resumer.py SORTIE --chercher MOT    le mot dans le texte du document, lu ou non comme un lieu
"""
import argparse, csv, gzip, json, sys, unicodedata
from pathlib import Path

ROLES = ["objet_reglemente", "territoire_etude", "site", "mention", "exemple", "enumeration", "contexte", "illustration"]   # du plus central au plus lointain
CHAMPS = ["libelle", "uri", "type", "role", "statut", "mentions", "pages", "lon", "lat", "citation"]


def plat(t):
    return "".join(c for c in unicodedata.normalize("NFD", t or "") if not unicodedata.combining(c)).lower().replace("’", "'")


def charger(sortie):
    f = Path(sortie) / "geofacts.jsonl.gz"
    if not f.exists():
        if (Path(sortie) / "document.json").exists(): return []      # aucune page lisible
        raise SystemExit(f"{f} absent : donner le dossier passé à --sortie")
    with gzip.open(f, "rt", encoding="utf-8") as h:
        return [json.loads(l) for l in h if l.strip()]


def pages_du_document(sortie):
    f = Path(sortie) / "document.json"
    return json.loads(f.read_text(encoding="utf-8"))["pages"] if f.exists() else []


def lieux(faits):
    L = {}
    for g in faits:
        c = g["cible"]
        x = L.setdefault(c["uri"], {"libelle": c.get("libelle"), "uri": c["uri"], "type": c.get("nature") or c.get("type"),
                                    "role": (g.get("roles") or {}).get("role_lieu") or "-", "statut": g["statut"], "mentions": 0, "pages": set(),
                                    "citation": g.get("citation")})
        x["mentions"] += 1
        if (g.get("ancrage") or {}).get("page") is not None: x["pages"].add(g["ancrage"]["page"])
        x["lon"], x["lat"] = (c.get("centroide") or [None, None])[:2]
    return sorted(L.values(), key=lambda x: (ROLES.index(x["role"]) if x["role"] in ROLES else len(ROLES), x["role"], -x["mentions"], x["libelle"] or ""))


def suite(pages):
    """[1, 2, 3, 7] -> « 1-3 7 »"""
    P, r = sorted(pages), []
    for p in P:
        if r and p == r[-1][1] + 1: r[-1][1] = p
        else: r.append([p, p])
    return " ".join(str(a) if a == b else f"{a}-{b}" for a, b in r)


def chercher(sortie, mot, maximum):
    n, m = 0, plat(mot)
    for p in pages_du_document(sortie):
        for b in p.get("blocs", []):
            t = " ".join((b.get("texte") or "").split()); q = plat(t); i = q.find(m)
            while i >= 0:
                n += 1
                if n <= maximum: print(f"p. {p['numero']} : ...{t[max(0, i - 70):i + len(m) + 70]}...")
                i = q.find(m, i + len(m))
    lus = [x for x in lieux(charger(sortie)) if m in plat(x["libelle"])]
    print(f"\n« {mot} » : {n} fois dans le texte ; lu comme lieu : " + (", ".join(f"{x['libelle']} ({x['uri']}, {x['mentions']} mentions)" for x in lus) or "non"))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("sortie"); p.add_argument("--role", nargs="+"); p.add_argument("--page", nargs="+", type=int)
    p.add_argument("--statut", nargs="+"); p.add_argument("--max", type=int, default=60); p.add_argument("--csv")
    p.add_argument("--lieu"); p.add_argument("--chercher")
    a = p.parse_args()
    if a.chercher: return chercher(a.sortie, a.chercher, a.max)
    F = [g for g in charger(a.sortie) if not a.page or (g.get("ancrage") or {}).get("page") in a.page]
    if a.lieu:
        F = [g for g in F if plat(a.lieu) in plat(g["cible"].get("libelle")) or a.lieu == g["cible"]["uri"]]
        for g in F[:a.max]: print(f"{g['cible']['libelle']} | {g['cible']['uri']} | {g['roles'].get('role_mention')} | p. {g['ancrage'].get('page')}\n  « {g['citation']} »")
        return print(f"\n{len(F)} mentions" + (f", {a.max} affichées" if len(F) > a.max else ""))
    L = [x for x in lieux(F) if (not a.role or x["role"] in a.role) and (not a.statut or x["statut"] in a.statut)]
    for x in L: x["pages"] = suite(x["pages"])
    if a.csv:
        with open(a.csv, "w", encoding="utf-8-sig", newline="") as h:
            w = csv.DictWriter(h, CHAMPS); w.writeheader(); w.writerows(L)
        return print(f"{len(L)} lieux -> {a.csv}")
    P = pages_du_document(a.sortie); vides = [x["numero"] for x in P if x.get("a_extraire")]
    if P: print(f"{len(P)} pages" + (f", NON LUES : {suite(vides)}" if vides else ", toutes lues"))
    print(f"{len(L)} lieux, {sum(x['mentions'] for x in L)} mentions")
    for x in L[:a.max]:
        print(f"\n{x['libelle']} | {x['type']} | {x['uri']} | {x['role']} | {x['statut']} | {x['mentions']} mention(s), p. {x['pages'] or '-'}\n  « {(x['citation'] or '')[:220]} »")
    if len(L) > a.max: print(f"\n... {len(L) - a.max} lieux de plus : filtrer, augmenter --max, ou écrire un --csv")


if __name__ == "__main__":
    main()

"""Contexte de chaque mention de c.lecture, lu dans le texte d'origine (corpus, lecture seule).

Usage : python contextes.py extraire | resumer
- extraire : out/contextes_mentions.parquet (une ligne par mention, traits de contexte) ;
- resumer  : out/contextes_resume.json et out/contextes_top.txt (contextes les plus frequents par strate).
Analyse exploratoire : rien ici n'est encore une regle declaree.
"""
import sys
import collections, json, re, unicodedata
from pathlib import Path

import duckdb, pandas as pd
from . import normalisation as V
from . import espaces as ES
from . import journal as JR
from . import parallele as PA

from .chemins import REG, PAQUET
OUT = REG / "out"
JETON = re.compile(r"[^\W_]+|[^\w\s]", re.U)
MOT_MAJ = re.compile(r"[^\W\d_][\w'’]*", re.U)
EXTENSION = re.compile(r"\.(pdf|docx?|xlsx?|xls|csv|png|jpe?g|tiff?|shp|zip|txt|pptx?|odt|ods|qgs|dwg|gpkg)\b", re.I)
CODE_POSTAL = re.compile(r"\b\d{5}\s*$")
PAREN_DEP = re.compile(r"^\s*\(\s*(\d{2,3}|2[ab])\s*\)", re.I)
FENETRE = 120
CHIFFRES = re.compile(r"\d+")


def sans_accent(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()


def classe_car(c):
    if c == "": return "debut_ou_fin"
    if c in " \t": return "espace"
    if c in "\n\r": return "saut_de_ligne"
    if c in "-‐‑": return "trait_union"
    if c in "'’": return "apostrophe"
    if c.isdigit(): return "chiffre"
    if c.isalpha(): return "lettre"
    return "ponct:" + c


def casse(s):
    lettres = [c for c in s if c.isalpha()]
    if not lettres: return "aucune"
    if all(c.isupper() for c in lettres): return "majuscules"
    if lettres[0].isupper(): return "initiale"
    return "minuscules"


def run_majuscules(fragment, sens):
    """Mots a initiale majuscule colles a la mention (separes par espace ou trait d'union seulement), dans l'ordre du texte."""
    mots = list(MOT_MAJ.finditer(fragment))
    if sens < 0: mots = mots[::-1]
    pris, bord = [], (len(fragment) if sens < 0 else 0)
    for m in mots:
        ecart = fragment[m.end():bord] if sens < 0 else fragment[bord:m.start()]
        if ecart.strip(" -\u2010\u2011") != "" or "\n" in ecart: break
        if not m.group()[0].isupper(): break
        pris.append(m.group()); bord = m.start() if sens < 0 else m.end()
    return pris[::-1] if sens < 0 else pris


def traits(tx, a, b):
    gauche, droite = tx[max(0, a - FENETRE):a], tx[b:b + FENETRE]
    jg = [sans_accent(j) for j in JETON.findall(gauche)][-3:]
    jd = [sans_accent(j) for j in JETON.findall(droite)][:3]
    ligne_debut = tx.rfind("\n", 0, a) + 1
    ligne_fin = tx.find("\n", b); ligne_fin = len(tx) if ligne_fin < 0 else ligne_fin
    return {
        "forme": tx[a:b], "casse": casse(tx[a:b]),
        "car_avant": classe_car(tx[a - 1] if a > 0 else ""), "car_apres": classe_car(tx[b] if b < len(tx) else ""),
        "g3": " ".join(jg), "g1": jg[-1] if jg else "", "g2": " ".join(jg[-2:]),
        "g3_brut": " ".join(JETON.findall(gauche)[-3:]),
        "d3": " ".join(jd), "d1": jd[0] if jd else "", "d2": " ".join(jd[:2]),
        "suite_avant": " ".join(ra := run_majuscules(gauche, -1)), "suite_apres": " ".join(rd := run_majuscules(droite, +1)),
        "maj_avant": len(ra), "maj_apres": len(rd),
        "debut_de_ligne": tx[ligne_debut:a].strip(" \t-•*–—·") == "",
        "longueur_ligne": ligne_fin - ligne_debut,
        "ligne": CHIFFRES.sub("#", " ".join(tx[ligne_debut:ligne_fin].split()))[:200],
        "extension_apres": bool(EXTENSION.match(droite)),
        "code_postal_avant": bool(CODE_POSTAL.search(gauche[-12:])),
        "departement_entre_parentheses_apres": bool(PAREN_DEP.match(droite)),
    }


_LOT = {}

@ES.a_reinitialiser
def _nouvel_espace():
    _LOT.clear()


def _traits_passages(L, textes):
    lignes = []
    for p, g in L.groupby("passage"):
        tx = textes[p]; _, idx = V.norm_map(tx)
        for r in g.itertuples():
            a, b = idx[r.debut], idx[min(r.fin, len(idx) - 1)]
            while a < b and not tx[a].isalnum(): a += 1
            while b > a and not tx[b - 1].isalnum(): b -= 1
            lignes.append({"passage": p, "debut": int(r.debut), "fin": int(r.fin), "motif": r.motif, "strate": r.strate,
                           "statut": r.statut, "livrable_id": r.livrable_id, **traits(tx, a, b)})
    return lignes


def _traits_lot(i):
    L = _LOT["L"]; m = L.passage.isin(_LOT["lots"][i])
    return _traits_passages(L[m], _LOT["textes"])


def calculer_textes(L, textes, nproc=1):
    """Traits de contexte de chaque mention de L, lus dans textes {passage: texte d'origine}. Commun au corpus (calculer) et a la
    lecture d'un texte isole (lire_texte.py) : les memes traits donnent les memes patrons (patrons.py).
    nproc > 1 : lots de passages en processus fils (fork) ; le resultat ne depend pas du decoupage."""
    if "strate" not in L.columns:
        L = L.copy(); L["strate"] = L.apply(JR.strate, axis=1)
    passages = sorted(L.passage.unique())
    if PA.FORK and nproc > 1 and len(passages) > 1000:
        import multiprocessing as mp
        n = min(nproc, len(passages) // 500)
        _LOT.update(L=L, textes=textes, lots=[set(passages[i::n]) for i in range(n)])
        with mp.get_context("fork").Pool(n) as pool:
            lignes = [x for part in pool.map(_traits_lot, range(n)) for x in part]
        _LOT.clear()
    else:
        lignes = _traits_passages(L, textes)
    C = pd.DataFrame(lignes)
    if not len(C): return C
    # repetition : nombre de passages distincts du meme livrable ou la meme ligne (chiffres masques) revient
    rep = C.drop_duplicates(["livrable_id", "passage", "ligne"]).groupby(["livrable_id", "ligne"]).size().rename("repetitions_ligne")
    return C.join(rep, on=["livrable_id", "ligne"])


def calculer(L, nproc=1):
    """Traits de contexte de chaque mention de L (index c.lecture), lus dans le texte d'origine du corpus."""
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    textes = dict(con.execute("select rowid, text from chunks where rowid in (select unnest(?))",
                              [sorted(set(L.passage.astype(int)))]).fetchall())
    con.close()
    L = L.assign(passage=L.passage.astype(int), livrable_id=L.livrable_id.astype(int))
    return calculer_textes(L, textes, nproc)


def extraire():
    C = calculer(JR.lecture())
    C.to_parquet(OUT / "contextes_mentions.parquet", index=False)
    print(json.dumps({"mentions": len(C), "passages": int(C.passage.nunique()), "livrables": int(C.livrable_id.nunique())}))


def resumer(top=25):
    C = pd.read_parquet(OUT / "contextes_mentions.parquet")
    res, txt = {}, []
    for s, g in C.groupby("strate"):
        n = len(g)
        r = {"mentions": n, "livrables": int(g.livrable_id.nunique()),
             "drapeaux": {**{k: int(g[k].sum()) for k in ("debut_de_ligne", "extension_apres", "code_postal_avant",
                                                      "departement_entre_parentheses_apres")},
                          "ligne_repetee_3_fois_ou_plus": int((g.repetitions_ligne >= 3).sum())},
             "colle_avant": {k: int(v) for k, v in g.car_avant.value_counts().head(8).items()},
             "colle_apres": {k: int(v) for k, v in g.car_apres.value_counts().head(8).items()},
             "majuscules_contigues": {"avant>=1": int((g.maj_avant >= 1).sum()), "apres>=1": int((g.maj_apres >= 1).sum())},
             "casse": {k: int(v) for k, v in g.casse.value_counts().items()}}
        for col in ("g1", "g2", "d1", "d2"):
            vc = g.groupby(col).agg(n=("motif", "size"), livrables=("livrable_id", "nunique")).sort_values("n", ascending=False).head(top)
            r[col] = [[k, int(v.n), int(v.livrables)] for k, v in vc.iterrows()]
        res[s] = r
        txt.append(f"=== {s} : {n} mentions, {r['livrables']} livrables")
        txt.append(f"  drapeaux {r['drapeaux']} ; maj contigues {r['majuscules_contigues']}")
        txt.append(f"  colle avant {r['colle_avant']}")
        txt.append(f"  colle apres {r['colle_apres']}")
        for col in ("g2", "d2"):
            txt.append(f"  {col} : " + " | ".join(f"{k!r} {v}/{lv}" for k, v, lv in r[col]))
    json.dump(res, open(OUT / "contextes_resume.json", "w"), ensure_ascii=False, indent=1)
    (OUT / "contextes_top.txt").write_text("\n".join(txt) + "\n")
    print("\n".join(txt)[:20000])


if __name__ == "__main__":
    {"extraire": extraire, "resumer": resumer}[sys.argv[1] if len(sys.argv) > 1 else "resumer"]()

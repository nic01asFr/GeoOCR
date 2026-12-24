"""Propositions : ce qu'un proposeur (LLM ServiceLlm ou un second service, Claude, humain) avance sur un objet de geomind, avec sa
provenance, et leur corroboration compilee (c.propositions). Une proposition n'est jamais un fait : corroboree (corpus,
geometrie, echantillon juge), puis validee, elle est promue en declaration.

Usage :
  python propositions.py dossier <nature> <cle>      dossier de contexte remis au proposeur -> out/dossiers/<nature>.<cle>.json
  python propositions.py inscrire <fichier.json>     inscrit des entrees (ajout seul, sans doublon) dans journal/propositions.jsonl
  python propositions.py etat                        etat compile des propositions (c.propositions)

Journal : journal/propositions.jsonl, jamais reecrit. Types d'entree :
- proposition : {nature, cible: {espace, cle, ensemble, version}, contenu, proposeur: {type, fournisseur, modele, dimension,
  prompt, dossier}, justification}
- validation  : {proposition (id), decision: promouvoir | rejeter, par}
- jugement    : {cible, verdict, ...} (jugements hors grille de c.lecture : relecture, assertions...)
Un proposeur ne voit que son dossier ; la meme proposition (meme cible, meme contenu) n'est inscrite qu'une fois par proposeur.
"""
import sys
import collections, datetime, hashlib, json, re
from pathlib import Path

import pandas as pd

from .chemins import REG, PAQUET
from . import espaces as ES
FICHIER = REG / "journal" / "propositions.jsonl"
DOSSIERS = REG / "out" / "dossiers"

# nature -> ce qu'on attend du proposeur et comment c'est corrobore
NATURES = {
    "expression_de_predicat": {
        "cible": "geomind:predicat",
        "consigne": "Propose des expressions francaises, telles qu'on les ecrit dans des rapports techniques et des documents "
                    "d'urbanisme, qui expriment ce predicat spatial entre un sujet et un lieu {X}. Une expression se termine par {X}. "
                    "N'inclus pas les expressions deja declarees. Evite les sens figures.",
        "reponse": {"expressions": ["<expression se terminant par {X}>"], "justification": "<une phrase>"},
        "corroboration": "corpus_expression"},
    "cle_de_lecture": {
        "cible": "geomind:cle_de_lecture",
        "consigne": "Propose des tetes suivies d'un connecteur (de, du, des, d') qui, dans ces textes, annoncent un nom de la classe donnee.",
        "reponse": {"cles": [{"tete": "<mot>", "connecteur": "de", "classe": "commune|territoire|toponymie"}], "justification": "<une phrase>"},
        "corroboration": "application_corpus"},
    "libelle_de_groupe": {
        "cible": "geomind:groupe",
        "consigne": "Donne un libelle court et une description d'une phrase de ce groupe d'objets, a partir de leurs traits communs.",
        "reponse": {"libelle": "<5 mots au plus>", "description": "<une phrase>"},
        "corroboration": "validation_humaine"},
    "sens_d_expression": {
        "cible": "geomind:proposition",
        "consigne": "voir classer_expressions.CONSIGNE (prompt sens_d_expression@1)",
        "reponse": {"classements": [{"id": "<id du contexte>", "categorie": "relation|relation_autre|designation|autre"}]},
        "corroboration": "echantillon_juge"},
    "classement": {
        "cible": "geomind:mention",
        "consigne": "Classe chaque occurrence selon les categories donnees, a partir de son contexte.",
        "reponse": {"classements": [{"id": "<id>", "categorie": "<categorie>"}]},
        "corroboration": "echantillon_juge"},
}


def canon(o): return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
def empreinte(o): return hashlib.sha256(canon(o).encode()).hexdigest()[:16]


def lire_journal():
    return [json.loads(l) for l in open(FICHIER)] if FICHIER.exists() else []


def inscrire(entrees):
    """Ajout seul ; l'identifiant est l'empreinte de l'entree hors date d'inscription : une meme entree n'entre qu'une fois."""
    deja = {e["id"] for e in lire_journal()}
    n = 0
    with open(FICHIER, "a") as f:
        for e in entrees:
            e = {k: v for k, v in e.items() if k not in ("id", "inscrit_le")}
            i = empreinte(e)
            if i in deja: continue
            f.write(canon({**e, "id": i, "inscrit_le": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}) + "\n")
            deja.add(i); n += 1
    return n


# ---------------------------------------------------------------- dossiers (ce que recoit le proposeur)

def _contextes(textes, rx, n):
    """Jusqu'a n contextes (texte d'origine) ou l'expression normalisee apparait."""
    from . import normalisation as V
    out = []
    for t in textes:
        tn, idx = V.norm_map(t)
        m = rx.search(tn)
        if m:
            a = idx[m.start() + 1] if m.start() + 1 < len(idx) else 0
            out.append(" ".join(t[max(0, a - 120): a + 160].split()))
            if len(out) >= n: break
    return out


def dossier(nature, cle, lire, textes=None):
    """Dossier de contexte d'une cible : l'objet, ce qui existe deja, des exemples du corpus, la consigne et le format de reponse.
    Son empreinte entre dans la provenance de chaque proposition qui en sort."""
    N = NATURES[nature]
    d = {"nature": nature, "cible": {"espace": N["cible"], "cle": cle}, "consigne": N["consigne"], "reponse_attendue": N["reponse"]}
    if nature == "expression_de_predicat":
        from . import relations_enoncees as RE
        P = {p["id"]: p for p in json.load(open(PAQUET / "declarations" / "predicats.json"))}[cle]
        X = lire("c.predicats_textuels")
        ex = X[X.predicat == cle].sort_values("occurrences", ascending=False)
        d["objet"] = {"predicat": cle, "famille": P.get("famille"), "signature": P.get("signature"), "sens_geometrique": P.get("implementation"),
                      "expressions_declarees": [{"expression": r.expression, "occurrences_corpus": int(r.occurrences)} for r in ex.itertuples()]}
        if textes is not None and len(ex):
            R = {"verification": {cle: "proximite"}}
            g = RE.gabarits(ex.head(3).assign(predicat=cle), R)
            d["exemples_corpus"] = [c for _p, _e, rx, _u in g for c in _contextes(textes, rx, 2)][:6]
    d["empreinte"] = empreinte(d)
    return d


# ---------------------------------------------------------------- corroboration (compilee dans c.propositions)

def corroborer_expressions(props, textes_par_doc, debuts_mentions, R):
    """Expression proposee -> occurrences dans le corpus, documents, part des occurrences suivies d'un lieu lu (mention qui
    commence juste apres, article admis). textes_par_doc : {document: [(passage, texte)]} ; debuts_mentions : {passage: set(debuts)}."""
    from . import normalisation as V
    from . import relations_enoncees as RE
    out = []
    pass_norm = {pid: [(p, *V.norm_map(t)) for p, t in lst] for pid, lst in textes_par_doc.items()}
    for p in props:
        for expr in p["contenu"].get("expressions", []):
            g = RE.gabarits(pd.DataFrame([{"predicat": "x", "expression": expr}]), {"verification": {"x": "proximite"}})
            if not g:
                out.append({**_ligne(p, expr), "etat": "forme_non_lisible"}); continue
            rx = g[0][2]; occ, docs, lus = 0, set(), 0
            for doc, lst in pass_norm.items():
                for passage, t, _idx in lst:
                    for m in rx.finditer(t):
                        occ += 1; docs.add(doc)
                        px = m.end("X"); fa = RE.ARTICLE.match(t, px).end()
                        if any(px <= d <= fa for d in debuts_mentions.get(passage, ())): lus += 1
            part = round(lus / occ, 3) if occ else 0.0
            etat = "corroboree" if occ >= R["occurrences_min"] and len(docs) >= R["documents_min"] and part >= R["part_objet_lu_min"] \
                else "sans_lieu_lu" if occ >= R["occurrences_min"] else "rare" if occ else "absente_du_corpus"
            out.append({**_ligne(p, expr), "occurrences": occ, "documents": len(docs), "part_objet_lu": part, "etat": etat})
    return out


def _ligne(p, contenu):
    pr = p.get("proposeur", {})
    return {"proposition": p["id"], "nature": p["nature"], "cible": f"{p['cible']['espace']}:{p['cible']['cle']}", "contenu": contenu,
            "proposeur": f"{pr.get('type', '')}:{pr.get('fournisseur', '')}:{pr.get('modele', '')}", "prompt": pr.get("prompt", ""),
            "dossier": pr.get("dossier", "")}


def main(args):
    from . import geomind_pilote as GP
    cmd = args[0] if args else "etat"
    if cmd == "dossier":
        nature, cle = args[1], args[2]
        import duckdb
        from . import normalisation as V
        L = GP.lire("c.lecture")
        con = duckdb.connect(ES.base_corpus(), read_only=True)
        txt = [r[0] for r in con.execute("select text from chunks where rowid in (select unnest(?))", [sorted({int(p) for p in L.passage})[:4000]]).fetchall()]
        con.close()
        d = dossier(nature, cle, GP.lire, txt)
        DOSSIERS.mkdir(parents=True, exist_ok=True)
        f = DOSSIERS / f"{nature}.{cle}.json"; json.dump(d, open(f, "w"), ensure_ascii=False, indent=1)
        print(f, d["empreinte"]); print(json.dumps(d, ensure_ascii=False, indent=1)[:3000])
    elif cmd == "inscrire":
        print("inscrites :", inscrire(json.load(open(args[1]))))
    elif cmd == "etat":
        P = GP.lire("c.propositions")
        pd.set_option("display.width", 250); pd.set_option("display.max_colwidth", 50)
        print(P.drop(columns=["proposition", "dossier"], errors="ignore").to_string())


if __name__ == "__main__":
    main(sys.argv[1:])

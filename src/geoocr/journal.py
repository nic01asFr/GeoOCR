"""Journal des jugements geomind (CONTRAT.md, section 8).

Usage :
  python journal.py inscrire     inscrit les jugements des fichiers de journal/sources/ (ajout seulement, sans doublon)
  python journal.py rejouer      rejoue le journal sur les index compiles : valide, rejoue (version changee) ou orphelin
  python journal.py mesurer      precision par strate (grille 2), ponderee par la taille reelle des strates

Regles :
- journal/jugements.jsonl n'est jamais reecrit : on y ajoute des lignes, on n'en retire aucune ;
- une entree juge un objet d'un ensemble a une version donnee (empreinte du manifeste) ;
- l'objet d'une mention est (passage, debut, fin, motif) dans c.lecture ;
- un jugement dont l'objet a disparu est signale orphelin, jamais efface.

Jugements d'un client (juger, Espace.juger) : meme entree, sans echantillon ni grille, avec le contexte du lieu juge (document,
cible) et, s'il y a lieu, une correction. Un jugement valide par une personne (valide_par) s'applique a l'export : le geofact
de la mention porte ses jugements, et son statut devient verifie (juste) ou exclu (faux) ; un desaccord entre personnes le met
a_verifier. Un jugement sans validation (un proposeur automatique) est inscrit et rejoue, mais ne change rien a l'export.
"""
import sys
import datetime, hashlib, json, math
from pathlib import Path

import pandas as pd

from .chemins import REG, PAQUET
from . import espaces as ES
IDX, SORTIE, JOURNAL = ES.IDX, ES.SORTIE, ES.JOURNAL
FICHIER = JOURNAL / "jugements.jsonl"


@ES.a_reinitialiser
def _nouvel_espace():
    global SORTIE, JOURNAL, FICHIER
    SORTIE, JOURNAL = ES.SORTIE, ES.JOURNAL
    FICHIER = JOURNAL / "jugements.jsonl"
ENSEMBLE = "c.lecture"
VERDICTS = {1: {"juste", "ambigu", "faux"}, 2: {"juste", "partiel", "ambigu", "faux"}}
QUOTA = {"retenu:commune": 15, "retenu:toponymie": 20, "retenu:ban": 15, "retenu:commune_hors_13_du_territoire": 12,
         "retenu:territoire": 8, "retenu:organisme": 5, "retenu:epci": 3, "rejete:prenom": 8, "rejete:homonyme_exterieur": 8,
         "rejete:mot_courant": 8, "rejete:commune_hors_territoire": 8, "classe": 20}
# Lots de jugements a inscrire : fichier, auteur, validation, grille, date du jugement.
LOTS = [
    {"fichier": "utilisateur_grille1.json", "auteur": "utilisateur", "valide_par": "utilisateur", "grille": 1,
     "juge_le": "2026-12-16T15:46:00+00:00"},
    {"fichier": "claude_grille2.csv", "auteur": "claude", "valide_par": "utilisateur", "grille": 2,
     "juge_le": "2026-12-16T16:52:00+00:00"},
]


def canon(o): return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
def empreinte(o): return hashlib.sha256(canon(o).encode()).hexdigest()[:16]


def strate(r):
    if r.genre == "classe": return "classe"
    return f"retenu:{r.categorie.split(':')[0]}" if r.statut == "retenu" else f"rejete:{r.raison}"


def lecture(passages=None):
    """Mentions de c.lecture, avec leur strate ; passages : seulement celles de ces passages (lecture filtree, pour juger ou
    rejouer sans charger l'index entier)."""
    filtres = [("passage", "in", sorted({int(p) for p in passages}))] if passages is not None else None
    if passages is not None and not filtres[0][2]:
        L = pd.read_parquet(IDX / f"{ENSEMBLE}.parquet").head(0)
    else:
        L = pd.read_parquet(IDX / f"{ENSEMBLE}.parquet", filters=filtres)
    L["strate"] = L.apply(strate, axis=1) if len(L) else pd.Series(dtype=str)
    return L


def version(ensemble=ENSEMBLE):
    return json.load(open(IDX / f"{ensemble}.manifeste.json"))["empreinte"]


def echantillon(L):
    """Meme tirage que echantillon.py : le numero de cas designe une mention precise."""
    E = pd.concat([L[L.strate == s].sample(min(n, (L.strate == s).sum()), random_state=13) for s, n in QUOTA.items()])
    E = E.reset_index(drop=True); E["cas"] = range(1, len(E) + 1)
    return E


def lire_journal():
    if not FICHIER.exists(): return []
    return [json.loads(l) for l in open(FICHIER, encoding="utf-8") if l.strip()]


def lire_lot(lot):
    p = JOURNAL / "sources" / lot["fichier"]
    if p.suffix == ".json": return pd.DataFrame(json.load(open(p, encoding="utf-8")))
    return pd.read_csv(p, sep=";", keep_default_na=False)


def echantillon_fige():
    """Identites des cas du jeu de developpement, figees (ne dependent pas de l'ordre des lignes d'un index)."""
    return pd.read_csv(JOURNAL / "sources" / "echantillon_dev.csv", sep=";")


def inscrire():
    L = lecture().set_index(["passage", "debut", "fin"]); ver = version()
    F = echantillon_fige()
    F = F.join(L.drop(columns=["motif", "strate"]), on=["passage", "debut", "fin"]).set_index("cas")
    if F.livrable_id.isna().any(): raise SystemExit(f"cas absents de l'index courant : {list(F[F.livrable_id.isna()].index)}")
    E = F
    deja = {e["id"] for e in lire_journal()}
    nouvelles = []
    for lot in LOTS:
        J = lire_lot(lot)
        for r in J.itertuples():
            m = E.loc[int(r.cas)]
            if "motif" in J.columns and r.motif != m.motif:
                raise SystemExit(f"cas {r.cas} : motif {r.motif!r} different de l'echantillon {m.motif!r}")
            if r.verdict not in VERDICTS[lot["grille"]]:
                raise SystemExit(f"cas {r.cas} : verdict {r.verdict!r} hors grille {lot['grille']}")
            objet = {"type": "mention", "passage": int(m.passage), "debut": int(m.debut), "fin": int(m.fin), "motif": m.motif}
            e = {"auteur": lot["auteur"], "valide_par": lot["valide_par"], "grille": lot["grille"], "juge_le": lot["juge_le"],
                 "ensemble": ENSEMBLE, "version": ver, "objet": objet,
                 "contexte_objet": {"livrable_id": int(m.livrable_id), "page": int(m.page), "strate": m.strate,
                                    "resolution": m.resolution, "n_candidats": int(m.n_candidats)},
                 "echantillon": {"tirage": "echantillon.py, random_state=13", "cas": int(r.cas)},
                 "verdict": r.verdict, "objet_vise": getattr(r, "objet_vise", "") or "",
                 "commentaire": getattr(r, "commentaire", "") or ""}
            e["id"] = empreinte({k: e[k] for k in ("auteur", "grille", "ensemble", "objet", "verdict", "objet_vise")})
            if e["id"] in deja: continue
            e["inscrit_le"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
            nouvelles.append(e); deja.add(e["id"])
    JOURNAL.mkdir(exist_ok=True)
    with open(FICHIER, "a", encoding="utf-8") as f:
        for e in nouvelles: f.write(canon(e) + "\n")
    print(json.dumps({"inscrites": len(nouvelles), "total": len(deja)}, ensure_ascii=False))


# Un jugement porte sur un objet ; l'identifiant d'un toponyme BD TOPO s'est ecrit ign:<cleabs>:<rang de ligne> puis
# ign:<cleabs>:<nom normalise> : on compare l'objet (cleabs). Une commune hors du 13 etait « commune_hors_13_du_territoire »
# quand le gazetteer n'avait que le 13 ; le gazetteer national la range avec les communes.
STRATES_EQUIVALENTES = {"retenu:commune_hors_13_du_territoire": "retenu:commune", "retenu:commune_hors_territoire": "retenu:commune"}


def ids_comparables(resolution):
    out = set()
    for x in str(resolution or "").split("|"):
        if x.startswith("ign:"): x = ":".join(x.split(":")[:2])
        out.add(x)
    return out


def etats(entrees=None):
    """Etat de chaque jugement sur l'index courant : valide (meme version), rejoue (version changee, meme resolution et meme
    strate), a_revoir (resolution changee), orphelin (objet disparu). Rend [(entree, etat)]."""
    entrees = lire_journal() if entrees is None else entrees
    L = lecture({e["objet"]["passage"] for e in entrees}).drop_duplicates(["passage", "debut", "fin"]).set_index(["passage", "debut", "fin"])
    ver = version(); out = []
    for e in entrees:
        o = e["objet"]; cle = (o["passage"], o["debut"], o["fin"]); ctx = e.get("contexte_objet") or {}
        if cle not in L.index or L.loc[cle, "motif"] != o["motif"]:
            st = "orphelin"
        elif e["version"] == ver:
            st = "valide"
        else:
            cur = L.loc[cle]
            meme = ids_comparables(cur.resolution) == ids_comparables(ctx.get("resolution"))
            st = "rejoue" if (meme and STRATES_EQUIVALENTES.get(cur.strate, cur.strate)
                              == STRATES_EQUIVALENTES.get(ctx.get("strate"), ctx.get("strate"))) else "a_revoir"
        out.append((e, st))
    return out


def rejouer():
    """Rejoue chaque jugement sur l'index courant ; ne modifie jamais le journal."""
    ver = version()
    compte, lignes = {}, []
    for e, st in etats():
        compte[st] = compte.get(st, 0) + 1
        lignes.append({"id": e["id"], "grille": e.get("grille"), "cas": (e.get("echantillon") or {}).get("cas"), "etat": st})
    res = {"version_courante": ver, "etats": compte, "a_revoir_ou_orphelins": [l for l in lignes if l["etat"] in ("a_revoir", "orphelin")]}
    json.dump(res, open(SORTIE / "journal_rejeu.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False)[:3000])
    return res


# ------------------------------------------------------------------ jugements d'un client
CORRECTIONS = ("uri", "point", "commune", "description")


def _maintenant():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def positions(passages):
    """Correspondance des positions d'une mention : c.lecture les compte dans le texte normalise, l'export (ancrage des
    geofacts) dans le texte brut du passage ; c.geofacts porte les deux. Rend (vers_export, vers_lecture), deux dictionnaires
    (passage, debut, fin, motif) -> (debut, fin) ; vides sans c.geofacts (positions alors egales)."""
    f = Path(IDX / "c.geofacts.parquet")
    passages = sorted({int(p) for p in passages})
    if not passages or not f.exists(): return {}, {}
    G = pd.read_parquet(f, columns=["passage", "debut", "fin", "motif", "debut_norm", "fin_norm"],
                        filters=[("passage", "in", passages)])
    vers_export, vers_lecture = {}, {}
    for p, d, fi, m, dn, fn in G.itertuples(index=False):
        if pd.isna(dn) or pd.isna(fn): continue
        vers_export[(int(p), int(dn), int(fn), str(m))] = (int(d), int(fi))
        vers_lecture[(int(p), int(d), int(fi), str(m))] = (int(dn), int(fn))
    return vers_export, vers_lecture


def juger(objet, verdict, auteur, correction=None, valide=True, commentaire="", origine=None, contexte=None, juge_le=None):
    """Inscrit le jugement d'un client sur une mention de c.lecture (ajout seul ; le meme jugement n'est inscrit qu'une fois).

    objet : {passage, debut, fin, motif}, positions de c.lecture (texte normalise), ou celles de l'export avec
    "positions": "export" (ancrage d'un geofact, converti par c.geofacts) ; verdict : juste, partiel, ambigu ou faux ;
    auteur : qui juge ; valide : jugement
    d'une personne (il s'applique a l'export), sinon d'un proposeur automatique (inscrit, rejoue, sans effet) ; correction :
    {uri | point: [lon, lat] | commune: nom | description: texte} ; origine : le client et sa reference (ex. une correction de
    un client) ; contexte : le lieu juge (document, cible). Rend l'entree, avec deja=True si elle etait inscrite."""
    if verdict not in VERDICTS[2]:
        raise ValueError(f"verdict {verdict!r} : attendu {sorted(VERDICTS[2])}")
    if correction is not None and (not isinstance(correction, dict) or not correction or not set(correction) <= set(CORRECTIONS)):
        raise ValueError(f"correction : un objet avec l'une des cles {list(CORRECTIONS)}")
    o = {"type": "mention", "passage": int(objet["passage"]), "debut": int(objet["debut"]), "fin": int(objet["fin"]),
         "motif": str(objet["motif"])}
    if objet.get("positions") == "export":
        _, vers_lecture = positions([o["passage"]])
        o["debut"], o["fin"] = vers_lecture.get((o["passage"], o["debut"], o["fin"], o["motif"]), (o["debut"], o["fin"]))
    L = lecture([o["passage"]])
    m = L[(L.debut == o["debut"]) & (L.fin == o["fin"]) & (L.motif == o["motif"])]
    if not len(m):
        raise KeyError(f"mention absente de {ENSEMBLE} : {o}")
    m = m.iloc[0]
    e = {"auteur": str(auteur), "valide_par": str(auteur) if valide else None, "grille": None, "juge_le": juge_le or _maintenant(),
         "ensemble": ENSEMBLE, "version": version(), "objet": o,
         "contexte_objet": {"livrable_id": str(m.livrable_id), "page": None if pd.isna(m.page) else int(m.page), "strate": m.strate,
                            "resolution": m.resolution, "n_candidats": None if pd.isna(m.n_candidats) else int(m.n_candidats)},
         "verdict": verdict, "correction": correction, "commentaire": commentaire or "", "origine": origine, "contexte": contexte}
    e["id"] = empreinte({k: e[k] for k in ("auteur", "ensemble", "objet", "verdict", "correction")})
    for x in lire_journal():
        if x["id"] == e["id"]:
            return {**x, "deja": True}
    e["inscrit_le"] = _maintenant()
    JOURNAL.mkdir(parents=True, exist_ok=True)
    with open(FICHIER, "a", encoding="utf-8") as f:
        f.write(canon(e) + "\n")
    return e


def applicables():
    """Jugements valides par une personne et toujours d'actualite (valide ou rejoue), par mention (passage, debut, fin, motif),
    positions de c.lecture."""
    par = {}
    for e, st in etats():
        if not e.get("valide_par") or st not in ("valide", "rejoue"): continue
        o = e["objet"]
        par.setdefault((o["passage"], o["debut"], o["fin"], o["motif"]), []).append(e)
    return par


def statut_juge(jugements):
    """Statut d'un lieu juge : verifie si des personnes le jugent juste et aucune faux, exclu dans le cas inverse,
    a_verifier si elles se contredisent ; None si aucun jugement ne tranche (partiel, ambigu)."""
    v = {e["verdict"] for e in jugements}
    if "juste" in v and "faux" in v: return "a_verifier"
    if "juste" in v: return "verifie"
    if "faux" in v: return "exclu"
    return None


def reappliquer(dossier):
    """Applique les jugements a un export deja ecrit (apres un nouveau jugement) et note le bilan dans son manifeste."""
    bilan = appliquer_a_l_export(dossier)
    m = Path(dossier) / "manifeste.json"
    if bilan is not None and m.exists():
        man = json.loads(m.read_text()); man["jugements"] = bilan
        m.write_text(json.dumps(man, ensure_ascii=False, indent=1))
    return bilan


def objet_du_geofact(g):
    """Objet d'un jugement et contexte, depuis un geofact/0.2 : positions de l'export, que juger convertit."""
    a, m = g["ancrage"], g["mention"]
    return ({"passage": a["passage"], "debut": a["debut"], "fin": a["fin"], "motif": m["motif"], "positions": "export"},
            {"document": g["document"]["uri"], "cible": g["cible"]["uri"], "geofact": g["id"], "forme": m.get("forme")})


def appliquer_a_l_export(dossier):
    """Applique les jugements applicables aux geofacts d'un export (geofacts.jsonl.gz, reecrit) ; rend le bilan, ou None
    quand l'espace n'a pas de journal (l'export reste alors identique)."""
    import gzip
    if not FICHIER.exists(): return None
    par = applicables()
    f = Path(dossier) / "geofacts.jsonl.gz"
    bilan = {"jugements_applicables": sum(len(v) for v in par.values()), "geofacts_juges": 0, "par_statut": {}}
    if not f.exists() or not par: return bilan
    vers_export, _ = positions({k[0] for k in par})
    par = {(k[0], *vers_export.get(k, (k[1], k[2])), k[3]): v for k, v in par.items()}
    tmp = f.with_name(f.name + ".tmp")
    with gzip.open(f, "rt", encoding="utf-8") as src, gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as dst:
        for ligne in src:
            g = json.loads(ligne); a = g.get("ancrage") or {}
            js = par.get((a.get("passage"), a.get("debut"), a.get("fin"), (g.get("mention") or {}).get("motif")))
            if js:
                st = statut_juge(js)
                g["jugements"] = [{"id": e["id"], "verdict": e["verdict"], "auteur": e["auteur"], "valide_par": e["valide_par"],
                                   "juge_le": e["juge_le"], "correction": e.get("correction"), "origine": e.get("origine")} for e in js]
                if st:
                    g["statut"] = st; g["mention"]["statut"] = st
                bilan["geofacts_juges"] += 1; bilan["par_statut"][st or "inchange"] = bilan["par_statut"].get(st or "inchange", 0) + 1
                ligne = json.dumps(g, ensure_ascii=False, default=str) + "\n"
            dst.write(ligne)
    tmp.replace(f)
    return bilan


def wilson(k, n, z=1.96):
    if n == 0: return (None, None)
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(c - h, 3), round(c + h, 3))


def mesurer(grille=2):
    """Precision par strate et globale ponderee (estimateur stratifie), sur les jugements valides de la grille."""
    L = lecture(); tailles = L.strate.value_counts().to_dict()
    J = [e for e in lire_journal() if e["grille"] == grille]
    D = pd.DataFrame([{"strate": e["contexte_objet"]["strate"], "verdict": e["verdict"]} for e in J])
    par_strate = {}
    for s, g in D.groupby("strate"):
        n = len(g); c = g.verdict.value_counts().to_dict()
        k_objet = c.get("juste", 0); k_lieu = k_objet + c.get("partiel", 0)
        par_strate[s] = {"taille_reelle": int(tailles.get(s, 0)), "n_juges": n, "verdicts": c,
                         "objet_juste": round(k_objet / n, 3), "ic95_objet": wilson(k_objet, n)}
        if s.startswith("retenu:"):
            par_strate[s].update({"lieu_juste": round(k_lieu / n, 3), "ic95_lieu": wilson(k_lieu, n)})

    def pondere(prefixe, cle):
        ss = [s for s in par_strate if s.startswith(prefixe)]
        N = sum(par_strate[s]["taille_reelle"] for s in ss)
        p = sum(par_strate[s]["taille_reelle"] * par_strate[s][cle] for s in ss) / N
        v = sum((par_strate[s]["taille_reelle"] / N) ** 2 * par_strate[s][cle] * (1 - par_strate[s][cle]) / par_strate[s]["n_juges"]
                for s in ss)
        return {"strates": ss, "mentions": N, "valeur": round(p, 3),
                "ic95": (round(max(0, p - 1.96 * math.sqrt(v)), 3), round(min(1, p + 1.96 * math.sqrt(v)), 3))}

    res = {"grille": grille, "ensemble": ENSEMBLE, "version": version(), "jugements": len(D),
           "noms_retenus_objet_identifie": pondere("retenu:", "objet_juste"),
           "noms_retenus_bonne_localite": pondere("retenu:", "lieu_juste"),
           "noms_rejetes_a_raison": pondere("rejete:", "objet_juste"),
           "mots_de_classe_au_sens_physique": pondere("classe", "objet_juste"),
           "par_strate": par_strate}
    json.dump(res, open(SORTIE / f"mesure_grille{grille}.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "rejouer"
    {"inscrire": inscrire, "rejouer": rejouer, "mesurer": lambda: mesurer(int(sys.argv[2]) if len(sys.argv) > 2 else 2)}[cmd]()

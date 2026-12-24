"""Construire des paquets depuis un registre compile (cote mainteneur) : geoocr donnees construire NOM... --vers DEPOT.

Le depot ecrit est un dossier ; le publier (Hugging Face, S3) est une autre etape, qui ne se fait pas ici. Chaque paquet dit
s'il est publiable (publication.publiable) et pourquoi pas (publication.raisons) : licence a determiner, savoir qui ne
respecte pas la regle de publication, decision de publication non prise. Un paquet non publiable se construit quand meme,
pour une installation sur ses propres machines.

Refus (aucun paquet ecrit) : ensemble non compile ou perime, fichier exclu (DVF), index des services locaux absent.
"""
import datetime
import glob
import json
import os
import re
import shutil
from pathlib import Path

import pyarrow.parquet as pq

from .. import __version__
from ..chemins import REG
from . import FORMAT_DEPOT, FORMAT_PAQUET, ErreurPaquet, _ecrire_json, declarations, serie, sha256


def proprietaire(nom_table, ids):
    """Ensemble d'une table d'index (<ensemble>[.<table>]) : l'identifiant le plus long qui la prefixe."""
    meilleur = None
    for i in ids:
        if (nom_table == i or nom_table.startswith(i + ".")) and (meilleur is None or len(i) > len(meilleur)): meilleur = i
    return meilleur


def tables_index(i, ids, reg):
    return sorted(f"index/{p.name}" for p in (reg / "index").glob("*.parquet") if proprietaire(p.name[:-len(".parquet")], ids) == i)


def sources_amont(i, ens, manifestes):
    """Sources (nature source) dont un ensemble est compile, directement ou par d'autres : producteur, adresse, licence,
    millesime declare (sinon null) et date de compilation de son index."""
    vus, pile, res = set(), [i], {}
    while pile:
        x = pile.pop()
        if x in vus or x not in ens: continue
        vus.add(x)
        d = ens[x]
        if d["nature"] == "source":
            s, det = d["source"], d["source"].get("detection", {})
            res[x] = {"producteur": s.get("producteur"), "adresse": s.get("acces", {}).get("url"), "licence": s.get("licence"),
                      "millesime": det.get("valeur") if det.get("type") == "millesime" else None,
                      "compile_le": (manifestes(x) or {}).get("compile_le")}
        pile.extend(d.get("composition", {}).get("entrees", []))
    return dict(sorted(res.items()))


def controler_savoir(chemin, regle, sans=(), textes_admis=()):
    """Raisons pour lesquelles une table de savoir ne se publie pas (regle publication_savoirs), ou [].
    sans : colonnes que le paquet retire (non controlees) ; textes_admis : colonnes dont les textes longs ont ete juges."""
    raisons, s = [], pq.read_schema(chemin)
    garder = [c for c in s.names if c not in set(sans)]
    interdites = re.compile(regle["colonnes_interdites"])
    for c in garder:
        if interdites.match(c): raisons.append(f"colonne {c} (identifiant de document ou passage)")
    import duckdb
    con = duckdb.connect()
    for c in garder:
        t = str(s.field(c).type)
        if c in regle["colonnes_de_compte"] and t.startswith(("int", "uint")):
            n = con.execute(f'select count(*) from read_parquet(?) where "{c}" < ?', [str(chemin), regle["documents_min"]]).fetchone()[0]
            if n: raisons.append(f"{n} lignes de {c} < {regle['documents_min']}")
        elif t in ("string", "large_string") and c not in set(textes_admis):
            n = con.execute(f'select count(*) from read_parquet(?) where length("{c}") > ?', [str(chemin), regle["texte_max"]]).fetchone()[0]
            if n: raisons.append(f"{n} valeurs de {c} de plus de {regle['texte_max']} caracteres")
    con.close()
    return raisons


def _index_services_locaux(reg, regles):
    from .. import identites as IDM
    from .. import services_locaux as SL
    v = IDM.version_cle_services(regles["identites"])
    p = SL.chemin_index(v)
    if not p.exists():
        raise ErreurPaquet("index des services locaux absent pour ces sources et ce code : lire un document "
                           "(geoocr lire) pour le compiler, puis reconstruire")
    SL._noter_cle(p, v)
    return [str(p.relative_to(reg)), str((p.parent / "cle.json").relative_to(reg))]


def construire(noms, vers, version=None, journal=print):
    """Ecrit les paquets nommes dans le depot vers (dossier) depuis le registre courant. Rend {nom: resume}."""
    from .. import espaces as ES
    from .. import geomind_pilote as G
    if ES.ESPACE: raise ErreurPaquet("construire se lance sur le registre, hors espace de lecture (GEOOCR_ESPACE)")
    reg, vers = REG, Path(vers)
    D = declarations(); catalogue, regle_savoirs, exclus = D["paquets"], D["publication_savoirs"], D["exclus"]
    inconnus = [n for n in noms if n not in catalogue]
    if inconnus: raise ErreurPaquet(f"paquets non declares : {inconnus} (declares : {sorted(catalogue)})")
    ens, regles, preds = G.charger(); memo = {}
    ids = set(ens)

    def manifeste(i):
        p = G.chemin_manifeste(i)
        return json.load(open(p)) if p.exists() else None

    res = {}
    for nom in noms:
        d = catalogue[nom]; v = version or d["version"]; raisons = []
        fichiers, ensembles, licences_fichiers, ecartes = [], {}, {}, {}
        retirees = d.get("colonnes_retirees", {}); a_filtrer = {}
        admis_texte = {}
        for cle in d.get("textes_admis", {}):
            table, colonne = cle.split(":")
            admis_texte.setdefault(table, set()).add(colonne)
        for i in d["ensembles"]:
            m = manifeste(i)
            if not m: raise ErreurPaquet(f"{nom} : {i} n'est pas compile")
            att = G.manifeste_attendu(i, ens, regles, preds, memo)
            if m["empreinte"] != att["empreinte"]: raise ErreurPaquet(f"{nom} : {i} est perime (geoocr registre compiler {i})")
            tables = tables_index(i, ids, reg)
            if not tables: raise ErreurPaquet(f"{nom} : {i} n'a pas d'index")
            fichiers += tables + [f"index/{i}.manifeste.json"]
            ensembles[i] = {"titre": ens[i].get("titre"), "nature": ens[i]["nature"], "empreinte": m["empreinte"],
                            "licence": m["licence_resultante"], "compile_le": m.get("compile_le"),
                            "publication": m.get("publication"), "tables": [t[len("index/"):] for t in tables],
                            "sources": sources_amont(i, ens, manifeste)}
            for t in tables:
                if i in retirees: a_filtrer[t] = list(retirees[i]["colonnes"])
            if d.get("savoirs"):
                for t in tables:
                    raisons += [f"{t[len('index/'):]} : {r}" for r in controler_savoir(
                        reg / t, regle_savoirs, sans=a_filtrer.get(t, ()), textes_admis=admis_texte.get(t[len("index/"):], ()))]
        for i, raison in d.get("manifestes_seuls", {}).items():
            m = manifeste(i)
            if not m: raise ErreurPaquet(f"{nom} : {i} n'est pas compile")
            att = G.manifeste_attendu(i, ens, regles, preds, memo)
            if m["empreinte"] != att["empreinte"]: raise ErreurPaquet(f"{nom} : {i} est perime (geoocr registre compiler {i})")
            fichiers.append(f"index/{i}.manifeste.json")
            ensembles[i] = {"titre": ens[i].get("titre"), "nature": ens[i]["nature"], "empreinte": m["empreinte"],
                            "licence": m["licence_resultante"], "compile_le": m.get("compile_le"),
                            "publication": m.get("publication"), "tables": [], "manifeste_seul": raison,
                            "sources": sources_amont(i, ens, manifeste)}
        lpf = d.get("licence_par_fichier")
        for motif in d["fichiers"]:
            for f in sorted(glob.glob(str(reg / motif), recursive=True)):
                if not os.path.isfile(f): continue
                rel = str(Path(f).relative_to(reg))
                if lpf and Path(rel).match(lpf["motif"]):
                    lu = str(json.load(open(f)).get(lpf["champ"]) or "non precisee")
                    if lu not in lpf["acceptees"]:
                        ecartes[lu] = ecartes.get(lu, 0) + 1; continue
                    licences_fichiers[rel] = lpf["acceptees"][lu]
                fichiers.append(rel)
        if d.get("services_locaux"): fichiers += _index_services_locaux(reg, regles)
        fichiers = sorted(set(fichiers))
        interdits = [f for f in fichiers if re.search(exclus["motif"], f.lower())] + \
                    [i for i in ensembles if re.search(exclus["motif"], i.lower())]
        if interdits: raise ErreurPaquet(f"{nom} : {exclus['raison']} ({interdits[:3]})")
        # licences : celle de chaque ensemble (manifeste), des fichiers hors ensembles (declaree), par fichier si lue
        licences = {}
        for i, e in ensembles.items(): licences.setdefault(e["licence"], []).append(i)
        hors = [f for f in fichiers if not f.startswith("index/") and f not in licences_fichiers]
        if hors and d.get("licence"): licences.setdefault(d["licence"]["licence"], []).append(f"{len(hors)} fichiers de cache")
        par_fichier = {}
        for f, l in licences_fichiers.items(): par_fichier[l] = par_fichier.get(l, 0) + 1
        for l, n in par_fichier.items(): licences.setdefault(l, []).append(f"{n} fichiers (licence lue dans le fichier)")
        admises = d.get("licences_admises", {})
        for l in licences:
            if l == "a determiner par livrable" or l.startswith("variable"):
                non_admis = sorted(str(x) for x in licences[l] if x not in admises)
                if non_admis: raisons.append(f"licence {l!r} : {non_admis[:6]}")
        if d.get("savoirs") and not d.get("decision_publication"):
            raisons.append("savoirs appris d'un corpus : decision de publication de l'espace source non prise")
        decision = d.get("decision_publication") if d.get("savoirs") else None
        if decision and decision.get("licence"):
            licences.setdefault(decision["licence"], []).append("savoirs agreges (decision de publication)")
        # copie, jamais de lien dur : le registre reecrit certains fichiers sur place (manifestes recompiles), ce qui
        # changerait un paquet deja construit (constat du 2026-12-21 : noyau 0.1.0 altere par la recompilation de
        # c.grammaire_noms)
        racine = vers / nom / v
        if racine.exists(): shutil.rmtree(racine)
        liste = []
        for f in fichiers:
            src, dst = reg / f, racine / "fichiers" / f
            dst.parent.mkdir(parents=True, exist_ok=True)
            if f in a_filtrer:
                tab = pq.read_table(src)
                pq.write_table(tab.drop_columns([c for c in a_filtrer[f] if c in tab.column_names]), dst)
            else:
                shutil.copy2(src, dst)
            st = src.stat()
            e = {"chemin": f, "octets": dst.stat().st_size, "sha256": sha256(dst), "mtime": int(st.st_mtime)}
            if f in a_filtrer: e["colonnes_retirees"] = a_filtrer[f]
            if f in licences_fichiers: e["licence"] = licences_fichiers[f]
            liste.append(e)
        m = {"format": FORMAT_PAQUET, "nom": nom, "version": v, "titre": d["titre"], "requiert": d.get("requiert", []),
             "geoocr": {"construit_avec": __version__, "serie": serie(__version__)},
             "construit_le": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
             "ensembles": ensembles, "licences": {l: sorted(map(str, x)) for l, x in sorted(licences.items())},
             "licences_admises": {i: admises[i] for i in sorted(admises) if i in ensembles},
             "ecartes": {"par_licence": ecartes, "raison": "licence absente ou non redistribuable : acquis a la demande"} if ecartes else {},
             "publication": {"publiable": not raisons, "raisons": raisons},
             "colonnes_retirees": retirees, "textes_admis": d.get("textes_admis", {}), "decision_publication": decision,
             "octets": sum(e["octets"] for e in liste), "fichiers": liste}
        _ecrire_json(racine / "paquet.json", m)
        p_idx = vers / "index.json"
        idx = json.load(open(p_idx)) if p_idx.exists() else {"format": FORMAT_DEPOT, "paquets": {}}
        idx["paquets"][nom] = sorted(set(idx["paquets"].get(nom, [])) | {v})
        _ecrire_json(p_idx, idx)
        res[nom] = {"version": v, "fichiers": len(liste), "octets": m["octets"], "licences": sorted(licences),
                    "publiable": not raisons, "raisons": raisons[:12], "ecartes": ecartes}
        journal(f"{nom} {v} : {len(liste)} fichiers, {m['octets'] / 1e6:.1f} Mo, publiable={not raisons}")
    return res

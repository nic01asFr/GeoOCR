"""Convergence des resultats de lecture : relations entre resultats, cles de lecture deduites, confirmation ou infirmation.

Principes decides avec l'utilisateur (2026-12-17) :
- qu'un meme identifiant sorte de deux chemins n'est qu'une indication parmi d'autres : il traduit des liens deja faits ;
- les relations utiles entre resultats sont :
  geographiques  : candidat dans une commune du document (point dans le polygone communal), dans une commune voisine,
                   proche des candidats des autres mentions du meme passage ou d'un objet compose ;
  informelles    : dans les donnees des referentiels, un nom qui en contient un autre (Pointe de Bonnieu / Bonnieu,
                   Route de Port-de-Bouc / Port-de-Bouc), le meme nom dans deux sources au meme endroit ;
  textuelles     : une forme incluse dans une forme plus longue resolue lui est rattachee (Berre dans etang de Berre) ;
- les associations donnent de nouvelles cles de lecture : le territoire communal etabli rend lisibles les noms des objets
  qui s'y trouvent (une forme ecartee comme mot courant est reprise si d'autres resultats la recoupent) ; une proposition
  que rien ne recoupe, alors que le territoire est connu, est infirmee ; on itere jusqu'a stabilite.
Ce module sert a la compilation du corpus (c.convergence) et a la lecture d'un texte isole (lire_texte.py).
"""
import collections
import re

import numpy as np
import pandas as pd
from . import espaces as ES
from . import parallele as PA
from shapely import STRtree, points
from shapely.geometry import Point

PREFIXE = re.compile(r"^(ign|ban|insee|siren|osm|departement|region|pays):")


def ids_de(resolution):
    """Identifiants d'une resolution « a|b|c » ; les identifiants BAN contiennent eux-memes une barre (ban:voie:13041|Route Blanche)."""
    out = []
    for t in str(resolution or "").split("|"):
        if not t: continue
        if PREFIXE.match(t) or not out: out.append(t)
        else: out[-1] += "|" + t
    return out


def inclut(a, b):
    """Le nom a contient le nom b, mot pour mot, et lui est different."""
    return a != b and f" {b} " in f" {a} "


class Voisines(dict):
    """Communes voisines d'une commune (polygones a moins de la marge), calculees a la premiere demande : un document ne
    regarde que les voisines de ses communes principales, pas celles des 35 000 communes du referentiel."""

    def __init__(self, codes, geoms, arbre, marge):
        super().__init__()
        self.arbre, self.marge, self.geoms, self.codes = arbre, marge, geoms, codes
        self.rang = collections.defaultdict(list)
        for i, c in enumerate(codes): self.rang[c].append(i)

    def __missing__(self, code):
        v = set()
        for i in self.rang.get(code, ()):
            v.update(self.codes[k] for k in self.arbre.query(self.geoms[i].buffer(self.marge), predicate="intersects") if k != i)
        self[code] = v
        return v


class Lieux:
    """Position (Lambert 93), commune par inclusion geographique, nom et source de chaque entite du gazetteer ;
    communes voisines par contact des polygones."""

    def __init__(self, ent, communes, R):
        poly = communes[["code_insee", "geometry"]].reset_index(drop=True)
        codes, geoms = poly.code_insee.to_numpy(), poly.geometry.values
        arbre = STRtree(geoms)
        self.voisines = Voisines(codes, geoms, arbre, R["communes_voisines_marge_m"])
        e = ent[ent.x.notna() & ent.y.notna()]
        ip, ic = arbre.query(points(e.x.to_numpy(), e.y.to_numpy()), predicate="within")
        commune = dict(zip(e.index[ip], codes[ic]))
        self.classe = dict(zip(ent.index, ent.categorie)) if "categorie" in ent.columns else {}
        self.info = {}
        for i, x, y, nom, insee in zip(ent.index, ent.x, ent.y, ent.nom_norm, ent.insee):
            cs = frozenset(c for c in (commune.get(i), insee if isinstance(insee, str) and len(insee) == 5 else None) if c)
            self.info[i] = (x if pd.notna(x) else None, y if pd.notna(y) else None, cs, nom, i.split(":")[0])

    def de(self, id_):
        """(x, y, communes, nom, source). communes : commune qui contient le point ET commune que le referentiel donne a
        l'objet ; elles different en limite de commune (voie BAN de Martigues dont le point tombe a Port-de-Bouc)."""
        if id_ in self.info: return self.info[id_]
        if id_.startswith("insee:") and len(id_) == 11: return (None, None, frozenset([id_[6:]]), None, "insee")
        return None


def meme_designation(a, b):
    """Deux formes dont l'une contient l'autre (Tamaris, les Tamaris, chemin des Tamaris) : variantes d'une meme designation,
    qui ne s'appuient pas l'une l'autre comme des resultats independants."""
    return a == b or inclut(a, b) or inclut(b, a)


def _poids(appuis, R):
    return round(sum(R["poids"][a] for a in appuis), 3)


def _groupes(cands, lieux, R):
    """Candidats de meme nom a moins de meme_lieu_m : un seul lieu vu par plusieurs sources."""
    gs = []
    for c in cands:
        x, y, _co, nom, _s = lieux.de(c)
        for g in gs:
            if g["nom"] == nom and x is not None and g["x"] is not None and np.hypot(x - g["x"], y - g["y"]) <= R["meme_lieu_m"]:
                g["ids"].append(c); break
        else:
            gs.append({"ids": [c], "nom": nom, "x": x, "y": y})
    return gs


def _classes_doc(classes, lid, props, R):
    """Appuis de classe (seconde passe) : ce que l'analyse a appris de la classe des lieux, a trois echelles.
    classes = {"prior": {signature: {classe: part}}, "obs": {document: [(passage, position, signature, classe)]}} (c.patrons :
    classes trouvees par signature sur le corpus ; observations etablies du document a la premiere passe).
    -> (signature a (passage, position), profil du document hors designation donnee)"""
    obs = classes["obs"].get(str(lid), [])
    sig_at = {(p, q): s for p, q, s, _k in obs}
    cls_at = {(p, q): k for p, q, _s, k in obs}
    prof = collections.Counter(cls_at.values())
    pos_motif = collections.defaultdict(list)
    for p in props: pos_motif[p["r"].motif].append((p["r"].passage, p["r"].debut))
    def profil_hors(motif):
        # la designation evaluee ne compte pas dans le profil qui la juge (la premiere passe a pu se tromper sur elle)
        c = prof.copy()
        for pq in pos_motif.get(motif, ()):
            if pq in cls_at: c[cls_at[pq]] -= 1
        return +c
    return sig_at, profil_hors


def _appuis_classe(classes_g, r, sig_at, profil_hors, prior, etablis, A):
    """classes_g : classes des candidats du groupe ; etablis : (designation, nature, x, y, passage, classe)."""
    ap = set()
    pr = prior.get(sig_at.get((r.passage, r.debut)))
    if pr and any(pr.get(k, 0) >= A["part_min_patron"] for k in classes_g): ap.add("classe:patron")
    pf = profil_hors(r.motif); tot = sum(pf.values())
    if tot >= A["observations_min_profil"] and any(pf[k] / tot >= A["part_min_profil"] for k in classes_g):
        ap.add("classe:profil_document")
    vois = collections.Counter(k for m, k in {(e[0], e[5]) for e in etablis if e[4] == r.passage and e[5]
                                                and not meme_designation(e[0], r.motif)})
    if vois:
        haut = max(vois.values())
        if haut >= A["voisins_min"] and classes_g & {k for k, n in vois.items() if n == haut}: ap.add("classe:voisins_passage")
    return ap


def _document(lid, Md, Od, lieux, gaz, R, xy_objets, formes_doc=None, geom_de=None, relations=None, classes=None):
    reprise = set(R["reprise"]["raisons"])
    props = []
    for r in Md.itertuples():
        if r.statut == "retenu" and str(r.categorie).startswith("territoire"):
            props.append({"r": r, "type": "territoire", "cands": ids_de(r.resolution)}); continue
        if r.statut == "retenu":
            cands = ids_de(r.resolution); typ = "lieu"
        elif r.raison in reprise:
            cands = list(gaz.get(r.motif, [])); typ = "rejete"
        else:
            continue
        cands = [c for c in cands if lieux.de(c)][: R["candidats_max"] if typ == "lieu" else R["candidats_max_reprise"]]
        if cands: props.append({"r": r, "type": typ, "cands": cands, "choix": None, "statut": None})
    # objets composes : etendue dans le texte, nom, position (reference du gazetteer ou objet trouve par service)
    objets = []
    for i, o in Od.iterrows():
        # un objet compose n'est un chemin independant que s'il est trouve par service ou resolu sans ambiguite : resolu par la
        # meme recherche ambigue que ses variantes, il ne ferait que les repeter (chemin des Tamaris de Rognac / Tamaris)
        ref = [c for c in ids_de(o.resolution) if o.statut == "reference" and lieux.de(c) and lieux.de(c)[0] is not None]
        pts = [lieux.de(ref[0])[:2]] if len(ref) == 1 else []
        if i in xy_objets: pts = [xy_objets[i]]
        objets.append({"passage": o.passage, "debut": o.debut, "fin": o.fin, "nom": " ".join(str(o.forme).split()), "pts": pts,
                       "resolu": bool(pts), "forme": o.forme})
    lieux_props = [p for p in props if p["type"] != "territoire"]
    # liens constates sur les geometries reelles des resultats remontes (liens_constates.py) : appui geographique topologique
    # un grand contenant (etang de Berre, 155 km2) ne dit presque rien de ce qui le borde : seules les formes de taille
    # locale appuient (surface et longueur bornees par la regle)
    if formes_doc:
        formes_doc = [(m, g) for m, g in formes_doc if g.area <= R["lien_constate_surface_max_m2"] and g.length <= R["lien_constate_longueur_max_m"]
                      or g.geom_type == "Point"]
    arbre_formes = STRtree([g for _m, g in formes_doc]) if formes_doc else None
    noms_formes = [m for m, _g in formes_doc] if formes_doc else []
    for p in lieux_props: p["groupes"] = _groupes(p["cands"], lieux, R)
    # appuis de classe : seulement pour departager des groupes de classes differentes (jamais pour confirmer un candidat seul)
    A = R["appuis_de_classe"]
    if classes is not None:
        sig_at, profil_hors = _classes_doc(classes, lid, lieux_props, R)
        for p in lieux_props:
            for g in p["groupes"]: g["classes"] = {lieux.classe.get(c) for c in g["ids"]} - {None}
            p["discrimine_classe"] = len({frozenset(g["classes"]) for g in p["groupes"]}) > 1

    def communes_de(ids):
        return set().union(*(lieux.de(c)[2] for c in ids)) if ids else set()

    T = None
    for it in range(1, R["iterations_max"] + 1):
        # 1. territoire communal : formes distinctes dont la proposition retenue (ou reprise) designe une seule commune ;
        #    la diversite des formes compte, pas la repetition d'une meme forme (adresse en en-tete de page)
        votes = collections.defaultdict(lambda: collections.defaultdict(set))
        for p in lieux_props:
            ids = p["choix"] if p["choix"] is not None else (p["cands"] if p["type"] == "lieu" else [])
            if p["statut"] == "infirme": continue
            cs = communes_de(ids)
            if len(cs) == 1: votes[next(iter(cs))][p["r"].motif].add(p["r"].passage)
        tot = sum(len(v) for v in votes.values())
        part = {c: len(v) / tot for c, v in votes.items()} if tot else {}
        haut = max(part.values()) if part else 0
        principales = {c for c, x in part.items() if x >= R["territoire_communal"]["part_principale"] or x == haut}
        mentionnees = set(part)
        voisines = set().union(*(lieux.voisines[c] for c in principales)) - mentionnees if principales else set()
        connu = haut >= R["territoire_communal"]["part_territoire_connu"]
        # 2. resultats etablis (cles de lecture deduites) : propositions a un seul lieu ou deja tranchees, communes nommees,
        #    objets composes resolus ; une proposition encore ambigue ne sert d'appui a personne
        etablis = []  # (nom, nature, x, y, passage)
        communes_passage = collections.defaultdict(list)  # passage -> [(designation, commune)] des resultats etablis
        for p in lieux_props:
            if p["type"] == "rejete" and p["statut"] != "repris": continue
            if p["statut"] in ("infirme", "ambigu", "rejete_confirme", "sans_candidat"): continue
            if p["statut"] is None and len(p["groupes"]) > 1: continue
            nature = "commune" if all(c.startswith("insee:") for c in p["cands"]) else "mention"
            cs = communes_de(p["choix"] if p["choix"] is not None else p["cands"])
            if len(cs) == 1: communes_passage[p["r"].passage].append((p["r"].motif, next(iter(cs))))
            for c in (p["choix"] if p["choix"] is not None else p["cands"]):
                x, y = lieux.de(c)[:2]
                if x is not None: etablis.append((p["r"].motif, nature, x, y, p["r"].passage, lieux.classe.get(c)))
        for o in objets:
            for x, y in o["pts"]: etablis.append((o["nom"], "objet", x, y, o["passage"], None))
        ids_ailleurs = collections.defaultdict(set)  # objet designe sans ambiguite par une autre forme : indication seulement
        for p in lieux_props:
            if p["type"] == "lieu" and len(p["cands"]) == 1: ids_ailleurs[p["cands"][0]].add(p["r"].motif)

        def proche(x, y, liste, d):
            return any(np.hypot(x - a, y - b) <= d for a, b in liste)

        # 3. appuis de chaque candidat, decision, nouvelles cles
        change = False
        for p in lieux_props:
            r = p["r"]
            ens = []
            for g in p["groupes"]:
                ap = set()
                autres = [e for e in etablis if not meme_designation(e[0], r.motif)]
                for c in g["ids"]:
                    x, y, cos, nom, src = lieux.de(c)
                    if any(co in cos for m, co in communes_passage[r.passage] if not meme_designation(m, r.motif)):
                        ap.add("geo:commune_du_passage")  # inclusion : le lieu est dans une commune citee a cote de lui
                    for co in cos:
                        # une commune n'appuie que si d'autres designations y votent : pas d'appui par soi-meme ni par ses variantes
                        if not any(not meme_designation(m, r.motif) for m in votes.get(co, {})) and co not in voisines: continue
                        if co in principales: ap.add("geo:commune_principale")
                        elif co in mentionnees: ap.add("geo:commune_mentionnee")
                        elif co in voisines: ap.add("geo:commune_voisine")
                    if x is not None:
                        if proche(x, y, [(e[2], e[3]) for e in autres if e[4] == r.passage], R["voisinage_m"]):
                            ap.add("geo:voisin_du_passage")
                        if nom:
                            liens = [e for e in etablis if e[0] != r.motif and (inclut(e[0], nom) or inclut(nom, e[0]))
                                     and np.hypot(x - e[2], y - e[3]) <= R["lien_de_nom_m"]]
                            if any(e[1] in ("commune", "objet") for e in liens): ap.add("nom:lien_de_nom_autre_chemin")
                            elif liens: ap.add("nom:lien_de_nom_variante")
                    if ids_ailleurs.get(c, set()) - {r.motif}: ap.add("id:meme_objet")
                    if relations and c in relations.get((r.passage, r.debut), ()):
                        ap.add("geo:relation_enoncee")  # relation du texte (au nord de, traverse, dans...) verifiee sur les geometries
                    if arbre_formes is not None:
                        gc = (geom_de(c) if geom_de else None) or (Point(x, y) if x is not None else None)
                        if gc is not None and any(not meme_designation(noms_formes[k], r.motif) for k in
                                                  arbre_formes.query(gc.buffer(R["lien_constate_tolerance_m"]), predicate="intersects")):
                            ap.add("geo:lien_constate")
                if len({lieux.de(c)[4] for c in g["ids"]}) > 1: ap.add("nom:sources_concordantes")
                if classes is not None and p.get("discrimine_classe"):
                    ap |= _appuis_classe(g["classes"], r, sig_at, profil_hors, classes["prior"], etablis, A)
                if p["type"] == "rejete" and not any(lieux.de(c)[2] & (mentionnees | voisines) for c in g["ids"]):
                    continue  # cle deduite : seuls les objets du territoire du document rendent lisible une forme ecartee
                ens.append((_poids(ap, R), sorted(ap), g))
            ens.sort(key=lambda e: (-e[0], e[2]["ids"][0]))
            s1 = ens[0][0] if ens else 0; s2 = ens[1][0] if len(ens) > 1 else 0
            if p["type"] == "lieu" and all(c.startswith("insee:") for c in p["cands"]) and r.raison not in ("cle_de_lecture", "cle_de_lecture_commune_citee"):
                # un nom de commune du referentiel officiel la designe : il vote, il n'est pas juge (y compris un nom complet lu par
                # une cle de lecture) ; une commune proposee par une cle (repechee, forme courte) est une hypothese : jugee comme un lieu
                st, choix = "commune", p["cands"]
            elif p["type"] == "rejete":
                ok = ens and s1 >= R["reprise"]["score_min"] and (len(ens) == 1 or s1 - s2 >= R["marge"])
                st, choix = ("repris", ens[0][2]["ids"]) if ok else ("rejete_confirme", [])
            elif not ens:
                st, choix = "sans_candidat", []
            elif s1 == 0 and connu and r.raison == "cle_de_lecture_commune_citee":
                st, choix = "hors_territoire", p["cands"]  # commune reconnue, citee hors du territoire du document : ni fausse, ni etablie ici
            elif s1 == 0 and connu:
                st, choix = "infirme", []
            elif len(ens) == 1:
                st = "confirme" if s1 >= R["seuil_confirme"] else "faible"; choix = ens[0][2]["ids"]
            elif s1 >= R["seuil_confirme"] and s1 - s2 >= R["marge"]:
                st, choix = "departage", ens[0][2]["ids"]
            else:
                st, choix = "ambigu", [c for e in ens if e[0] == s1 for c in e[2]["ids"]]
            nouveau = (st, tuple(choix))
            if nouveau != (p["statut"], tuple(p["choix"] or ())): change = True
            p.update(statut=st, choix=choix, score=s1, ecart=round(s1 - s2, 3), appuis=",".join(ens[0][1]) if ens else "", iteration=it)
        T = [(lid, c, len(votes[c]), sum(len(s) for s in votes[c].values()), round(part[c], 3),
              "principale" if c in principales else "mentionnee") for c in sorted(part)]
        if not change: break

    lignes = []
    for p in props:
        r = p["r"]
        incl = [o for o in objets if o["passage"] == r.passage and o["debut"] <= r.debut and r.fin <= o["fin"]
                and o["fin"] - o["debut"] > r.fin - r.debut]
        rattache = incl[0]["forme"] if incl and incl[0]["resolu"] else ""
        if p["type"] == "territoire":
            deps = {c[:2] for c in mentionnees}
            codes = [c.split(":")[1] for c in p["cands"] if c.startswith("departement:")]
            st = ("recoupe" if any(d in deps for d in codes) else "isole") if codes else "non_evalue"
            lignes.append([lid, r.passage, r.debut, r.fin, r.motif, r.statut, r.raison, r.categorie, st, "", "", 0, 0, "", 0])
            continue
        st = "rattache" if rattache and p["statut"] not in ("rejete_confirme",) else p["statut"]
        lignes.append([lid, r.passage, r.debut, r.fin, r.motif, r.statut, r.raison, r.categorie, st, " ; ".join(p["choix"] or []),
                       "|".join(sorted(communes_de(p["choix"] or []))), p["score"], p["ecart"], p["appuis"], p["iteration"]])
        if rattache: lignes[-1][13] = (lignes[-1][13] + ",texte:inclus_dans " + rattache).lstrip(",")
    return lignes, T or []


COLONNES = ["livrable_id", "passage", "debut", "fin", "motif", "statut_lecture", "raison", "categorie", "convergence", "choix",
            "communes_choix", "score", "ecart", "appuis", "iteration"]


_ETAT = {}

@ES.a_reinitialiser
def _nouvel_espace():
    _ETAT.clear()


def _documents(lots):
    """Un lot de documents (processus fils) : l'etat partage (lieux, gazetteer, regles) est herite du parent."""
    E = _ETAT; C, T = [], []
    for lid, Md, Od in lots:
        gaz = E["gaz"](lid) if callable(E["gaz"]) else E["gaz"]
        c, t = _document(lid, Md, Od, E["lieux"], gaz, E["R"], E["xy"], E["formes"].get(lid), E["geom_de"], E["relations"],
                         E["classes"])
        C += c; T += t
    return C, T


def converger(M, O, lieux, gaz, R, xy_objets=None, formes=None, geom_de=None, relations=None, nproc=None, classes=None):
    """M : mentions (c.lecture ou lire_texte) ; O : objets composes ; gaz : {forme normalisee: [entites du gazetteer]}, ou
    fonction document -> vue de ce dictionnaire restreinte a son territoire ;
    xy_objets : {index de O: (x, y)} des objets trouves par service ; formes : {document: [(designation, geometrie L93)]} des
    resultats etablis dont on a constate la geometrie reelle ; geom_de : entite -> geometrie reelle (ou None) ; relations : {(passage, debut): candidats qui verifient une relation
    enoncee avec un resultat etabli} (relations_enoncees.py). Renvoie (C, T) : une ligne par mention de nom evaluee,
    et le territoire communal de chaque document."""
    noms = M[M.genre == "nom"]
    par_doc_O = {l: g for l, g in O.groupby("livrable_id", sort=False)} if len(O) else {}
    lots = [(lid, Md.sort_values(["passage", "debut"]), par_doc_O.get(lid, O.iloc[:0])) for lid, Md in noms.groupby("livrable_id", sort=True)]
    _ETAT.update(lieux=lieux, gaz=gaz, R=R, xy=xy_objets or {}, formes=formes or {}, geom_de=geom_de, relations=relations,
                 classes=classes)
    if PA.FORK and nproc and nproc > 1 and len(lots) > nproc:
        import gc, multiprocessing as mp
        gc.freeze()
        with mp.get_context("fork").Pool(nproc) as pool:
            res = pool.map(_documents, [lots[i::nproc] for i in range(nproc)])
        gc.unfreeze()
    else:
        res = [_documents(lots)]
    C, T = [], []
    for c, t in res: C += c; T += t
    C = pd.DataFrame(C, columns=COLONNES).sort_values(["livrable_id", "passage", "debut"], kind="stable").reset_index(drop=True)
    T = pd.DataFrame(T, columns=["livrable_id", "commune", "formes", "mentions", "part", "role"])
    return C, T

"""geomind, pilote 13 : grammaire des noms et composition classe + nom.

Deux compilateurs, importes par geomind_pilote.py :
- c_grammaire_noms : extrait des referentiels la grammaire de formation des noms (tete de nom, connecteur, specifique),
  chaque tete reliee aux classes et natures qui la portent et aux noeuds du lexique des classes ; compile un motif par tete ;
- c_composition : applique ces motifs aux passages lus, delimite le specifique par la majuscule, puis resout l'objet
  compose (objet nomme du referentiel, sinon objet compose ancre sur le specifique).
"""
import collections
import json
import multiprocessing as mp
import re

import ahocorasick
import duckdb
import pandas as pd

from . import normalisation as V
from . import memoire as ME
from . import parallele as PA
from . import espaces as ES

G = {}

@ES.a_reinitialiser
def _nouvel_espace():
    G.clear()
SEPARATEUR = re.compile(r"[,.;:()\[\]|/]|\s[-\u2013\u2014]\s")


def _connecteurs(regle):
    return sorted(regle["connecteurs"], key=lambda c: (-len(c.split()), c))


def decouper(nom_norm, conns):
    """'echangeur des arnavaux' -> ('echangeur', 'des', 'arnavaux') ; None si le nom ne commence pas par une tete."""
    toks = nom_norm.split()
    if len(toks) < 2 or toks[0] in V.ARTICLES or toks[0].isdigit() or len(toks[0]) < 3:
        return None
    tete, reste, conn = toks[0], toks[1:], ""
    for c in conns:
        cs = c.split()
        if reste[:len(cs)] == cs and len(reste) > len(cs):
            conn, reste = c, reste[len(cs):]
            break
    return tete, conn, " ".join(reste)


def formes_tete(tete):
    return {tete} | set(V.pluriels(tete))


# =============================================================== grammaire
GABARIT = re.compile(r"^\{(\w+)\}$")


def noms_declares(ens, entrees, lire):
    """Noms de toutes les entrees qui declarent, pour un champ de nom, comment le lire en grammaire (referentiel, classe, nature).

    Une valeur « {colonne} » se lit dans la ligne ; une autre valeur est une constante. valeurs_uniques : chaque nom distinct une fois.
    """
    noms = []   # nom_norm, referentiel, classe, nature, nom
    for e in entrees:
        decl = [n for n in ens[e].get("noms", []) if n.get("grammaire")]
        if not decl: continue
        df = lire(e)
        for n in decl:
            g = n["grammaire"]
            def val(spec, ligne):
                m = GABARIT.match(spec)
                return getattr(ligne, m.group(1)) if m else spec
            if g.get("valeurs_uniques"):
                for nom in df[n["champ"]].dropna().unique():
                    noms.append((V.norm(nom), g["referentiel"], g["classe"], g["nature"], nom))
            else:
                for ligne in df.itertuples():
                    nom = getattr(ligne, n["champ"])
                    if not isinstance(nom, str): continue
                    noms.append((V.norm(nom), g["referentiel"], val(g["classe"], ligne), val(g["nature"], ligne), nom))
    return noms


def c_grammaire_noms(ctx, lire, ecrire, ens):
    R = ctx.regles["grammaire_noms"]
    conns = _connecteurs(R)
    formes_cl = lire("c.classes", ".formes")
    # un nom est lu dans son departement : la grammaire d'un departement suit les memes regles que celle du pilote 13, et la
    # grammaire nationale est l'union des tetes gardees par departement (seuils d'effectif sans effet d'echelle)
    noms = [(*n, "") for n in noms_declares(ens, ctx.d["composition"]["entrees"], lire)]
    if "c.gazetteer" in ctx.d["composition"]["entrees"]:
        ng = lire("c.gazetteer", ".noms_grammaire")
        noms += [(V.norm(n), r, c, t, n, d) for n, r, c, t, d in zip(ng.nom, ng.referentiel, ng.classe, ng.nature, ng.dep) if isinstance(n, str)]
    mots_conn = {w for c in conns for w in c.split()}
    lignes, internes = [], collections.Counter()
    apres_conn, final_ou_conn = collections.Counter(), collections.Counter()
    for nn, ref, cl, nat, brut, dep in noms:
        d = decouper(nn, conns)
        toks = nn.split()
        for i in range(1, len(toks)):
            w = (dep, toks[i])
            internes[w] += 1
            if toks[i - 1] in mots_conn: apres_conn[w] += 1
            if i == len(toks) - 1 or toks[i + 1] in mots_conn: final_ou_conn[w] += 1
        if d:
            lignes.append((d[0], d[1], d[2], ref, cl, nat, brut, dep))
    D = pd.DataFrame(lignes, columns=["tete", "connecteur", "specifique", "referentiel", "classe", "nature", "nom", "dep"])
    com = lire("c.communes_france")
    noms_communes = set(com.nom_norm) | {" ".join(n.split()[1:]) for n in com.nom_norm if n.split()[0] in V.ARTICLES}
    organismes = {V.norm(x) for x in ctx.regles["organismes"]["prefixes"]}
    # un mot grammatical (« par », « dans ») ou une forme de territoire (« france ») n'est jamais une tete de nom : rares dans
    # chaque departement, ils passaient le jugement « rare » et composaient des centaines de milliers d'objets
    tf = lire("c.territoires_fr")
    jamais_tete = {V.norm(w) for w in R.get("mots_grammaticaux", [])} | \
        set(tf[tf.niveau.isin(["pays", "region", "departement"])].forme)

    def statistiques(st, cle):
        st["n_interne"] = [internes_de(k) for k in cle(st)]
        st["part_interne"] = (st.n_interne / st.n).round(3)
        ap = [apres_de(k) for k in cle(st)]; fi = [final_de(k) for k in cle(st)]
        # un mot de classe, a l'interieur d'un nom, suit un connecteur et finit le nom ou precede un connecteur (« avenue de la gare ») ;
        # un composant de nom suit directement un mot (« rue saint jean ») ou precede un nom (« chemin du grand pin »)
        st["part_apres_connecteur"] = (pd.Series(ap, index=st.index) / st.n_interne.where(st.n_interne > 0)).round(3)
        st["part_final_ou_connecteur"] = (pd.Series(fi, index=st.index) / st.n_interne.where(st.n_interne > 0)).round(3)
        return st

    def gardees(st):
        rare = st.n_interne < R["interne_occurrences_min_pour_juger"]
        structure = (st.part_apres_connecteur >= R["part_apres_connecteur_min"]) & (st.part_final_ou_connecteur >= R["part_final_ou_connecteur_min"])
        usage_de_tete = st.part_interne <= R["tete_part_interne_max"]
        commune_peu_employee = st.tete.isin(noms_communes) & (st.n < R["commune_en_tete_occurrences_min"])
        organisme = st.tete.isin(organismes)
        return (st.n >= R["tete_occurrences_min"]) & (rare | usage_de_tete | structure) & ~commune_peu_employee & ~organisme \
            & ~st.tete.isin(jamais_tete)

    internes_de = lambda k: internes[k]; apres_de = lambda k: apres_conn[k]; final_de = lambda k: final_ou_conn[k]
    sd = D.groupby(["dep", "tete"]).agg(n=("nom", "size"), n_specifiques=("specifique", "nunique")).reset_index()
    sd = statistiques(sd, lambda st: list(zip(st.dep, st.tete)))
    n_dep = sd[gardees(sd)].groupby("tete").dep.nunique()
    plusieurs = D.dep.nunique() > 1
    union = set(n_dep[n_dep >= R.get("departements_min", 1)].index) if plusieurs else set(n_dep.index)
    if plusieurs and R.get("specifiques_seul_departement_min"):
        # une tete propre a un departement mais tres productive (gaudre) est un usage regional, pas un nom
        fortes = sd[gardees(sd) & (sd.n_specifiques >= R["specifiques_seul_departement_min"])]
        union |= set(fortes.tete)
    # statistiques nationales des tetes gardees (comptes sommes sur les departements)
    tot = collections.defaultdict(collections.Counter)
    for (d, w), v in internes.items(): tot["i"][w] += v
    for (d, w), v in apres_conn.items(): tot["a"][w] += v
    for (d, w), v in final_ou_conn.items(): tot["f"][w] += v
    internes_de = lambda k: tot["i"][k]; apres_de = lambda k: tot["a"][k]; final_de = lambda k: tot["f"][k]
    st = D.groupby("tete").agg(n=("nom", "size"), n_specifiques=("specifique", "nunique")).reset_index()
    st = statistiques(st, lambda st: list(st.tete))
    st["departements"] = st.tete.map(n_dep).fillna(0).astype(int)
    internes = tot["i"]
    garde = st[st.tete.isin(union)].copy()
    garde["origine"] = "referentiel"
    # tetes du lexique des classes (OSM, BD TOPO, BPE) : un mot seul, admis seulement suivi d'un connecteur
    lex = formes_cl[~formes_cl.forme.str.contains(" ")]
    noeuds_par_forme = lex.groupby("forme").noeud.apply(lambda s: sorted(set(s))).to_dict()
    if R.get("tetes_du_lexique_des_classes"):
        deja = set(garde.tete)
        sing = {f for f in noeuds_par_forme if not f.endswith(("s", "x")) or f + "s" not in noeuds_par_forme}
        extra = sorted(f for f in sing if f not in deja and f not in V.ARTICLES and internes[f] <= R["lexique_part_interne_max_abs"])
        garde = pd.concat([garde, pd.DataFrame({"tete": extra, "n": 0, "n_specifiques": 0, "n_interne": [internes[f] for f in extra],
                                                "origine": "lexique"})], ignore_index=True)
    Dg = D[D.tete.isin(set(garde.tete))]
    par_tete = {t: g for t, g in Dg.groupby("tete")}
    rows = []
    for r in garde.itertuples():
        g = par_tete.get(r.tete)
        noeuds = sorted({n for f in formes_tete(r.tete) for n in noeuds_par_forme.get(f, [])})
        origine = r.origine if not (r.origine == "referentiel" and noeuds) else "referentiel+lexique"
        if g is not None:
            cn = g.connecteur.value_counts()
            conn = {c: int(v) for c, v in cn.items() if v / len(g) >= R["connecteur_part_min"]}
            cls = g.groupby(["referentiel", "classe", "nature"]).size().sort_values(ascending=False)
            classes = [{"referentiel": a, "classe": b, "nature": c, "n": int(v)} for (a, b, c), v in cls.head(R["natures_max_par_tete"]).items()]
            exemples = list(g.nom.drop_duplicates().head(3))
        else:
            conn, classes, exemples = {c: 0 for c in conns}, [], []
        exige = r.origine == "lexique" or (conn.get("", 0) == 0)
        cl = [c for c in conn if c]
        k = ctx.regles["composition"]["specifique_mots_max"] - 1
        partie_conn = ""
        if cl:
            partie_conn = "(?:(?P<conn>" + "|".join(re.escape(c) for c in sorted(cl, key=len, reverse=True)) + ") )" + ("" if exige else "?")
        motif = r" (?P<tete>" + re.escape(r.tete) + r")(?:s|x)? " + partie_conn + r"(?P<specifique>[^ ]+(?: [^ ]+){0,%d})(?= |$)" % k
        rows.append([r.tete, origine, int(r.n), int(r.n_specifiques), r.part_apres_connecteur, r.part_final_ou_connecteur, exige, json.dumps(conn, ensure_ascii=False),
                     json.dumps(classes, ensure_ascii=False), "|".join(noeuds), " ; ".join(exemples), motif, int(getattr(r, "departements", 0) or 0)])
    T = pd.DataFrame(rows, columns=["tete", "origine", "n", "n_specifiques", "part_apres_connecteur", "part_final_ou_connecteur", "exige_connecteur", "connecteurs",
                                    "classes", "noeuds_classes", "exemples", "motif", "departements"])
    for m in T.motif: re.compile(m)
    ecrire(ctx.id, T)
    ecrire(ctx.id, D, ".decoupage")
    return {"noms_lus": len(noms), "noms_decoupes": len(D), "tetes": len(T), **{f"tetes_{k}": int(v) for k, v in T.origine.value_counts().items()},
            "tetes_reliees_au_lexique": int((T.noeuds_classes != "").sum()),
            "tetes_principales": " ".join(T[T.origine != "lexique"].sort_values("n", ascending=False).tete.head(40))}


# =============================================================== composition
def _specifique(texte, t, idx, pos, mots_max, conns_mots, tetes):
    """Mots qui suivent pos tant qu'ils portent une majuscule ; articles admis a l'interieur ; un chiffre seulement en premier mot ;
    une autre tete de nom ouvre un nouvel objet et arrete le specifique."""
    mots, p, n_maj = [], pos, 0
    while p < len(t) and len(mots) < mots_max:
        q = t.find(" ", p)
        if q < 0: q = len(t)
        w = t[p:q]
        if not w: break
        if mots:
            ecart = texte[idx[mots[-1][2] - 1] + 1: idx[p]] if p < len(idx) else ""
            if SEPARATEUR.search(ecart): break
            if w in tetes and mots[-1][0] not in conns_mots and ecart.strip() != "-": break
        o = texte[idx[p]] if p < len(idx) else ""
        if o.isdigit() or w.isdigit():
            break
        elif o.isupper():
            mots.append((w, p, q)); n_maj += 1
        elif w in conns_mots and mots:
            mots.append((w, p, q))
        else:
            break
        p = q + 1
    while mots and (mots[-1][0] in conns_mots):
        mots.pop()
    if not n_maj or not mots:
        return None
    return [w for w, _, _ in mots], mots[0][1], [q for _, _, q in mots]


def _compo_lot(lot):
    A, T, CM, mx = G["A_tete"], G["tetes"], G["conns_mots"], G["mots_max"]
    out = []
    for rid, lid, page, texte in lot:
        if not texte: continue
        t, idx = V.norm_map(texte)
        for fin, f in A.iter(t):
            deb = fin - len(f)
            tete, rx = T[f]
            m = rx.match(t, deb - 1)
            if not m: continue
            conn = m.groupdict().get("conn") or ""
            s = _specifique(texte, t, idx, m.start("specifique"), mx, CM, T)
            if not s: continue
            mots, sdeb, fins = s
            if len(mots) == 1 and mots[0] in T: continue
            out.append((rid, lid, page, deb, fins, f, tete, conn, mots, sdeb))
    return out


def preparer_composition(T, R, Rg):
    """Automate des tetes de nom (formes et abreviations) et motifs compiles ; renseigne G pour _compo_lot.
    T : table de tetes (colonnes tete, motif), celle de c.grammaire_noms ou une union avec d'autres tetes. Le lecteur garde
    l'automate d'un document a l'autre (memoire.par_contenu : il ne depend que des tetes, de leurs motifs et des regles)."""
    def construire():
        conns_mots = set(V.ARTICLES) | {w for c in Rg["connecteurs"] for w in c.split()}
        abrev = collections.defaultdict(set)
        for a, plein in R["abreviations"].items(): abrev[plein].add(a)
        tetes, A = {}, ahocorasick.Automaton()
        for r in T.itertuples():
            for f in formes_tete(r.tete) | abrev.get(r.tete, set()):
                if f not in tetes:
                    rx = re.compile(r.motif.replace("(?P<tete>" + re.escape(r.tete) + ")", "(?P<tete>" + re.escape(f) + ")", 1))
                    tetes[f] = (r.tete, rx); A.add_word(" " + f + " ", f)
        A.make_automaton()
        return frozenset(conns_mots), A, tetes
    conns_mots, A, tetes = ME.par_contenu(("preparer_composition", tuple(zip(T.tete, T.motif)), R["abreviations"],
                                           tuple(Rg["connecteurs"])), construire)
    G.update(A_tete=A, tetes=tetes, conns_mots=conns_mots, mots_max=R["specifique_mots_max"])
    return set(conns_mots)


def composer(rows, nproc=None):
    """rows : [(passage, document, page, texte)] -> occurrences tete + specifique."""
    if nproc:
        res = PA.carte(_compo_lot, [rows[i::nproc] for i in range(nproc)], len(rows))
        return [o for lot in res for o in lot]
    return _compo_lot(rows)


def resoudre_compositions(occ, terr_doc, entr, ent, com, terr, T, R, conns_mots):
    """Resolution des objets composes : objet nomme du gazetteer, sinon objet compose ancre sur le specifique. Le gazetteer est
    national : nom exact et index inverse sont tenus par departement, et un objet ne se cherche que dans le territoire de son
    document."""
    noms_communes = set(com.nom_norm) | {" ".join(n.split()[1:]) for n in com.nom_norm if n.split()[0] in V.ARTICLES}
    ABR_SPEC = R["abreviations_dans_le_nom"]
    # index du gazetteer : nom exact, et index inverse par mot significatif
    par_nom = collections.defaultdict(lambda: collections.defaultdict(set))
    inv = collections.defaultdict(lambda: collections.defaultdict(set))
    toks_e = {}
    for i, nom, eid, ds in zip(entr.index, entr.nom_norm, entr.entite_id, entr.deps):
        s = [w for w in nom.split() if w not in conns_mots]
        toks_e[i] = (eid, s)
        for d in str(ds).split("|"):
            par_nom[d][nom].add(eid)
            for w in set(s): inv[d][w].add(i)
    com_par_nom = collections.defaultdict(list)
    for r in com[com.typecom == "COM"].itertuples(): com_par_nom[r.nom_norm].append((f"insee:{r.code}", r.dep))
    VAR = R["variantes_article"]
    cat = ent.categorie.to_dict()
    exige_tete = {r.tete: r.exige_connecteur for r in T.itertuples()}
    lignes = []
    def references(tete, conn, sw, deps_doc, inclusion=True):
        spec = " ".join(sw)
        variantes = {" ".join(x for x in (tete, conn, spec) if x), f"{tete} {spec}"}
        if sw[0] in VAR and len(sw) > 1:
            variantes.add(f"{tete} {VAR[sw[0]]} {' '.join(sw[1:])}")
        if sw[0] in V.ARTICLES and len(sw) > 1:
            variantes.add(f"{tete} {' '.join(sw[1:])}")
        exact = set().union(*(par_nom[d].get(v, set()) for v in variantes for d in deps_doc if d in par_nom))
        if exact:
            return sorted(exact), 0
        if not inclusion:
            return [], None
        besoin = {tete} | {w for w in sw if w not in conns_mots}
        inv_doc = [inv[d] for d in deps_doc if d in inv]
        rare = min(besoin, key=lambda w: sum(len(x.get(w, ())) for x in inv_doc))
        meilleurs, best = set(), None
        for i in set().union(*(x.get(rare, set()) for x in inv_doc)):
            eid, s = toks_e[i]
            if not s or s[0] not in formes_tete(tete) or not besoin <= set(s): continue
            sup = [w for w in s if w not in besoin]
            x = len(sup)
            if x > R["mots_supplementaires_max"] or (sup and " ".join(sup) not in noms_communes): continue
            if best is None or x < best: best, meilleurs = x, {eid}
            elif x == best: meilleurs.add(eid)
        return sorted(meilleurs), best

    terr_par_forme = collections.defaultdict(list)
    for r in terr[terr.niveau.isin(["pays", "region", "departement"])].itertuples(): terr_par_forme[r.forme].append(f"{r.niveau}:{r.code}")

    def ancres(sw, deps_doc):
        spec = " ".join(sw)
        spec_sa = " ".join(sw[1:]) if sw[0] in V.ARTICLES and len(sw) > 1 else spec
        a = []
        for v in {spec, spec_sa}:
            if terr_par_forme.get(v):
                return sorted(set(terr_par_forme[v]))
            a += sorted(set().union(*(par_nom[d].get(v, set()) for d in deps_doc if d in par_nom)))
            a += [c for c, d in com_par_nom.get(v, []) if d in deps_doc]
        return sorted(set(a))

    def significatifs(sw): return [w for w in sw if w not in conns_mots]

    lignes = []
    for rid, lid, page, deb, fins, f, tete, conn, mots, sdeb in occ:
        mots = [ABR_SPEC.get(w, w) for w in mots]
        deps_doc = set((terr_doc.departements_territoire.get(lid) or "").split("|")) - {""}
        statut, resol, extra, ancre, k_ret = "", [], None, [], None
        n_sig = len(significatifs(mots))
        tous = [k for k in range(len(mots), 0, -1) if mots[k - 1] not in conns_mots]
        prefixes = [k for k in tous if len(significatifs(mots[:k])) >= R["raccourci_mots_significatifs_min"]
                    or len(significatifs(mots[:k])) == n_sig]
        for k in tous:
            resol, extra = references(tete, conn, mots[:k], deps_doc, inclusion=(k == tous[0] or k in prefixes))
            if resol:
                statut, k_ret = "reference", k
                break
        if not statut:
            for k in prefixes:
                ancre = ancres(mots[:k], deps_doc)
                if ancre:
                    statut, k_ret = "compose", k
                    break
        if not statut:
            statut, k_ret = "compose_sans_ancre", min(tous[0], R["specifique_sans_ancre_mots_max"])
        elif statut == "reference":
            ancre = ancres(mots[:k_ret], deps_doc)
        sw = mots[:k_ret]
        spec = " ".join(sw)
        categ = cat.get(resol[0], "") if resol else f"tete:{tete}"
        lignes.append([rid, lid, page, deb, fins[k_ret - 1], tete, conn, spec, " ".join(x for x in (tete, conn, spec) if x), statut,
                       "|".join(resol[:5]), categ, len(resol), extra, "|".join(ancre[:5]), len(ancre), bool(exige_tete.get(tete)),
                       terr_doc.statut.get(lid)])
    df = pd.DataFrame(lignes, columns=["passage", "livrable_id", "page", "debut", "fin", "tete", "connecteur", "specifique", "forme",
                                       "statut", "resolution", "categorie", "n_candidats", "mots_supplementaires", "ancre", "n_ancre",
                                       "tete_du_lexique", "statut_document"])
    return df


def c_composition(ctx, lire, ecrire, nproc, documents_lus):
    R = ctx.regles["composition"]
    T = lire("c.grammaire_noms")
    terr_doc = lire("c.territoire_documents").set_index("livrable_id")
    entr = lire("c.gazetteer", ".entrees")
    ent = lire("c.gazetteer").set_index("entite_id")
    com = lire("c.communes_france")
    terr = lire("c.territoires_fr")
    conns_mots = preparer_composition(T, R, ctx.regles["grammaire_noms"])
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    ids = documents_lus(terr_doc)
    con.execute("create temp table d13 as select unnest(?) as livrable_id", [ids])
    rows = con.execute("select c.rowid, c.livrable_id, c.page, c.text from chunks c join d13 using(livrable_id)").fetchall()
    con.close()
    occ = composer(rows, nproc)
    df = resoudre_compositions(occ, terr_doc, entr, ent, com, terr, T, R, conns_mots)
    ecrire(ctx.id, df)
    return {"passages_lus": len(rows), "objets_composes": len(df), **{f"statut_{k}": int(v) for k, v in df.statut.value_counts().items()},
            "references_par_nom_exact": int(((df.statut == "reference") & (df.mots_supplementaires == 0)).sum()),
            "references_par_inclusion": int(((df.statut == "reference") & (df.mots_supplementaires > 0)).sum()),
            "tetes_les_plus_frequentes": " ".join(f"{k}:{v}" for k, v in df.tete.value_counts().head(25).items())}

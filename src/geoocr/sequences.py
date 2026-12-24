"""Sequences de motifs : l'enchainement des motifs reconnus dans un passage, lu comme une phrase de second niveau.

Chaque motif reconnu devient un jeton type, place a sa position dans le texte normalise (V.norm_map) :
  L:<famille>   un lieu lu (c.geofacts : commune, dept, region, pays, epci, hydro, route, pr, voie, zonage...) ;
  R:<predicat>  une expression de relation (c.predicats_textuels, gabarits de relations_enoncees : dans, entre, traverse...) ;
  I:<indice>    un indice de role declare (geofacts.roles_lieux : exemple, citation_locale, adresse_editeur) ;
  P:<motif>     un motif de passage declare (roles_passages.motifs_du_passage : sommaire, affiliation, citation, legende) ;
  M:<marqueur>  un marqueur generique declare (regle sequences : annee, mesure, puce) ;
  |             une fin de phrase.
L'ordre des jetons porte du sens a trois echelles (regle sequences) :
  - entre motifs : « L R L » dans une phrase est une relation enoncee entre deux lieux (relations) ;
  - dans le passage : la forme de l'enchainement annonce la fonction du passage et le role des lieux (enchainements) ;
  - dans le document : la suite des formes de passage est son parcours ; un changement de fonction est une coupure de sens.
Les enchainements appris sur un corpus sont un savoir (aucun identifiant de document) ; les sequences, relations et parcours
d'un document restent dans son espace.
"""
import bisect, collections, math, re

from . import familles_lieux as FL
from . import relations_enoncees as RE
from . import espaces as ES

FIN_DE_PHRASE = re.compile(r"[.;!?](\s|$)|\n\s*\n")
NIVEAUX = {"commune": "commune", "departement": "dept", "region": "region", "pays": "pays", "epci": "epci"}


# ---- 1. jetons ------------------------------------------------------------------------------------------------------------
def famille_geofact(referentiel, categorie, code):
    """Famille d'un lieu de c.geofacts, dans le vocabulaire de familles_lieux (memes familles que la carte)."""
    ref = str(referentiel or "")
    if ref.startswith("insee:") or ref.startswith("siren:"):
        return NIVEAUX.get(ref.split(":", 1)[1], ref.split(":", 1)[1])
    if ref.startswith("route:"): return "pr" if str(code or "").count("|") >= 2 else "route"
    if ref == "ban": return "voie"
    pre = ref.split(":", 1)[0]
    if pre in ("zonage", "masse_eau", "transport"): return pre
    return FL.famille({"nature": str(categorie or "")})


def motifs_declares(R):
    """Motifs a lire sur le texte brut : [(jeton, regex)]. R : regles completes (sequences, geofacts, roles_passages)."""
    S, RL, RP = R["sequences"], R["geofacts"]["roles_lieux"], R["roles_passages"]["motifs_du_passage"]
    out = [("M:" + nom, re.compile(rx, re.I | re.M)) for nom, rx in S["marqueurs"].items()]
    out.append(("I:exemple", re.compile(RL["exemple"]["indices"], re.I)))
    for nom in S["indices_de_role"]:
        out += [("I:" + nom, re.compile(m, re.I)) for m in RL[nom]["motifs"]]
    for nom, d in RP.items():
        if nom in S["motifs_de_passage"]:
            out += [("P:" + nom, re.compile(m, re.I | re.M)) for m in d["motifs"]]
    return out


def jetons_passage(texte, t, idx, lieux, gabarits, motifs):
    """Jetons d'un passage, dans l'ordre du texte. texte : brut ; (t, idx) : V.norm_map(texte) ; lieux : [(debut, fin,
    famille, id)] en positions du texte brut (celles de c.geofacts) ; gabarits : RE.gabarits(...) ; motifs : motifs_declares(R).
    -> [(debut, fin, jeton, valeur, id)] en positions du texte normalise. Un jeton contenu dans un lieu cede au lieu."""
    norm = lambda p: bisect.bisect_left(idx, p)
    J = [(norm(int(a)), max(norm(int(b)), norm(int(a)) + 1), "L:" + f, "", i) for a, b, f, i in lieux]
    spans = sorted((a, b) for a, b, *_ in J)
    for pred, expr, rx, _u in gabarits:
        for m in rx.finditer(t):
            J.append((m.start(), m.end("X"), "R:" + pred, expr, ""))
    for jeton, rx in motifs:
        for m in rx.finditer(texte):
            a = norm(m.start()); J.append((a, max(norm(m.end()), a + 1), jeton, m.group(0)[:40], ""))
    for m in FIN_DE_PHRASE.finditer(texte):
        a = norm(m.start()); J.append((a, a + 1, "|", "", ""))

    def dans_un_lieu(a, b):
        k = bisect.bisect_right(spans, (a, 10 ** 9)) - 1
        return k >= 0 and spans[k][0] <= a and b <= spans[k][1]
    J = [j for j in J if j[2].startswith("L:") or not dans_un_lieu(j[0], j[1])]
    J.sort(key=lambda x: (x[0], x[2] != "|", -x[1], x[2]))      # a position egale, la fin de phrase d'abord
    # un meme motif lu deux fois au meme endroit (deux regex d'un meme indice) ne compte qu'une fois
    vus, out = set(), []
    for j in J:
        if (j[0], j[2]) in vus: continue
        vus.add((j[0], j[2])); out.append(j)
    return out


def forme(jetons):
    """Forme d'un passage : suite des types de jetons, repetitions consecutives fondues (« L:commune+ » = enumeration),
    fins de phrase consecutives fondues, sans fin de phrase en tete ni en queue.
    -> [(element, [rangs des jetons fondus dans l'element])]."""
    out = []
    for k, j in enumerate(x[2] for x in jetons):
        if out and out[-1][0].rstrip("+") == j:
            if j != "|" and not out[-1][0].endswith("+"): out[-1][0] += "+"
            out[-1][1].append(k); continue
        out.append([j, [k]])
    while out and out[0][0] == "|": out.pop(0)
    while out and out[-1][0] == "|": out.pop()
    return [(e, r) for e, r in out]


def texte_forme(f):
    return " ".join(e for e, _ in f)


# ---- 2. enchainements (savoir) --------------------------------------------------------------------------------------------
def ngrammes(f, n_max):
    """n-grammes (1..n_max) d'une forme, sans franchir une fin de phrase : {enchainement: [rangs des jetons couverts]}."""
    out = {}
    for n in range(1, n_max + 1):
        for i in range(len(f) - n + 1):
            g = f[i:i + n]
            if any(e == "|" for e, _ in g): continue
            out.setdefault(" ".join(e for e, _ in g), []).extend(k for _, r in g for k in r)
    return out


class Apprentissage:
    """Comptes d'enchainements sur des documents entiers (un document n'est vu que par un apprentissage, les comptes de
    plusieurs apprentissages s'ajoutent) : occurrences, documents, roles des lieux et role du passage qui les portent."""

    def __init__(self, n_max):
        self.n_max = n_max
        self.occ, self.docs = collections.Counter(), collections.Counter()
        self.roles = collections.defaultdict(collections.Counter)
        self.passages = collections.defaultdict(collections.Counter)

    def document(self, passages):
        """passages : [(forme, {rang du jeton: role du lieu}, role du passage)] ; un enchainement ne compte que les roles des
        lieux qu'il couvre."""
        vus = set()
        for f, roles, role_passage in passages:
            for g, rangs in ngrammes(f, self.n_max).items():
                self.occ[g] += 1; vus.add(g)
                self.passages[g][role_passage] += 1
                for k in rangs:
                    if k in roles: self.roles[g][roles[k]] += 1
        for g in vus: self.docs[g] += 1

    def ajouter(self, autre):
        self.occ.update(autre.occ); self.docs.update(autre.docs)
        for g, c in autre.roles.items(): self.roles[g].update(c)
        for g, c in autre.passages.items(): self.passages[g].update(c)
        return self

    def savoir(self, occurrences_min, documents_min):
        """Lignes du savoir c.enchainements : ce qu'annonce chaque enchainement assez frequent."""
        lignes = []
        for g, n in self.occ.items():
            d = self.docs[g]
            if n < occurrences_min or d < documents_min: continue
            ro, rp = self.roles.get(g, collections.Counter()), self.passages[g]
            tr, tp = sum(ro.values()), sum(rp.values())
            r1, n1 = (ro.most_common(1)[0] if ro else ("", 0))
            p1, m1 = rp.most_common(1)[0]
            lignes.append({"enchainement": g, "longueur": g.count(" ") + 1, "occurrences": n, "documents": d,
                           "role_lieu_dominant": r1, "part_role_lieu": round(n1 / tr, 4) if tr else 0.0,
                           "roles_lieux": " | ".join(f"{k}:{v}" for k, v in ro.most_common(5)),
                           "role_passage_dominant": p1, "part_role_passage": round(m1 / tp, 4),
                           "roles_passage": " | ".join(f"{k}:{v}" for k, v in rp.most_common(4))})
        return lignes


def contexte_lieu(f_jetons, k, largeur):
    """Contexte d'un lieu dans sa phrase : jetons voisins (types, sans fondre) a gauche et a droite, jusqu'a la fin de phrase."""
    g, d = [], []
    for j in reversed(f_jetons[:k]):
        if j == "|" or len(g) >= largeur: break
        g.insert(0, j)
    for j in f_jetons[k + 1:]:
        if j == "|" or len(d) >= largeur: break
        d.append(j)
    return g, d


def cles_contexte(g, soi, d):
    """Cles de contexte d'un lieu, de la plus precise a la plus large (repli)."""
    g1, d1 = (g[-1] if g else "^"), (d[0] if d else "$")
    g2 = " ".join(g[-2:]) if len(g) >= 2 else "^ " + g1
    return [f"{g2} [{soi}] {d1}", f"{g1} [{soi}] {d1}", f"{g1} [{soi}]", f"[{soi}] {d1}", f"[{soi}]"]


# ---- 3. relations entre lieux --------------------------------------------------------------------------------------------
def relations(jetons, t, R, coordination=None):
    """Relations enoncees d'un passage, lues sur ses jetons : un jeton R entre un lieu (le plus proche avant, dans la meme
    phrase, a moins de fenetre_sujet caracteres) et le lieu qui commence juste apres l'expression (article admis) ;
    « entre X et Y » demande un second lieu apres « et » ; coordination (regex sur le texte normalise) : un lieu separe de
    l'expression par une coordination (« Draguignan et sur la commune de... ») appartient a une autre proposition, il n'est pas
    le sujet ; de meme un lieu separe de l'expression par un code de route non lu (« Orleans RN 143 entre... ») : la regex
    coordination recoit aussi la regle interpose. -> [(predicat, expression, sujet, objet, objet_2, debut)]."""
    out = []
    lieux = [j for j in jetons if j[2].startswith("L:")]
    for k, j in enumerate(jetons):
        if not j[2].startswith("R:"): continue
        pred = j[2][2:]
        fin_a = RE.ARTICLE.match(t, j[1]).end()
        ob = next((l for l in lieux if j[1] <= l[0] <= fin_a), None)
        if ob is None: continue
        su = None
        for x in reversed(jetons[:k]):
            if x[2] == "|": break
            if x[2].startswith("L:"):
                if j[0] - x[1] <= R["fenetre_sujet"]: su = x
                break
        if su is None or su[4] == ob[4]: continue
        if coordination is not None and coordination.search(t, su[1], j[0] + 1): continue
        oy = None
        if R["verification"].get(pred) == "entre":
            my = re.compile(r" et ").match(t, ob[1])
            if not my: continue
            fin_y = RE.ARTICLE.match(t, my.end()).end()
            oy = next((l for l in lieux if my.end() <= l[0] <= fin_y), None)
            if oy is None: continue
        out.append((pred, j[3], su, ob, oy, j[0]))
    return out


# ---- 4. parcours du document ----------------------------------------------------------------------------------------------
def fonction_passage(role_passage, roles_lieux, P):
    """Fonction d'un passage dans le parcours (regle sequences.parcours) : son role de passage s'il porte une fonction
    (sommaire, bibliographie, annexe...), sinon la fonction dominante de ses lieux (etude, comparaison, contexte) ; les
    roles sans fonction geographique (acteur, affiliation, credit...) ne comptent pas ; « sans_lieu » sinon."""
    if role_passage in P["fonctions_de_passage"]: return P["fonctions_de_passage"][role_passage]
    f = [P["fonctions_de_lieu"][r] for r in roles_lieux if r in P["fonctions_de_lieu"]]
    if not f: return "sans_lieu"
    c = collections.Counter(f); top = max(c.values())
    return next(x for x in P["priorite"] if c.get(x) == top)


def parcours(fonctions, P):
    """Segments du parcours : suites de passages de meme fonction ; un passage sans fonction ne coupe pas un segment ; un
    segment court (lissage_passages) entre deux segments de meme fonction y est fondu.
    fonctions : [(passage, fonction)] dans l'ordre du document -> [(fonction, premier passage, dernier passage, n)]."""
    seg = []
    for p, f in fonctions:
        if f == "sans_lieu":
            if seg: seg[-1][2] = p; seg[-1][3] += 1
            continue
        if seg and seg[-1][0] == f: seg[-1][2] = p; seg[-1][3] += 1
        else: seg.append([f, p, p, 1])
    k, court = 1, P["lissage_passages"]
    while k < len(seg) - 1:
        if seg[k][3] <= court and seg[k - 1][0] == seg[k + 1][0]:
            seg[k - 1][2] = seg[k + 1][2]; seg[k - 1][3] += seg[k][3] + seg[k + 1][3]
            del seg[k:k + 2]; k = max(1, k - 1)
        else: k += 1
    return [tuple(s) for s in seg]


# ---- 5. compilation d'un corpus (c.sequences, c.enchainements) -----------------------------------------------------------
_ETAT = {}

@ES.a_reinitialiser
def _nouvel_espace():
    _ETAT.clear()


def preparer(G, roles_passages, gabarits, R):
    """Etat partage par les lots (avant fork). G : c.geofacts (passage, debut, fin, referentiel, categorie, code, role_lieu,
    statut, id) ; roles_passages : {passage: role}."""
    G = G[G.statut != "exclu"]
    lieux, role = collections.defaultdict(list), {}
    for p, a, b, r_, c_, k_, i, rl in zip(G.passage, G.debut, G.fin, G.referentiel, G.categorie, G.code, G.id, G.role_lieu):
        lieux[int(p)].append((a, b, famille_geofact(r_, c_, k_), i)); role[i] = rl
    _ETAT.update(lieux=lieux, role=role, roles_passages=roles_passages, gabarits=gabarits, motifs=motifs_declares(R), R=R,
                 coordination=re.compile(R["sequences"]["relations"]["coordination"] + "|" + R["sequences"]["relations"]["interpose"]))


def lire_lot(rows):
    """rows : [(livrable_id, passage, texte)] tries par document puis passage, ou le rang d'un lot de _ETAT["lots"] (prepare
    avant fork). -> (jetons, passages, relations) en listes."""
    from . import normalisation as V
    E = _ETAT; seq, pas, rel = [], [], []
    if isinstance(rows, int): rows = E["lots"][rows]
    for lid, rid, texte in rows:
        texte = texte or ""
        t, idx = V.norm_map(texte)
        J = jetons_passage(texte, t, idx, E["lieux"].get(int(rid), []), E["gabarits"], E["motifs"])
        rp = E["roles_passages"].get(int(rid), "corps")
        for k, j in enumerate(J):
            seq.append((rid, lid, k, j[0], j[1], j[2], j[3], j[4], E["role"].get(j[4], "") if j[4] else ""))
        pas.append((rid, lid, texte_forme(forme(J)), sum(1 for j in J if j[2].startswith("L:")), rp))
        for pred, expr, su, ob, oy, deb in relations(J, t, E["R"]["relations_enoncees"], E["coordination"]):
            a, b = idx[min(su[0], len(idx) - 1)], idx[min((oy or ob)[1], len(idx) - 1)]
            rel.append((rid, lid, deb, pred, expr, su[4], ob[4], oy[4] if oy else "", deb - su[1],
                        " ".join(texte[a:b + 1].split())[:300]))
    return seq, pas, rel


COLONNES = {"jetons": ["passage", "livrable_id", "rang", "debut", "fin", "jeton", "valeur", "geofact", "role_lieu"],
            "passages": ["passage", "livrable_id", "forme", "lieux", "role_passage"],
            "relations": ["passage", "livrable_id", "debut", "predicat", "expression", "sujet", "objet", "objet_2", "ecart_sujet", "phrase"]}


def geometries(ids, G, communes, communes_france, S):
    """Geometrie reelle de chaque lieu (L93) et sa representation : contour de commune, departement par fusion de ses communes,
    point sinon ; un point est « point » pour les familles ponctuelles, « point_etendu » pour un lieu etendu (cours d'eau...).
    G : c.geofacts (id, referentiel, code, categorie, lon, lat) ; communes : GeoSeries L93 indexee par code INSEE."""
    import pyproj
    from shapely.geometry import Point
    ponct = set(S["relations"]["familles_ponctuelles"])
    com_dep = communes_france[communes_france.typecom == "COM"].groupby("dep").code.apply(list).to_dict()
    tr = pyproj.Transformer.from_crs(4326, 2154, always_xy=True)
    out, deps = {}, {}
    for r in G[G.id.isin(ids)].drop_duplicates("id").itertuples():
        fam = famille_geofact(r.referentiel, r.categorie, r.code)
        if fam == "commune" and r.code in communes.index: out[r.id] = (communes[r.code], "surface")
        elif fam == "dept" and r.code in com_dep:
            if r.code not in deps: deps[r.code] = communes.reindex(com_dep[r.code]).dropna().simplify(50).union_all()
            out[r.id] = (deps[r.code], "surface")
        elif r.lon == r.lon and r.lon is not None:
            out[r.id] = (Point(*tr.transform(r.lon, r.lat)), "point" if fam in ponct else "point_etendu")
    return out


def verifier_relations(REL, geom, R):
    """Verdict de chaque relation sur les geometries reelles (RE.verifier) ; un lieu etendu represente par un point ne verifie
    rien (representation_ponctuelle). -> colonnes verdict, mesure, representation."""
    S, R_re = R["sequences"], R["relations_enoncees"]
    sans_point = set(S["relations"]["predicats_sans_point_etendu"])
    distance = re.compile(r"(\d+([.,]\d+)?)\s*(km|m)\b")
    out = []
    for r in REL.itertuples():
        a, b = geom.get(r.sujet), geom.get(r.objet)
        y = geom.get(r.objet_2) if r.objet_2 else None
        if a is None or b is None or (r.objet_2 and y is None):
            out.append(("non_verifiable", "sans_geometrie", "")); continue
        rep = "+".join(sorted({a[1], b[1]} | ({y[1]} if y else set())))
        v = R_re["verification"][r.predicat]
        if "point_etendu" in rep and v in sans_point:
            out.append(("non_verifiable", "representation_ponctuelle", rep)); continue
        n = unite = None
        if v == "distance_enoncee":
            m = distance.search(r.phrase)
            if m: n, unite = float(m.group(1).replace(",", ".")), RE.UNITES.get(m.group(3))
        vd, mesure = RE.verifier(r.predicat, r.expression, a[0], b[0], y[0] if y else None, n, unite, R_re)
        out.append((vd, str(mesure), rep))
    return out


def identites_contredites(REL, G, noms_hydro):
    """Relation contredite dont le sujet est un territoire (departement, region) qui porte aussi le nom d'un cours d'eau :
    l'identite du sujet est contredite par le texte (« l'Oise sur la commune de Danizy » : la riviere)."""
    mot = G.drop_duplicates("id").set_index("id")
    c = REL.join(mot[["motif", "referentiel"]], on="sujet")
    return ((c.verdict == "contredite") & c.referentiel.isin(["insee:departement", "insee:region"])
            & c.motif.isin(noms_hydro)).tolist()


def noms_de_cours_d_eau(GZ):
    """Noms normalises des cours et plans d'eau du gazetteer, avec et sans article."""
    h = set(GZ[GZ.categorie.isin(["toponymie:Cours d'eau", "toponymie:Plan d'eau"])].nom_norm)
    return h | {n.split(" ", 1)[1] for n in h if " " in n and n.split(" ", 1)[0] in ("le", "la", "les", "l")}


def formes_des_jetons(J):
    """c.sequences (jetons) -> [(livrable_id, passage, forme detaillee, {rang: role du lieu})] dans l'ordre du corpus."""
    out = []
    for (lid, p), g in J.sort_values(["livrable_id", "passage", "rang"]).groupby(["livrable_id", "passage"], sort=False):
        jet = list(zip(g.debut, g.fin, g.jeton, g.valeur, g.geofact))
        out.append((lid, p, forme(jet), {int(k): r for k, r in zip(g.rang, g.role_lieu) if r}))
    return out


def contextes_lieux(J, largeur):
    """Contexte d'enchainement de chaque lieu (cles_contexte) : [(livrable_id, passage, geofact, role, k0..k4)]."""
    out = []
    for (lid, p), g in J.sort_values(["livrable_id", "passage", "rang"]).groupby(["livrable_id", "passage"], sort=False):
        types = g.jeton.tolist()
        for k, (j, gf, rl) in enumerate(zip(types, g.geofact, g.role_lieu)):
            if not j.startswith("L:"): continue
            gg, d = contexte_lieu(types, k, largeur)
            out.append((lid, p, gf, rl, *cles_contexte(gg, j, d)))
    return out

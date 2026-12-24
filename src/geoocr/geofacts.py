"""Geofacts : ce qu'un document dit d'un lieu, au grain de la mention, avec sa preuve et son role (contrat geofact/0.1).

Un geofact = identite resolue (referentiel, code, communes de rattachement) + preuve (document, passage, debut, fin, citation)
+ role du passage (c.roles_passages) + role du lieu dans le document + couche de carte + statut et confiance declares.
Regles : regle geofacts (statuts, roles des lieux, couches, identifiants de l'ecosysteme).
La table .documents regroupe par (document, entite) : c'est le grain d'une assertion Strate et d'une feature de carte ;
la confiance y est le minimum de ses preuves retenues (invariant de Strate : jamais plus sure que son maillon le plus faible).
"""
import math
import re, json, hashlib, collections

import pandas as pd


def empreinte(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def _parents(CF):
    """code -> commune de rattachement (arrondissement municipal -> commune ; commune deleguee -> commune nouvelle)."""
    p = {}
    for r in CF.itertuples():
        p[str(r.code)] = str(r.parent) if isinstance(r.parent, str) and r.parent and r.typecom != "COM" else str(r.code)
    return p


def identite(row, resolution, P):
    """-> (referentiel, code, communes de rattachement, candidats). Plusieurs candidats distincts = identite ambigue."""
    choix = str(row.choix or "")
    if not choix:
        choix = str(resolution or "")
    alts = [a.strip() for a in re.split(r"\s;\s|\|(?=(?:insee|ign|ban|siren|pays|departement|region):)", choix) if a.strip()]
    communes = sorted({P.get(c, c) for c in re.split(r"[|;\s]+", str(row.communes_choix or "")) if c})
    ents = []
    for a in alts:
        k, _, v = a.partition(":")
        if k == "insee": ents.append(("insee:commune", P.get(v, v)))
        elif k == "ign": ents.append(("ign:bdtopo", v))
        elif k == "ban": ents.append(("ban", v))
        elif k == "siren": ents.append(("siren:epci", v))
        elif k in ("pays", "departement", "region"): ents.append((f"insee:{k}", v))
    ents = list(dict.fromkeys(ents))
    if not ents:
        return None, None, communes, []
    if ents[0][0] == "insee:commune" and not communes:
        communes = sorted({e[1] for e in ents})
    return ents[0][0], ents[0][1], communes, ents


def _gaz(e):
    """(referentiel, code) -> identifiant du gazetteer (positions) ; None pour les territoires INSEE et les EPCI."""
    return {"ign:bdtopo": "ign:", "ban": "ban:"}.get(e[0], "") + e[1] if e[0] in ("ign:bdtopo", "ban") else None


def groupes_meme_lieu(ents, positions, distance_m):
    """Meme regle que la convergence (convergence._groupes, regle convergence.meme_lieu_m) : candidats de meme nom a moins de
    distance_m = un seul lieu vu par plusieurs objets (canal en deux troncons, voie a cheval sur deux arrondissements, quartier et
    site du meme nom). Un candidat sans position forme son propre groupe."""
    gs = []
    for e in ents:
        p = positions.get(_gaz(e)) if _gaz(e) else None
        for g in gs:
            q = g["p"]
            if p and q and p[2] == q[2] and math.hypot(p[0] - q[0], p[1] - q[1]) <= distance_m:
                g["ents"].append(e); break
        else:
            gs.append({"ents": [e], "p": p})
    return gs


def facette_principale(motif, ents, positions, X):
    """Facette d'un lieu a plusieurs objets que designe la tete de la mention : classes BD TOPO de la tete (cap -> detail
    orographique), famille voie -> BAN ; sans indice, l'ordre de la convergence."""
    if X is None: return ents[0]
    mots = [w for w in norm_simple(motif).split() if w not in ("le", "la", "les", "l", "d", "de", "du", "des")]
    tete = mots[0] if mots else ""
    classes, nature = X.classes_tete.get(tete, set()), X.nature_tete.get(tete)
    for e in ents:
        p = positions.get(_gaz(e)) if _gaz(e) else None
        if p is None: continue
        if nature == "voie" and e[0] == "ban": return e
        if e[0] == "ign:bdtopo" and classes and p[3] in classes: return e
    return ents[0]


def norm_simple(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


_ADR = {}


def adresse_editeur(m, R, texte):
    """Regle roles_lieux.adresse_editeur : (role, raison) si la mention est prise dans une adresse d'editeur, de diffuseur ou
    d'imprimeur, ou dans une mention d'edition (« Paris : ADEME, 2019 ») ; sinon None. Decide a la mention : le pied de page
    partage souvent son passage avec du contenu, le role du passage ne suffit pas."""
    A = R["roles_lieux"].get("adresse_editeur")
    if not A or m.debut is None: return None
    k = id(A)
    if k not in _ADR:
        _ADR[k] = ([re.compile(x, re.I) for x in A["motifs"]], re.compile(A["lieu_d_edition"]["apres"]), re.compile(A["code_postal_avant"]),
                   re.compile(A["code_postal_apres"]), [re.compile(x, re.I) for x in A["motifs_forts"]], re.compile(A["collections"], re.I),
                   re.compile(A["organisme_adresse_avant"]))
    motifs, edition, cp, cpa, forts, coll, org = _ADR[k]
    if edition.match(texte[m.fin: m.fin + A["lieu_d_edition"]["fenetre"]]):
        return "citation", "lieu_d_edition"
    w = texte[max(0, m.debut - A["avant"]): m.fin + A["apres"]]
    if any(x.search(w) for x in forts):
        return "affiliation", "adresse_d_editeur:fort"
    if org.search(texte[max(0, m.debut - 120): m.debut]):
        return "affiliation", "adresse_d_organisme"
    n = (sum(1 for x in motifs if x.search(w)) + bool(cp.search(texte[max(0, m.debut - 8): m.debut]))
         + bool(cpa.search(texte[m.fin: m.fin + 16])) + bool(coll.search(w)))
    return ("affiliation", f"adresse_d_editeur:{n}") if n >= A["seuil"] else None


def role_lieu(m, R, texte, voisins, terr_doc, genre, role_passage, titre_doc=""):
    """Role du lieu dans le document, d'apres le role du passage puis le contexte de la mention."""
    RL = R["roles_lieux"]
    if getattr(m, "decision_identite", "") == "acteur":
        return "acteur", "nom_englobant:" + (m.nature_englobant or "organisme")
    ae = adresse_editeur(m, R, texte)
    if ae: return ae
    if norm_simple(m.motif) in RL["organisme"].get("noms_seuls", ()):
        return "acteur", "nom_d_organisme_seul"
    if re.search(RL["credit"]["avant"], texte[max(0, m.debut - RL["credit"]["fenetre"]): m.debut], re.I):
        return "credit", "credit_ou_copyright"
    fc = RL["citation_locale"]
    autour = texte[max(0, m.debut - fc["fenetre"]): m.fin + fc["fenetre"]]
    if sum(len(re.findall(x, autour, re.I)) for x in fc["motifs"]) >= fc["seuil"]:
        return "citation", "citation_autour_de_la_mention"
    if re.search(RL["organisme"]["tete_avant"], texte[max(0, m.debut - RL["organisme"]["fenetre"]): m.debut]):
        return "acteur", "nom_d_organisme"
    if f" {m.motif} " in titre_doc and role_passage not in RL["titre"]["sauf_roles_du_passage"]:
        return "territoire_etude", "titre_du_document" + (":entete" if m.entete else "")
    if m.categorie in RL["par_categorie"]:
        return RL["par_categorie"][m.categorie], f"categorie:{m.categorie}"
    if role_passage in RL["par_role_du_passage"]:
        return RL["par_role_du_passage"][role_passage], f"passage:{role_passage}"
    if genre == "arrete" and role_passage == "dispositif":
        return "objet_reglemente", "arrete:dispositif"
    # ligne d'une liste de communes donnees par leur code : la liste ne dit pas que le document etudie chacune
    if getattr(m, "liste_codes", 0) >= RL["enumeration"]["min"]:
        return "enumeration", f"liste_de_codes:{m.liste_codes}"
    # enumeration : chaine d'au moins n mentions separees seulement par , ; / et ou
    sep = re.compile(RL["enumeration"]["separateur"], re.I)
    chaine, cur = [], []
    for v in voisins:
        if cur and v[0] - cur[-1][1] <= RL["enumeration"]["ecart_max"] and sep.fullmatch(texte[cur[-1][1]:v[0]] or " "):
            cur.append(v)
        else:
            if cur: chaine.append(cur)
            cur = [v]
    if cur: chaine.append(cur)
    for c in chaine:
        if len(c) >= RL["enumeration"]["min"] and any(a == m.debut and b == m.fin for a, b in c):
            return "enumeration", f"chaine:{len(c)}"
    avant = texte[max(0, m.debut - RL["exemple"]["fenetre"]): m.debut]
    if re.search(RL["exemple"]["indices"], avant, re.I):
        return "exemple", "indice_exemple"
    communes = set(m.communes)
    if m.referentiel in ("insee:commune",) and communes & terr_doc:
        return "territoire_etude", "commune_principale" + (":entete" if m.entete else "")
    if m.entete:
        return "entete", "contexte_repete"
    if m.referentiel in ("ign:bdtopo", "ban"):
        return "site", "objet_localise" + (":dans_territoire" if communes & terr_doc else "")
    return "mention", "defaut"


def statut(conv, referentiel, ambigu, R):
    S = R["statuts"]
    if conv in S["exclu"]: return "exclu"
    if ambigu: return "a_verifier"
    if referentiel and referentiel.startswith("insee:") and referentiel != "insee:commune": return "presomption_haute"
    for k in ("presomption_haute", "a_verifier"):
        if conv in S[k]: return k
    return "a_verifier"


# rang des statuts, du plus sur au moins sur (contrat geofact/0.2)
RANG_STATUT = {"verifie": 0, "presomption_haute": 1, "presomption": 2, "presomption_basse": 3, "a_verifier": 4, "exclu": 5}


def plafonner(G, R):
    """Plafond de statut par role du passage (regle plafonds) : un lieu lu dans une figure ne depasse pas presomption."""
    pl = (R.get("plafonds") or {}).get("par_role_du_passage") or {}
    if not pl:
        return 0
    n = 0
    for i, (rp, st) in enumerate(zip(G.role_passage, G.statut)):
        cap = pl.get(rp)
        if cap and RANG_STATUT.get(st, 9) < RANG_STATUT[cap]:
            G.iat[i, G.columns.get_loc("statut")] = cap; n += 1
    return n


def _valeurs(m):
    """Groupes nommes d'une correspondance, normalises (nombre sans zeros de tete, texte en capitales sans espaces)."""
    return {k: (str(int(v)) if v.isdigit() else "".join(v.split()).upper()) for k, v in m.groupdict().items() if v}


def controler_codes(G, R, methode_p):
    """Controle des codes lus par un service (regle controle_codes) : la mention d'un code (route, PR, masse d'eau, code
    INSEE ecrit en chiffres) dont le texte vient d'un service (OCR, vision) doit correspondre au motif declare de son
    referentiel, porter le code de l'objet resolu et avoir une position ; sinon le geofact est a_verifier.
    -> colonne controle_code : "" (non concerne), "ok" ou "echec:<cause>"."""
    K = R.get("controle_codes") or {}
    methodes = set(K.get("methodes") or [])
    regles = [(r, re.compile(r["lu"]), re.compile(r["cible"])) for r in K.get("regles") or []]
    out = []
    for p, ref, code, nat, forme, lon, st in zip(G.passage, G.referentiel, G.code, G.nature_englobant, G.forme, G.lon, G.statut):
        if methode_p.get(int(p)) not in methodes:
            out.append(""); continue
        res = ""
        for r, lu, cible in regles:
            if r["referentiel"] != ref: continue
            if r.get("natures") and str(nat or "") not in r["natures"]: continue
            if r.get("natures_exclues") and str(nat or "") in r["natures_exclues"]: continue
            m = lu.search(str(forme or ""))
            if m is None:
                res = "" if r.get("si_lu") else "echec:motif"
                break
            c = cible.search(str(code or ""))
            if c is None or not str(code or ""):
                res = "echec:referentiel"; break
            a, b = _valeurs(m), _valeurs(c)
            communs = set(a) & set(b)
            if not communs:
                res = "echec:motif"; break
            if any(a[k] != b[k] for k in communs):
                res = "echec:code_different"; break
            if lon is None or (isinstance(lon, float) and math.isnan(lon)):
                if r.get("position_exigee", True) and ref not in ("insee:commune",):
                    res = "echec:sans_position"; break
            res = "ok"; break
        out.append(res)
    G["controle_code"] = out
    echec = G.controle_code.str.startswith("echec") & (G.statut != "exclu")
    G.loc[echec, "statut"] = "a_verifier"
    return int(echec.sum())


def etendre(G, revisions, textes):
    """La mention prend l'etendue du nom qui a donne son identite, sauf si une autre mention du passage s'y trouve."""
    places = collections.defaultdict(list)
    for i, (p, a, b) in enumerate(zip(G.passage, G.debut, G.fin)): places[int(p)].append((int(a), int(b), i))
    for i, r in enumerate(revisions):
        if not r or not r.get("etendue"): continue
        a, b = r["etendue"]; p = int(G.at[i, "passage"])
        if any(j != i and x < b and a < y for x, y, j in places[p]): continue
        G.at[i, "debut"], G.at[i, "fin"] = a, b
        G.at[i, "forme"] = " ".join(textes.get(p, "")[a:b].replace("’", "'").split())
        places[p] = [(a, b, j) if j == i else (x, y, j) for x, y, j in places[p]]


def integrer_transport(G, T, textes):
    """Faits de transport (c.transport) : « les stations Saint Charles » prend l'arret du reseau, pas le lieu-dit BAN."""
    return integrer_faits(G, T, "transport", lambda f: "transport.data.gouv.fr:" + str(f.reseau))


def integrer_routes(G, T, textes):
    """Faits routiers (c.routes) : « Route Départementale 643 » prend la route de la BD TOPO, pas la voie BAN ; PR et sections."""
    return integrer_faits(G, T, "route", lambda f: "ign.bdtopo:" + str(f.gestionnaire))




def integrer_faits(G, T, famille, source):
    """Faits d'une famille resolue sur son referentiel (transport, routes) : une mention recouverte prend l'identite du fait,
    sauf une commune ou un territoire, qui reste ; un fait sans mention s'ajoute (objet que la lecture generale n'a pas pris)."""
    import sys
    from . import normalisation as V
    idx = collections.defaultdict(list)
    for i, (l, p, a, b) in enumerate(zip(G.livrable_id, G.passage, G.debut, G.fin)): idx[(str(l), int(p))].append((int(a), int(b), i))
    ajouts, faits_vus = [], set()
    for f in T.itertuples():
        statut_f = "a_verifier" if bool(f.ambigu) else "presomption_haute"
        val = {"referentiel": f.referentiel, "code": f.code, "lon": f.lon, "lat": f.lat, "decision_identite": "remplace",
               "raison_identite": famille + ":" + str(f.raison), "source_identite": source(f),
               "englobant": f.libelle, "nature_englobant": famille + ":" + str(f.objet), "candidats": f"{f.referentiel}:{f.code}",
               "ambigu": bool(f.ambigu), "facettes": "", "statut": statut_f}
        # une mention qui porte plusieurs faits (route traversant deux departements) : le premier prend la mention, les autres s'ajoutent
        cle = (str(f.livrable_id), int(f.passage), int(f.debut), int(f.fin))
        deja = cle in faits_vus
        faits_vus.add(cle)
        recouv = [] if deja else [i for a, b, i in idx.get((str(f.livrable_id), int(f.passage)), []) if a < int(f.fin) and int(f.debut) < b
                                  and not str(G.at[i, "referentiel"]).startswith(("insee:", "siren:"))]
        if recouv:
            for i in recouv:
                for k, v in val.items(): G.at[i, k] = v
                G.at[i, "communes"] = []
            continue
        ajouts.append({"livrable_id": str(f.livrable_id), "passage": int(f.passage), "debut": int(f.debut), "fin": int(f.fin),
                       "motif": V.norm(f.forme), "categorie": famille + ":" + str(f.objet), "convergence": famille, "score": 1.0,
                       "appuis": "", "communes": [], "debut_norm": None, "fin_norm": None, "forme": f.forme, **val})
    if ajouts:
        G = pd.concat([G, pd.DataFrame(ajouts)], ignore_index=True)
    return G


def integrer_codes_communes(G, T, P):
    """Communes ecrites avec leur code INSEE (codes_communes.py) : le code l'emporte sur toute lecture du meme endroit."""
    from . import normalisation as V
    idx = collections.defaultdict(list)
    for i, (l, p, a, b) in enumerate(zip(G.livrable_id, G.passage, G.debut, G.fin)): idx[(str(l), int(p))].append((int(a), int(b), i))
    retirees, ajouts = set(), []
    for f in T.itertuples():
        retirees.update(i for a, b, i in idx.get((f.livrable_id, f.passage), []) if a < f.fin and f.debut < b)
        code = P.get(f.code, f.code)
        ajouts.append({"livrable_id": f.livrable_id, "passage": f.passage, "debut": f.debut, "fin": f.fin, "motif": V.norm(f.forme),
                       "categorie": "commune", "convergence": "code_insee", "score": 1.0, "appuis": "code_insee", "referentiel": "insee:commune",
                       "code": code, "communes": [code], "candidats": f"insee:commune:{code}", "ambigu": False, "facettes": "",
                       "debut_norm": None, "fin_norm": None, "forme": f.forme, "statut": "presomption_haute", "englobant": "",
                       "nature_englobant": "", "decision_identite": "", "raison_identite": "", "source_identite": "", "lon": None, "lat": None})
    if not ajouts: return G
    return pd.concat([G.drop(index=list(retirees)), pd.DataFrame(ajouts)], ignore_index=True)


def construire(C, L, RO, TC, CF, textes, R, version, titres=None, identites=None, positions=None, meme_lieu_m=None, transport=None, routes=None, nommes=None, codes=None):
    """C : c.convergence_relue ; L : c.lecture ; RO : c.roles_passages ; TC : territoire communal ; textes : {passage: texte} ;
    positions : {id du gazetteer: (x, y, nom_norm, classe)} et meme_lieu_m : regle meme lieu (candidats d'un seul lieu)."""
    P = _parents(CF)
    res = {(r.passage, r.debut, r.fin): r.resolution for r in L.itertuples()}
    role_p = dict(zip(RO.passage.astype(int), RO.role)); genre_d = dict(zip(RO.livrable_id.astype(str), RO.genre))
    methode_p = dict(zip(RO.passage.astype(int), RO.methode)) if "methode" in RO.columns else {}
    terr = collections.defaultdict(set)
    for r in TC[TC.role == "principale"].itertuples(): terr[str(r.livrable_id)].add(P.get(str(r.commune), str(r.commune)))
    C = C[C.categorie.fillna("") != ""].copy()
    lignes = []
    for r in C.itertuples():
        ref, code, communes, cands = identite(r, res.get((r.passage, r.debut, r.fin)), P)
        if ref is None: continue
        facettes = []
        if positions is not None and len(cands) > 1:
            gs = groupes_meme_lieu(cands, positions, meme_lieu_m)
            if len(gs) == 1:
                p = facette_principale(r.motif, gs[0]["ents"], positions, identites)
                facettes = [e for e in cands if e != p]
                ref, code, cands = p[0], p[1], [p] + facettes
        ambigu = not facettes and len({c for c in cands}) > 1 and not (len({e[0] for e in cands}) == 1 and cands[0][0] == "insee:commune"
                                                                       and len({e[1] for e in cands}) == 1)
        lignes.append({"livrable_id": str(r.livrable_id), "passage": int(r.passage), "debut": int(r.debut), "fin": int(r.fin),
                       "motif": r.motif, "categorie": r.categorie, "convergence": r.convergence, "score": float(r.score or 0),
                       "appuis": r.appuis, "referentiel": ref, "code": code, "communes": communes,
                       "candidats": "|".join(f"{a}:{b}" for a, b in cands), "ambigu": ambigu,
                       "facettes": "|".join(f"{a}:{b}" for a, b in facettes)})
    # colonnes explicites : un document sans lieu retenu donne une table vide, pas une table sans colonnes
    G = pd.DataFrame(lignes, columns=["livrable_id", "passage", "debut", "fin", "motif", "categorie", "convergence", "score",
                                      "appuis", "referentiel", "code", "communes", "candidats", "ambigu", "facettes"])
    # positions : la lecture les donne dans le texte normalise (norm_map) ; le contrat les veut dans le texte brut du passage
    import sys
    from . import normalisation as V
    cartes = {}
    def brut(p, a, b):
        if p not in cartes: cartes[p] = V.norm_map(textes.get(p, ""))[1]
        idx = cartes[p]
        if not idx or a >= len(idx) or b - 1 >= len(idx) or b <= a: return None, None
        return int(idx[a]), int(idx[b - 1]) + 1
    G["debut_norm"], G["fin_norm"] = G.debut, G.fin
    pos = [brut(r.passage, r.debut, r.fin) for r in G.itertuples()]
    G["debut"], G["fin"] = [x[0] for x in pos], [x[1] for x in pos]
    G = G[G.debut.notna()].astype({"debut": int, "fin": int})
    # forme ecrite : le nom tel que le texte l'ecrit (casse, accents, traits d'union), pour l'affichage
    G["forme"] = [" ".join(textes.get(p, "")[a:b].replace("’", "'").split()) for p, a, b in zip(G.passage, G.debut, G.fin)]
    G["statut"] = [statut(c, ref, a, R) for c, ref, a in zip(G.convergence, G.referentiel, G.ambigu)]
    G = G.reset_index(drop=True)
    # adresses d'editeur (regle roles_lieux.adresse_editeur) : une commune dont toutes les mentions du document sont prises dans
    # une adresse ou une mention d'edition n'est pas le territoire du document (le siege social en pied de page de chaque page)
    adr = [adresse_editeur(m, R, textes.get(m.passage, "")) is not None for m in G.itertuples()]
    G["adresse_editeur"] = adr
    for (l, code), g in G[G.referentiel == "insee:commune"].groupby(["livrable_id", "code"]):
        if g.adresse_editeur.all(): terr[l].discard(P.get(str(code), str(code)))
    G = G.drop(columns="adresse_editeur")
    G["englobant"], G["nature_englobant"], G["decision_identite"], G["raison_identite"], G["source_identite"] = "", "", "", "", ""
    G["lon"], G["lat"] = None, None
    if identites is not None:
        # nom englobant (noms composes) et resolution a la demande par les services (module identites, regle identites)
        from . import identites as IDM
        rev = IDM.reviser_tout(identites, G, textes, terr, P, CF)
        for i, r in enumerate(rev):
            if not r: continue
            for k_src, k_dst in (("englobant", "englobant"), ("nature_englobant", "nature_englobant"), ("decision", "decision_identite"),
                                 ("raison", "raison_identite"), ("source_identite", "source_identite"), ("lon", "lon"), ("lat", "lat")):
                if r.get(k_src) not in (None, ""): G.at[i, k_dst] = r[k_src]
            if r.get("decision") == "remplace":
                G.at[i, "referentiel"], G.at[i, "code"] = r["referentiel"], r["code"]
                G.at[i, "communes"] = [c for c in str(r.get("communes") or "").split("|") if c]
                G.at[i, "candidats"] = f'{r["referentiel"]}:{r["code"]}'; G.at[i, "ambigu"] = False; G.at[i, "facettes"] = ""
                if "seul_homonyme" in str(r.get("raison")): G.at[i, "statut"] = "a_verifier"
            elif r.get("decision") == "non_etablie":
                G.at[i, "statut"] = "a_verifier" if G.at[i, "statut"] != "exclu" else "exclu"
        etendre(G, rev, textes)
    if transport is not None and len(transport):
        G = integrer_transport(G, transport, textes)
    if routes is not None and len(routes):
        G = integrer_routes(G, routes, textes)
    # referentiels nommes (zonages, masses d'eau...) : « PNR du Pilat », « FR9301999 », « FRDG514 » prennent l'objet du
    # referentiel, pas le lieu-dit ou le massif ; nommes : [(famille, source de l'identite, faits)] dans l'ordre des entrees
    for famille, source, T in (nommes or []):
        if len(T): G = integrer_faits(G, T, famille, source)
    if codes is not None and len(codes):
        codes = codes.assign(forme=[" ".join(textes[p][a:b].replace("’", "'").split()) for p, a, b in zip(codes.passage, codes.debut, codes.fin)])
        G = integrer_codes_communes(G, codes, P)
        par_code = G[G.convergence == "code_insee"].groupby("passage").code.nunique()
        G["liste_codes"] = [int(par_code.get(p, 0)) if c == "code_insee" else 0 for p, c in zip(G.passage, G.convergence)]
    G["role_passage"] = G.passage.map(role_p).fillna("inconnu")
    # codes lus par un service (OCR, vision) : controles ; lieux lus dans une figure : plafonnes a presomption
    if methode_p:
        controler_codes(G, R, methode_p)
    plafonner(G, R)
    G["genre"] = G.livrable_id.map(genre_d).fillna("rapport")
    par_passage = {p: sorted(zip(g.debut, g.fin)) for p, g in G[G.statut != "exclu"].groupby("passage")}
    titres_n = {str(k): f" {V.norm(v)} " for k, v in (titres or {}).items()}
    # en-tete / pied de page : le meme contexte autour de la mention revient dans plusieurs passages du meme document
    E = R["roles_lieux"]["entete"]
    def contexte(r):
        t = textes.get(r.passage, "")
        return " ".join(t[max(0, r.debut - E["fenetre"]): r.fin + E["fenetre"]].lower().split())
    G["_ctx"] = [contexte(r) for r in G.itertuples()]
    # compte en Python : un groupby pandas sur des chaines tronque une cle au premier octet nul (textes extraits de PDF)
    rep_ctx = collections.defaultdict(set)
    for l, c, p in zip(G.livrable_id, G._ctx, G.passage): rep_ctx[(l, c)].add(p)
    G["entete"] = [len(rep_ctx[(l, c)]) >= E["min_passages"] and len(c) >= E["longueur_min"] for l, c in zip(G.livrable_id, G._ctx)]
    G = G.drop(columns="_ctx")
    roles, raisons, citations = [], [], []
    av, ap = R["citation"]["avant"], R["citation"]["apres"]
    for m in G.itertuples():
        t = textes.get(m.passage, "")
        rl, ra = role_lieu(m, R, t, par_passage.get(m.passage, []), terr.get(m.livrable_id, set()), m.genre, m.role_passage,
                           titres_n.get(m.livrable_id, ""))
        roles.append(rl); raisons.append(ra)
        a = max(0, m.debut - av)
        citations.append(("..." if a else "") + " ".join(t[a:m.fin + ap].split()) + ("..." if m.fin + ap < len(t) else ""))
    G["role_lieu"], G["raison_role"], G["citation"] = roles, raisons, citations
    G = G.drop(columns="liste_codes", errors="ignore")
    couche = {r: c for c, rs in R["couches_carte"].items() for r in rs}
    G["couche_carte"] = G.role_lieu.map(couche).fillna("secondaire")
    G.loc[G.statut == "exclu", "couche_carte"] = "exclue"
    G.loc[G.decision_identite == "non_etablie", "couche_carte"] = "exclue"
    conf = R["confiance_declaree"]
    G["confiance"] = G.statut.map(conf).fillna(0.0)
    G["communes"] = G.communes.map(lambda x: "|".join(x))
    G["id"] = [empreinte([r.livrable_id, r.passage, r.debut, r.fin, r.referentiel, r.code]) for r in G.itertuples()]
    G["methode"] = R["methode"]; G["version"] = version
    return G


PREUVES_CORPUS = 5      # preuves gardees par lieu et document dans l'export d'un corpus


def documents(G, R, toutes=False):
    """Regroupe par (document, entite) : role principal = le premier dans l'ordre declare ; preuves = mentions de ce role et du
    meilleur statut ; confiance = min sur ces preuves. toutes : un document lu seul garde toutes les mentions de ses lieux, quel que soit
    leur role, sauf les exclues (mention rejetee, adresse d'editeur...) ; un corpus n'en garde que PREUVES_CORPUS."""
    ordre = {r: i for i, r in enumerate(R["roles_lieux"]["ordre"])}
    rang_statut = RANG_STATUT
    out = []
    for (lid, ref, code), g in G.groupby(["livrable_id", "referentiel", "code"], sort=True):
        g = g.assign(_o=g.role_lieu.map(ordre).fillna(99), _s=g.statut.map(rang_statut).fillna(9)).sort_values(["_o", "_s", "passage", "debut"])
        best = g.iloc[0]
        retenues = g[(g.role_lieu == best.role_lieu) & (g.statut == best.statut)]
        gardees = retenues.head(PREUVES_CORPUS) if not toutes else g[g.id.isin(retenues.id) | ((g.statut != "exclu") & (g.couche_carte != "exclue"))]
        libelle = best.englobant if best.decision_identite == "remplace" and best.englobant else best.motif
        out.append({"livrable_id": lid, "referentiel": ref, "code": code, "libelle": libelle, "communes": best.communes,
                    "lon": best.lon, "lat": best.lat, "source_identite": best.source_identite, "nature_englobant": best.nature_englobant,
                    "role_lieu": best.role_lieu, "couche_carte": best.couche_carte, "statut": best.statut,
                    "confiance": float(retenues.confiance.min()), "mentions": len(g), "mentions_role": len(retenues),
                    "roles_vus": "|".join(sorted(set(g.role_lieu))), "preuves": "|".join(gardees.id),
                    "citation": best.citation, "ambigu": bool(best.ambigu), "facettes": best.facettes})
    D = pd.DataFrame(out, columns=["livrable_id", "referentiel", "code", "libelle", "communes", "lon", "lat", "source_identite",
                                   "nature_englobant", "role_lieu", "couche_carte", "statut", "confiance", "mentions",
                                   "mentions_role", "roles_vus", "preuves", "citation", "ambigu", "facettes"])
    D["id"] = [empreinte([r.livrable_id, r.referentiel, r.code]) for r in D.itertuples()]
    return D

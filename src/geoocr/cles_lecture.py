"""Cles de lecture : les patrons de contexte forts du plan (c.patrons) deviennent des cles appliquees a la lecture.

Une cle = tete + famille de connecteur -> classe attendue (ex. « commune de NOM » -> commune). Appliquee a un texte, elle :
- restitue l'article contracte par le connecteur (« commune du Rove » -> « le rove ») ;
- repeche une mention ecartee (mot courant, homonyme exterieur, sans candidat...) quand un candidat est de la classe attendue ;
- restreint les candidats d'une mention retenue a la classe attendue, quand il y en a ;
- ajoute la mention quand le nom n'avait pas ete lu du tout.
Generique : la classe attendue se cherche dans son referentiel entier (communes : toutes les communes), jamais dans un departement.
"""
import collections, re

import pandas as pd

RECETTE = re.compile(r"retenu:([^:|]+(?::[^|]*?)?):(\d+)")
COLONNES = ["tete", "connecteur", "classe", "documents", "occurrences", "part_succes", "part_classe", "signatures"]


def famille_de(categorie, familles):
    for f, prefixes in familles.items():
        if any(categorie == p or categorie.startswith(p) for p in prefixes): return f
    return None


def appartient(categorie, classe, familles):
    """La categorie est-elle de la classe ? Par prefixe : une classe large (toponymie) contient une classe declaree (hydro)."""
    return any(categorie == p or categorie.startswith(p) for p in familles.get(classe, ()))


def familles_lecture(R):
    """Classes des cles : familles apprises du plan et classes declarees (hydro...)."""
    return {**R["familles"], **R.get("classes_declarees", {})}


def avec_cles_declarees(K, R):
    """Cles apprises du plan, plus les cles declarees par la regle (elles l'emportent sur une cle apprise de meme tete)."""
    lignes = [[t, c["connecteur"], c["classe"], 0, 0, 1.0, 1.0, "declaree"] for c in R.get("cles_declarees", []) for t in c["tetes"]]
    if not lignes: return K
    D = pd.DataFrame(lignes, columns=COLONNES)
    garde = ~K.set_index(["tete", "connecteur"]).index.isin(D.set_index(["tete", "connecteur"]).index) if len(K) else []
    return pd.concat([K[garde], D], ignore_index=True) if len(K) else D


def deriver(P, R):
    """Cles de lecture depuis le plan : signatures de contexte « tete connecteur NOM », regroupees par famille de connecteur."""
    conn = {v: f for f, vs in R["connecteurs"].items() for v in vs}
    agg = collections.defaultdict(lambda: {"docs": 0, "occ": 0, "succes": 0.0, "classes": collections.Counter(), "sigs": []})
    for r in P[P.famille == "contexte"].itertuples():
        mots = r.signature.split(" ")
        if len(mots) != 3 or mots[2] != "NOM" or mots[1] not in conn: continue
        tete = mots[0]
        if len(tete) < R["tete_longueur_min"] or not tete.isalpha() or tete in R["tetes_exclues"]: continue
        a = agg[(tete, conn[mots[1]])]
        a["docs"] = max(a["docs"], int(r.documents)); a["occ"] += int(r.occurrences); a["succes"] += r.part_succes * r.occurrences
        a["sigs"].append(r.signature)
        for cat, n in RECETTE.findall(r.recettes_qui_marchent or ""):
            f = famille_de(cat, R["familles"])
            if f: a["classes"][f] += int(n)
    lignes = []
    for (tete, c), a in agg.items():
        if not a["classes"] or a["docs"] < R["documents_min"]: continue
        part = a["succes"] / a["occ"]
        classe, n = a["classes"].most_common(1)[0]
        pc = n / sum(a["classes"].values())
        if part >= R["part_succes_min"] and pc >= R["part_classe_min"]:
            lignes.append([tete, c, classe, a["docs"], a["occ"], round(part, 3), round(pc, 3), " | ".join(sorted(a["sigs"]))])
    return pd.DataFrame(lignes, columns=COLONNES).sort_values(["documents", "occurrences"], ascending=False, ignore_index=True)


class Referentiels:
    """Candidats d'un nom pour une classe attendue, dans le referentiel entier de la classe."""

    def __init__(self, LEX, com, cat, familles, prefixes_max, mots_outils=frozenset(), population_dominante=float("inf"),
                 deps_ent=None, deps_docs=None):
        """deps_ent : departements de chaque entite ; deps_docs : departements du territoire de chaque document. Donnes, un nom
        (hors commune) ne designe que des entites du territoire de son document."""
        self.population_dominante = population_dominante
        self.deps_ent, self.deps_docs = deps_ent, deps_docs
        self.LEX, self.cat, self.familles = LEX, cat, familles
        c = com[com.typecom == "COM"]
        self.communes = c.groupby("nom_norm").code.apply(lambda s: sorted(set(s))).to_dict()
        self.nom_commune = dict(zip(c.code, c.nom_norm))
        pop = dict(zip(c.code, c.population.fillna(0))); self.pop = pop
        self.prefixes = collections.defaultdict(list)
        for code, nom in zip(c.code, c.nom_norm):
            mots = nom.split(" ")
            for j in range(1, len(mots)):
                if mots[j - 1] not in mots_outils: self.prefixes[" ".join(mots[:j])].append(code)  # « pays de » : pas une forme
        self.prefixes = {k: sorted(set(v), key=lambda x: -pop.get(x, 0)) for k, v in self.prefixes.items()}
        self.prefixes_max, self.mots_outils = prefixes_max, mots_outils

    def citees(self, M):
        """Communes deja citees par chaque document (mentions retenues de categorie commune), avec leur nom."""
        out = collections.defaultdict(set)
        for r in M[(M.statut == "retenu") & M.categorie.fillna("").str.startswith("commune")].itertuples():
            for x in str(r.resolution).split("|"):
                if x.startswith("insee:") and x[6:] in self.nom_commune: out[r.livrable_id].add((x[6:], self.nom_commune[x[6:]]))
        return out

    def candidats(self, motif, classe, citees=(), courte_permise=True, document=None):
        """(resolution, categorie, n, nature) ou None. Commune : le nom exact d'une ville dominante (population declaree)
        la designe seule ; une forme courte d'une commune deja citee par le document (« Aix » quand le document cite
        Aix-en-Provence) passe avant les homonymes exacts de tout le referentiel. nature : exacte_dominante, exacte, courte_citee,
        multiple."""
        if classe == "commune":
            exact = self.communes.get(motif, [])
            if len(exact) == 1 and self.pop.get(exact[0], 0) >= self.population_dominante:
                return f"insee:{exact[0]}", "commune", 1, "exacte_dominante"
            courtes = sorted(c for c, nom in citees if nom.startswith(motif + " ")) if courte_permise else []
            if len(courtes) == 1:
                codes = courtes
            else:
                # nom exact, puis communes dont le nom commence par la forme (forme courte), dans tout le referentiel ;
                # trop de communes commencent ainsi (« saint ») : la forme ne designe rien
                pref = self.prefixes.get(motif, []) if courte_permise else []
                pref = pref if len(pref) <= self.prefixes_max else []
                codes = list(dict.fromkeys(exact + pref))
            nature = "courte_citee" if len(courtes) == 1 else "exacte" if codes == exact and len(exact) == 1 else "multiple"
            return ("|".join(f"insee:{c}" for c in codes), "commune", len(codes), nature) if codes else None
        x = self.LEX.get(motif)
        if not x: return None
        if classe == "territoire" and x["terr"]:
            return ("|".join(f"{a}:{b}" for a, b in x["terr"]), f"territoire:{x['terr'][0][0]}", len(x["terr"]), "")
        gaz = sorted(g for g in x["gaz"] if appartient(self.cat[g], classe, self.familles))
        if self.deps_ent is not None and document is not None:
            d = self.deps_docs.get(document, frozenset())
            gaz = [g for g in gaz if self.deps_ent.get(g, frozenset()) & d]
        return ("|".join(gaz[:5]), self.cat[gaz[0]], len(gaz), "") if gaz else None


def motifs_possibles(mots, connecteur, contractes, mots_max, abreviations=None):
    """Noms candidats apres le connecteur, du plus long au plus court, article restitue d'abord : (k, motif, article_restitue).
    Les abreviations declarees sont developpees dans le motif (« Ste » -> sainte)."""
    art = contractes.get(connecteur)
    ab = abreviations or {}
    for k in range(min(mots_max, len(mots)), 0, -1):
        x = " ".join(ab.get(w, w) for w in mots[:k])
        if art: yield k, f"{art} {x}", True
        yield k, x, False


JOURNAL_COLONNES = ["passage", "livrable_id", "debut", "cle", "classe", "motif", "forme", "effet", "resolution"]


def appliquer(textes, M, K, REF, maj, R):
    """Applique les cles aux passages. textes : passage -> (livrable_id, page, texte, t, idx) ; M : mentions resolues.
    maj(texte, idx, deb, motif) -> 'ok' | 'debut' | 'non'. Renvoie (M modifie, journal des applications)."""
    K = avec_cles_declarees(K, R)
    if K.empty: return M, pd.DataFrame(columns=JOURNAL_COLONNES)
    familles = familles_lecture(R)
    variantes = {f: vs for f, vs in R["connecteurs"].items()}
    par_tete = {(r.tete, r.connecteur): r for r in K.itertuples()}
    tetes = "|".join(sorted({re.escape(t) for t in K.tete}, key=len, reverse=True))
    conns = "|".join(sorted({v for f in set(K.connecteur) for v in variantes[f]}, key=len, reverse=True))
    rx = re.compile(rf" ({tetes}) ({conns}) ")
    conn_famille = {v: f for f, vs in variantes.items() for v in vs}
    M = M.copy(); M["cle"] = ""
    # ecritures differees : une affectation par ligne dans un tableau de millions de lignes coute en proportion du tableau ;
    # les lectures voient les ecritures deja faites, appliquees colonne par colonne a la fin
    differe = collections.defaultdict(dict)
    def val(i, c):
        d = differe.get(i)
        return d[c] if d is not None and c in d else M.at[i, c]
    def poser(i, cols, vals):
        differe[i].update(zip(cols, vals))
    index = collections.defaultdict(list)
    for i, r in zip(M.index, M.itertuples()): index[r.passage].append((r.debut, r.fin, i))
    nouvelles, journal, remplacees = [], [], set()
    citees = REF.citees(M)
    for passage, (lid, page, texte, t, idx) in textes.items():
        for m in rx.finditer(t):
            tete, c = m.group(1), m.group(2)
            k = par_tete.get((tete, conn_famille[c]))
            if k is None: continue
            s = m.end()
            mots = t[s:s + 200].split(" ")
            mots = [w for w in mots[:R["mots_max"] + 1] if w][: R["mots_max"]]
            trouve = None
            for n, motif, restitue in motifs_possibles(mots, c, R["articles_contractes"], R["mots_max"], R["abreviations"]):
                x = " ".join(mots[:n])
                if maj(texte, idx, s, x) not in ("ok", "debut"): continue
                # le nom continue (« Pays de Martigues », « ville d'Art et d'Histoire ») : pas une forme courte ; une
                # ponctuation dans le texte d'origine (« nord d'Aix) et ») arrete le nom
                suite = mots[n] if n < len(mots) else ""
                fx = s + len(x)
                if suite and fx < len(idx) and re.search(r"[^\w\s'’-]", texte[idx[fx - 1] + 1: idx[min(fx + 1, len(idx) - 1)]]): suite = ""
                cand = REF.candidats(motif, k.classe, citees.get(lid, ()), suite not in REF.mots_outils, document=lid)
                if cand: trouve = (n, motif, x, cand, restitue); break
            if not trouve: continue
            n, motif, x, (resol, categ, ncand, nature), restitue = trouve
            # nom complet : lu comme sans la cle (la commune vote, elle n'est pas jugee) quand le nom exact designe une seule
            # commune, par l'article restitue ou parce que c'est une ville dominante, et que le texte ne le prolonge pas
            fx = s + len(x)
            apres = texte[idx[fx - 1] + 1: idx[fx - 1] + 1 + 30].lstrip(" ") if fx - 1 < len(idx) else ""
            prolonge = bool(re.match(r"[a-zà-ÿ]", apres))
            nom_complet = k.classe == "commune" and ncand == 1 and not prolonge and \
                (nature == "exacte_dominante" or (nature == "exacte" and restitue))
            deb, fin = s, s + len(x)
            sig = f"{tete} {c} NOM"
            recouvre = [(d, f, i) for d, f, i in index[passage] if not (fin <= d or deb >= f)]
            noms = [(d, f, i) for d, f, i in recouvre if val(i, "genre") == "nom"]
            effet = None
            if not noms and any(f_ - d_ > fin - deb for d_, f_, _i in recouvre):
                effet = "classe_plus_longue"  # « Parc national » est une classe : la cle ne lit pas « Le Parc »
            elif not noms:
                remplacees.update(i for _d, _f, i in recouvre)  # classe relue comme nom : retiree (trace : applications)
                nouvelles.append([passage, lid, page, deb, fin, motif, "nom", maj(texte, idx, s, x), "retenu",
                                  "cle_de_lecture_nom_complet" if nom_complet else "cle_de_lecture",
                                  resol, categ, ncand, None, sig])
                effet = "ajoutee"
            else:
                d, f, i = max(noms, key=lambda h: h[1] - h[0])
                if f - d > fin - deb:
                    effet = "deja_lue_plus_longue"
                elif f - d < fin - deb and d >= deb and f <= fin:
                    # fragment d'un nom plus long que la cle lit (« Mirabeau » dans « commune des Pennes Mirabeau ») : etendu
                    poser(i, ["statut", "raison", "resolution", "categorie", "n_candidats", "motif", "debut", "fin"],
                          ["retenu", "cle_de_lecture_nom_complet" if nom_complet else "cle_de_lecture", resol, categ, ncand, motif, deb, fin])
                    remplacees.update(i2 for d2, f2, i2 in noms if i2 != i)
                    effet = "etendue"
                elif val(i, "statut") != "retenu":
                    if val(i, "raison") in R["raisons_repechables"]:
                        # le lecteur avait reconnu une commune, ecartee seulement pour le territoire : citee, pas une hypothese de mot
                        citee = val(i, "raison") == "commune_hors_territoire" and ncand == 1 and motif.split(" ")[0] not in REF.mots_outils
                        poser(i, ["statut", "raison", "resolution", "categorie", "n_candidats", "motif", "debut", "fin"],
                              ["retenu", "cle_de_lecture_commune_citee" if citee else "cle_de_lecture_nom_complet" if nom_complet and val(i, "raison") != "mot_courant"
                               else "cle_de_lecture", resol, categ, ncand, motif, deb, fin])
                        effet = "repechee"
                    else:
                        effet = "ecartee_non_repechable"
                elif appartient(val(i, "categorie") or "", k.classe, familles):
                    effet = "confirmee"
                elif k.part_classe >= R["part_classe_pour_restreindre_min"]:
                    poser(i, ["raison", "resolution", "categorie", "n_candidats"], ["cle_de_lecture_nom_complet" if nom_complet else "cle_de_lecture",
                                                                                    resol, categ, ncand])
                    effet = "restreinte"
                else:
                    effet = "contredite_non_restreinte"
                poser(i, ["cle"], [sig])
            journal.append({"passage": passage, "livrable_id": lid, "debut": deb, "cle": sig, "classe": k.classe, "motif": motif,
                            "forme": texte[idx[deb]:idx[fin - 1] + 1], "effet": effet, "resolution": resol})
    for c in sorted({c for d in differe.values() for c in d}):
        lignes = [i for i, d in differe.items() if c in d]
        if M[c].dtype != object and any(isinstance(differe[i][c], str) for i in lignes): M[c] = M[c].astype(object)
        M.loc[lignes, c] = [differe[i][c] for i in lignes]
    # une mention par position : les lectures remplacees (classe relue comme nom, fragment d'un nom etendu) sont retirees
    M = M.drop(index=sorted(remplacees))
    if nouvelles:
        N = pd.DataFrame(nouvelles, columns=list(M.columns[:13]) + ["statut_document", "cle"])
        N["statut_document"] = N.livrable_id.map(dict(zip(M.livrable_id, M.statut_document)))
        M = pd.concat([M, N[M.columns]], ignore_index=True)
    M["debut"] = M.debut.astype(int); M["fin"] = M.fin.astype(int)
    return M.sort_values(["passage", "debut"], kind="stable").reset_index(drop=True), pd.DataFrame(journal, columns=JOURNAL_COLONNES)

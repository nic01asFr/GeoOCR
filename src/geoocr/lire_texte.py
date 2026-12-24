"""Lire un texte quelconque avec les index compiles de geomind : MEME code que la compilation du corpus
(automate_territoire, classer_territoires, lexique_lecture, resoudre_mentions, preparer_composition, resoudre_compositions),
plus deux etapes que le corpus n'a pas encore :
- les tetes nationales de c.grammaire_interrogee (tete_de_lieu hors grammaire du 13) s'ajoutent a la composition ;
- un objet compose non trouve dans le gazetteer est cherche par le service BD TOPO dans l'emprise de son ancre
  (nom exact, sinon objets de la classe dans l'emprise : rade + Toulon -> petite rade).

API : Lecteur() charge les index une fois ; Lecteur.lire(docs, service, cles, patrons, journaliser) lit une requete
comme un document complet et rend ses tables ; ecrire_sorties() ecrit les sorties d'une lecture de documents.

Usage : python lire_texte.py [--sans-service] [--sans-tetes-nationales] [id ...]   (defaut : tous les essais/textes/*.json)
Entree : essais/textes/<id>.json ({"id", "titre", "source", "pages": [texte, ...]}) ;
Sorties : essais/resultats/<id>.mentions.csv, <id>.objets.csv ; essais/resultats/resume.json.
Les mots courants et les formes admises en debut de phrase sont ceux appris sur le corpus (index .noms_courants, .mots_courants).
"""
import collections, json, re, sys
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer

from . import convergence as CV
from . import geomind_pilote as GP
from . import liens_constates as LC  # apres geomind_pilote, qui met palmares13_v2 sur le chemin
from . import contextes as CX
from . import cles_lecture as CL
from . import relations_enoncees as RE
from . import patrons as PT
from . import grammaire as GR
from . import interroger as IQ
from . import normalisation as V

ESSAIS = GP.REG / "essais"
VERS_WGS84 = Transformer.from_crs(2154, 4326, always_xy=True)
VERS_L93 = Transformer.from_crs(4326, 2154, always_xy=True)
VOYELLES = re.compile(r"[aàâäeéèêëiîïoôöuùûüyÿcç’']", re.I)
PONCTUATION = re.compile(r"[.:;?!()/]")
CONTEXTE = 70


def extrait(texte, idx, deb, fin):
    """Forme ecrite (accents et casse d'origine) d'une plage de la forme normalisee."""
    return texte[idx[deb]: idx[min(fin, len(idx) - 1)]].strip()


def contexte(texte, idx, deb, fin):
    a, b = idx[deb], idx[min(fin, len(idx) - 1)]
    return (texte[max(0, a - CONTEXTE): a] + "[[" + texte[a:b].strip() + "]]" + texte[b: b + CONTEXTE]).replace("\n", " ")


def regles_de(ens, regles, id_):
    e = ens[id_]  # ensemble compile (espace) ou savoir publie (geomind seul) : memes regles de lecture
    return {k: regles[k] for k in (e.get("composition") or e.get("savoir") or {}).get("regles", [])}


class Emprises:
    """Emprises (lon_min, lat_min, lon_max, lat_max) des ancres, lues par le service (communes) ou autour d'un point."""

    def __init__(self, ign, ent, rayon_m):
        self.ign, self.ent, self.rayon, self.memo = ign, ent, rayon_m, {}

    def _service(self, requete, **p):
        r = IQ.executer(self.ign, requete, **p)
        return r["lignes"][0]["emprise"] if r["lignes"] and r["lignes"][0].get("emprise") else None

    def de(self, ancre):
        if ancre in self.memo: return self.memo[ancre]
        e = None
        if ancre.startswith("insee:"):
            e = self._service("emprise_commune", insee=ancre[6:])
        elif ancre in self.ent.index:
            x = self.ent.loc[ancre]
            if isinstance(x.insee, str) and x.insee and x.categorie in ("commune", "arrondissement_municipal"):
                e = self._service("emprise_commune", insee=x.insee)
            elif pd.notna(x.x) and pd.notna(x.y):
                lon0, lat0 = VERS_WGS84.transform(x.x - self.rayon, x.y - self.rayon)
                lon1, lat1 = VERS_WGS84.transform(x.x + self.rayon, x.y + self.rayon)
                e = f"{lon0:.6f},{lat0:.6f},{lon1:.6f},{lat1:.6f}"
        self.memo[ancre] = e
        return e


def motif_sans_accents(nom):
    """L'ILIKE de la BD TOPO respecte les accents : « Etang de Berre » ne trouve pas « étang de Berre ». Chaque lettre accentuable
    devient le joker « _ » ; l'egalite exacte des formes normalisees est verifiee au retour."""
    return VOYELLES.sub("_", nom)


def tete_puis_nom(mots, tete, spec):
    """Le nom trouve porte la tete puis le nom propre, dans cet ordre, comme le compose : « grand parc de figuerolles » pour
    « parc de Figuerolles », pas « berre-l'etang » pour « etang de Berre »."""
    if tete not in mots: return False
    reste = mots[mots.index(tete) + 1:]
    return all(w in reste for w in spec)


def emprise_reunie(emprises, communes):
    """Emprise du territoire du document : reunion des emprises des communes qu'il cite (generique, sans departement)."""
    bs = [tuple(float(v) for v in b.split(",")) for b in (emprises.de(f"insee:{c}") for c in communes) if b]
    if not bs: return None
    return f"{min(b[0] for b in bs):.6f},{min(b[1] for b in bs):.6f},{max(b[2] for b in bs):.6f},{max(b[3] for b in bs):.6f}"


def chercher_par_service(o, ign, emprises, communes_doc, territoire_bbox, R):
    """Objet compose hors gazetteer -> objets BD TOPO. Emprises en cascade : ancres du texte, communes principales du document
    (territoire communal deduit), territoire du document (emprise reunie des communes qu'il cite). Par nom (sans accents, egalite normalisee) a chaque niveau ; par classe seulement
    dans l'emprise d'une ancre, et seulement les objets qui portent le nom propre du compose."""
    niveaux = [("ancre", a, None) for a in (o.ancre or "").split("|") if a][: R["ancres_max"]]
    niveaux += [("commune_du_document", f"insee:{c}", None) for c in communes_doc] + [("territoire_du_document", "emprise", territoire_bbox)]
    nom = " ".join(o.forme_ecrite.split()); nom_n = V.norm(nom)
    spec = [w for w in V.norm(str(o.specifique or "")).split() if len(w) > 2 and w not in R["mots_outils"]]
    vues = set()
    for niveau, a, bbox in niveaux:
        bbox = bbox or (emprises.de(a) if a != "emprise" else None)
        if not bbox or bbox in vues: continue
        vues.add(bbox)
        r = IQ.executer(ign, "resoudre_nom_emprise", nom=motif_sans_accents(nom), bbox=bbox)
        lignes = [x for x in r["lignes"] if V.norm(x["nom"]) == nom_n]
        if lignes: return "nom_dans_l_emprise", f"{niveau}:{a}", lignes
        if niveau == "ancre" and o.statut == "compose" and spec:
            r = IQ.executer(ign, "chercher_classe_emprise", tete=o.tete_ecrite, bbox=bbox)
            tete = V.norm(o.tete_ecrite)
            lignes = [x for x in r["lignes"] if tete_puis_nom(V.norm(x["nom"]).split(), tete, spec)]
            if lignes: return "classe_et_nom_dans_l_emprise", f"{niveau}:{a}", lignes
    return "introuvable", "", []


class Lecteur:
    """Index de geomind charges UNE fois ; lire() lit n'importe quel texte, une requete comme un document complet, avec le
    meme code (territoire, mentions, cles de lecture, composition, service, convergence, relations, patrons)."""

    R_SRV = {"ancres_max": 2, "rayon_point_m": 2000, "mots_outils": {"de", "des", "du", "la", "le", "les", "et", "sur", "aux"}}

    def __init__(self, nationales=True):
        lire = GP.lire
        ens, regles, _ = GP.charger()
        self.ens, self.regles = ens, regles
        self.R_lec = regles_de(ens, regles, "c.lecture")
        self.terr = lire("c.territoires_fr"); self.com = lire("c.communes_france")
        self.ent = lire("c.gazetteer").set_index("entite_id"); self.entr = lire("c.gazetteer", ".entrees")
        self.deps_ent = GP.deps_entites(self.ent)
        ex = self.entr.deps.str.split("|").explode()
        self.entr_par_dep = {d: g.index.unique().to_numpy() for d, g in ex.groupby(ex)}
        self.polys = lire("c.gazetteer", ".communes", geo=True)
        self._lieux = {}
        self.prenoms = set(lire("c.anti_lexique_prenoms").forme)
        from . import personnes as PE
        self.personnes = PE.Personnes(self.R_lec["personnes"], self.prenoms, self.com.nom_norm, self.terr.forme,
                                      lire("c.grammaire_noms").tete)
        self.locaux = GP.locaux_du_gazetteer(self.entr)
        self.niv = GP.automate_territoire(self.terr, set(self.locaux))
        self.courant_terr = set(lire("c.territoire_documents", ".noms_courants").forme)
        self.LEX = GP.lexique_lecture(self.entr, self.terr, lire("c.classes", ".formes"))
        mc = lire("c.lecture", ".mots_courants")
        self.courant = set(mc[mc.type == "mot_courant"].forme)
        GP.G["accepte_debut"] = set(mc[mc.type == "accepte_en_debut_de_phrase"].forme)
        R_cl = regles["cles_de_lecture"]
        self.REF = CL.Referentiels(self.LEX, self.com, self.ent.categorie.to_dict(), CL.familles_lecture(R_cl), R_cl["formes_courtes_max"],
                                   V.ARTICLES, R_cl["population_ville_dominante"], deps_ent=self.deps_ent, deps_docs={})
        self.K = lire("c.cles_de_lecture")
        T = lire("c.grammaire_noms").assign(origine_tete="grammaire")
        if nationales:
            N = lire("c.grammaire_interrogee")
            N = N[N.statut.str.contains("tete_de_lieu") & ~N.dans_grammaire & (N.motif != "")]
            T = pd.concat([T, pd.DataFrame({"tete": N.tete, "motif": N.motif, "exige_connecteur": False, "origine_tete": "nationale_interrogee"})],
                          ignore_index=True)
        self.T = T
        self.conns_mots = GR.preparer_composition(T, regles["composition"], regles["grammaire_noms"])
        self.gaz = {}
        e = self.entr[["nom_norm", "entite_id"]].drop_duplicates().sort_values(["nom_norm", "entite_id"])
        for m, eid in zip(e.nom_norm, e.entite_id): self.gaz.setdefault(m, []).append(eid)
        self.ign = ens["ign.bdtopo.service"]
        self.emprises = Emprises(self.ign, self.ent, self.R_SRV["rayon_point_m"])
        predicats = json.load(open(GP.PAQUET / "declarations" / "predicats.json"))
        self.proche_m = next(p["parametres"]["d_m"] for p in predicats if p["id"] == "proche_de")
        self.gabarits = RE.gabarits(lire("c.predicats_textuels"), regles["relations_enoncees"])
        self._corpus_patrons = None

    def territoire(self, deps):
        """Gazetteer des departements d'une lecture : entrees, entites et lieux (communes voisines comprises), en cache par
        ensemble de departements."""
        cle = tuple(sorted(deps))
        if cle not in self._lieux:
            idx = np.unique(np.concatenate([self.entr_par_dep.get(d, np.array([], dtype=int)) for d in cle] or [np.array([], dtype=int)]))
            entr = self.entr.loc[idx] if len(idx) else self.entr.iloc[:0]
            ent = self.ent[self.ent.index.isin(set(entr.entite_id))]
            dans = self.polys.code_insee.str[:2].isin({d[:2] for d in cle})
            self._lieux[cle] = (entr, ent, CV.Lieux(ent, self.polys[dans], self.regles["convergence"]), self.polys[dans])
        return self._lieux[cle]

    def corpus_patrons(self):
        """Observations, objets etablis et titres du corpus : charges a la premiere lecture qui calcule les patrons."""
        if self._corpus_patrons is None:
            lire = GP.lire
            if not (GP.IDX / "c.empreintes_documents.observations.parquet").exists():
                # geomind seul (hors espace de lecture) : pas de corpus ; les liens se font avec les lectures precedentes
                self._corpus_patrons = (pd.DataFrame(columns=PT.COLONNES), None, {})
                return self._corpus_patrons
            corpus = lire("c.empreintes_documents", ".observations"); corpus["document"] = corpus.document.astype(str)
            objets = GP.objets_etablis(lire("c.convergence_relue")).astype({"document": str})
            td = lire("c.territoire_documents")
            titres = {str(k): v for k, v in zip(td.livrable_id, td.titre)}
            self._corpus_patrons = (corpus, objets, titres)
        return self._corpus_patrons

    def lire(self, docs, service=True, cles=True, patrons=True, journaliser=False):
        """docs : [{"id", "titre", "pages": [texte, ...]}]. Rend les tables de la lecture (dict). journaliser : ajoute la lecture
        a journal/lectures.jsonl (documents ; jamais pour une requete)."""
        regles, ens, lire = self.regles, self.ens, GP.lire
        R_terr, R_lec, R_comp, R_cv = regles["territoire"], self.R_lec, regles["composition"], regles["convergence"]
        R_srv, ent, entr, com, terr, T = self.R_SRV, self.ent, self.entr, self.com, self.terr, self.T

        # 1. territoire du document (regles et noms courants du corpus)
        lot = []
        for d in docs:
            lot.append((d["id"], d["titre"], True))
            lot += [(d["id"], p, False) for p in d["pages"]]
        par_doc, _, _ = GP.compter_territoires(lot)
        terr_doc, _ = GP.classer_territoires(par_doc, {d["id"]: (d["titre"], None, None) for d in docs}, self.courant_terr, self.locaux,
                                             self.niv, R_terr, {str(c): x for c, x in zip(self.com[self.com.typecom == "COM"].code,
                                                                                         self.com[self.com.typecom == "COM"].population.fillna(0))})
        terr_doc = terr_doc.set_index("livrable_id")
        deps_docs = {l: frozenset(x for x in (d or "").split("|") if x) for l, d in terr_doc.departements_territoire.items()}
        entr, ent, lieux, polys = self.territoire(set().union(*deps_docs.values()))
        self.REF.deps_docs = deps_docs
        GP.G["deps_docs"] = deps_docs

        # 2. mentions et resolution
        rows = [(f"{d['id']}#{i}", d["id"], i, p) for d in docs for i, p in enumerate(d["pages"])]
        textes = {r[0]: r[3] for r in rows}
        mentions = GP._mentions_lot(rows)
        M = GP.resoudre_mentions(mentions, terr_doc, self.LEX, self.courant, R_lec, com, terr, self.ent.categorie.to_dict(),
                                 self.deps_ent, self.prenoms, self.personnes.marquer(mentions, textes))

        # 2b. cles de lecture apprises du plan des patrons : article restitue, repechage, restriction a la classe attendue
        cles_journal = pd.DataFrame()
        if cles:
            tx = {r[0]: (r[1], r[2], r[3], *V.norm_map(r[3])) for r in rows if r[3]}
            M, cles_journal = CL.appliquer(tx, M, self.K, self.REF, GP._maj, regles["cles_de_lecture"])

        # 3. composition classe + nom (grammaire des referentiels, plus les tetes nationales interrogees)
        O = GR.resoudre_compositions(GR.composer(rows), terr_doc, entr, ent, com, terr, T, R_comp, self.conns_mots)
        O["origine_tete"] = O.tete.map(dict(zip(T.tete, T.origine_tete)))

        # formes ecrites et contextes
        def ecrites(df):
            f, c = [], []
            for r in df.itertuples():
                texte = textes[r.passage]; t, idx = V.norm_map(texte)
                f.append(extrait(texte, idx, r.debut, r.fin)); c.append(contexte(texte, idx, r.debut, r.fin))
            return f, c
        M["forme_ecrite"], M["contexte"] = ecrites(M)
        O["forme_ecrite"], O["contexte"] = ecrites(O)
        O["tete_ecrite"] = [f.split()[0] if f else "" for f in O.forme_ecrite]

        # 4. convergence, premier passage : territoire communal deduit des resultats (cle de lecture pour le service)
        O = O.reset_index(drop=True)
        gaz = GP.GazetteerDuDocument(self.gaz, self.deps_ent, deps_docs)
        _C0, T0 = CV.converger(M, O, lieux, gaz, R_cv)
        principales = {l: sorted(g[g.role == "principale"].commune) for l, g in T0.groupby("livrable_id")}
        citees = {l: sorted(g.commune) for l, g in T0.groupby("livrable_id")}

        # 5. objets composes hors gazetteer : service BD TOPO, emprises en cascade (ancre, communes du document, territoire du document)
        O["service"], O["service_ancre"], O["service_objets"] = "", "", ""
        xy_objets, ligne_objet = {}, {}
        territoires = {}
        if service:
            ign, emprises = self.ign, self.emprises
            for i, o in O[O.statut != "reference"].iterrows():
                if PONCTUATION.search(o.forme_ecrite):
                    O.at[i, "service"] = "non_interroge_ponctuation"; continue
                if o.livrable_id not in territoires:
                    territoires[o.livrable_id] = emprise_reunie(emprises, citees.get(o.livrable_id, []))
                st, a, lignes = chercher_par_service(o, ign, emprises, principales.get(o.livrable_id, []), territoires[o.livrable_id], R_srv)
                O.at[i, "service"], O.at[i, "service_ancre"] = st, a
                O.at[i, "service_objets"] = " | ".join(f"{l['nom']} [{l.get('nature') or l.get('classe')}] {l['id']}" for l in lignes[:5])
                if lignes and lignes[0].get("lon") is not None:
                    xy_objets[i] = VERS_L93.transform(lignes[0]["lon"], lignes[0]["lat"]); ligne_objet[i] = lignes[0]

        # 6. convergence, passage final : avec les objets trouves par service
        C, T_ = CV.converger(M, O, lieux, gaz, R_cv, xy_objets)

        # 7. une fois les resultats remontes : geometries reelles, liens constates entre eux, appui en retour, convergence finale
        liens, relations, avant, GEO = {}, {}, C.convergence.value_counts().to_dict(), None
        if service:
            R_lc = R_cv["liens_constates"]
            GEO = LC.Geometries(ens["ign.bdtopo.service"], ent, polys, 10 ** 9)

            def etablis(Cd, Od, lid):
                res = {}
                for r in Cd[Cd.convergence.isin(["commune", "confirme", "departage", "repris"])].itertuples():
                    for c in [x for x in str(r.choix).split(" ; ") if x]:
                        res.setdefault(c, {"cle": c, "nom": r.motif, "nature": "commune" if c.startswith("insee:") else "mention", "geom": GEO.de(c)})
                for i, o in Od.iterrows():
                    if i in ligne_objet:
                        l = ligne_objet[i]
                        res.setdefault(l["id"], {"cle": l["id"], "nom": " ".join(str(o.forme).split()), "nature": "objet_service",
                                                 "geom": GEO.objet(l["id"], l.get("classe"))})
                    elif o.statut == "reference" and len(CV.ids_de(o.resolution)) == 1:
                        c = CV.ids_de(o.resolution)[0]
                        res.setdefault(c, {"cle": c, "nom": " ".join(str(o.forme).split()), "nature": "objet_compose", "geom": GEO.de(c)})
                return list(res.values())

            formes = {}
            for d in docs:
                lid = d["id"]; GEO.requetes, GEO.requetes_max = 0, R_lc["requetes_geometrie_max_par_document"]
                E_ = etablis(C[C.livrable_id == lid], O[O.livrable_id == lid], lid)
                formes[lid] = [(e["nom"], e["geom"]) for e in E_ if e["geom"] is not None and e["nature"] != "commune"]
                # suggestions encore ouvertes (peu de candidats) : leur geometrie reelle est lue aussi, pour constater leurs liens
                for r in C[(C.livrable_id == lid) & C.convergence.isin(["ambigu", "faible", "departage", "infirme"])].itertuples():
                    cands = CV.ids_de(M.loc[(M.passage == r.passage) & (M.debut == r.debut), "resolution"].iloc[0])
                    if len(cands) <= 8:
                        for c in cands: GEO.de(c)
            # relations enoncees par le texte (au nord de X, traverse X, entre X et Y...), verifiees sur les geometries reelles
            R_re = regles["relations_enoncees"]
            resol = dict(zip(zip(M.passage, M.debut), M.resolution))
            geom_obj = {}
            G_re = {"gabarits": self.gabarits, "geom": lambda c: geom_obj.get(c) or GEO.de(c)}
            appuis_rel = {}
            for d in docs:
                lid = d["id"]; GEO.requetes, GEO.requetes_max = 0, R_lc["requetes_geometrie_max_par_document"]
                pas = {rid: (txt, *V.norm_map(txt)) for rid, l, _p, txt in rows if l == lid and txt}
                Od = O[O.livrable_id == lid]
                ids_service = {i: ligne_objet[i]["id"] for i in Od.index if i in ligne_objet}
                for i, c in ids_service.items(): geom_obj.setdefault(c, GEO.objet(c, ligne_objet[i].get("classe")))
                lr, ap = RE.lire_relations(pas, RE.resultats(C[C.livrable_id == lid], Od, resol, ids_service), G_re, R_re)
                relations[lid] = pd.DataFrame(lr); appuis_rel.update(ap)
            C, T_ = CV.converger(M, O, lieux, gaz, R_cv, xy_objets, formes, GEO.connue, appuis_rel)
            for d in docs:
                lid = d["id"]; GEO.requetes, GEO.requetes_max = 0, R_lc["requetes_geometrie_max_par_document"]
                liens[lid] = pd.DataFrame(LC.constater(etablis(C[C.livrable_id == lid], O[O.livrable_id == lid], lid),
                                                       R_lc["tolerance_m"], self.proche_m))
        sortie = {"docs": docs, "textes": textes, "rows": rows, "terr_doc": terr_doc, "M": M, "O": O, "C": C, "T": T_, "liens": liens,
                  "relations": relations, "cles_journal": cles_journal, "avant": avant, "ligne_objet": ligne_objet, "GEO": GEO,
                  "territoires": territoires, "service": service}
        if not patrons:
            return sortie

        # 8. patrons du document et leurs enchainements, empreinte d'analyse, liens avec tous les documents deja lus (corpus et
        #    lectures precedentes, journal/lectures.jsonl, en ajout seul) ; plan de recherche appris par patron
        R_pt = regles["patrons"]
        conv = dict(zip(zip(C.passage, C.debut), C.convergence))
        X = CX.calculer_textes(M[M.genre == "nom"], textes)
        O2 = O.assign(service_classe=[ligne_objet.get(i, {}).get("classe", "") for i in O.index])
        obs = []
        for d in docs:
            lid = d["id"]; g = X[X.livrable_id == lid] if len(X) else X
            ctxs = [(r.passage, r.debut, r.g2, r.car_avant, r.strate, conv.get((r.passage, r.debut), "")) for r in g.itertuples()]
            gab = [(r.passage, r.debut, r.ligne) for r in g[g.repetitions_ligne >= R_pt["gabarit_repetitions_min"]].itertuples()] if len(g) else []
            comps = [(r.passage, r.debut, r.fin, r.tete, r.connecteur, r.statut, r.resolution, r.categorie, r.service, r.service_ancre,
                      r.service_classe) for r in O2[O2.livrable_id == lid].itertuples()]
            obs += PT.observations(lid, comps, ctxs, gab)
        OBS = pd.DataFrame(obs, columns=PT.COLONNES); OBS = pd.concat([OBS, PT.enchainements(OBS)], ignore_index=True)
        lus = [d["id"] for d in docs]
        corpus, objets_corpus, titres0 = self.corpus_patrons()
        journal_lectures = GP.ES.JOURNAL / "lectures.jsonl"
        precedentes = {}
        if journal_lectures.exists():
            for l in open(journal_lectures): e = json.loads(l); precedentes[e["document"]] = e  # la derniere lecture d'un document fait foi
        TOUT = pd.concat([corpus] + [pd.DataFrame(e["observations"], columns=PT.COLONNES) for k, e in sorted(precedentes.items()) if k not in lus]
                         + [OBS], ignore_index=True)
        E, vect = PT.empreintes(TOUT, R_pt)
        objets = pd.concat([o for o in (objets_corpus, GP.objets_etablis(C)) if o is not None], ignore_index=True)
        LD = PT.liens_documents(vect, TOUT, objets, R_pt, documents=lus)
        titres = dict(titres0)
        titres.update({d["id"]: d["titre"] for d in docs}); titres.update({k: e.get("titre", "") for k, e in precedentes.items()})
        LD["titre_b"] = LD.document_b.map(lambda x: str(titres.get(str(x), ""))[:90])
        P = PT.plan(TOUT)
        if journaliser:
            maintenant = pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")
            with open(journal_lectures, "a") as jl:
                for d in docs:
                    od = OBS[OBS.document == d["id"]]
                    emp = E[E.document == d["id"]]
                    jl.write(json.dumps({"document": d["id"], "titre": d["titre"], "source": d.get("source", ""), "lu_le": maintenant,
                                         "empreinte_simhash": emp.empreinte_simhash.iloc[0] if len(emp) else "",
                                         "observations": [[str(r.document), str(r.passage), int(r.position), r.famille, r.signature, r.recette,
                                                           r.classe, bool(r.succes)] for r in od.itertuples()]}, ensure_ascii=False) + "\n")
        sortie.update({"OBS": OBS, "E": E, "LD": LD, "P": P})
        return sortie


def ecrire_sorties(L):
    """Sorties d'une lecture de documents : CSV par document et resume.json (essais/resultats)."""
    docs, M, O, C, T, terr_doc = L["docs"], L["M"], L["O"], L["C"], L["T"], L["terr_doc"]
    OBS, E, LD, P, cles_journal = L["OBS"], L["E"], L["LD"], L["P"], L["cles_journal"]
    M = M.merge(C[["passage", "debut", "convergence", "choix", "communes_choix", "score", "ecart", "appuis", "iteration"]],
                on=["passage", "debut"], how="left")
    sortie = ESSAIS / "resultats"; sortie.mkdir(exist_ok=True)
    resume = {}
    for d in docs:
        m, o = M[M.livrable_id == d["id"]], O[O.livrable_id == d["id"]]
        m.to_csv(sortie / f"{d['id']}.mentions.csv", index=False, sep=";")
        o.to_csv(sortie / f"{d['id']}.objets.csv", index=False, sep=";")
        Lk = L["liens"].get(d["id"], pd.DataFrame())
        Lk.to_csv(sortie / f"{d['id']}.liens.csv", index=False, sep=";")
        od = OBS[OBS.document == d["id"]].merge(P, on=["famille", "signature"], how="left")
        od.to_csv(sortie / f"{d['id']}.patrons.csv", index=False, sep=";")
        LD[LD.document_a == d["id"]].to_csv(sortie / f"{d['id']}.liens_documents.csv", index=False, sep=";")
        rel = L["relations"].get(d["id"], pd.DataFrame()) if L["service"] else pd.DataFrame()
        rel.to_csv(sortie / f"{d['id']}.relations.csv", index=False, sep=";")
        cj = cles_journal[cles_journal.livrable_id == d["id"]] if len(cles_journal) else pd.DataFrame(columns=["effet", "cle"])
        cj.to_csv(sortie / f"{d['id']}.cles.csv", index=False, sep=";")
        emp = E[E.document == d["id"]]
        noms = m[m.genre == "nom"]; ret = noms[noms.statut == "retenu"]
        resume[d["id"]] = {
            "titre": d["titre"], "passages": len(d["pages"]),
            "territoire": terr_doc.loc[d["id"]][["statut", "departement_principal", "part", "departements_territoire", "departements_principaux"]].to_dict(),
            "mentions_de_noms": len(noms), "noms_retenus": len(ret), "noms_distincts_retenus": int(ret.motif.nunique()),
            "noms_rejetes_par_raison": noms[noms.statut == "rejete"].raison.value_counts().to_dict(),
            "noms_retenus_par_categorie": ret.categorie.str.split(":").str[0].value_counts().to_dict(),
            "mentions_de_classes": int((m.genre == "classe").sum()),
            "objets_composes": len(o), "objets_par_statut": o.statut.value_counts().to_dict(),
            "objets_tetes_nationales": int((o.origine_tete == "nationale_interrogee").sum()),
            "objets_par_resultat_service": o.service.replace("", "non_interroge").value_counts().to_dict(),
            "convergence_des_noms": noms.convergence.fillna("non_evaluee").value_counts().to_dict(),
            "liens_constates": Lk.predicat.value_counts().to_dict() if len(Lk) else {},
            "cles_de_lecture": cj.effet.value_counts().to_dict(),
            "relations_enoncees": {f"{k[0]}:{k[1]}": int(n) for k, n in rel.groupby(["predicat", "verdict"]).size().items()} if len(rel) else {},
            "patrons": od.famille.value_counts().to_dict(),
            "patrons_deja_vus_ailleurs": int((od.documents >= 2).sum()) if len(od) else 0,
            "empreinte": emp.iloc[0][["empreinte_simhash", "traits_caracteristiques"]].to_dict() if len(emp) else {},
            "documents_lies": LD[LD.document_a == d["id"]][["document_b", "similarite", "gabarits_communs", "objets_communs", "titre_b"]].values.tolist(),
            "territoire_communal": T[T.livrable_id == d["id"]].sort_values("part", ascending=False).head(4)[["commune", "part", "role"]].values.tolist(),
        }
    resume["_convergence_avant_liens_constates"] = L["avant"]
    resume["_convergence_apres_liens_constates"] = C.convergence.value_counts().to_dict()
    json.dump(resume, open(sortie / "resume.json", "w"), ensure_ascii=False, indent=1, default=str)
    return resume


def main(args):
    ids = [a for a in args if not a.startswith("--")]
    fichiers = sorted((ESSAIS / "textes").glob("*.json"))
    docs = [json.load(open(f)) for f in fichiers if not ids or f.stem in ids]
    lecteur = Lecteur(nationales="--sans-tetes-nationales" not in args)
    L = lecteur.lire(docs, service="--sans-service" not in args, cles="--sans-cles" not in args, journaliser=True)
    print(json.dumps(ecrire_sorties(L), ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1:])

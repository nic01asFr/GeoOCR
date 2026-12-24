"""Identite des lieux : nom englobant d'une mention (noms composes) et resolution a la demande par les services.

Une mention lue (« Marseille ») peut n'etre qu'une partie d'un nom plus long qui vise autre chose :
« Grand Port maritime de Marseille », « Stade de France », « Nouvelle-Orleans », « Cete Nord-Picardie », « ENSG Nancy »,
« golfe de la Napoule », « avenue de Toulon », « Metropole Aix-Marseille-Provence ».
1. Le nom englobant se lit dans le texte brut autour de la mention (traits d'union, connecteur de/du/des/d', tete avant le nom,
   tete apres le nom declaree).
2. Sa tete se classe par la grammaire extraite des referentiels : c.grammaire_noms (tetes des noms de la BD TOPO et de la BAN,
   famille voie si la BAN domine) et c.grammaire_interrogee (tetes de lieu, de voie, d'organisme mesurees sur les services) ;
   seules les tetes de designation administrative (commune de X) et les tetes placees apres le nom sont declarees dans la regle.
3. L'objet vise se resout aupres des services (BD TOPO, geo.api, SIRENE, BAN), interroges a la demande, reponses en cache.
4. Un objet du gazetteer local dont la commune n'est pas du territoire du document est re-resolu par son nom aupres du service
   national et choisi dans l'emprise des communes que cite le document.
5. Un nom repandu (porte par beaucoup de communes) ne designe un lieu que pres du document : regle noms_repandus.
Le resultat d'une revision : nature du nom englobant, identite eventuellement remplacee, source de l'identite, coordonnees
de l'objet resolu, et une decision (garde, remplace, acteur, non_etablie).
"""
import json, re, unicodedata, collections
from pathlib import Path

from . import interroger as I

from .chemins import REG, PAQUET
MAJ = "A-ZÀ-ÖØ-Þ"


def norm(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def cle(s, vides):
    """Forme de comparaison : sans accents ni connecteurs, saint/sainte developpes."""
    abr = {"st": "saint", "ste": "sainte", "sts": "saints"}
    return " ".join(abr.get(w, w) for w in norm(s).split() if w not in vides)


def version_cle_services(R):
    """Ce dont depend l'index des services locaux cote client : connecteurs ignores et code de la forme de comparaison."""
    import inspect
    return [sorted(set(R["connecteurs_ignores"])), inspect.getsource(cle), inspect.getsource(norm)]


def _decl(i):
    return json.load(open(PAQUET / "declarations" / "ensembles" / f"{i}.json"))


def _dans(lon, lat, emprise):
    if lon is None or lat is None or not emprise: return False
    x0, y0, x1, y1 = (float(v) for v in emprise.split(","))
    return x0 <= float(lon) <= x1 and y0 <= float(lat) <= y1


class Identites:
    def __init__(self, R, GN, GI, CF, TF, prenoms=(), personnes=None, services_indexes=False):
        """R : regle identites ; GN : c.grammaire_noms ; GI : c.grammaire_interrogee ; CF : c.communes_france ; TF : c.territoires_fr ;
        prenoms : formes de c.anti_lexique_prenoms (prenoms courants de l'INSEE) ; personnes : personnes.Personnes (meme regle que
        la lecture : seconde ligne pour les mentions que la relecture a etendues) ; services_indexes : services locaux lus dans leur
        index compile sur disque, cle par cle (lecture de peu de documents), au lieu d'etre charges en memoire."""
        self.R = R
        self.personnes = personnes
        self.prenoms = set(prenoms)
        self.vides = set(R["connecteurs_ignores"])
        self.outils = set(R["mots_outils"])
        NR = R.get("noms_repandus") or {}
        self.repandu_min = NR.get("communes_min")
        self.repandu_exempt, self.tetes_ordinaires = set(NR.get("categories_exemptees", ())), set(NR.get("tetes_ordinaires", ()))
        self.designation = set(R["tetes_de_designation"])
        self.epci = set(R["tetes_d_epci"])
        self.apres = R["tetes_apres_le_nom"]
        self.nature_tete = {}
        for r in GN.itertuples():
            cl = json.loads(r.classes) if isinstance(r.classes, str) else list(r.classes or [])
            n = collections.Counter()
            for c in cl: n[c.get("referentiel")] += c.get("n", 1)
            tot = sum(n.values()) or 1
            self.nature_tete[r.tete] = "voie" if n.get("ban", 0) / tot > R["part_ban_voie"] else "lieu"
        for r in GI.itertuples():
            s = str(r.statut)
            if "tete_d_organisme" in s: self.nature_tete[r.tete] = "organisme"
            elif "tete_de_lieu" in s and self.nature_tete.get(r.tete) != "voie": self.nature_tete[r.tete] = "lieu"
        for t in R["tetes_de_lieu_complementaires"]: self.nature_tete.setdefault(t, "lieu")
        for t in self.designation: self.nature_tete[t] = "designation"
        for t in self.epci: self.nature_tete[t] = "epci"
        self.org = re.compile(R["organisme_regex"])
        on = R.get("organisme_dans_le_nom") or {}
        self.org_articles = set(on.get("articles", []))
        self.org_premiers = set(on.get("premiers_mots", []))
        self.org_composes = tuple(on.get("premiers_mots_composes", []))
        self.org_derniers = set(on.get("derniers_mots", []))
        qc = R.get("qualifiant_commune") or {}
        self.qualifiant = re.compile(qc["regex"]) if qc.get("regex") else None
        self.qualifiant_max = qc.get("communes_max", 3)
        self.parent = {str(r.code): str(r.parent) for r in CF.itertuples() if r.typecom == "ARM"}
        self.a_arrondissements = set(self.parent.values())
        self.nom_commune = dict(zip(CF.code.astype(str), CF.nom))
        self.communes = collections.defaultdict(list)
        for r in CF[CF.typecom == "COM"].itertuples():
            self.communes[cle(r.nom, self.vides)].append(str(r.code))
        self.territoires = collections.defaultdict(list)
        for r in TF[TF.niveau.isin(["departement", "region"])].itertuples():
            self.territoires[cle(r.forme, self.vides)].append((f"insee:{r.niveau}", str(r.code)))
        self.svc = {i: _decl(i) for i in ("ign.bdtopo.service", "dinum.geoapi.service", "insee.sirene.service", "ban.service")}
        self.appels = collections.Counter(); self.distincts = set(); self._memo = {}; self.erreurs = collections.Counter()
        self.hors_cache = collections.Counter(); self.mode = R.get("mode_services", "interroger")
        self.cache_seul = self.mode == "cache_seul"
        # local_puis_reseau : requetes que les index acquis contiennent servies localement (services_locaux), le reste au reseau
        self.local, self.locaux = None, collections.Counter()
        if self.mode == "local_puis_reseau":
            from . import services_locaux as SL
            version_cle = version_cle_services(R)
            self.local = SL.services(lambda s: cle(s, self.vides), version_cle, self.parent,
                                     [tuple(x.split(":")) for x in R["requetes_locales"]], indexes=services_indexes)
        self.classes_tete = collections.defaultdict(set)
        for r in GN.itertuples():
            cl = json.loads(r.classes) if isinstance(r.classes, str) else list(r.classes or [])
            tot = sum(c.get("n", 1) for c in cl) or 1
            for c in cl:
                if c.get("referentiel") == "bdtopo" and c.get("n", 1) / tot >= R["part_classe_tete"]: self.classes_tete[r.tete].add(c.get("classe"))
        for t, cs in R["classes_par_tete"].items(): self.classes_tete[t] |= set(cs)

    # ---- 1. nom englobant ------------------------------------------------------------------------------------------------
    @staticmethod
    def _sans_elision(w):
        return re.sub(r"^[lLdD][’']", "", w)

    def _ancrable(self, w):
        w = self._sans_elision(w) or w
        wn = norm(w)
        return wn not in self.vides and (w[0].isupper() or wn.split(" ")[0] in self.nature_tete)

    def englobant(self, t, a, b, autres=()):
        """Nom englobant autour de la mention [a, b).
        h0, h1 : bloc lie par traits d'union (Nouvelle-Orleans, Rhone- Mediterranee-Corse, Saint-Martin-de-Crau) ;
        ancres : mots avant le bloc qui peuvent porter le nom (majuscule ou tete connue), du plus proche au plus lointain ; la
        lecture s'arrete a une ponctuation, un mot outil, une autre mention, ou un mot en minuscule qui n'est pas accole a un
        mot ancrable (« digue protegeant Avignon » : pas de nom) ; apres : tete declaree placee apres le nom (Nantes Metropole)."""
        F = self.R["fenetre"]
        h0, h1 = a, b
        m = re.match(r"(?:-\s?[^\W\d_][\w’']*)+", t[b:b + F])
        if m: h1 = b + m.end()
        g = t[max(0, a - F): a]
        m = re.search(rf"(?:[{MAJ}][\w’']*-\s?)+$", g)
        if m: h0 = a - (len(g) - m.start())
        base = max(0, h0 - F)
        g = t[base: h0]
        toks = list(re.finditer(r"[\w’'.]+|[^\w\s]", g))
        ancres, n = [], 0
        for k in range(len(toks) - 1, -1, -1):
            if n >= self.R["mots_max_avant"]: break
            w = toks[k].group(0); pos = base + toks[k].start()
            if not re.match(r"[^\W\d_]", w): break
            if w.endswith(".") and len(w.rstrip(".")) > 3: break          # fin de phrase (« Flamanville. Baie du... »)
            if any(x0 <= pos < x1 for x0, x1 in autres): break
            wn = norm(w)
            if wn in self.outils: break
            n += 1
            # en debut de phrase la majuscule ne dit rien : un mot qui n'est pas une tete connue n'y prolonge pas un nom qu'une
            # tete en minuscule plus proche porte deja (« Etude des berges de l'Huveaune » : berges de l'Huveaune) ; seul ou
            # devant un nom a majuscule, il reste une ancre (« Grand Lyon », « CETE de Lyon »)
            avant = t[:pos].rstrip()
            if any(x[1][:1].islower() for x in ancres) and (not avant or avant[-1] in ".!?:;\n") and norm(self._sans_elision(w) or w).split(" ")[0] not in self.nature_tete: break
            if self._ancrable(w):
                w2 = self._sans_elision(w) or w
                ancres.append((pos, w2, norm(w2).split(" ")[0], any(norm(toks[j].group(0)) in self.vides for j in range(k + 1, len(toks)))))
            elif wn not in self.vides and not (k > 0 and self._ancrable(toks[k - 1].group(0))):
                break
        apres = None
        m = re.match(r"\s+([\w’']+)", t[h1:h1 + 30])
        if m and norm(m.group(1)) in self.apres: apres = (h1 + m.end(), norm(m.group(1)))
        return {"h0": h0, "h1": h1, "trait": (h0, h1) != (a, b), "ancres": ancres, "apres": apres}

    # ---- 2. services ---------------------------------------------------------------------------------------------------
    hors_ligne = False

    def _x(self, svc, rq, **p):
        self.appels[f"{svc}:{rq}"] += 1
        self.distincts.add((svc, rq, tuple(sorted(p.items()))))
        if self.hors_ligne: return []
        k = (svc, rq, tuple(sorted(p.items())))
        if k in self._memo: return self._memo[k]
        if self.local is not None and self.local.sert(svc, rq):
            self.locaux[f"{svc}:{rq}"] += 1
            self._memo[k] = self.local.repondre(svc, rq, **p)
            return self._memo[k]
        r = I.executer(self.svc[svc], rq, essais=self.R["essais"], delai=self.R["delai_s"], cache_seul=self.cache_seul, **p)
        self._memo[k] = (r.get("lignes") or []) if not r.get("erreur") else []
        if r.get("erreur") == "hors_cache": self.hors_cache[f"{svc}:{rq}"] += 1
        elif r.get("erreur"): self.erreurs[f"{svc}:{rq}"] += 1
        return self._memo[k]

    def bdtopo_nom(self, nom, emprise, classes=None):
        """Objets de la BD TOPO qui portent ce nom dans une emprise (filtre cote serveur, 0,1 a 0,6 s ; la recherche nationale
        sans emprise depasse 40 s et n'est jamais utilisee)."""
        if not emprise: return []
        return [l for l in self._x("ign.bdtopo.service", "resoudre_nom_emprise", nom=nom, bbox=emprise)
                if cle(l.get("nom") or "", self.vides) == cle(nom, self.vides) and (not classes or l.get("classe") in classes)]

    def ban_lieu(self, nom):
        """Index poi de la BAN (alimente par la BD TOPO), France entiere : nom exact et une seule commune, sinon rien."""
        ls = [l for l in self._x("ban.service", "resoudre_lieu", nom=nom) if cle(l.get("nom") or "", self.vides) == cle(nom, self.vides)]
        un = lambda v: "|".join(map(str, v)) if isinstance(v, list) else str(v)
        if not ls or len({un(l.get("insee")) for l in ls}) != 1: return None
        l = dict(ls[0])
        for k in ("id", "insee"):
            if isinstance(l.get(k), list): l[k] = l[k][0] if l[k] else None
        return l

    def nom_repandu(self, nom):
        """Le nom est-il porte par au moins communes_min communes de France (toponymie, regle noms_repandus) ?"""
        if not self.repandu_min: return False
        k = cle(nom, self.vides)
        return len({str(l.get("insee")) for l in self._x("ban.service", "resoudre_lieu", nom=nom)
                    if l.get("insee") and cle(l.get("nom") or "", self.vides) == k}) >= self.repandu_min

    def _repandu_ailleurs(self, m, territoire):
        """Objet a convergence faible, sans autre appui qu'une commune citee ailleurs dans le document, et de nom repandu."""
        if (m.referentiel != "ign:bdtopo" or m.convergence != "faible" or str(m.appuis or "") != "geo:commune_mentionnee"
                or m.categorie in self.repandu_exempt or not territoire["principales"]): return False
        cm = (set(m.communes) if isinstance(m.communes, (list, tuple)) else set(str(m.communes).split("|"))) - {""}
        if not cm or cm & (territoire["principales"] | territoire["passage"]): return False
        return self.nom_repandu(m.motif)

    def sirene_exact(self, nom):
        k = cle(nom, self.vides)
        return [l for l in self._x("insee.sirene.service", "resoudre_organisme", nom=nom)
                if k and k in (cle(l.get("nom") or "", self.vides), cle(re.sub(r"\s*\(.*\)$", "", l.get("nom") or ""), self.vides))]

    def sirene(self, nom):
        k = cle(nom, self.vides)
        return [l for l in self._x("insee.sirene.service", "resoudre_organisme", nom=nom)
                if k and k in cle(l.get("nom") or "", self.vides)]

    def epci(self, nom):
        k = set(cle(nom, self.vides).split()) - self.epci
        return [l for l in self._x("dinum.geoapi.service", "resoudre_epci", nom=nom)
                if k and k <= set(cle(l.get("nom") or "", self.vides).split())]

    def voie(self, nom, communes):
        out = []
        for c in communes[: self.R["communes_max_voie"]]:
            out += [dict(l, insee=c) for l in self._x("ban.service", "resoudre_voie", nom=nom, insee=c)
                    if cle(l.get("nom") or "", self.vides) == cle(nom, self.vides) and float(l.get("score") or 0) >= self.R["score_ban_min"]]
        return out

    def emprise_commune(self, c):
        l = self._x("ign.bdtopo.service", "emprise_commune", insee=c)
        return l[0].get("emprise") if l else None

    def emprise_departement(self, d):
        l = self._x("ign.bdtopo.service", "emprise_departement", code=d)
        return l[0].get("emprise") if l else None

    # ---- 3. revision d'une mention -------------------------------------------------------------------------------------
    def _nature(self, w, wn, titre_capitales=False):
        if re.fullmatch(r"[A-Z]{2,%d}" % self.R["sigle_longueur_max"], w.strip(".")) and wn not in self.nature_tete and not titre_capitales:
            return "organisme"
        if self.org.fullmatch(w): return "organisme"
        return self.nature_tete.get(wn)

    def _objet(self, noms, territoire, specifique=None, tete=None, national=True):
        """Objet nomme : dans l'emprise des communes du passage, puis des departements du document, puis (nom propre) la BAN
        France entiere ; le specifique seul se cherche dans les classes de la tete (fleuve Var -> cours d'eau Var)."""
        for nom in noms:
            for portee in ("proches", "larges"):
                ls = self.bdtopo_nom(nom, territoire[portee])
                if ls: return ls[0], f"emprise_{portee}", nom
        cls = set(self.R["classes_par_tete"].get(tete, [])) if tete else None
        if specifique and cls:
            for portee in ("proches", "larges"):
                ls = self.bdtopo_nom(specifique, territoire[portee], cls)
                if ls: return ls[0], f"emprise_{portee}:specifique_dans_la_classe", specifique
        if national:
            for nom in noms[:1]:
                l = self.ban_lieu(nom)
                if l and l.get("id"): return l, "ban_poi_france", nom
        return None, None, None

    def organisme_dans_le_nom(self, forme):
        """Le nom lu designe-t-il lui-meme un organisme (premier mot apres l'article, ou dernier mot declare) ?"""
        w = norm(forme).split()
        while w and w[0] in self.org_articles: w = w[1:]
        if not w: return False
        tete = " ".join(w)
        return w[0] in self.org_premiers or tete.startswith(self.org_composes) or w[-1] in self.org_derniers

    def qualifiant_commune(self, t, fin):
        """« X (commune de Y) » juste apres la mention -> (codes INSEE de Y, Y) ; None si absent ou commune inconnue."""
        if self.qualifiant is None: return None
        q = self.qualifiant.match(t[fin: fin + 90])
        if not q: return None
        nom = q.group(1).strip()
        codes = self.communes.get(cle(nom, self.vides), [])
        return (codes, nom) if codes else None

    def _regles_objet(self, m, t):
        """Regles qui portent sur l'objet lu lui-meme (gazetteer, BAN) : organisme dans le nom, qualifiant de commune."""
        if m.referentiel not in ("ign:bdtopo", "ban"): return None
        base = {"englobant": "", "tete_englobant": "", "lien_englobant": ""}
        forme = " ".join(t[m.debut:m.fin].replace("’", "'").split())
        if self.organisme_dans_le_nom(forme):
            return {**base, "nature_englobant": "organisme", "decision": "acteur", "raison": "organisme_dans_le_nom:" + forme}
        q = self.qualifiant_commune(t, m.fin)
        if not q: return None
        codes, nom_q = q
        cm = (set(m.communes) if isinstance(m.communes, (list, tuple)) else set(str(m.communes).split("|"))) - {""}
        cm |= {self.parent.get(c, c) for c in cm}
        if cm & set(codes):
            return {**base, "nature_englobant": "designation", "decision": "garde", "raison": "qualifiant_commune:" + nom_q}
        for c in codes[: self.qualifiant_max]:
            ls = self.bdtopo_nom(forme, self.emprise_commune(c))
            if ls:
                o = ls[0]
                return {**base, "nature_englobant": "designation", "decision": "remplace", "referentiel": "ign:bdtopo",
                        "code": str(o["id"]), "communes": c, "lon": o.get("lon"), "lat": o.get("lat"),
                        "source_identite": "ign.bdtopo.service", "raison": "qualifiant_commune:" + nom_q}
        return {**base, "nature_englobant": "designation", "decision": "non_etablie",
                "raison": "qualifiant_commune_autre:" + nom_q}

    def reviser(self, m, t, territoire, autres=()):
        """Revision d'une mention (_reviser), puis regle noms_repandus sur l'identite que la revision garde."""
        r = self._reviser(m, t, territoire, autres)
        # etendue du nom qui a donne l'identite : « Métropole Aix-Marseille-Provence », pas « Marseille »
        noms, tete = r.pop("_noms", {}), r.pop("_tete", None)
        if r.get("decision") == "remplace":
            s = tete if r.get("nature_englobant") == "epci" else noms.get(str(r.get("raison") or "").split(":", 1)[-1])
            if s and s[0] <= m.debut and m.fin <= s[1] and s != (m.debut, m.fin): r["etendue"] = s
        if (r.get("decision") in (None, "garde") and r.get("nature_englobant") not in ("designation", "liaison")
                and r.get("raison") != "hors_territoire:confirme_par_service" and self._repandu_ailleurs(m, territoire)):
            return {"englobant": "", "nature_englobant": "nom_repandu", **r, "decision": "non_etablie",
                    "raison": "nom_repandu_hors_passage"}
        return r

    def _reviser(self, m, t, territoire, autres=()):
        """m : geofact ; t : texte du passage ; territoire : emprises et communes du document ; autres : autres mentions du passage.
        -> dict de revision (decision garde | remplace | acteur | non_etablie), vide si la mention n'est pas dans un nom plus long."""
        r0 = self._regles_objet(m, t)
        if r0 is not None: return r0
        e = self.englobant(t, m.debut, m.fin, autres)
        insee = m.referentiel.startswith("insee:")
        net = lambda a, b: " ".join(t[a:b].replace("’", "'").split())
        bloc = net(e["h0"], e["h1"])
        d0 = e["ancres"][-1][0] if e["ancres"] else e["h0"]
        f0 = e["apres"][0] if e["apres"] else e["h1"]
        out = {"englobant": net(d0, f0) if (d0, f0) != (m.debut, m.fin) else "", "tete_englobant": "", "lien_englobant": ""}
        # nature : la premiere ancre qui a une nature, du plus proche au plus lointain (un sigle est un organisme)
        nat, tete, lien = None, None, None
        if e["apres"] and m.referentiel == "insee:commune":
            nat, tete, lien = ("epci" if e["apres"][1] in self.epci or e["apres"][1] == "agglomeration" else "organisme"), e["apres"][1], "apres"
        elif e["apres"]:
            e["apres"] = None; f0 = e["h1"]
            out["englobant"] = net(d0, f0) if (d0, f0) != (m.debut, m.fin) else ""
        indice = self.personnes.raison(t, m.debut, m.fin) if self.personnes is not None and m.referentiel != "insee:pays" else ""
        if indice:
            return {**out, "nature_englobant": "personne", "decision": "acteur", "raison": indice}
        voisinage = re.findall(r"[^\W\d_]{3,}", t[max(0, m.debut - 40): m.fin + 40])
        titre_capitales = len(voisinage) >= 3 and sum(x.isupper() for x in voisinage) / len(voisinage) >= self.R["part_capitales_titre"]
        for pos, w, wn, conn in e["ancres"]:
            x = self._nature(w, wn, titre_capitales)
            if x and nat is None:
                nat, tete, lien = x, wn, ("connecteur" if conn else "adjacent")
                break
        for forme, (nat_f, tete_f) in self.R["tetes_composees"].items():
            if nat == "voie" and norm(out["englobant"]).startswith(forme):
                nat, tete = nat_f, tete_f
        d_tete = next((p for p, _, wn, _ in e["ancres"] if wn == tete), e["h0"]) if lien != "apres" else e["h0"]
        out.update(_noms={**{net(p, f0): (p, f0) for p, *_ in e["ancres"]}, bloc: (e["h0"], e["h1"])}, _tete=(d_tete, f0))
        out.update(tete_englobant=tete or "", lien_englobant=lien or ("trait_d_union" if e["trait"] else ""))
        noms = [net(p, f0) for p, *_ in reversed(e["ancres"])]        # du nom le plus long au plus court
        # nom englobant qui designe un organisme (Mairie de Paris, Tribunal administratif de Nice) : regle organisme_dans_le_nom
        if out["englobant"] and self.organisme_dans_le_nom(out["englobant"]):
            return {**out, "nature_englobant": "organisme", "decision": "acteur", "raison": "organisme_dans_le_nom:" + out["englobant"]}
        if nat == "organisme":
            return {**out, "nature_englobant": "organisme", "decision": "acteur"}
        if nat == "epci":
            k = set(cle(bloc, self.vides).split()) - self.epci - set(self.R["mots_generiques_epci"])
            for l in self._x("dinum.geoapi.service", "resoudre_epci", nom=bloc):
                if k and k <= set(cle(l.get("nom") or "", self.vides).split()):
                    return {**out, "nature_englobant": "epci", "decision": "remplace", "referentiel": "siren:epci", "code": str(l["id"]),
                            "communes": "", "source_identite": "dinum.geoapi.service", "raison": "epci:" + str(l.get("nom"))}
            return {**out, "nature_englobant": "epci", "decision": "non_etablie", "raison": "epci_non_resolu"}
        # bloc a traits d'union : nom d'une commune ou d'un territoire, liaison de lieux, ou nom compose a resoudre
        if e["trait"]:
            kb = cle(bloc, self.vides)
            if kb in self.communes:
                cs = self.communes[kb]
                if m.code in cs: return {**out, "nature_englobant": "commune", "decision": "garde"}
                if len(cs) == 1:
                    return {**out, "nature_englobant": "commune", "decision": "remplace", "referentiel": "insee:commune", "code": cs[0],
                            "communes": cs[0], "source_identite": "c.communes_france", "raison": "nom_complet:" + bloc}
            if kb in self.territoires:
                ref, code = self.territoires[kb][0]
                return {**out, "nature_englobant": "territoire", "decision": "garde" if code == m.code else "remplace",
                        "referentiel": ref, "code": code, "communes": "", "source_identite": "c.territoires_fr"}
            segs = [cle(x, self.vides) for x in re.split(r"\s?-\s?", bloc) if x.strip()]
            if len(segs) >= 2 and all(set(self.communes.get(x, [])) & territoire["communes_set"] or x in self.territoires for x in segs):
                return {**out, "nature_englobant": "liaison", "decision": "garde", "raison": "liaison_de_lieux:" + bloc}
            if all(x in self.R["points_cardinaux"] for x in segs):
                return {**out, "nature_englobant": "orientation", "decision": "non_etablie", "raison": "orientation:" + bloc}
            o, comment, nom = self._objet([n for n in noms if n] + [bloc], territoire)
            if o:
                return {**out, "nature_englobant": "nom_propre", "decision": "remplace", "referentiel": "ign:bdtopo", "code": str(o["id"]),
                        "communes": "", "lon": o.get("lon"), "lat": o.get("lat"), "source_identite": "ign.bdtopo.service",
                        "raison": f"{comment}:{nom}"}
            if self.sirene(bloc):
                return {**out, "nature_englobant": "organisme", "decision": "acteur", "source_identite": "insee.sirene.service"}
            if e["h0"] == m.debut and m.referentiel == "insee:commune":
                return {**out, "nature_englobant": "nom_compose", "decision": "garde", "raison": "suite_a_droite:" + bloc}
            if insee or nat not in (None, "lieu", "designation"):
                return {**out, "nature_englobant": "nom_compose", "decision": "non_etablie", "raison": "nom_compose_introuvable:" + bloc}
            return {**out, "nature_englobant": "nom_compose", "decision": "garde", "raison": "nom_compose_introuvable:localite_approchee"}
        if not e["ancres"]:
            return self._hors_territoire(m, t, territoire, out)
        if nat == "designation":
            return {**out, "nature_englobant": "designation", "decision": "garde"}
        if nat == "voie":
            nom = noms[-1]
            for c in territoire["communes"][: self.R["communes_max_voie"]]:
                # la BAN interrogee ne connait pas le code d'une commune a arrondissements : nom + commune ; l'index local connait ses arrondissements
                par_nom = c in self.a_arrondissements and not (self.local is not None and self.local.sert("ban.service", "resoudre_voie"))
                lignes = (self._x("ban.service", "resoudre_voie", nom=f"{nom} {self.nom_commune.get(c, '')}")
                          if par_nom else self._x("ban.service", "resoudre_voie", nom=nom, insee=c))
                for l in lignes:
                    if c in self.a_arrondissements and self.parent.get(str(l.get("insee")), str(l.get("insee"))) != c: continue
                    if cle(l.get("nom") or "", self.vides) == cle(nom, self.vides) and float(l.get("score") or 0) >= self.R["score_ban_min"]:
                        return {**out, "nature_englobant": "voie", "decision": "remplace", "referentiel": "ban", "code": f"voie:{l['id']}",
                                "communes": c, "source_identite": "ban.service", "raison": "voie:" + nom}
            return {**out, "nature_englobant": "voie", "decision": "non_etablie", "raison": "voie_introuvable:" + nom}
        # nom propre inconnu : un organisme du meme nom exact passe avant un objet homonyme (Meteo France : l'organisme)
        if nat is None and noms and self.sirene_exact(noms[0]):
            return {**out, "nature_englobant": "organisme", "decision": "acteur", "source_identite": "insee.sirene.service"}
        # tete de lieu ou nom propre inconnu : l'objet nomme se cherche dans la BD TOPO (nom le plus long d'abord)
        # tete ordinaire (quartier, ZAC) et nom repandu : un homonyme unique en France est un hasard, pas l'objet vise
        national = not (tete in self.tetes_ordinaires and m.referentiel in ("ign:bdtopo", "ban") and self.nom_repandu(m.motif))
        o, comment, nom = self._objet(noms, territoire, bloc, tete, national=national)
        if o:
            return {**out, "nature_englobant": "lieu_nomme" if nat else "nom_propre", "decision": "remplace", "referentiel": "ign:bdtopo",
                    "code": str(o["id"]), "communes": "", "lon": o.get("lon"), "lat": o.get("lat"),
                    "source_identite": "ign.bdtopo.service", "raison": f"{comment}:{nom}"}
        if nat is None:
            if any(self.sirene(n) for n in noms[:1]):
                return {**out, "nature_englobant": "organisme", "decision": "acteur", "source_identite": "insee.sirene.service"}
            return self._hors_territoire(m, t, territoire, {**out, "englobant": "", "nature_englobant": "nom_inconnu"})
        if m.referentiel in ("insee:commune", "ign:bdtopo", "ban"):
            return {**out, "nature_englobant": "lieu_nomme", "decision": "garde", "raison": "objet_non_resolu:localite_approchee"}
        return {**out, "nature_englobant": "lieu_nomme", "decision": "non_etablie", "raison": "objet_non_resolu:" + noms[-1]}

    def _hors_territoire(self, m, t, territoire, out):
        """Objet du gazetteer local : sa commune doit etre du territoire du document, sinon on le cherche par son nom dans
        l'emprise du passage puis des departements du document."""
        if m.referentiel != "ign:bdtopo": return out if out.get("nature_englobant") else {}
        cm = (set(m.communes) if isinstance(m.communes, (list, tuple)) else set(str(m.communes).split("|"))) - {""}
        if not cm or (cm & territoire["communes_set"]) or not territoire["communes_set"]:
            return out if out.get("nature_englobant") else {}
        nom = " ".join(t[m.debut:m.fin].replace("’", "'").split())
        o, comment, _ = self._objet([nom], territoire, national=False)
        if o and comment != "emprise_proches" and str(o["id"]) not in str(m.code):
            return {**out, "decision": "garde", "raison": "hors_territoire:homonyme_hors_passage_non_retenu"}
        if o and str(o["id"]) not in str(m.code):
            return {**out, "decision": "remplace", "referentiel": "ign:bdtopo", "code": str(o["id"]), "communes": "",
                    "lon": o.get("lon"), "lat": o.get("lat"), "source_identite": "ign.bdtopo.service", "raison": "hors_territoire:" + comment}
        if o:
            return {**out, "decision": "garde", "raison": "hors_territoire:confirme_par_service"}
        return {**out, "decision": "garde", "raison": "hors_territoire:non_confirme"}

    @staticmethod
    def _union(emprises):
        es = [[float(v) for v in e.split(",")] for e in emprises if e]
        if not es: return None
        return ",".join(f"{v:.6f}" for v in (min(e[0] for e in es), min(e[1] for e in es), max(e[2] for e in es), max(e[3] for e in es)))

    def territoire(self, communes_passage, communes_doc, deps_doc, principales=()):
        """Emprises de recherche : communes du passage (proches), departements du document (larges), en une boite chacune."""
        proches = self._union([self.emprise_commune(c) for c in sorted(communes_passage)[: self.R["communes_max_emprise"]]])
        larges = self._union([self.emprise_departement(d) for d in sorted(deps_doc)[: self.R["departements_max"]]])
        return {"proches": proches, "larges": larges if larges != proches else None,
                "communes": sorted(communes_passage) or (sorted(principales) + sorted(set(communes_doc) - set(principales))),
                "communes_set": set(communes_doc), "passage": set(communes_passage), "principales": set(principales)}

def territoires_documents(G, terr, P, CF):
    """Communes du document (mentions de communes non exclues + territoire principal) et communes de chaque passage."""
    dep = dict(zip(CF.code.astype(str), CF.dep.astype(str)))
    doc, pas = collections.defaultdict(set), collections.defaultdict(set)
    for r in G[(G.referentiel == "insee:commune") & (G.statut != "exclu")].itertuples():
        for c in (r.communes if isinstance(r.communes, (list, tuple)) else str(r.communes).split("|")):
            if c: doc[r.livrable_id].add(c); pas[r.passage].add(c)
    for l, cs in terr.items(): doc[l] |= cs
    deps = {l: {dep.get(c) for c in cs if dep.get(c)} for l, cs in doc.items()}
    return doc, pas, deps


def reviser_tout(X, G, textes, terr, P, CF, fils=12):
    """Applique la revision a chaque geofact, passages en parallele (le debit de chaque service reste celui declare) ;
    -> liste de dicts alignee sur G."""
    from concurrent.futures import ThreadPoolExecutor
    doc, pas, deps = territoires_documents(G, terr, P, CF)
    spans = collections.defaultdict(list)
    for r in G.itertuples(): spans[r.passage].append((r.debut, r.fin))
    lignes = list(G.itertuples())
    par_passage = collections.defaultdict(list)
    for i, m in enumerate(lignes): par_passage[(m.livrable_id, m.passage)].append(i)
    out = [None] * len(lignes)

    def un_passage(k):
        lid, pid = k
        terr_p = X.territoire(pas.get(pid, set()), doc.get(lid, set()), deps.get(lid, set()), terr.get(lid, set()))
        for i in par_passage[k]:
            m = lignes[i]
            autres = [s for s in spans[m.passage] if s != (m.debut, m.fin)]
            out[i] = X.reviser(m, textes.get(m.passage, ""), terr_p, autres)

    # grain du passage : les gros documents ne gardent pas un fil seul en fin de calcul
    with ThreadPoolExecutor(fils) as ex:
        list(ex.map(un_passage, sorted(par_passage)))
    return out

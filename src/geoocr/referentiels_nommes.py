"""Referentiels nommes : objets nommes et codes (zonages, masses d'eau, monuments...) entierement decrits par une regle.

Une regle de referentiel nomme (declarations/regles.json, bloc marque nature_regle = referentiel_nomme, ecrit par
declarations_referentiels.py) dit tout :
- source : protocole et adresse du service, champ du code, champ du nom, champs gardes (territoire, gestionnaire...),
  geometrie, filtre (CQL ou FES), casse des noms, marque d'une variante secondaire, catalogue (complet ou par code) ;
- couches : nom de la couche dans le service, libelle, sous-type ;
- lecture : codes (motif, valeur, contexte exige, couches selon un groupe du motif), tetes suivies d'un nom, connecteur,
  nom, nom entre guillemets, suite d'enumeration, mots vides ;
- decision : homonymes ; diffusion : type de lieu corpus, nature, identite, couleur, libelles, zoom.
Un nouveau referentiel de cette forme est une declaration, une mesure et un test : aucun code.

Acquisition (protocole wfs) :
- catalogue complet : codes, noms et champs gardes d'une couche, lus une fois sans geometrie (cache/<cache>/catalogue) ;
- catalogue par code : le service n'est interroge que pour les codes lus (cache/<cache>/codes), objet et geometrie ensemble ;
- geometrie d'un objet au premier besoin (homonymes a departager, trace a exporter), simplifiee (cache/<cache>/geom).
Filtre CQL (GeoServer de la Geoplateforme) ou FES 2.0 (MapServer du Sandre, qui ignore CQL_FILTER).

Lecture :
- motifs de texte : un code -> identite exacte, et le nom de l'objet qui suit le code fait partie de la mention ; une tete
  suivie d'un nom -> la tete fixe les couches, le nom doit etre celui d'un objet de ces couches (le plus long prefixe qui
  correspond) ; un nom entre guillemets est pris tel quel ; une enumeration prolonge la tete ;
- motif de document : une liste de types (« reserve naturelle, site classe, Parc national ») est thematique : le mot qui
  suit une tete et qui est lui-meme une tete n'est pas un nom ;
- territoire : un nom porte par plusieurs objets est celui qui touche le departement du passage, puis du document.
Un fait n'est produit que si le code ou le nom lu designe un objet du referentiel : la tete seule ne suffit pas.
"""
import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

from . import routes as RT

from .chemins import REG, PAQUET
UA = {"User-Agent": "geoocr/0.1"}


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def jolie_casse(nom):
    """« ILE RIOU, ILOTS CONGLUÉ » -> « Ile riou, ilots conglué » ; « Vosges Du Nord » -> « Vosges du Nord »."""
    nom = " ".join(str(nom or "").split())
    if nom.isupper(): return nom[:1] + nom[1:].lower()
    # casse de titre (« Vosges Du Nord », « Caps Et Marais D'Opale ») : mots de liaison en minuscules
    return re.sub(r"(?<=\S)\s(Du|De|Des|La|Le|Les|Et|En|Sur|Sous|Aux?|À|Lès|Lez)(?=\s)|(?<=\s)(D|L)(?=['’])",
                  lambda m: " " + m.group(1).lower() if m.group(1) else m.group(2).lower(), nom)


def familles(regles):
    """{nom de regle: regle} des referentiels nommes declares."""
    return {k: v for k, v in regles.items() if isinstance(v, dict) and v.get("nature_regle") == "referentiel_nomme"}


def par_referentiel(regles):
    """{referentiel des faits (« zonage:inpn »): regle}."""
    return {v["referentiel"]: v for v in familles(regles).values()}


def regles_declarees():
    return json.loads((PAQUET / "declarations" / "regles.json").read_text())


# ------------------------------------------------------------------ service
def _filtre_egal(S, champ, valeur):
    """Parametres d'un filtre « champ = valeur » dans le dialecte du service."""
    if S.get("filtre") == "fes":
        return {"FILTER": '<Filter xmlns="http://www.opengis.net/fes/2.0"><PropertyIsEqualTo>'
                          f"<ValueReference>{escape(champ)}</ValueReference><Literal>{escape(str(valeur))}</Literal>"
                          "</PropertyIsEqualTo></Filter>"}
    return {"CQL_FILTER": f"{champ}='{str(valeur).replace(chr(39), chr(39) * 2)}'"}


def _wfs(S, typename, params, essais=3):
    """Toutes les features d'une couche pour ces parametres (pagination STARTINDEX ; tri sur le code si le service le permet)."""
    out, depart, page = [], 0, S.get("page", 5000)
    while True:
        p = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "OUTPUTFORMAT": S.get("format", "application/json"),
             "SRSNAME": "EPSG:4326", "TYPENAMES": typename, "COUNT": page, "STARTINDEX": depart, **params}
        if S.get("tri", True): p.setdefault("SORTBY", S["champ_code"])
        for k in range(essais):
            try:
                with urllib.request.urlopen(urllib.request.Request(S["url"] + "?" + urllib.parse.urlencode(p), headers=UA),
                                            timeout=S.get("delai_s", 90)) as r:
                    d = json.loads(r.read().decode("utf-8"))
                break
            except Exception:
                if k == essais - 1: raise
                time.sleep(2 * (k + 1))
        fs = d.get("features") or []
        out += fs
        if len(fs) < page: return out
        depart += page


# ------------------------------------------------------------------ referentiel
class Referentiel:
    """Catalogue des objets par couche (codes, noms, champs gardes) et geometries lues au premier besoin."""

    def __init__(self, R, cache=None):
        """cache : dossier du catalogue et des geometries, par defaut celui que la regle declare dans le registre."""
        self.R, self.S = R, R["source"]
        self.couches = R["couches"]
        self.vides = set(R["lecture"]["mots_vides"])
        self.cache = Path(cache) if cache else REG / "cache" / R["acquisition"]["cache"]
        self.secondaire = re.compile(self.S["variante_secondaire"]) if self.S.get("variante_secondaire") else None
        self.cat, self.par_code, self.par_cle, self.geoms, self.contours, self.codes_lus = {}, {}, {}, {}, {}, {}
        self.journal = {"couches_lues": 0, "couches_en_erreur": 0, "codes_demandes": 0, "codes_en_erreur": 0,
                        "geometries_lues": 0, "geometries_en_erreur": 0}
        (self.cache / "geom").mkdir(parents=True, exist_ok=True)

    def champs(self, c):
        """{notre champ: champ du service} gardes pour une couche (la couche peut en retirer : champ absent du service)."""
        ch = dict(self.S.get("champs", {}))
        ch.update(self.couches[c].get("champs", {}))
        return {k: v for k, v in ch.items() if v}

    def cles(self, nom):
        """Cles de recherche d'un nom : mots significatifs (sans mots vides), avec et sans le contenu des parentheses ;
        un suffixe entre crochets (« [Aire D'Adhésion] ») est retire."""
        base = re.sub(r"\[[^\]]*\]", " ", nom)
        sans_par = re.sub(r"\([^)]*\)", " ", base)
        out = set()
        for v in (base, sans_par):
            mots = [m for m in norm(v).split() if m not in self.vides]
            if mots: out.add(" ".join(sorted(mots)))
        return out

    def _objet(self, c, props):
        ch = self.champs(c)
        z = {"id": str(props.get(self.S["champ_code"]) or ""), "nom": " ".join(str(props.get(self.S["champ_nom"]) or "").split())}
        for k, v in ch.items(): z[k] = props.get(v) or ""
        return z

    def _indexer(self, c, z):
        """Complete un objet lu (couche, casse, variante) et l'ajoute aux index par code et par cle de nom."""
        z["couche"] = c
        for k, v in self.champs(c).items():
            if k not in z: z[k] = z.get(v) or ""      # cache ecrit sous le nom du champ du service
        z["capitales"] = z["nom"].isupper()
        if self.S.get("casse") == "titre": z["nom"] = jolie_casse(z["nom"])
        elif self.S.get("casse") == "initiale": z["nom"] = z["nom"][:1].upper() + z["nom"][1:]
        z["secondaire"] = bool(self.secondaire and self.secondaire.search(z["nom"]))
        self.par_code.setdefault(z["id"], []).append(z)
        for k in self.cles(z["nom"]): self.par_cle.setdefault((c, k), []).append(z)
        return z

    def couche(self, c):
        """[objet] d'une couche (catalogue complet) ; lue une fois (attributs seuls) puis en cache."""
        if c in self.cat: return self.cat[c]
        p = self.cache / "catalogue" / f"{c}.json"
        if p.exists():
            d = json.loads(p.read_text())
            L = d.get("objets", d.get("zonages", [])) if isinstance(d, dict) else d
        else:
            d = self.couches[c]
            props = ",".join([self.S["champ_code"], self.S["champ_nom"]] + list(self.champs(c).values()))
            filtre = ({"CQL_FILTER": f'{self.S["champ_code"]} IS NOT NULL'} if self.S.get("filtre", "cql") == "cql" else {})
            try:
                fs = _wfs(self.S, d["typename"], {**filtre, "PROPERTYNAME": props})
            except Exception:
                self.journal["couches_en_erreur"] += 1
                self.cat[c] = []
                return []
            L = [self._objet(c, f["properties"]) for f in fs if f["properties"].get(self.S["champ_code"])]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"couche": c, "lu_le": time.strftime("%Y-%m-%d"), "licence": self.S["licence"], "objets": L},
                                    ensure_ascii=False))
        L = [self._indexer(c, z) for z in L]
        self.journal["couches_lues"] += 1
        self.cat[c] = L
        return L

    def charger(self):
        if self.S.get("catalogue", "complet") == "complet":
            for c in self.couches: self.couche(c)
        return self

    def objets_du_code(self, code, couches=None):
        """Objets qui portent ce code, dans ces couches (toutes si None) ; catalogue par code : le service est interroge
        une fois par (couche, code), reponse vide comprise, et la geometrie lue avec l'objet est gardee."""
        couches = couches or list(self.couches)
        if self.S.get("catalogue", "complet") == "complet":
            return [z for z in self.par_code.get(code, []) if z["couche"] in couches]
        out = []
        for c in couches:
            cle = (c, code)
            if cle not in self.codes_lus:
                p = self.cache / "codes" / c / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', code)}.json"
                if p.exists():
                    z = json.loads(p.read_text())
                else:
                    self.journal["codes_demandes"] += 1
                    try:
                        fs = _wfs(self.S, self.couches[c]["typename"], _filtre_egal(self.S, self.S["champ_code"], code))
                    except Exception:
                        self.journal["codes_en_erreur"] += 1
                        self.codes_lus[cle] = None
                        continue
                    fs = [f for f in fs if str(f["properties"].get(self.S["champ_code"])) == code]
                    z = self._objet(c, fs[0]["properties"]) if fs else None
                    if z: self._ecrire_geometrie(c, code, [f.get("geometry") for f in fs])
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(json.dumps(z, ensure_ascii=False))
                self.codes_lus[cle] = self._indexer(c, z) if z else None
            if self.codes_lus[cle]: out.append(self.codes_lus[cle])
        return out

    def _ecrire_geometrie(self, c, i, geometries):
        from shapely.geometry import shape, mapping
        import shapely
        gs = [shape(g) for g in geometries if g]
        gj = None
        if gs:
            g = shapely.make_valid(shapely.union_all(gs)) if len(gs) > 1 else shapely.make_valid(gs[0])
            g = g.simplify(self.R["acquisition"]["simplification_deg"], preserve_topology=True)
            gj = mapping(g)
        p = self.cache / "geom" / c / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', str(i))}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(gj))
        self.journal["geometries_lues"] += 1
        return gj

    def geometrie(self, z):
        """Geometrie (shapely, EPSG:4326, simplifiee) d'un objet ; lue une fois puis en cache."""
        cle = f'{z["couche"]}|{z["id"]}'
        if cle in self.geoms: return self.geoms[cle]
        from shapely.geometry import shape
        p = self.cache / "geom" / z["couche"] / f'{re.sub(r"[^A-Za-z0-9_.-]", "_", str(z["id"]))}.json'
        if p.exists():
            gj = json.loads(p.read_text())
        else:
            S, d = self.S, self.couches[z["couche"]]
            params = _filtre_egal(S, S["champ_code"], z["id"])
            if S.get("geometrie"): params["PROPERTYNAME"] = S["champ_code"] + "," + S["geometrie"]
            try:
                fs = _wfs(S, d["typename"], params)
            except Exception:
                self.journal["geometries_en_erreur"] += 1
                self.geoms[cle] = None
                return None
            gj = self._ecrire_geometrie(z["couche"], z["id"], [f.get("geometry") for f in fs
                                                               if str(f["properties"].get(S["champ_code"], z["id"])) == str(z["id"])])
        g = shape(gj) if gj else None
        self.geoms[cle] = g
        return g

    def contour_departement(self, dep):
        """Contour d'un departement en EPSG:4326 (meme cache que les routes : cache/routes/departements)."""
        if dep in self.contours: return self.contours[dep]
        p = RT.CACHE / "departements" / f"{dep}.json"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            fs = RT._wfs("departement", f"code_insee='{dep}'", "code_insee,geometrie", espace="ADMINEXPRESS-COG-CARTO.LATEST:", tri="code_insee")
            p.write_text(json.dumps(fs[0]["geometry"] if fs else None))
        from shapely.geometry import shape
        g = json.loads(p.read_text())
        self.contours[dep] = shape(g) if g else None
        return self.contours[dep]

    def touche(self, z, deps):
        """L'objet touche-t-il l'un de ces departements ? (champ departement declare, sinon geometrie reelle)"""
        if z.get("departement"):
            return bool({d.strip() for d in re.split(r"[,;|]", str(z["departement"]))} & set(deps))
        g = self.geometrie(z)
        if g is None: return False
        for d in deps:
            c = self.contour_departement(d)
            if c is not None and g.intersects(c): return True
        return False


# ------------------------------------------------------------------ lecture
class Lecteur:
    def __init__(self, R):
        L = R["lecture"]
        self.R = R
        self.tetes = [(re.compile(t["motif"]), t["couches"], t.get("variante")) for t in L.get("tetes", [])]
        self.toute_tete = re.compile("|".join(f"(?:{t['motif']})" for t in L["tetes"])) if L.get("tetes") else None
        self.connecteur = re.compile(L["connecteur"])
        self.nom = re.compile(L["nom"])
        self.guillemets = re.compile(L["nom_entre_guillemets"])
        self.suite_enum = re.compile(L["suite_enumeration"])
        self.codes_motifs = [(re.compile(c["motif"]), c.get("valeur", r"\g<0>"), re.compile(c["contexte"]) if c.get("contexte") else None,
                              c.get("couches"), c.get("couches_selon"), bool(c.get("majuscules"))) for c in L.get("codes", [])]
        self.mots_max = L["mots_max_nom"]

    def tetes_du(self, t):
        """[(debut, fin, couches, variante)] des tetes du texte, sans chevauchement (dans l'ordre declare)."""
        vus, out = [], []
        for motif, couches, variante in self.tetes:
            for m in motif.finditer(t):
                if any(a < m.end() and m.start() < b for a, b in vus): continue
                vus.append((m.start(), m.end())); out.append((m.start(), m.end(), couches, variante))
        return sorted(out)

    def noms_apres(self, t, fin):
        """Candidats de nom apres une tete : [(debut, fin, texte, entre_guillemets)] ; le nom entre guillemets est pris
        tel quel, sinon une suite de mots dont on essaiera les prefixes du plus long au plus court."""
        out = []
        while True:
            m = self.connecteur.match(t, fin)
            p = m.end() if m else fin
            g = self.guillemets.match(t, p)
            if g:
                out.append((g.start(1), g.end(1), g.group(1), True)); fin = g.end()
            else:
                n = self.nom.match(t, p)
                if not n or (self.toute_tete and self.toute_tete.match(t, p)): return out
                out.append((n.start(), n.end(), n.group(0), False)); fin = n.end()
            e = self.suite_enum.match(t, fin)
            if not e: return out
            fin = e.end() - len(e.group("reste") or "")

    def codes(self, t):
        """[(debut, fin, code, couches)] des codes du texte (couches None : toutes) ; un motif a contexte n'est lu que si
        le passage contient ce contexte (9 chiffres dans un passage qui parle de ZNIEFF)."""
        out = {}
        for motif, valeur, contexte, couches, selon, majuscules in self.codes_motifs:
            if contexte and not contexte.search(t): continue
            for m in motif.finditer(t):
                cs = couches
                if selon: cs = selon["valeurs"].get(m.group(selon["groupe"]))
                if selon and not cs: continue
                v = m.expand(valeur)
                out.setdefault((m.start(), m.end(), v.upper() if majuscules else v), cs)
        return [(a, b, code, cs) for (a, b, code), cs in sorted(out.items(), key=lambda kv: kv[0])]


def _prefixes(REF, texte, couches, mots_max):
    """Prefixe (en mots) du nom lu, du plus long au plus court : (longueur en caracteres, objets) du premier qui
    correspond a un objet des couches ; un prefixe qui finit sur un mot vide n'est pas essaye."""
    mots = list(re.finditer(r"[^\s,;:()]+", texte))[:mots_max]
    for k in range(len(mots), 0, -1):
        if norm(mots[k - 1].group(0)) in REF.vides: continue
        bout = texte[:mots[k - 1].end()]
        for cle in REF.cles(bout):
            zs = [z for c in couches for z in REF.par_cle.get((c, cle), [])]
            if zs: return mots[k - 1].end(), zs
    return None, []


def choisir(REF, zs, deps_passage, deps_doc, variante=None):
    """Objets retenus parmi les homonymes : variante demandee (aire d'adhesion), puis principale ; puis ceux qui touchent
    le departement du passage, puis du document. -> (objets, ambigu, niveau)"""
    if variante: zs = [z for z in zs if z["secondaire"]] or zs
    else: zs = [z for z in zs if not z["secondaire"]] or zs
    if len(zs) == 1: return zs, False, "unique"
    parties = lambda L: len({z["couche"] for z in L}) == 1 and len({min(REF.cles(re.sub(r"\([^)]*\)", " ", z["nom"]))) for z in L}) == 1
    for deps, niveau in ((deps_passage, "passage"), (deps_doc, "document")):
        if not deps: continue
        t = [z for z in zs if REF.touche(z, deps)]
        if t: zs = t
        if len(zs) == 1: return zs, False, niveau
    # un objet declare en parties (« Baie de l'Aiguillon (Vendée) », « (Charente-Maritime) ») : le nom les designe toutes
    if parties(zs): return zs, False, "parties"
    # homonymes de couches differentes (ZSC et ZPS, ZNIEFF 1 et 2) qui restent : le nom les designe ensemble
    if len({z["couche"] for z in zs}) == len(zs) and len(zs) <= REF.R["decision"]["homonymes_couches_differentes_max"]:
        return zs, False, "couches"
    return zs[:1], True, "ambigu"


def libelle(REF, z, nom_lu=None):
    """« Parc naturel régional · Pilat » ; un nom que le referentiel ecrit en capitales sans accents prend la graphie du
    texte quand elle designe le meme nom."""
    nom = z["nom"]
    if z.get("capitales") and nom_lu:
        nom_lu = " ".join(nom_lu.replace("-\n", "").split()).strip(" «»\"“”:-–")
        if nom_lu and not nom_lu.isupper() and REF.cles(nom_lu) & REF.cles(z["nom"]): nom = nom_lu[:1].upper() + nom_lu[1:]
    return f'{REF.couches[z["couche"]]["libelle"]} · {nom}'


COLONNES = ["livrable_id", "passage", "debut", "fin", "forme", "objet", "referentiel", "code", "libelle", "gestionnaire",
            "sous_type", "niveau", "raison", "ambigu", "lon", "lat"]


def lire_document(lid, textes, deps_doc, deps_passages, REF, lec):
    """Faits d'un document. textes : {passage: texte} ; deps_doc : departements du document ;
    deps_passages : {passage: departements lus dans le passage}."""
    faits, R = [], REF.R

    def fait(p, a, b, forme, z, raison, niveau, ambigu, nom_lu=None):
        faits.append({"livrable_id": lid, "passage": p, "debut": a, "fin": b, "forme": forme, "objet": z["couche"],
                      "referentiel": R["referentiel"], "code": f'{z["couche"]}|{z["id"]}', "libelle": libelle(REF, z, nom_lu),
                      "gestionnaire": z.get("gestionnaire", ""), "sous_type": REF.couches[z["couche"]].get("sous_type", ""),
                      "niveau": niveau, "raison": f'{R["famille"]}:{raison}', "ambigu": ambigu})

    for p, t in textes.items():
        dp = set(deps_passages.get(p, set()))
        pris = []
        # codes : identite exacte ; le nom de l'objet qui suit le code fait partie de la mention
        for a, b, code, couches in lec.codes(t):
            zs = REF.objets_du_code(code, couches)
            if not zs: continue
            z = zs[0]
            fin = b
            suite = t[b:b + 200]
            m = re.match(r"[\s\-–:»«\"“”)(]*", suite)
            if m:
                lg, zz = _prefixes(REF, suite[m.end():], [z["couche"]], lec.mots_max)
                if lg and any(x["id"] == z["id"] for x in zz): fin = b + m.end() + lg
            fait(p, a, fin, t[a:fin], z, "code", "code", False, t[b:fin] if fin > b else None)
            pris.append((a, fin))
        # tetes suivies d'un nom : la premiere mention va de la tete au nom, les suivantes d'une enumeration couvrent leur nom
        for a, b, couches, variante in lec.tetes_du(t):
            for i, (na, nb, nom, guill) in enumerate(lec.noms_apres(t, b)):
                if any(x < nb and na < y for x, y in pris): continue
                if guill:
                    zs = [z for c in couches for k in REF.cles(nom) for z in REF.par_cle.get((c, k), [])]
                    morceaux = [(na, na + len(nom), zs)] if zs else []
                else:
                    morceaux, pos = [], 0
                    while pos < len(nom):
                        lg, zs = _prefixes(REF, nom[pos:], couches, lec.mots_max)
                        if not zs: break
                        morceaux.append((na + pos, na + pos + lg, zs))
                        e = lec.suite_enum.match(nom, pos + lg)
                        if not e: break
                        c = lec.connecteur.match(nom, e.end() - len(e.group("reste") or ""))
                        pos = c.end() if c else e.end()
                for j, (ma, mb, zs) in enumerate(morceaux):
                    debut = a if i == 0 and j == 0 else ma
                    uniques = list({(z["couche"], z["id"]): z for z in zs}.values())
                    choix, ambigu, niveau = choisir(REF, uniques, dp, deps_doc, variante)
                    for z in choix: fait(p, debut, mb, t[debut:mb], z, "tete_nom", niveau, ambigu, t[ma:mb])
                    pris.append((debut, mb))
    return faits


def source_identite(R):
    """Fonction fait -> source de l'identite (« inpn.patrinat:<gestionnaire, sinon couche> »), selon la diffusion declaree."""
    d = R["diffusion"]["source_identite"]
    return lambda f: d["prefixe"] + str(next((getattr(f, c) for c in d["champs"] if getattr(f, c, None)), ""))


def types_de_lieux(regles):
    """Types de lieux corpus des referentiels nommes : [{type, couleur, libelle, libelle_pluriel, libelle_un, apres}]
    (static/types_lieux.json, lu par le widget : un nouveau referentiel n'y ajoute aucun code)."""
    out = {}
    for R in familles(regles).values():
        d = R["diffusion"]
        out.setdefault(d["type"], {k: d[k] for k in ("type", "couleur", "libelle", "libelle_pluriel", "libelle_un", "apres")})
    return list(out.values())

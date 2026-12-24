"""Transport en commun : referentiel arrets / lignes (GTFS de transport.data.gouv.fr) et lecture des motifs de transport.

Referentiel (source transport.gtfs.service) : rien n'est telecharge en masse. Un reseau (une ressource GTFS) n'est acquis
que si un document lit un motif de transport et que son territoire est couvert par ce reseau ; il est alors reduit a un
fichier compact (lignes : mode, numero, nom, couleur, arrets desservis, trace ; arrets : nom, position) garde en cache.

Lecture (regle transport) :
- motifs de texte : lignes (« ligne 1 du métro », « ligne de tram T2 », « lignes 1 et 2 du métro ») ; tetes d'arret
  (station, arret, halte, terminus, gare, pole d'echanges) dont la tete vaut pour toute l'enumeration qui suit
  (« les stations Saint Charles, Vieux Port et Castellane ») ;
- associations : un arret lu dans le meme passage qu'une ligne est cherche parmi les arrets de cette ligne ; un arret suivi
  d'une voie (« arret Castellane, rue de Rome ») est l'arret de ce nom le plus proche de cette voie dans la commune ;
- territoire : seuls les reseaux qui couvrent les communes du document (commune, EPCI, puis departement, region).
Un fait n'est produit que si le nom lu designe un arret ou une ligne du reseau : la tete seule ne suffit pas.
"""
import csv
import io
import json
import math
import re
import time
import unicodedata
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .chemins import REG, PAQUET
CACHE = REG / "cache" / "transport"
UA = {"User-Agent": "geoocr/0.1"}
MODES_GTFS = {0: "tram", 1: "metro", 2: "train", 3: "bus", 4: "ferry", 5: "tram", 6: "telepherique", 7: "funiculaire",
              11: "trolleybus", 12: "monorail"}


# ------------------------------------------------------------------ acces
def _get(url, delai=60, essais=3, binaire=False, plafond=None):
    for k in range(essais):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=delai) as r:
                if not binaire:
                    return json.loads(r.read().decode("utf-8"))
                morceaux, n = [], 0
                while True:
                    b = r.read(1 << 20)
                    if not b: break
                    n += len(b)
                    if plafond and n > plafond: raise ValueError(f"au-dela de {plafond // (1 << 20)} Mo")
                    morceaux.append(b)
                return b"".join(morceaux)
        except ValueError:
            raise
        except Exception:
            if k == essais - 1: raise
            time.sleep(2 * (k + 1))


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\bsainte?s?\b", "st", s)
    return " ".join(s.split())


def mode_de(route_type):
    try: t = int(route_type)
    except (TypeError, ValueError): return "inconnu"
    if t in MODES_GTFS: return MODES_GTFS[t]
    for (a, b), m in (((100, 199), "train"), ((200, 299), "bus"), ((400, 499), "metro"), ((700, 799), "bus"), ((800, 899), "trolleybus"),
                      ((900, 999), "tram"), ((1000, 1099), "ferry"), ((1300, 1399), "telepherique"), ((1400, 1499), "funiculaire")):
        if a <= t <= b: return m
    return "inconnu"


# ------------------------------------------------------------------ catalogue et couverture
class Catalogue:
    """Jeux « public-transit » de transport.data.gouv.fr et territoires qu'ils couvrent (cache local, rafraichi a la demande)."""

    def __init__(self, R, CF, territoires=()):
        self.R = R
        CACHE.mkdir(parents=True, exist_ok=True)
        p = CACHE / "jeux.json"
        if not p.exists():
            p.write_text(json.dumps(_get(R["service"]["api"] + "/datasets", delai=120), ensure_ascii=False))
        jeux = [j for j in json.loads(p.read_text()) if j.get("type") == "public-transit"]
        self.jeux = {j["id"]: j for j in jeux}
        self.dep = dict(zip(CF.code.astype(str), CF.dep.astype(str)))
        self.reg = dict(zip(CF.code.astype(str), CF.reg.astype(str)))
        self.parent = {c: p for c, p in zip(CF.code.astype(str), CF.parent.astype(str)) if p and p != "None" and p != "nan"}
        self.noms_communes = {norm(n) for n in CF.nom.astype(str)} | {norm(n) for n in territoires}
        self.par_niveau = {}
        for j in jeux:
            for a in j.get("covered_area") or []:
                self.par_niveau.setdefault((a.get("type"), str(a.get("insee"))), []).append(j["id"])
        # lien commune -> EPCI : une seule requete pour toutes les communes (geo.api.gouv.fr), gardee en cache
        pe = CACHE / "epci_des_communes.json"
        if not pe.exists():
            d = _get(self.R["service"]["geoapi"] + "/communes?fields=code,codeEpci&format=json", delai=180)
            pe.write_text(json.dumps({c["code"]: c.get("codeEpci") or "" for c in d}))
        self._epci = json.loads(pe.read_text())

    def epci(self, commune):
        return self._epci.get(commune, "")

    def jeux_de(self, communes):
        """Jeux qui couvrent ces communes, du niveau le plus fin au plus large : [(niveau, [ids])]."""
        out = []
        cs = {self.parent.get(c, c) for c in communes}
        for niveau in self.R["couverture"]["niveaux"]:
            ids = set()
            for c in cs:
                cle = {"commune": c, "epci": self.epci(c) if niveau == "epci" else None, "departement": self.dep.get(c),
                       "region": self.reg.get(c)}.get(niveau)
                if cle: ids |= set(self.par_niveau.get((niveau, str(cle)), []))
            if ids: out.append((niveau, sorted(ids)))
        return out

    def ressources(self, jeu_id):
        j = self.jeux.get(jeu_id) or {}
        return [(r, j) for r in j.get("resources", []) if (r.get("format") or "").upper() == "GTFS" and r.get("is_available", True)]


# ------------------------------------------------------------------ reseau (une ressource GTFS reduite)
def _lire_csv(z, nom):
    noms = {n.split("/")[-1]: n for n in z.namelist()}
    if nom not in noms: return
    with z.open(noms[nom]) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace"))


def _simplifier(pts, tol):
    from shapely.geometry import LineString
    if len(pts) < 3: return [[round(x, 5), round(y, 5)] for x, y in pts]
    g = LineString(pts).simplify(tol, preserve_topology=False)
    return [[round(x, 5), round(y, 5)] for x, y in g.coords]


def construire_reseau(res, jeu, R):
    """Telecharge une ressource GTFS, la reduit (lignes, arrets) et ecrit le fichier compact. Le zip n'est pas garde."""
    rid = str(res["id"])
    sortie = CACHE / "reseaux" / f"{rid}.json"
    if sortie.exists(): return json.loads(sortie.read_text())
    sortie.parent.mkdir(parents=True, exist_ok=True)
    try:
        brut = _get(res["url"], delai=300, binaire=True, plafond=R["acquisition"]["taille_max_mo"] << 20)
    except Exception as e:
        d = {"ressource": rid, "erreur": f"{type(e).__name__}: {e}"[:300]}
        sortie.write_text(json.dumps(d, ensure_ascii=False)); return d
    try:
        z = zipfile.ZipFile(io.BytesIO(brut))
        d = _reduire(z, rid, res, jeu, R)
    except Exception as e:   # ressource qui n'est pas un GTFS lisible (page HTML, zip vide, fichier tronque)
        d = {"ressource": rid, "erreur": f"{type(e).__name__}: {e}"[:300]}
    sortie.write_text(json.dumps(d, ensure_ascii=False))
    return d


def _reduire(z, rid, res, jeu, R):
    arrets, parent = {}, {}
    for s in _lire_csv(z, "stops.txt"):
        try: lon, lat = float(s.get("stop_lon") or "nan"), float(s.get("stop_lat") or "nan")
        except ValueError: continue
        if math.isnan(lon) or math.isnan(lat): continue
        if (s.get("parent_station") or "").strip(): parent[s["stop_id"]] = s["parent_station"].strip()
        if (s.get("location_type") or "0").strip() in ("", "0", "1"):
            arrets[s["stop_id"]] = {"nom": (s.get("stop_name") or "").strip(), "lon": round(lon, 6), "lat": round(lat, 6)}
    logique = lambda sid: parent.get(sid) if parent.get(sid) in arrets else sid
    routes = {}
    for r in _lire_csv(z, "routes.txt"):
        routes[r["route_id"]] = {"id": r["route_id"], "court": (r.get("route_short_name") or "").strip(),
                                 "long": (r.get("route_long_name") or "").strip(), "mode": mode_de(r.get("route_type")),
                                 "couleur": (r.get("route_color") or "").strip(), "arrets": set(), "formes": set()}
    voyages = {}
    for t in _lire_csv(z, "trips.txt"):
        if t.get("route_id") in routes:
            voyages[t["trip_id"]] = (t["route_id"], (t.get("shape_id") or "").strip(), (t.get("direction_id") or "").strip())
    # un voyage representatif par (ligne, sens, forme) : le plus long ; ses arrets sont ceux de la ligne
    compte = {}
    for st in _lire_csv(z, "stop_times.txt"):
        tid = st.get("trip_id")
        if tid in voyages: compte[tid] = compte.get(tid, 0) + 1
    rep = {}
    for tid, n in compte.items():
        k = voyages[tid]
        if n > rep.get(k, ("", 0))[1]: rep[k] = (tid, n)
    garde = {tid for tid, _n in rep.values()}
    seq = {}
    for st in _lire_csv(z, "stop_times.txt"):
        tid = st.get("trip_id")
        if tid in garde:
            try: o = int(st.get("stop_sequence") or 0)
            except ValueError: o = 0
            seq.setdefault(tid, []).append((o, st.get("stop_id")))
    for tid in garde:
        rt, sh, _d = voyages[tid]
        for _o, sid in sorted(seq.get(tid, [])):
            a = logique(sid)
            if a in arrets: routes[rt]["arrets"].add(a)
        if sh: routes[rt]["formes"].add(sh)
    formes = {sh for r in routes.values() for sh in r["formes"]}
    pts = {}
    for p in _lire_csv(z, "shapes.txt"):
        if p.get("shape_id") in formes:
            try: pts.setdefault(p["shape_id"], []).append((int(float(p.get("shape_pt_sequence") or 0)), float(p["shape_pt_lon"]), float(p["shape_pt_lat"])))
            except (TypeError, ValueError): pass
    tol = R["acquisition"]["simplification_deg"]
    lignes = []
    for r in routes.values():
        traces, vus = [], set()
        for sh in sorted(r["formes"]):
            c = [(x, y) for _o, x, y in sorted(pts.get(sh, []))]
            if len(c) >= 2:
                s = _simplifier(c, tol)
                k = (tuple(s[0]), tuple(s[-1]), len(s))
                if k not in vus: vus.add(k); traces.append(s)
        if not traces:  # sans formes publiees : l'ordre des arrets du voyage representatif
            for (rt, _sh, _d), (tid, _n) in rep.items():
                if rt == r["id"]:
                    c = [(arrets[logique(sid)]["lon"], arrets[logique(sid)]["lat"]) for _o, sid in sorted(seq.get(tid, [])) if logique(sid) in arrets]
                    if len(c) >= 2: traces.append([[round(x, 5), round(y, 5)] for x, y in c])
        if not r["arrets"]: continue
        lignes.append({"id": r["id"], "court": r["court"], "long": r["long"], "mode": r["mode"], "couleur": r["couleur"],
                       "arrets": sorted(r["arrets"]), "traces": traces})
    utiles = {a for l in lignes for a in l["arrets"]}
    d = {"ressource": rid, "jeu": jeu.get("id"), "titre_jeu": jeu.get("title"), "titre": res.get("title"), "licence": jeu.get("licence"),
         "source": res.get("page_url") or res.get("url"), "lu_le": time.strftime("%Y-%m-%d"),
         "lignes": lignes, "arrets": {a: arrets[a] for a in utiles}}
    return d


# ------------------------------------------------------------------ lecture des motifs
class Lecteur:
    def __init__(self, R):
        self.R = R
        L = R["lignes"]
        self.formes_lignes = [re.compile(f) for f in L["formes"]]
        self.modes = L["modes"]
        A = R["arrets"]
        self.tete_arret = re.compile(A["tetes"])
        self.coupure = re.compile(A["fin_d_enumeration"])
        self.separateur = re.compile(A["separateurs"])
        self.nom = re.compile(A["nom"])
        self.generiques = set(A["mots_generiques"])
        self.voie = re.compile(R["associations"]["voie_apres_arret"]["regex"])

    def lignes(self, t):
        """[(debut, fin, mode, [refs])] des motifs de ligne d'un texte."""
        out, pris = [], []
        for rx in self.formes_lignes:
            for m in rx.finditer(t):
                if any(a < m.end() and m.start() < b for a, b in pris): continue
                mode = self.modes.get(norm(m.group("mode")))
                if not mode: continue
                refs = [x for x in re.split(r"\s*(?:,|\bet\b|\bou\b|/)\s*", m.group("refs")) if x]
                out.append((m.start(), m.end(), mode, refs)); pris.append((m.start(), m.end()))
        return out

    def cle_nom(self, s):
        return " ".join(w for w in norm(s).split() if w not in self.generiques)

    def arrets(self, t):
        """[(debut, fin, forme, tete)] : chaque nom de l'enumeration qui suit une tete d'arret."""
        out = []
        for m in self.tete_arret.finditer(t):
            reste = t[m.end(): m.end() + self.R["arrets"]["fenetre"]]
            c = self.coupure.search(reste)
            if c: reste = reste[:c.start()]
            pos = m.end()
            for morceau in self.separateur.split(reste):
                i = t.find(morceau, pos) if morceau else -1
                if i < 0: continue
                pos = i + len(morceau)
                if self.voie.match(morceau) and self.voie.match(morceau).group("voie"): break   # « arret X, rue Y » : la voie clot l'enumeration
                noms = list(self.nom.finditer(morceau))
                if not noms: continue
                # le nom ouvre le morceau ; sinon le dernier nom propre du morceau (« selon les matchs Castellane »)
                n = noms[0] if noms[0].start() <= 1 else noms[-1]
                forme = n.group(0).strip()
                if not self.cle_nom(forme): continue
                out.append((i + n.start(), i + n.start() + len(forme), forme, m.group("tete")))
        return out


def _ref(s, mode):
    s = re.sub(r"\s+", "", str(s or "")).upper()
    lettre = {"metro": "M", "tram": "T", "bus": "B", "train": ""}.get(mode, "")
    if lettre and len(s) > 1 and s[0] == lettre and s[1:2].isdigit(): s = s[1:]
    return s.lstrip("0") or s


def _dist_m(a, b):
    kx = 111320 * math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot((a[0] - b[0]) * kx, (a[1] - b[1]) * 111320)


class Referentiel:
    """Reseaux des documents : ressources acquises a la demande, index des lignes et des noms d'arrets."""

    def __init__(self, R, catalogue, lecteur):
        self.R, self.cat, self.lec = R, catalogue, lecteur
        # noms de commune et de territoire sous la forme des cles d'arret (mots vides retires : « ile de france » -> « ile france »)
        self.noms_territoires = {lecteur.cle_nom(n) for n in catalogue.noms_communes}
        self.reseaux = {}
        self.journal = {"reseaux_acquis": 0, "reseaux_en_erreur": 0, "reseaux_ignores": 0}

    def reseau(self, res, jeu):
        rid = str(res["id"])
        if rid not in self.reseaux:
            ignore = self.R["acquisition"]["ressources_ignorees"]
            if re.search(ignore, (res.get("title") or ""), re.I) and len(self.cat.ressources(jeu["id"])) > 1:
                self.reseaux[rid] = None; self.journal["reseaux_ignores"] += 1; return None
            d = construire_reseau(res, jeu, self.R)
            if d.get("erreur"):
                self.reseaux[rid] = None; self.journal["reseaux_en_erreur"] += 1; return None
            d["_noms"] = {}
            for aid, a in d["arrets"].items():
                d["_noms"].setdefault(self.lec.cle_nom(a["nom"]), []).append(aid)
            d["_lignes_de"] = {}
            for l in d["lignes"]:
                for a in l["arrets"]: d["_lignes_de"].setdefault(a, []).append(l["id"])
            self.reseaux[rid] = d; self.journal["reseaux_acquis"] += 1
        return self.reseaux[rid]

    def niveaux_de(self, communes):
        """Par niveau de couverture (du plus fin au plus large) : (niveau, acces) ; acces() acquiert les reseaux au premier besoin."""
        out = []
        for niveau, ids in self.cat.jeux_de(communes):
            def acces(ids=tuple(ids)):
                return [r for r in (self.reseau(res, jeu) for i in ids for res, jeu in self.cat.ressources(i)) if r]
            out.append((niveau, acces))
        return out

    def variantes(self, cle):
        """Le nom lu, puis le meme sans ses premiers mots (« marseille st charles » -> « st charles ») tant qu'il reste un nom."""
        mots = cle.split()
        out = [cle]
        for k in range(1, len(mots)):
            if " ".join(mots[:k]) not in self.noms_territoires: continue   # on ne retire en tete qu'un nom de commune
            reste = mots[k:]
            if len(reste) >= 2 or (len(reste) == 1 and len(reste[0]) >= self.R["arrets"]["suffixe_mot_seul_min"]): out.append(" ".join(reste))
        return out

    def exige_association(self, cle):
        """Nom qui ne designe pas seul un arret : nom de commune, nom trop generique, mot seul trop court."""
        A = self.R["arrets"]
        return (cle in self.noms_territoires or cle in set(A["noms_trop_generiques"])
                or (len(cle.split()) == 1 and len(cle) < A["mot_seul_sans_association_min"]))


def lire_document(lid, textes, communes, REF, voies):
    """Faits de transport d'un document. textes : {passage: texte} ; communes : codes du territoire du document ;
    voies : fonction (nom, communes) -> [(lon, lat)] des voies BAN de ce nom (association arret + rue)."""
    R, lec = REF.R, REF.lec
    lus = {p: (lec.lignes(t), lec.arrets(t)) for p, t in textes.items()}
    if not any(a or b for a, b in lus.values()): return []
    niveaux = REF.niveaux_de(communes)
    if not niveaux: return []
    faits = []
    assoc_m = R["associations"]["voie_apres_arret"]["distance_max_m"]
    meme_lieu = R["arrets"]["meme_lieu_m"]
    for p, (Ls, As) in lus.items():
        t = textes[p]
        lignes_du_passage = []
        for a, b, mode, refs in Ls:
            for ref in refs:
                trouve = None
                for niveau, acces in niveaux:
                    if niveau in R["couverture"]["niveaux_avec_association"] and mode not in R["lignes"]["modes_reseau_large"]: continue
                    rs = acces()
                    cands = [(r, l) for r in rs for l in r["lignes"] if l["mode"] == mode and _ref(l["court"], mode) == _ref(ref, mode)]
                    if cands:
                        r, l = max(cands, key=lambda c: len(c[0]["lignes"]))   # en attendant : le reseau qui a le plus de lignes
                        trouve = (r, l, niveau, len({x["ressource"] for x, _y in cands}) > 1, cands)
                        break
                if not trouve: continue
                r, l, niveau, ambigu, cands = trouve
                lignes_du_passage.append((r, l))
                faits.append({"livrable_id": lid, "passage": p, "debut": a, "fin": b, "forme": " ".join(t[a:b].split()), "objet": "ligne",
                              "referentiel": "transport:gtfs", "code": f"{r['ressource']}:ligne:{l['id']}",
                              "libelle": libelle_ligne(l), "mode": l["mode"], "reseau": r["titre_jeu"], "licence": r["licence"],
                              "niveau": niveau, "raison": f"ligne:{mode}:{ref}", "ambigu": ambigu, "lon": None, "lat": None,
                              "_cands": cands if ambigu else None})
        for a, b, forme, tete in As:
            cle = lec.cle_nom(forme)
            associable = bool(lignes_du_passage) or bool(lec.voie.match(t, b))
            for niveau, acces in niveaux:
                if niveau in R["couverture"]["niveaux_avec_association"] and not associable: break   # reseau large : pas sans association
                rs = acces()
                cands = []
                for v in REF.variantes(cle):
                    cands = [(r, aid) for r in rs for aid in r["_noms"].get(v, [])]
                    if cands: break
                if not cands: continue
                raison = "tete:" + norm(tete).split()[0]
                faible = REF.exige_association(cle) or niveau in R["couverture"]["niveaux_avec_association"]
                # association 1 : arrets de la ligne lue dans le meme passage
                if lignes_du_passage:
                    sur = [(r, aid) for r, aid in cands for (r2, l2) in lignes_du_passage if r2 is r and aid in l2["arrets"]]
                    if sur: cands, raison = sur, raison + "+ligne_du_passage"
                # association 2 : voie nommee juste apres l'arret
                v = lec.voie.match(t, b)
                if v and len(cands) > 1:
                    pts = voies(v.group("voie"), communes)
                    if pts:
                        best = min(cands, key=lambda c: min(_dist_m((c[0]["arrets"][c[1]]["lon"], c[0]["arrets"][c[1]]["lat"]), q) for q in pts))
                        dmin = min(_dist_m((best[0]["arrets"][best[1]]["lon"], best[0]["arrets"][best[1]]["lat"]), q) for q in pts)
                        if dmin <= assoc_m: cands, raison = [best], raison + "+voie_adjacente"
                if faible and "+" not in raison: continue   # nom faible ou reseau large : il faut une association
                # un seul lieu si tous les candidats sont a moins de meme_lieu_m du premier
                r0, a0 = cands[0]; p0 = (r0["arrets"][a0]["lon"], r0["arrets"][a0]["lat"])
                ambigu = any(_dist_m(p0, (r["arrets"][aid]["lon"], r["arrets"][aid]["lat"])) > meme_lieu for r, aid in cands)
                # l'arret affiche : celui du mode le plus lourd (metro > tram > train > bus) parmi les candidats du meme lieu
                rang = {m: i for i, m in enumerate(R["arrets"]["priorite_modes"])}
                def poids(c):
                    r, aid = c
                    ms = {l["mode"] for l in r["lignes"] if l["id"] in r["_lignes_de"].get(aid, [])}
                    return min((rang.get(m, 99) for m in ms), default=99)
                r, aid = min(cands, key=poids)
                ar = r["arrets"][aid]
                modes = sorted({l["mode"] for l in r["lignes"] if l["id"] in r["_lignes_de"].get(aid, [])})
                faits.append({"livrable_id": lid, "passage": p, "debut": a, "fin": b, "forme": forme, "objet": "arret",
                              "referentiel": "transport:gtfs", "code": f"{r['ressource']}:arret:{aid}", "libelle": ar["nom"],
                              "mode": "|".join(modes), "reseau": r["titre_jeu"], "licence": r["licence"], "niveau": niveau,
                              "raison": raison, "ambigu": ambigu, "lon": ar["lon"], "lat": ar["lat"]})
                break
    # coherence du document : une ligne presente dans plusieurs reseaux est prise dans celui qui porte les autres faits surs
    import collections
    appui = collections.Counter(f["code"].split(":")[0] for f in faits if not f["ambigu"])
    appui_p = collections.Counter((f["passage"], f["code"].split(":")[0]) for f in faits if not f["ambigu"])
    for f in faits:
        cands = f.pop("_cands", None)
        if not cands: continue
        # d'abord le reseau des autres faits surs du meme passage, puis celui du document
        r, l = max(cands, key=lambda c: (appui_p.get((f["passage"], c[0]["ressource"]), 0), appui.get(c[0]["ressource"], 0), len(c[0]["lignes"])))
        if appui_p.get((f["passage"], r["ressource"]), 0) >= 1:
            f.update({"code": f"{r['ressource']}:ligne:{l['id']}", "libelle": libelle_ligne(l), "reseau": r["titre_jeu"], "licence": r["licence"]})
            f["ambigu"], f["raison"] = False, f["raison"] + "+reseau_du_passage"
            continue
        n = appui.get(r["ressource"], 0)
        f.update({"code": f"{r['ressource']}:ligne:{l['id']}", "libelle": libelle_ligne(l), "reseau": r["titre_jeu"], "licence": r["licence"]})
        if n >= R["lignes"]["appui_document_min"] and n > max((appui.get(c[0]["ressource"], 0) for c in cands if c[0] is not r), default=0):
            f["ambigu"], f["raison"] = False, f["raison"] + "+reseau_du_document"
    return faits


def libelle_ligne(l):
    court, long_ = l.get("court") or "", l.get("long") or ""
    if l["mode"] == "train" and re.fullmatch(r"[A-E]", court): return f"RER {court}"
    if long_ and (long_ == court or long_.startswith(court + " ")): long_ = long_[len(court):].strip(" -")
    l = {**l, "long": long_}
    m = {"metro": "Métro", "tram": "Tram", "bus": "Bus", "train": "Train", "ferry": "Navette maritime", "trolleybus": "Trolleybus",
         "telepherique": "Téléphérique", "funiculaire": "Funiculaire"}.get(l["mode"], "Ligne")
    return f"{m} {l['court']}" + (f" ({l['long']})" if l.get("long") else "")

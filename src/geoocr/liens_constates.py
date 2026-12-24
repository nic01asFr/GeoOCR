"""Constat des liens entre les resultats remontes.

Demande de l'utilisateur (2026-12-17) : une fois les donnees et les suggestions remontees, on constate a ce moment les liens
entre elles, aussi geographiques.
- Geometries reelles. Un objet de la toponymie BD TOPO a sa geometrie dans la couche que designe sa classe : c'est un lien
  informel du referentiel (classe « Plan d'eau » -> couche plan_d_eau), declare dans ign.bdtopo.service (couches_par_classe)
  et verifie sur les 20 classes du 13. Les communes ont le polygone de c.gazetteer (.communes) ; les voies et lieux-dits BAN,
  leur point.
- Predicats declares (declarations/predicats.json), evalues sur ces geometries : dans, traverse, a_cheval_sur, touche,
  proche_de (distance d_m du registre). La tolerance suit la regle « tolerance ». La direction (au nord de) se calcule a la
  demande, quand un texte l'affirme.
- Les liens constates sont un resultat (graphe des lieux du document) et un appui pour la convergence (geo:lien_constate).
Toutes les geometries sont en Lambert 93.
"""
import re

import pandas as pd
from pyproj import Transformer
from shapely import STRtree
from shapely.geometry import Point, shape
from shapely.ops import transform

from . import interroger as IQ
from . import normalisation as V

VERS_L93 = Transformer.from_crs(4326, 2154, always_xy=True)


def couche_de(classe, regle):
    if classe in regle["exceptions"]: return regle["exceptions"][classe]
    return re.sub(r"[^a-z0-9]+", "_", V.norm(classe)).strip("_")


class Geometries:
    """Geometrie reelle de chaque resultat, lue a la demande (requete geometrie_objet, mise en cache) et bornee par document."""

    def __init__(self, ign, ent, communes, requetes_max):
        """communes : polygones deja compiles (cache local, par exemple un departement) ; toute autre commune de France est
        interrogee par son code INSEE (geometrie_commune, ADMIN EXPRESS) : rien n'est propre a un departement."""
        self.ign, self.ent, self.regle = ign, ent, ign["interrogation"]["couches_par_classe"]
        self.communes = dict(zip(communes.code_insee, communes.geometry))
        self.memo, self.requetes, self.requetes_max = {}, 0, requetes_max

    def objet(self, cleabs, classe):
        if cleabs in self.memo: return self.memo[cleabs]
        if not classe or self.requetes >= self.requetes_max: return None
        r = IQ.executer(self.ign, "geometrie_objet", couche=couche_de(classe, self.regle), cleabs=cleabs); self.requetes += 1
        g = r["lignes"][0].get("geometrie") if r["lignes"] else None
        self.memo[cleabs] = transform(VERS_L93.transform, shape(g)) if g else None
        return self.memo[cleabs]

    def commune(self, insee):
        if insee not in self.communes:
            r = IQ.executer(self.ign, "geometrie_commune", insee=insee); self.requetes += 1
            g = r["lignes"][0].get("geometrie") if r["lignes"] else None
            self.communes[insee] = transform(VERS_L93.transform, shape(g)) if g else None
        return self.communes[insee]

    def connue(self, id_):
        """Geometrie deja lue (sans nouvelle requete), sinon point : pour evaluer des candidats en nombre sans interroger."""
        if id_.startswith("ign:") and id_.split(":")[1] in self.memo and self.memo[id_.split(":")[1]] is not None:
            return self.memo[id_.split(":")[1]]
        if id_.startswith("insee:"): return self.communes.get(id_[6:])
        if id_ in self.ent.index:
            e = self.ent.loc[id_]
            return Point(e.x, e.y) if pd.notna(e.x) and pd.notna(e.y) else None
        return None

    def de(self, id_):
        """Entite du gazetteer (ign:, ban:, insee:) -> geometrie reelle si on la connait, sinon point."""
        if id_.startswith("insee:"): return self.commune(id_[6:])
        if id_ not in self.ent.index: return None
        e = self.ent.loc[id_]
        if id_.startswith("ign:") and str(e.categorie).startswith("toponymie:"):
            g = self.objet(id_.split(":")[1], str(e.categorie).split(":", 1)[1])
            if g is not None: return g
        return Point(e.x, e.y) if pd.notna(e.x) and pd.notna(e.y) else None


def constater(resultats, tolerance_m, proche_m):
    """resultats : [{"cle", "nom", "nature", "geom"}] -> liens constates [(a, predicat, b, distance_m)].
    dans : a dans b (b surface) ; traverse : a ligne qui traverse b ; a_cheval_sur : a deborde b ; touche ; proche_de."""
    R = [r for r in resultats if r["geom"] is not None and not r["geom"].is_empty]
    arbre = STRtree([r["geom"] for r in R])
    liens = []
    for i, a in enumerate(R):
        ga = a["geom"]
        for j in arbre.query(ga.buffer(proche_m), predicate="intersects"):
            if j == i: continue
            b = R[j]; gb = b["geom"]
            if a["cle"] == b["cle"]: continue
            surf_b = gb.geom_type.endswith("Polygon")
            if surf_b and ga.within(gb.buffer(tolerance_m)):
                liens.append((a, "dans", b, 0.0)); continue
            if ga.geom_type.endswith("Polygon") and gb.within(ga.buffer(tolerance_m)): continue  # lu dans l'autre sens
            if ga.geom_type.endswith("LineString") and ga.crosses(gb):
                liens.append((a, "traverse", b, 0.0)); continue
            if surf_b and ga.geom_type.endswith("Polygon") and ga.intersects(gb) \
                    and ga.intersection(gb).area > tolerance_m * min(ga.length, gb.length):  # un liseré de limite n'est qu'un contact
                if ga.area <= gb.area: liens.append((a, "a_cheval_sur", b, 0.0))  # signature (objet, surface) : le plus petit deborde
                continue
            if i > j: continue  # predicats symetriques : une fois par paire
            d = ga.distance(gb)
            if (d <= tolerance_m or ga.intersects(gb)) and not ga.crosses(gb):
                liens.append((a, "touche", b, round(d, 1)))
            elif d <= proche_m:
                liens.append((a, "proche_de", b, round(d, 1)))
    return [{"a": a["cle"], "nom_a": a["nom"], "nature_a": a["nature"], "predicat": p, "b": b["cle"], "nom_b": b["nom"],
             "nature_b": b["nature"], "distance_m": d} for a, p, b, d in liens]

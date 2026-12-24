"""Famille d'affichage d'un lieu lu : territoire (region, dept, epci, commune) ou famille d'objet (cours d'eau, route, PR,
ouvrage, bati, zonage...), tiree de la nature que l'export donne a la feature (classe de toponymie BD TOPO, ban:voie,
route:..., transport:..., couche d'un referentiel nomme). Les referentiels nommes apportent leurs familles par leur
declaration (diffusion) : un nouveau referentiel n'ajoute rien ici.

La meme table sert a l'espace corpus (importer_corpus.py) et a la scene Atlas d'un document (lire_document.py).
"""
from . import referentiels_nommes as RN

TYPE_NATURE = {"Cours d'eau": "hydro", "Détail hydrographique": "hydro", "Plan d'eau": "hydro",
               "Route": "route", "Itineraire autre": "route", "Voie ferrée": "route",
               "Equipement de transport": "ouvrage", "Point du réseau": "ouvrage", "Construction linéaire": "ouvrage",
               "Construction ponctuelle": "ouvrage", "Transport par cable": "ouvrage", "Poste de transformation": "ouvrage",
               "Construction surfacique": "bati", "Aérodrome": "aerodrome", "ban:voie": "voie_nommee",
               "transport:arret": "arret_tc", "transport:ligne": "ligne_tc",
               "route:route": "route", "route:section": "route", "route:pr": "pr"}
TYPE_NIVEAU = {"commune": "commune", "epci": "epci", "departement": "dept", "region": "region"}
TERRITOIRES = ("region", "dept", "epci", "commune")

# libelles et couleurs  des familles de base ; les referentiels nommes ont les leurs
LIBELLES = {"region": "Région", "dept": "Département", "epci": "Intercommunalité", "commune": "Commune", "zone": "Lieu-dit, zone",
            "hydro": "Cours d'eau, plan d'eau", "route": "Route, voie ferrée", "pr": "Point de repère routier",
            "voie_nommee": "Rue, voie", "ouvrage": "Ouvrage", "bati": "Bâti", "aerodrome": "Aérodrome",
            "arret_tc": "Arrêt de transport", "ligne_tc": "Ligne de transport"}
COULEURS = {"region": "#7f7f7f", "dept": "#7f7f7f", "epci": "#9a8ec2", "commune": "#9a8ec2", "zone": "#ef7757", "bati": "#ef7757",
            "hydro": "#5a71b4", "route": "#a3b86c", "pr": "#a3b86c", "voie_nommee": "#6b7a3a", "ouvrage": "#292574",
            "aerodrome": "#6b7a3a", "arret_tc": "#ef7757", "ligne_tc": "#ef7757"}


def _nommes():
    regles = RN.regles_declarees()
    types = {t["type"]: t for t in RN.types_de_lieux(regles)}
    natures = {}
    for R in RN.familles(regles).values():
        d = R["diffusion"]
        for c in R["couches"]: natures[d["nature"].format(couche=c)] = d["type"]
    return natures, types


NATURES_NOMMEES, TYPES_NOMMES = _nommes()


def famille(p):
    """Famille d'une feature exportee (proprietes type et nature)."""
    if p.get("type") in TYPE_NIVEAU: return TYPE_NIVEAU[p["type"]]
    nat = (p.get("nature") or "").split("toponymie:", 1)[-1]
    return TYPE_NATURE.get(nat) or NATURES_NOMMEES.get(nat) or "zone"


def libelle(f):
    t = TYPES_NOMMES.get(f, {})
    return t.get("libelle") or LIBELLES.get(f, f)


def couleur(f):
    return TYPES_NOMMES.get(f, {}).get("couleur") or COULEURS.get(f, "#888888")

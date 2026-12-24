"""Referentiels nommes : une declaration par referentiel (ensemble compile + regle), lue par referentiels_nommes.py.

Importe par ecrire_declarations.py. Chaque entree de REFERENTIELS donne :
- ensemble : identifiant de l'index compile (c.<famille>), titre, service interroge, espace des faits, type de geometrie ;
- regle    : le bloc ecrit dans declarations/regles.json (nature_regle = referentiel_nomme) : source, couches, lecture,
             decision, diffusion. Aucun code n'est propre a un referentiel : ajouter un referentiel de cette forme, c'est
             ajouter une entree ici (et son service dans SERVICES, et un test dans TESTS), puis mesurer et tester.
Cles de la regle :
- source      : service, protocole (wfs), url, format, filtre (cql | fes), tri (SORTBY sur le code), champ_code, champ_nom,
                champs gardes {notre champ: champ du service} (gestionnaire, territoire, departement), geometrie (champ, ou
                None : le service la rend toujours), catalogue (complet : lu une fois par couche | par_code : seuls les codes
                lus sont demandes), casse (titre : casse de titre corrigee ; initiale : premiere lettre en capitale), variante_secondaire (motif du nom), licence ;
- couches     : {couche: {typename, libelle, sous_type, champs (surcharge ; None retire un champ absent de la couche)}} ;
- acquisition : cache (dossier sous cache/), simplification_deg, processus ;
- lecture     : codes [{motif, valeur, contexte, couches | couches_selon {groupe, valeurs}, majuscules}], tetes
                [{motif, couches, variante}], connecteur, nom, nom_entre_guillemets, suite_enumeration, mots_vides, mots_max_nom ;
- decision    : homonymes_couches_differentes_max ;
- diffusion   : type (type de lieu corpus), nature (« zonage:{couche} »), identite (« inpn:{code} »), type_geofact,
                couleur, libelle, libelle_pluriel, libelle_un, apres (rang dans la liste des lieux), min_zoom, echelle,
                source_identite {prefixe, champs}.
"""
from .declarations_services import service, releve, LO

ZONAGES = {
    "ensemble": {"id": "c.zonages", "titre": "Zonages environnementaux (Natura 2000, ZNIEFF, reserves, parcs, arretes de biotope, Ramsar, biosphere, sites "
                 "classes, Conservatoire du littoral) lus dans les passages par leur code ou par une tete suivie de leur nom, resolus sur les "
                 "couches INPN (PatriNat) selon le departement du passage puis du document",
                 "service": "inpn.patrinat.service", "espace": "geomind:fait_zonage", "geometrie": "surface"},
    "regle": {
        "nature_regle": "referentiel_nomme", "referentiel": "zonage:inpn", "famille": "zonage",
        "source": {"service": "inpn.patrinat.service", "protocole": "wfs", "url": "https://data.geopf.fr/wfs/ows", "format": "application/json",
                   "filtre": "cql", "tri": True, "delai_s": 90, "page": 5000, "champ_code": "id_mnhn", "champ_nom": "nom_site",
                   "champs": {"territoire": "territoire", "gestionnaire": "operateur"}, "geometrie": "geom", "catalogue": "complet",
                   "casse": "titre", "variante_secondaire": r"\[",
                   "licence": "Licence Ouverte 2.0 (PatriNat : OFB, MNHN, CNRS, IRD ; diffusion IGN Geoplateforme)"},
        "diffusion": {"type": "zonage", "nature": "zonage:{couche}", "identite": "inpn:{code}", "type_geofact": "protected_area",
                      "couleur": "#448D60", "libelle": "Zonage environnemental", "libelle_pluriel": "zonages environnementaux",
                      "libelle_un": "zonage environnemental", "apres": "route", "min_zoom": 11, "echelle": "zone",
                      "source_identite": {"prefixe": "inpn.patrinat:", "champs": ["gestionnaire", "objet"]},
                      "effet": "couleur : vert du domaine Environnement et risques (charte, domaine E) ; rules/13 propose de ne pas \
montrer ensemble les verts D (routes) et E : a arbitrer"},
        "effet": "c.zonages : zonages environnementaux (Natura 2000, ZNIEFF, reserves, parcs, arretes de biotope, Ramsar, \
reserves de biosphere, sites classes, terrains du Conservatoire du littoral) lus dans les passages par leur code ou par une \
tete suivie de leur nom, resolus sur les couches INPN (PatriNat) de la Geoplateforme ; c.geofacts remplace l'identite d'une \
mention recouverte et ajoute les zonages que la lecture generale n'a pas pris",
        "prefiltre_document": r"(?i:natura\s?2000|znieff|parcs?\s+natur|parcs?\s+nationa|r[ée]serves?\s+(?:naturelle|biologique|de\s+(?:la\s+)?biosph|nationale\s+de\s+chasse)|protection\s+d[eu]s?\s+biotope|ramsar|sites?\s+class|conservatoire\s+du\s+littoral)|\b(?:ZSC|ZPS|SIC|PNR|PNM|RNN|RNR|APP?B)\b|\bFR\s?\d{7}\b",
        "prefiltre_passage": r"(?i:natura\s?2000|znieff|parcs?\s+natur|parcs?\s+nationa|r[ée]serves?\s+(?:naturelle|biologique|de\s+(?:la\s+)?biosph|nationale\s+de\s+chasse)|protection\s+d[eu]s?\s+biotope|ramsar|sites?\s+class|conservatoire\s+du\s+littoral)|\b(?:ZSC|ZPS|SIC|PNR|PNM|RNN|RNR|APP?B)\b|\bFR\s?\d{7}\b",
        "couches": {
            "sic": {"typename": "patrinat_sic:sic", "libelle": "Natura 2000 (ZSC)", "sous_type": "natura2000"},
            "zps": {"typename": "patrinat_zps:zps", "libelle": "Natura 2000 (ZPS)", "sous_type": "natura2000"},
            "znieff1": {"typename": "patrinat_znieff1:znieff1", "libelle": "ZNIEFF de type 1", "sous_type": "znieff"},
            "znieff2": {"typename": "patrinat_znieff2:znieff2", "libelle": "ZNIEFF de type 2", "sous_type": "znieff"},
            "znieff1_mer": {"typename": "patrinat_znieff1_mer:znieff1_mer", "libelle": "ZNIEFF marine de type 1", "sous_type": "znieff", "champs": {"territoire": None}},
            "znieff2_mer": {"typename": "patrinat_znieff2_mer:znieff2_mer", "libelle": "ZNIEFF marine de type 2", "sous_type": "znieff"},
            "rnn": {"typename": "patrinat_rnn:rnn", "libelle": "Réserve naturelle nationale", "sous_type": "reserve"},
            "rnr": {"typename": "patrinat_rnr:rnr", "libelle": "Réserve naturelle régionale", "sous_type": "reserve"},
            "rb": {"typename": "patrinat_rb:rb", "libelle": "Réserve biologique", "sous_type": "reserve"},
            "rncfs": {"typename": "patrinat_rncfs:rncfs", "libelle": "Réserve nationale de chasse et de faune sauvage", "sous_type": "reserve", "champs": {"territoire": None}},
            "pnr": {"typename": "patrinat_pnr:pnr", "libelle": "Parc naturel régional", "sous_type": "parc"},
            "pn": {"typename": "patrinat_pn2:pn", "libelle": "Parc national", "sous_type": "parc"},
            "pnm": {"typename": "patrinat_pnm:pnm", "libelle": "Parc naturel marin", "sous_type": "parc"},
            "apb": {"typename": "patrinat_apb:apb", "libelle": "Arrêté de protection de biotope", "sous_type": "protection"},
            "ramsar": {"typename": "patrinat_ramsar:ramsar", "libelle": "Site Ramsar", "sous_type": "protection"},
            "bios": {"typename": "patrinat_bios:bios", "libelle": "Réserve de biosphère", "sous_type": "protection"},
            "sc": {"typename": "patrinat_sc:sc", "libelle": "Site classé", "sous_type": "site"},
            "cdl": {"typename": "patrinat_cdl2:cdl", "libelle": "Terrain du Conservatoire du littoral", "sous_type": "site"}},
        "acquisition": {"cache": "zonages", "simplification_deg": 0.0002, "processus": 4,
                        "effet": "une couche est lue une fois, attributs seuls (id_mnhn, nom_site, territoire, operateur) ; la \
geometrie d'un zonage au premier besoin (homonymes a departager, trace a exporter), simplifiee ; cache/zonages"},
        "lecture": {
            "tetes": [
                {"motif": r"(?i:\br[ée]serves?\s+nationales?\s+de\s+chasse\s+et\s+de\s+faune\s+sauvage)", "couches": ["rncfs"]},
                {"motif": r"(?i:\br[ée]serves?\s+naturelles?\s+nationales?)|\bRNN\b", "couches": ["rnn"]},
                {"motif": r"(?i:\br[ée]serves?\s+naturelles?\s+r[ée]gionales?)|\bRNR\b", "couches": ["rnr"]},
                {"motif": r"(?i:\br[ée]serves?\s+naturelles?)", "couches": ["rnn", "rnr"]},
                {"motif": r"(?i:\br[ée]serves?\s+biologiques?(?:\s+(?:dirig[ée]es?|int[ée]grales?|domaniales?|foresti[èe]res?|mixtes?))*)", "couches": ["rb"]},
                {"motif": r"(?i:\br[ée]serves?\s+de\s+(?:la\s+)?biosph[èe]re)", "couches": ["bios"]},
                {"motif": r"(?i:\bparcs?\s+naturels?\s+r[ée]gionaux?)|\bPNR\b", "couches": ["pnr"]},
                {"motif": r"(?i:\bparcs?\s+naturels?\s+marins?)|\bPNM\b", "couches": ["pnm"]},
                {"motif": r"(?i:\baires?\s+d['’]adh[ée]sion\s+du\s+parc\s+national)", "couches": ["pn"], "variante": "secondaire"},
                {"motif": r"(?i:\b(?:c[œo]e?urs?\s+du\s+)?parcs?\s+nationa(?:l|ux))", "couches": ["pn"]},
                {"motif": r"(?i:\b(?:sites?\s+|zones?\s+)?natura\s?2000\s*\(?\s*)ZPS\b\)?|\bZPS\b|(?i:\bzones?\s+de\s+protection\s+sp[ée]ciale)", "couches": ["zps"]},
                {"motif": r"(?i:\b(?:sites?\s+|zones?\s+)?natura\s?2000\s*\(?\s*)(?:ZSC|p?SIC)\b\)?|\b(?:ZSC|p?SIC)\b|(?i:\bzones?\s+sp[ée]ciales?\s+de\s+conservation|\bsites?\s+d['’]int[ée]r[êe]t\s+communautaire)", "couches": ["sic"]},
                {"motif": r"(?i:\b(?:sites?\s+|zones?\s+)?natura\s?2000)", "couches": ["sic", "zps"]},
                {"motif": r"(?i:\bZNIEFF\s*(?:de\s+)?(?:type\s*)?(?:I|1)\b)", "couches": ["znieff1", "znieff1_mer"]},
                {"motif": r"(?i:\bZNIEFF\s*(?:de\s+)?(?:type\s*)?(?:II|2)\b)", "couches": ["znieff2", "znieff2_mer"]},
                {"motif": r"(?i:\bZNIEFF\b)", "couches": ["znieff1", "znieff2", "znieff1_mer", "znieff2_mer"]},
                {"motif": r"(?i:\barr[êe]t[ée]s?\s+(?:pr[ée]fectora(?:l|ux)\s+)?de\s+protection\s+(?:de|du|des)\s+biotopes?)|\bAPP?B\b", "couches": ["apb"]},
                {"motif": r"(?i:\b(?:sites?|zones?\s+humides?)\s+(?:d['’]importance\s+internationale\s+)?(?:de\s+la\s+convention\s+de\s+)?ramsar)", "couches": ["ramsar"]},
                {"motif": r"(?i:\bsites?\s+class[ée]s?)", "couches": ["sc"]},
                {"motif": r"(?i:\b(?:terrains?|sites?)\s+du\s+conservatoire\s+du\s+littoral)", "couches": ["cdl"]}],
            "connecteur": r"\s*(?:\(\s*[A-Z]{2,5}\s*\)\s*)?(?:[:\-–]\s*)?(?:n°\s*\S+\s*)?(?:(?:de\s+la|de\s+l['’]|du|des|de|d['’])\s*)?",
            "nom": r"(?:[A-ZÀ-ÝŒ][\w'’\-]*|(?:domaine|vall[ée]e|marais|for[êe]t|[ée]tangs?|baie|lacs?|[îi]les?|gorges|haute|basse|plateau|massif|montagne|mont|c[ôo]te|estuaire|tourbi[èe]res?|landes?|bois|cirque|val|pointe|cap|dunes?|causses?|coteaux?|pelouses?|prairies?|falaises?|grottes?)\b)(?:(?:\s+|\s*-\s*)(?:(?:de\s+la|de\s+l['’]|du|des|de|d['’]|la|le|les|l['’]|et|en|sur|sous|aux|au|à|lès|lez)\s*)*(?:[A-ZÀ-ÝŒ][\w'’\-]*|[a-zà-ÿœ][\w'’\-]*)){0,13}",
            "nom_entre_guillemets": r"\s*[«\"“]\s*([^»\"”\n]{2,160}?)\s*[»\"”]",
            "suite_enumeration": r"\s*(?:,|et|ou)\s+(?P<reste>(?:de\s+la|de\s+l['’]|du|des|de|d['’])\s*)?(?=[A-ZÀ-ÝŒ«\"“])",
            "codes": [{"motif": r"\b(FR)\s?(\d{7})\b", "valeur": r"\1\2"},
                      {"motif": r"(?<![\d.,/-])\d{9}(?![\d.,/-])", "contexte": r"(?i:znieff)"}],
            "mots_vides": ["de", "du", "des", "la", "le", "les", "l", "d", "et", "en", "sur", "sous", "a", "au", "aux", "lez", "les"],
            "mots_max_nom": 14,
            "effet": "code -> identite exacte (FR + 7 chiffres : Natura 2000 et espaces proteges ; 9 chiffres si le passage parle de \
ZNIEFF) ; tete -> couches, puis le plus long prefixe du nom qui suit qui est le nom d'un zonage de ces couches (mots \
significatifs, avec et sans parentheses) ; nom entre guillemets pris tel quel ; un nom qui commence par une autre tete n'en est \
pas un (listes de types de zonages : motif de document thematique) ; mesure du 2026-12-19 (out/zonages_formes.json) : un nom \
suit la tete dans 10 a 15 % des mentions (PNR 66 %, RNN/RNR 48 %, parc national 37 %), le reste est thematique"},
        "decision": {"homonymes_couches_differentes_max": 3,
                     "effet": "homonymes : variante secondaire (aire d'adhesion, suffixe entre crochets) seulement si la tete la \
nomme, sinon la principale (coeur du parc) ; puis ceux qui touchent le departement du passage, puis du document (geometrie \
reelle) ; des homonymes de couches differentes qui restent (ZSC et ZPS « Camargue ») sont designes ensemble ; sinon ambigu",
                     "decision": "mainteneur 2026-12-19"}}}


LECTURE_ZONAGES = ZONAGES["regle"]["lecture"]

MASSES_EAU = {
    "ensemble": {"id": "c.masses_eau", "titre": "Masses d'eau DCE (cours d'eau, plans d'eau, cotieres, de transition, souterraines) lues "
                 "dans les passages par leur code europeen (FRDG514, FRDR244), resolues sur le referentiel du Sandre (etat des lieux 2019)",
                 "service": "sandre.masses_eau.service", "espace": "geomind:fait_masse_eau", "geometrie": "ligne ou surface"},
    "regle": {
        "nature_regle": "referentiel_nomme", "referentiel": "masse_eau:sandre", "famille": "masse_eau",
        "effet": "c.masses_eau : masses d'eau de la directive cadre sur l'eau lues par leur code europeen (FR + bassin + categorie \
+ numero), resolues une a une sur le service du Sandre ; le nom qui suit le code (« FRDG514 « Formations variées de la région de \
Toulon » ») fait partie de la mention ; c.geofacts remplace l'identite d'une mention recouverte et ajoute les masses d'eau que la \
lecture generale n'a pas prises",
        "prefiltre_document": r"\bFR[A-Z]{0,2}[RLCTG]\d{2,5}[A-Za-z]?\b",
        "prefiltre_passage": r"\bFR[A-Z]{0,2}[RLCTG]\d{2,5}[A-Za-z]?\b",
        "source": {"service": "sandre.masses_eau.service", "protocole": "wfs", "url": "https://services.sandre.eaufrance.fr/geo/sandre",
                   "format": "geojson", "filtre": "fes", "tri": False, "delai_s": 60, "page": 5000,
                   "champ_code": "CdEuMasseDEau", "champ_nom": "NomMasseDEau", "champs": {"gestionnaire": "CdEuBassinDCE"},
                   "geometrie": None, "catalogue": "par_code", "casse": "initiale", "variante_secondaire": None,
                   "licence": "Licence Ouverte 2.0 (Sandre, OFB : referentiel des masses d'eau, etat des lieux 2019)"},
        "couches": {
            "riviere": {"typename": "sa:MasseDEauRiviere_VEDL2019", "libelle": "Masse d'eau cours d'eau", "sous_type": "surface"},
            "plan_eau": {"typename": "sa:MasseDEauPlanDEau_VEDL2019", "libelle": "Masse d'eau plan d'eau", "sous_type": "surface"},
            "cotiere": {"typename": "sa:MasseDEauCotiere_VEDL2019", "libelle": "Masse d'eau côtière", "sous_type": "littorale"},
            "transition": {"typename": "sa:MasseDEauTransition_VEDL2019", "libelle": "Masse d'eau de transition", "sous_type": "littorale"},
            "souterraine": {"typename": "sa:MasseDEauSouterraine_VEDL2019", "libelle": "Masse d'eau souterraine", "sous_type": "souterraine"}},
        "acquisition": {"cache": "masses_eau", "simplification_deg": 0.0002, "processus": 2,
                        "effet": "pas de catalogue : chaque code lu est demande une fois au service (filtre FES : le MapServer du \
Sandre ignore CQL_FILTER), l'objet et sa geometrie ensemble, reponse vide comprise ; cache/masses_eau"},
        "lecture": {
            "codes": [{"motif": r"\b(FR[A-Z]{0,2}([RLCTG])\d{2,5}[A-Za-z]?)\b", "valeur": r"\1", "majuscules": True,
                       "couches_selon": {"groupe": 2, "valeurs": {"R": ["riviere"], "L": ["plan_eau"], "C": ["cotiere"],
                                                                  "T": ["transition"], "G": ["souterraine"]}}}],
            "tetes": [],
            "connecteur": LECTURE_ZONAGES["connecteur"], "nom": LECTURE_ZONAGES["nom"],
            "nom_entre_guillemets": LECTURE_ZONAGES["nom_entre_guillemets"], "suite_enumeration": LECTURE_ZONAGES["suite_enumeration"],
            "mots_vides": LECTURE_ZONAGES["mots_vides"], "mots_max_nom": 14,
            "effet": "code europeen -> identite exacte ; la lettre de categorie fixe la couche (R cours d'eau, L plan d'eau, C \
cotiere, T transition, G souterraine) ; lettre finale en majuscule (FRDC07a = FRDC07A) ; pas de tete : sans catalogue, un nom \
seul ne se resout pas ; mesure du 2026-12-19 : 259 codes dans 22 documents (G 179, R 67, C 57, L 15, T 2)"},
        "decision": {"homonymes_couches_differentes_max": 1, "effet": "un code est une identite : pas d'homonymes",
                     "decision": "mainteneur 2026-12-19 : referentiel nomme generique, « un nouveau referentiel = une declaration, \
une mesure et un test »"},
        "diffusion": {"type": "masse_eau", "nature": "masse_eau:{couche}", "identite": "sandre:masse_eau:{code}", "type_geofact": "water_body",
                      "couleur": "#7E97CE", "libelle": "Masse d'eau (DCE)", "libelle_pluriel": "masses d'eau", "libelle_un": "masse d'eau",
                      "apres": "hydro", "min_zoom": 10, "echelle": "zone",
                      "source_identite": {"prefixe": "sandre.masses_eau:", "champs": ["gestionnaire", "objet"]},
                      "effet": "couleur : bleu Mer et littoral demi-teinte (charte, domaine F, --domaine-mer-mid), distinct du bleu \
plein des cours et plans d'eau de la BD TOPO"}}}

REFERENTIELS = {"zonages": ZONAGES, "masses_eau": MASSES_EAU}

SERVICES = [
    service("sandre.masses_eau.service", "Sandre : referentiel des masses d'eau DCE (etat des lieux 2019), service WFS",
            "OFB / Sandre", LO,
            {"protocole": "wfs", "url": "https://services.sandre.eaufrance.fr/geo/sandre", "debit_par_s": 2, "delai_s": 60,
             "regles": ["MapServer : CQL_FILTER ignore, filtre FES 2.0 (FILTER) ; sortie OUTPUTFORMAT=geojson (application/json refuse)",
                        "PROPERTYNAME n'empeche pas la geometrie : un objet se lit avec sa geometrie",
                        "couches sa:MasseDEau<Categorie>_VEDL2019 (Riviere, PlanDEau, Cotiere, Transition, Souterraine) ; cle CdEuMasseDEau"],
             "parametres_communs": {"OUTPUTFORMAT": "geojson", "SRSNAME": "EPSG:4326"},
             "cles": [{"cle_service": "CdEuMasseDEau", "notre_cle": "code europeen lu dans le texte (FRDG514)", "operateurs": ["="]},
                      {"cle_service": "NomMasseDEau", "notre_cle": "nom qui suit le code", "operateurs": ["aucun : lu avec l'objet"]}],
             "requetes": {
                 "masse_par_code": {"but": "une masse d'eau et sa geometrie par son code europeen", "couche": "{couche}",
                                    "parametres": {"FILTER": "<Filter xmlns=\"http://www.opengis.net/fes/2.0\"><PropertyIsEqualTo><ValueReference>"
                                                             "CdEuMasseDEau</ValueReference><Literal>{code}</Literal></PropertyIsEqualTo></Filter>"},
                                    "resultat": "liste", "lit": {"liste": "features", "champs": {"id": "properties.CdEuMasseDEau",
                                                                                                "nom": "properties.NomMasseDEau"}}}}},
            {"cle": "CdEuMasseDEau", "espace": "sandre:masse_eau", "pivots": [], "validite": {}},
            [{"champ": "NomMasseDEau", "role": "principal"}], [{"classe": "masse_eau/{couche}", "critere": "couche"}],
            licence_releve=releve(False, "referentiels du Sandre publies en Licence Ouverte (data.gouv.fr, sandre.eaufrance.fr) ; le service "
                                  "WFS ne la rappelle pas : a relever sur la fiche du jeu", lu_le="2026-12-19")),
]

TESTS = [
    {"id": "sandre_masse_eau_frdg514", "service": "sandre.masses_eau.service", "requete": "masse_par_code",
     "params": {"couche": "sa:MasseDEauSouterraine_VEDL2019", "code": "FRDG514"}, "attendu": {"total_min": 1, "contient": "region de toulon"},
     "qualifie": "un code europeen de masse d'eau lu dans un texte donne la masse d'eau exacte (filtre FES)"},
]


def ensembles(compo, base):
    """Ensembles compiles des referentiels nommes : entrees communes (base) + service du referentiel + contours."""
    out = []
    for nom, d in REFERENTIELS.items():
        e = d["ensemble"]
        out.append(compo(e["id"], e["titre"], "deriver", base + [e["service"], "dinum.geoapi.service"],
                         {"referentiel_nomme": nom}, regles=[nom], identite={"cle": "livrable_id,passage,debut,fin", "espace": e["espace"]},
                         geometrie={"type": e["geometrie"], "crs": "EPSG:4326", "acces": "index"}, operations=("decrire", "relier")))
    return out

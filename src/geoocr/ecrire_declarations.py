"""Ecrit les declarations du pilote (une fois ; ensuite elles se modifient a la main, versionnees)."""
from .chemins import PAQUET
import json
from pathlib import Path

from . import declarations_referentiels as DR
from . import declarations_paquets as DP

D = PAQUET / "declarations"
LO, ODBL, ISC = "Licence Ouverte 2.0", "ODbL 1.0", "ISC"


def source(id_, titre, producteur, url, cache, licence, rythme, detection, identite, geometrie, precision_m=None,
           noms=None, classes=None, operations=("resoudre", "relier"), acces_direct=True, regles_acces=None, note=None):
    d = {"id": id_, "titre": titre, "nature": "source",
         "source": {"producteur": producteur, "acces": {"type": "fichier" if cache else "base", "url": url, "cache": cache,
                                                         "regles": regles_acces or []},
                    "licence": licence, "rythme": rythme, "detection": detection, "precision_m": precision_m,
                    "acces_direct": acces_direct},
         "identite": identite, "noms": noms or [], "classes": classes or [], "geometrie": geometrie,
         "operations": list(operations)}
    if note: d["note"] = note
    return d


def compo(id_, titre, operateur, entrees, parametres=None, regles=None, registres=None, identite=None, geometrie=None,
          operations=("resoudre", "relier")):
    return {"id": id_, "titre": titre, "nature": "composition",
            "composition": {"operateur": operateur, "entrees": entrees, "parametres": parametres or {},
                            "regles": regles or [], "registres": registres or []},
            "identite": identite or {}, "geometrie": geometrie or {"type": "aucune", "acces": "aucune"},
            "operations": list(operations)}


AUCUNE = {"type": "aucune", "acces": "aucune"}
WFS = ["BBOX en EPSG:4326 (jamais de BBOX en CQL)", "SORTBY sur la cle des que l'on pagine", "tuiles de 1 degre au plus",
       "relance avec attente (retry-after)"]
ENS = [
    source("insee.cog.communes", "COG : communes, arrondissements municipaux, communes deleguees et associees", "INSEE",
           "https://www.insee.fr/fr/statistiques/fichier/8377162/v_commune_2025.csv", "sources/cog_communes_2025.csv", LO, "annuel",
           {"type": "millesime", "valeur": "2025"},
           {"cle": "TYPECOM,COM", "espace": "insee:commune", "pivots": [], "validite": {"debut": None, "fin": None}}, AUCUNE,
           noms=[{"champ": "LIBELLE", "role": "principal"}],
           classes=[{"classe": "unite_administrative/commune", "critere": "TYPECOM in (COM, ARM, COMD, COMA)"}]),
    source("insee.cog.mouvements", "COG : historique des mouvements de communes depuis 1943", "INSEE",
           "https://www.insee.fr/fr/statistiques/fichier/8377162/v_mvt_commune_2025.csv", "sources/cog_mouvements_2025.csv", LO,
           "annuel", {"type": "millesime", "valeur": "2025"},
           {"cle": "MOD,DATE_EFF,TYPECOM_AV,COM_AV,TYPECOM_AP,COM_AP", "espace": "insee:commune", "pivots": [{"espace": "insee:commune", "champ": "COM_AP"}],
            "validite": {"debut": None, "fin": "DATE_EFF"}}, AUCUNE,
           noms=[{"champ": "LIBELLE_AV", "role": "ancien"}]),
    source("dinum.geoapi.communes", "API Decoupage administratif : communes et populations", "DINUM / INSEE",
           "https://geo.api.gouv.fr/communes", "sources/geo_communes.json", LO, "annuel", {"type": "empreinte"},
           {"cle": "code", "espace": "insee:commune", "pivots": [], "validite": {}}, AUCUNE,
           noms=[{"champ": "nom", "role": "principal"}]),
    source("dinum.geoapi.departements", "API Decoupage administratif : departements", "DINUM / INSEE",
           "https://geo.api.gouv.fr/departements", "sources/geo_departements.json", LO, "annuel", {"type": "empreinte"},
           {"cle": "code", "espace": "insee:departement", "pivots": [{"espace": "insee:region", "champ": "codeRegion"}], "validite": {}},
           AUCUNE, noms=[{"champ": "nom", "role": "principal"}]),
    source("dinum.geoapi.regions", "API Decoupage administratif : regions", "DINUM / INSEE",
           "https://geo.api.gouv.fr/regions", "sources/geo_regions.json", LO, "annuel", {"type": "empreinte"},
           {"cle": "code", "espace": "insee:region", "pivots": [], "validite": {}}, AUCUNE,
           noms=[{"champ": "nom", "role": "principal"}]),
    source("ign.bdtopo.departements", "BD TOPO : communes (limites), EPCI et toponymie, acquis departement par departement a la demande",
           "IGN", "https://data.geopf.fr/wfs/ows BDTOPO_V3:commune, BDTOPO_V3:epci, BDTOPO_V3:toponymie",
           "cache/departements", LO, "trimestriel",
           {"type": "empreinte", "motif": "cache/departements/*/acquis.json"},
           {"cle": "departement", "espace": "insee:departement", "pivots": [], "validite": {}}, AUCUNE, precision_m=50, regles_acces=WFS,
           note="sources_departements.py : communes et EPCI par filtre attributaire, toponymie par tuiles BBOX decoupees sur l'union "
                "des communes ; precision declaree : point de placement d'un toponyme (les limites de communes sont a 5 m). "
                "Un departement n'est acquis que si le territoire d'un document le demande"),
    source("ban.departements", "Base Adresse Nationale : index des voies, lieux-dits et anciennes communes, par departement",
           "DINUM / IGN / communes", "https://adresse.data.gouv.fr/data/ban/adresses/latest/csv/adresses-{departement}.csv.gz",
           "cache/departements", LO, "quotidien",
           {"type": "empreinte", "motif": "cache/departements/*/acquis.json"},
           {"cle": "departement", "espace": "insee:departement", "pivots": [], "validite": {}}, AUCUNE, precision_m=10,
           note="l'adressier brut n'est pas garde : position mediane des adresses de chaque voie et lieu-dit"),
    source("osm.id_presets", "Presets iD (schema d'etiquetage OSM) et traductions francaises", "OpenStreetMap / id-tagging-schema",
           "https://cdn.jsdelivr.net/npm/@openstreetmap/id-tagging-schema/dist/", "sources/osm_presets.json", ISC, "mensuel",
           {"type": "empreinte", "fichiers": ["sources/osm_presets.json", "sources/osm_translations_fr.json"]},
           {"cle": "pid", "espace": "osm:preset", "pivots": [], "validite": {}}, AUCUNE,
           noms=[{"champ": "name", "role": "principal"}], operations=("resoudre",)),
    source("insee.bpe_2025", "Base permanente des equipements 2025", "INSEE", "https://www.insee.fr/fr/statistiques/fichier/8217525/BPE25.zip",
           "sources/bpe25.zip", LO, "annuel", {"type": "millesime", "valeur": "2025"},
           {"cle": "rang dans le millesime (pas d'identifiant stable publie)", "espace": "insee:bpe",
            "pivots": [{"espace": "insee:commune", "champ": "DEPCOM"}, {"espace": "insee:siret", "champ": "SIRET"},
                       {"espace": "insee:iris", "champ": "DCIRIS"}], "validite": {}},
           {"type": "point", "crs": "EPSG:2154", "acces": "index"},
           precision_m={"champ": "TR_DIST_PRECISION", "valeurs": {"< 100": 100, "[100 - 500[": 500, ">= 500": None, "_U": None, "_Z": None}},
           noms=[{"champ": "NOMRS", "role": "principal"}],
           classes=[{"classe": "bpe/{TYPEQU}", "critere": "TYPEQU"}], operations=("decrire", "relier", "chercher"),
           note="precision par objet : erreur maximale de positionnement declaree par l'INSEE (TR_DIST_PRECISION)"),
    source("insee.bpe_typequ", "BPE : nomenclature des types d'equipements 2025", "INSEE",
           "https://www.insee.fr/fr/metadonnees/source/fichier/TYPEQU_2025.csv", "sources/bpe25_typequ.csv", LO, "annuel",
           {"type": "millesime", "valeur": "2025"}, {"cle": "TYPEQU", "espace": "insee:typequ", "pivots": [], "validite": {}},
           AUCUNE, noms=[{"champ": "LIB", "role": "principal"}], operations=("resoudre",)),
    source("insee.prenoms", "Fichier des prenoms (edition departementale, copie open data Lanester)", "INSEE",
           "https://www.insee.fr/fr/statistiques/2540004 (copie : data.lanester / opendata 56)", "sources/prenoms_56.csv", LO,
           "annuel", {"type": "empreinte"}, {"cle": "preusuel", "espace": "insee:prenom", "pivots": [], "validite": {}}, AUCUNE,
           noms=[{"champ": "preusuel", "role": "principal"}], operations=("resoudre",),
           note="copie departementale : seule la liste des prenoms courants est utilisee"),
    source("ign.bdtopo.valeurs_nature", "BD TOPO : vocabulaire des attributs de nature (valeurs relevees sur un departement echantillon)", "IGN",
           "https://data.geopf.fr/wfs/ows", "sources/profil_bdtopo_*.json", LO, "trimestriel",
           {"type": "empreinte", "motif": "sources/profil_bdtopo_*.json"},
           {"cle": "couche,attribut,valeur", "espace": "ign:nature", "pivots": [], "validite": {}}, AUCUNE,
           noms=[{"champ": "valeur", "role": "principal"}], operations=("resoudre",)),
    # la source d'un corpus (corpus...) est declaree par son espace de lecture (ecrire_espace.py), pas ici
    # ---------------- compositions ----------------
    compo("c.communes_france", "Communes de France : COG uni aux populations", "unir", ["insee.cog.communes", "dinum.geoapi.communes"],
          {"identite": ["pivot:insee:commune"]}, identite={"cle": "code", "espace": "insee:commune"}),
    compo("c.territoires_fr", "Lexique des territoires : pays, regions, departements, communes", "unir",
          ["c.communes_france", "dinum.geoapi.departements", "dinum.geoapi.regions"], regles=["pays", "communes_ignorees_territoire"]),
    compo("c.gazetteer", "Gazetteer national, compile departement par departement : communes, anciens noms, EPCI, toponymie, voies "
          "et lieux-dits BAN ; chaque entite porte ses departements (un nom ne se resout que dans le territoire de son document)", "unir",
          ["c.communes_france", "insee.cog.mouvements", "ign.bdtopo.departements", "ban.departements"],
          {"partition": "departement",
           "identite": ["pivot:insee:commune", "position+libelle", "embedding (non utilise dans le pilote)"]},
          regles=["identite_position_libelle"], identite={"cle": "entite_id", "espace": "geomind:entite"},
          geometrie={"type": "point", "crs": "EPSG:2154", "acces": "index"}),
    compo("c.classes", "Graphe de classes : presets OSM, natures BD TOPO, types d'equipements BPE", "projeter",
          ["osm.id_presets", "ign.bdtopo.valeurs_nature", "insee.bpe_typequ"], {"cible": "graphe_de_classes"},
          regles=["classes_exclues"], operations=("resoudre",)),
    compo("c.anti_lexique_prenoms", "Prenoms courants (anti-lexique)", "deriver", ["insee.prenoms"], regles=["prenoms"],
          operations=("resoudre",)),
    compo("c.territoire_documents", "Territoire de chaque livrable du corpus : statut (local, multi, national, indetermine), "
          "departement principal et departements du territoire", "deriver",
          ["corpus.documents.source", "c.territoires_fr", "c.anti_lexique_prenoms", "c.gazetteer", "c.communes_france"],
          {"selection": "tous les livrables"},
          regles=["majuscule", "territoire"], identite={"cle": "livrable_id", "espace": "corpus:livrable"}),
    compo("c.lecture", "Lecture territoire d'abord : mentions resolues dans le territoire de leur document (documents locaux et "
          "multi-departements)", "deriver",
          ["corpus.documents.source", "c.territoire_documents", "c.gazetteer", "c.communes_france", "c.territoires_fr",
           "c.classes", "c.anti_lexique_prenoms", "c.grammaire_noms"],
          regles=["majuscule", "mots_courants", "homonymes", "prenoms", "organismes", "territoire", "personnes"],
          identite={"cle": "livrable_id,passage,debut", "espace": "geomind:mention"}),
    compo("c.predicats_textuels", "Expressions de predicats reperees dans les livrables, avec leurs cases", "deriver",
          ["corpus.documents.source", "c.lecture"], registres=["predicats"]),
    compo("c.contextes", "Contexte de chaque mention lue : mots voisins, ponctuation collee, suites en majuscule, ligne et repetitions",
          "deriver", ["corpus.documents.source", "c.lecture"], identite={"cle": "passage,debut,fin", "espace": "geomind:mention"},
          operations=("decrire",)),
    compo("c.grammaire_noms", "Grammaire des noms extraite des referentiels : tete de nom, connecteurs, classes et natures liees, motif compile",
          "deriver", ["c.gazetteer", "c.classes", "c.communes_france", "c.territoires_fr"], regles=["grammaire_noms", "composition", "organismes"],
          identite={"cle": "tete", "espace": "geomind:tete_de_nom"}, operations=("decrire", "relier")),
    compo("c.patrons", "Patrons de lecture de la premiere passe (compose, contexte, gabarit) et leurs enchainements, plan de "
          "recherche par patron : apprend les cles de lecture (c.cles_de_lecture), seul lecteur de c.convergence", "deriver",
          ["c.contextes", "c.composition", "c.convergence"], regles=["patrons"],
          identite={"cle": "famille,signature", "espace": "geomind:patron"}, operations=("decrire", "relier")),
    compo("c.cles_de_lecture", "Cles de lecture : patrons de contexte forts du plan (tete + connecteur -> classe attendue), "
          "appliques a la lecture (article restitue, repechage, restriction a la classe)", "deriver", ["c.patrons"], regles=["cles_de_lecture"],
          identite={"cle": "tete,connecteur", "espace": "geomind:cle_de_lecture"}, operations=("decrire",)),
    compo("c.relecture", "Seconde passe de lecture du corpus : c.lecture relue avec les cles de lecture apprises de la premiere passe",
          "deriver", ["c.lecture", "c.cles_de_lecture", "corpus.documents.source", "c.gazetteer", "c.communes_france", "c.territoires_fr",
                      "c.classes"], regles=["cles_de_lecture"], identite={"cle": "livrable_id,passage,debut", "espace": "geomind:mention"}),
    compo("c.convergence_relue", "Convergence de la seconde passe (c.relecture) : memes regles que c.convergence",
          "deriver", ["c.relecture", "c.composition", "c.gazetteer", "c.territoire_documents", "c.patrons"], regles=["convergence"],
          identite={"cle": "livrable_id,passage,debut", "espace": "geomind:mention"}, operations=("resoudre", "relier")),
    compo("c.empreintes_documents", "Empreinte d'analyse de chaque document (enchainement de ses patrons) et documents lies par "
          "similarite d'empreinte, observes avec la convergence de la seconde passe", "deriver",
          ["c.contextes", "c.composition", "c.convergence_relue"], regles=["patrons"],
          identite={"cle": "document", "espace": "corpus:livrable"}, operations=("decrire", "relier")),
    compo("c.propositions", "Propositions du journal (LLM, Claude, humain) et leur corroboration : expressions de predicats par le "
          "corpus (occurrences, documents, lieu lu apres l'expression), autres natures en attente de leur mode ; validation par le journal",
          "deriver", ["corpus.documents.source", "c.lecture", "c.predicats_textuels", "c.voisinages"], regles=["propositions"],
          identite={"cle": "proposition,contenu", "espace": "geomind:proposition"}, operations=("decrire",)),
    compo("c.graphe", "Graphe semantique du vocabulaire de geomind : noeuds = objets des tables declarees (classes, tetes de nom, "
          "expressions de predicats, cles de lecture, patrons partages, propositions) avec un texte de description ; aretes = sous-tables "
          "de role arete. Les propositions n'en sont pas : elles se mesurent au graphe", "deriver", ["c.classes", "c.grammaire_noms", "c.predicats_textuels", "c.cles_de_lecture", "c.patrons"],
          regles=["graphe_semantique"],
          identite={"cle": "espace,cle", "espace": "geomind:noeud"}, operations=("decrire", "relier")),
    compo("c.voisinages", "Proposeur sans LLM : patrons proches d'une expression declaree (voisinage dans c.vecteurs), proposes comme "
          "expressions du predicat ; compile (plus de script a la main), corrobore ensuite par c.propositions", "deriver",
          ["c.graphe", "c.vecteurs"], regles=["propositions"], identite={"cle": "id", "espace": "geomind:proposition"}, operations=("decrire",)),
    compo("c.dossiers", "Dossiers RAG des expressions corroborees : contextes recuperes selon le plan declare rag.plans.sens_d_expression "
          "(motif, lieu lu, echantillon stratifie par document) ; l'empreinte du dossier est la cle du cache du LLM", "deriver",
          ["c.propositions", "c.lecture", "corpus.documents.source", "c.predicats_textuels"], regles=["rag"],
          identite={"cle": "cible", "espace": "geomind:dossier"}, operations=("decrire",)),
    compo("c.sens_expressions", "Sens des expressions en contexte, classe par un LLM (prompt declare) ; reponses en cache par (modele, "
          "prompt, dossier) : seuls les dossiers nouveaux ou modifies sont envoyes ; proposition en attente d'un echantillon juge",
          "deriver", ["c.dossiers"], parametres={"fournisseur": "service_llm", "modele": "gemma-4-31b-it", "prompt": "sens_d_expression@1"},
          regles=["fournisseurs_semantiques", "prompts"], identite={"cle": "proposition,contenu", "espace": "geomind:sens_d_expression"},
          operations=("decrire",)),
    compo("c.roles_passages", "Role de chaque passage du corpus dans son document (genre arrete ou rapport ; visas, considerants, "
          "dispositif, signature ; corps, annexe, legende, sommaire, glossaire, bibliographie, citation, bloc auteur, edition) ; "
          "regles declarees, l'origine de chaque decision est gardee (genre, region de section, motif, defaut)",
          "deriver", ["corpus.documents.source"], regles=["roles_passages"], identite={"cle": "passage", "espace": "corpus:passage"},
          operations=("decrire",)),
    compo("c.controle_roles", "Controle des roles de passage par le LLM declare sur un echantillon stratifie par role (reproductible) ; "
          "accord regle / LLM par role et par famille (contenu / appareil) ; reponses en cache",
          "deriver", ["c.roles_passages", "corpus.documents.source"],
          parametres={"fournisseur": "service_llm", "modele": "gemma-4-31b-it", "prompt": "role_passage@1", "par_role": 25, "graine": 2032,
                      "taille_lot": 8},
          regles=["fournisseurs_semantiques", "prompts", "roles_passages"], identite={"cle": "passage", "espace": "corpus:passage"},
          operations=("decrire",)),
    compo("c.geofacts", "Geofacts (contrat geofact/0.1) : chaque mention etablie d'un lieu, avec son identite, sa preuve (document, "
          "passage, debut, fin, citation), le role du passage, le role du lieu dans le document, la couche de carte, le statut et la "
          "confiance declares ; table .documents : un geofact par (document, entite), grain d'une assertion Strate et d'une feature",
          "deriver", ["c.convergence_relue", "c.lecture", "c.roles_passages", "c.communes_france", "corpus.documents.source",
                      "c.grammaire_noms", "c.grammaire_interrogee", "c.territoires_fr", "c.anti_lexique_prenoms", "ign.bdtopo.service", "dinum.geoapi.service",
                      "insee.sirene.service", "ban.service", "c.transport", "c.routes"] + [d["ensemble"]["id"] for d in DR.REFERENTIELS.values()],
          regles=["geofacts", "roles_passages", "identites", "personnes", "convergence"], identite={"cle": "id", "espace": "geomind:geofact"}, operations=("decrire", "relier")),
    compo("c.sequences", "Sequences de motifs : jetons de chaque passage (lieux, expressions de relation, indices de role, motifs de "
          "passage, marqueurs) dans l'ordre du texte ; .passages : forme et fonction de chaque passage ; .relations : relations "
          "enoncees entre lieux (sujet, predicat, objet), verifiees sur les geometries reelles ; .parcours : suite des fonctions "
          "de chaque document", "deriver",
          ["corpus.documents.source", "c.geofacts", "c.roles_passages", "c.predicats_textuels", "c.gazetteer", "c.communes_france"],
          regles=["sequences", "relations_enoncees", "geofacts", "roles_passages"], identite={"cle": "passage,rang", "espace": "geomind:jeton"},
          operations=("decrire", "relier")),
    compo("c.enchainements", "Ce qu'annonce chaque enchainement de motifs (n-grammes des formes de passage) et chaque contexte de "
          "lieu : roles des lieux couverts, role des passages qui le portent ; appris sur c.sequences, sans identifiant de document",
          "deriver", ["c.sequences"], regles=["sequences"], identite={"cle": "nature,enchainement", "espace": "geomind:enchainement"},
          operations=("decrire",)),
    compo("c.transport", "Transport en commun : arrets et lignes lus dans les passages (tetes, enumerations, numero et mode de ligne), "
          "resolus sur les reseaux GTFS qui couvrent le territoire du document, avec les associations ligne du passage et voie adjacente",
          "deriver", ["c.convergence_relue", "c.communes_france", "c.territoires_fr", "c.gazetteer", "corpus.documents.source", "transport.gtfs.service"],
          regles=["transport"], identite={"cle": "livrable_id,passage,debut,fin", "espace": "geomind:fait_transport"},
          geometrie={"type": "point", "crs": "EPSG:4326", "acces": "index"}, operations=("decrire", "relier")),
    compo("c.routes", "Routes numerotees et points de repere lus dans les passages (formes sures, avec article, nues validees par le "
          "document, enumerations ; PR, PR + abscisse, intervalles), resolus sur la BD TOPO selon le departement du passage puis du document",
          "deriver", ["c.convergence_relue", "c.communes_france", "c.territoires_fr", "corpus.documents.source", "ign.bdtopo.service",
                      "dinum.geoapi.service"],
          regles=["routes"], identite={"cle": "livrable_id,passage,debut,fin", "espace": "geomind:fait_route"},
          geometrie={"type": "ligne ou point", "crs": "EPSG:4326", "acces": "index"}, operations=("decrire", "relier")),
    compo("c.vecteurs_passages", "Vecteurs des passages du corpus (au moins longueur_min caracteres) dans l'espace de c.vecteurs : "
          "passages et objets de geomind se comparent directement ; vecteurs float16 en tranches, cache par empreinte du texte "
          "(reprise apres interruption, texte repete vectorise une fois) ; l'index relie chaque passage a sa ligne de tranche",
          "deriver", ["corpus.documents.source"], parametres={"espace_vectoriel": {"fournisseur": "service_llm", "modele": "bge-m3", "dimension": 1024}},
          regles=["fournisseurs_semantiques", "passages_vectorises"], identite={"cle": "passage", "espace": "corpus:passage"},
          operations=("decrire",)),
    compo("c.vecteurs", "Vecteurs des textes de description des noeuds du graphe, dans UN espace vectoriel (fournisseur, modele, dimension) : "
          "jamais de melange d'espaces ; une requete est vectorisee par le modele de l'espace", "deriver", ["c.graphe"],
          parametres={"espace_vectoriel": {"fournisseur": "service_llm", "modele": "bge-m3", "dimension": 1024}},
          regles=["fournisseurs_semantiques"], identite={"cle": "espace,cle", "espace": "geomind:noeud"}, operations=("decrire",)),
    compo("c.convergence", "Convergence : chaque mention evaluee par ce qui la recoupe (geographie, liens de noms des referentiels, "
          "inclusion dans un objet compose), territoire communal deduit et reutilise comme cle de lecture, iteration jusqu'a stabilite",
          "deriver", ["c.lecture", "c.composition", "c.gazetteer", "c.territoire_documents"], regles=["convergence"],
          identite={"cle": "livrable_id,passage,debut", "espace": "geomind:mention"}, operations=("resoudre", "relier")),
    compo("c.composition", "Composition classe + nom : objets nommes reperes par la grammaire et resolus dans le gazetteer",
          "deriver", ["corpus.documents.source", "c.territoire_documents", "c.grammaire_noms", "c.gazetteer", "c.communes_france",
                      "c.territoires_fr"],
          regles=["grammaire_noms", "composition"], identite={"cle": "livrable_id,passage,debut", "espace": "geomind:objet_compose"}),
]
# Identites et noms completes : constat des descripteurs referentiel-table/0.1 (2026-12-17). Une cle declaree doit exister dans l'index
# et y etre unique ; un ensemble sans identifiant stable publie (BPE) n'en recoit pas d'invente.
IDENTITES = {
    "c.communes_france": {"cle": "typecom,code", "espace": "insee:commune", "pivots": []},
    "c.territoires_fr": {"cle": "forme,niveau,code", "espace": "geomind:forme_de_territoire", "pivots": []},
    "c.classes": {"cle": "noeud", "espace": "geomind:classe", "pivots": []},
    "c.anti_lexique_prenoms": {"cle": "forme", "espace": "geomind:prenom", "pivots": []},
    "c.predicats_textuels": {"cle": "predicat,expression", "espace": "geomind:expression_de_predicat", "pivots": []},
    "c.gazetteer": {"cle": "entite_id", "espace": "geomind:entite", "pivots": [{"espace": "insee:commune", "champ": "insee"}]},
}
NOMS = {"c.communes_france": "nom", "c.territoires_fr": "forme", "c.classes": "libelle", "c.anti_lexique_prenoms": "forme", "c.gazetteer": "nom",
        "c.territoire_documents": "titre", "c.lecture": "motif", "c.contextes": "motif", "c.composition": "forme", "c.convergence": "motif", "c.patrons": "signature", "c.enchainements": "enchainement", "c.cles_de_lecture": "tete", "c.propositions": "contenu", "c.sens_expressions": "contenu", "c.relecture": "motif", "c.convergence_relue": "motif",
        "c.grammaire_noms": "tete", "c.predicats_textuels": "expression",
        "corpus.documents.source": "titre", "c.grammaire_interrogee": "tete", "c.qualification_services": "test"}
NOMS_CORRIGES = {"osm.id_presets": "nom"}  # declare « name », colonne de l'index : « nom »
for d in ENS:
    if d["id"] in IDENTITES: d["identite"] = {**IDENTITES[d["id"]], "validite": {}}
    if d["id"] in NOMS and not d.get("noms"): d["noms"] = [{"champ": NOMS[d["id"]], "role": "principal"}]
    if d["id"] in NOMS_CORRIGES: d["noms"] = [{**n, "champ": NOMS_CORRIGES[d["id"]]} if n.get("role") == "principal" else n for n in d["noms"]]

# Sous-tables compilees : identite et role dans le graphe (noeud = table principale ; arete, alias, occurrence, attribut,
# lexique, trace). Une arete dit sa source et sa cible (espace et champ) : le graphe se compile depuis ces declarations.
def _ar(cle, src, cible, predicat):
    return {"cle": cle, "role": "arete", "source": dict(zip(("espace", "champ"), src)), "cible": dict(zip(("espace", "champ"), cible)),
            "predicat": predicat}


TERR_COMMUNAL = _ar("livrable_id,commune", ("corpus:livrable", "livrable_id"), ("insee:commune", "commune"), "a_pour_territoire_communal")
SERVICE_CLES = {"cle": "cle_service", "role": "attribut", "de": "geomind:service", "espace": "geomind:cle_de_service"}
TABLES = {
    "c.classes": {".aretes": _ar("a,b,relation", ("geomind:classe", "a"), ("geomind:classe", "b"), "champ:relation"),
                  ".formes": {"cle": "forme,noeud,referentiel", "role": "alias", "forme": "forme", "de": {"espace": "geomind:classe", "champ": "noeud"}}},
    "c.convergence": {".territoire_communal": TERR_COMMUNAL},
    "c.convergence_relue": {".territoire_communal": TERR_COMMUNAL},
    "c.gazetteer": {".entrees": {"cle": "entite_id,source,id_source,nom", "role": "alias", "forme": "nom_norm", "de": {"espace": "geomind:entite", "champ": "entite_id"}},
                    ".communes": {"cle": "code_insee", "role": "attribut", "de": {"espace": "insee:commune", "champ": "code_insee"},
                                  "geometrie": {"type": "surface", "crs": "EPSG:2154"}},
                    ".noms_grammaire": {"cle": "nom,referentiel,classe,nature", "role": "lexique"}},
    "c.grammaire_noms": {".decoupage": {**_ar("referentiel,nom,tete,connecteur,specifique,classe,nature", ("geomind:nom_de_referentiel", "nom"),
                                              ("geomind:tete_de_nom", "tete"), "a_pour_tete"),
                                          "lignes_identiques": "une ligne par objet du referentiel de meme nom, classe et nature : a agreger"}},
    "c.lecture": {".mots_courants": {"cle": "forme,type", "role": "lexique"}},
    "c.empreintes_documents": {
        ".liens_documents": _ar("document_a,document_b", ("corpus:livrable", "document_a"), ("corpus:livrable", "document_b"), "empreinte_proche"),
        ".observations": {"cle": "document,passage,position,famille,signature", "role": "occurrence",
                          "de": {"espace": "geomind:patron", "champ": "famille,signature"}, "dans": {"espace": "corpus:livrable", "champ": "document"}}},
    "c.patrons": {".observations": {"cle": "document,passage,position,famille,signature", "role": "occurrence",
                                    "de": {"espace": "geomind:patron", "champ": "famille,signature"}, "dans": {"espace": "corpus:livrable", "champ": "document"}}},
    "c.predicats_textuels": {".ancres": {"cle": "predicat,ancre", "role": "attribut", "de": {"espace": "geomind:predicat", "champ": "predicat"}}},
    "c.sens_expressions": {".classements": {"cle": "proposition,contenu,contexte", "role": "occurrence",
                                            "de": {"espace": "geomind:sens_d_expression", "champ": "proposition,contenu"},
                                            "dans": {"espace": "corpus:livrable", "champ": "document"}}},
    "c.relecture": {".applications": {"cle": "passage,debut,cle", "role": "trace"}},
    "c.sequences": {".passages": {"cle": "passage", "role": "attribut", "de": {"espace": "geomind:passage", "champ": "passage"}},
                    ".relations": _ar("passage,debut,sujet,objet", ("geomind:geofact", "sujet"), ("geomind:geofact", "objet"), "champ:predicat"),
                    ".parcours": {"cle": "livrable_id,rang", "role": "attribut", "de": {"espace": "corpus:livrable", "champ": "livrable_id"}}},
    "c.territoire_documents": {".noms_courants": {"cle": "forme", "role": "lexique"}},
    "c.verif_troncon_commune": {".manquants": {"cle": "cleabs,commune", "role": "trace"}},
    **{s: {".cles": SERVICE_CLES} for s in ("ban.service", "dinum.geoapi.service", "ign.bdtopo.service", "insee.sirene.service", "sandre.bassins.service", "transport.gtfs.service")},
}

from .declarations_services import SERVICES, TESTS
SERVICES += DR.SERVICES
TESTS += DR.TESTS
ENS += SERVICES
ENS += DR.ensembles(compo, ["c.convergence_relue", "c.communes_france", "c.territoires_fr", "corpus.documents.source"])
for d in ENS:
    if d["id"] in TABLES: d["tables"] = TABLES[d["id"]]
ENS.append(compo("c.grammaire_interrogee", "Grammaire nationale par interrogation : tetes proposees par le corpus, qualifiees par les services (BD TOPO, SIRENE)",
                 "deriver", ["c.contextes", "c.grammaire_noms", "ign.bdtopo.service", "insee.sirene.service"],
                 regles=["grammaire_interrogee", "grammaire_noms", "composition"], registres=["predicats"],
                 identite={"cle": "tete", "espace": "geomind:tete_de_nom"},
                 operations=("decrire", "relier")))
ENS.append(compo("c.descripteurs", "Descripteurs referentiel-table/0.1 de chaque index (cle, libelle, geometrie WKT EPSG:4326, source) "
                 "pour l'export vers Grist et Atlas ; ecarts entre declaration et index", "decrire", [],
                 {"contrat": "referentiel-table/0.1", "schema": "contrats/referentiel-table.schema.json"},
                 identite={"cle": "ensemble", "espace": "geomind:ensemble"}, operations=("decrire",)))
ENS.append(compo("c.qualification_services", "Qualification des services interrogeables : chaque requete type posee a une question dont la reponse est connue",
                 "deriver", [d["id"] for d in SERVICES], {"tests": TESTS}, identite={"cle": "test", "espace": "geomind:test_de_service"},
                 operations=("decrire",)))

REGLES = {
    "recherche": {
        "lieux_etablis": ["commune", "confirme", "departage", "repris", "rattache"],
        "couches_preuve_lieu": ["principale", "secondaire"], "poids_couche": {"principale": 2.0, "secondaire": 1.0},
        "prefixe_identite": {"insee:commune": "insee", "ign:bdtopo": "ign", "ban": "ban", "siren:epci": "siren",
                             "insee:departement": "departement", "insee:region": "region", "insee:pays": "pays"},
        "marge_emprise_m": {"defaut": 0, "dans": 0, "proche_de": 500, "le_long_de": 200, "rive": 300, "face_a": 500, "direction": 5000,
                            "en_amont_de": 5000, "en_aval_de": 5000, "traverse": 0, "touche": 100},
        "poids_documents": {"theme": 1.0, "lieu_territoire": 1.0, "lieu_texte": 0.5, "lieu_mention": 0.25,
                            "effet": "force de la preuve : le lieu est le territoire principal du document (lu) > le document nomme le "
                                     "lieu (texte, tous documents) > le document etablit le lieu en passant ; le lieu compte UNE fois "
                                     "(sa meilleure preuve, pas la somme) ; si la requete a un theme, il est requis (le lieu reordonne, "
                                     "il n'ajoute pas de document hors theme)"},
        "classe_voisine_score_min": 0.7, "classes_max": 3, "objets_max": 30, "documents_max": 10, "lexical_k": 300, "dense_k": 300, "rerank_candidats": 40,
                  "cooccurrence": {"fenetre_passages": 2, "groupes": [["passage", "territoire"], ["voisin"], ["document"]],
                                   "effet": "theme et lieu dans le meme passage, ou lieu = territoire principal du document lu, d'abord ; "
                                            "puis a 2 passages au plus ; puis le lieu nomme ailleurs dans le document ; puis le theme seul"},
        "mots_outils": ["les", "des", "dans", "pour", "sur", "avec", "par", "une", "aux", "est", "qui", "que", "son", "ses", "leur", "entre"],
        "effet": "une requete est lue comme un document ; lieux -> emprise et documents lus ; classes -> couche et filtre du referentiel ; "
                 "relation enoncee -> emprise elargie autour de son objet puis verification geometrique ; theme -> BM25 + reranker ; "
                 "documents = fusion des rangs (theme, lieu)"},
    "exposition": {
        "effet": "usage de chaque ensemble : ce que le registre expose, lit a la demande, garde pour sa lecture, mesure, propose, ou peut "
                 "retirer ; verifie par exposition.py (tout est classe, aucun produit ne depend d'un ensemble a retirer, impasses listees)",
        "ordre": ["produit", "index_de_recherche", "interne", "mesure", "atelier", "a_retirer", "source"],
        "usages": {
            "produit": ["c.geofacts", "c.roles_passages", "c.empreintes_documents", "c.descripteurs", "c.sequences"],
            "index_de_recherche": ["c.vecteurs_passages", "c.graphe", "c.vecteurs"],
            "interne": ["c.communes_france", "c.territoires_fr", "c.classes", "c.grammaire_noms", "c.grammaire_interrogee", "c.gazetteer",
                        "c.anti_lexique_prenoms", "c.territoire_documents", "c.lecture", "c.composition", "c.contextes",
                        "c.convergence", "c.patrons", "c.relecture", "c.convergence_relue", "c.cles_de_lecture", "c.predicats_textuels",
                        "c.enchainements"],
            "mesure": ["c.qualification_services", "c.controle_roles"],
            "atelier": ["c.dossiers", "c.voisinages", "c.propositions", "c.sens_expressions"],
            "a_retirer": []},
        "surfaces": {
            "c.geofacts": ["carte", "Strate (entity/assertion/source)", "corpus (features/edge_a)", "Fact v0", "recherche (preuve de lieu)"],
            "c.roles_passages": ["corpus (exclure l'appareil du RAG et du BM25)", "recherche (preuve de lieu)", "plan du document"],
            "c.empreintes_documents": ["documents lies (.liens_documents : series, versions, traductions)", "empreinte d'analyse"],
            "c.descripteurs": ["catalogue referentiel-table/0.1 (Grist)"],
            "c.vecteurs_passages": ["recherche (theme, paraphrases)"], "c.graphe": ["recherche (classes, equivalences)"],
            "c.vecteurs": ["recherche (voisinage des classes)"],
            "c.sequences": ["corpus (relations entre lieux, parcours du document)", "carte (liens entre lieux, etapes du recit)"]},
        "notes": {
            "c.patrons": "premiere passe : plan des patrons dont sont apprises les cles de lecture ; les gabarits restent internes",
            "c.empreintes_documents": "seconde passe : empreintes et documents lies exposes ; .observations sert aussi de corpus a lire_texte",
            "c.convergence": "premiere passe, lue par c.patrons seul : les cles de lecture s'apprennent de ses succes ; la retirer romprait "
                                "l'ordre lecture -> patrons -> cles -> relecture (un cycle sinon) ; tout autre lecteur lit c.convergence_relue",
            "c.gazetteer": "index national compile par departement (sources acquises a la demande, adressier brut non garde) ; "
                           "un nom se resout dans les departements du territoire de son document",
            "c.roles_passages": "structure du document : utile tel quel (1 role par passage, 746 k passages)"}},
    "identites": {
        "effet": "nom englobant d'une mention (noms composes) et resolution a la demande par les services ; la grammaire des tetes vient "
                 "de c.grammaire_noms et c.grammaire_interrogee, seules les tetes ci-dessous sont declarees",
        "mode_services": "local_puis_reseau",
        "effet_mode_services": "local_puis_reseau : les requetes de requetes_locales sont servies par les index acquis par departement "
                               "(services_locaux.py : toponymie BD TOPO dont toponymie_mer, voies BAN, contours ADMIN EXPRESS, EPCI), "
                               "les autres au reseau au debit declare ; cache_seul : reponses deja en cache seulement, les manquantes "
                               "comptees (services_hors_cache) ; interroger : toutes au reseau",
        "requetes_locales": ["ign.bdtopo.service:resoudre_nom_emprise", "ign.bdtopo.service:emprise_commune",
                             "ign.bdtopo.service:emprise_departement", "ban.service:resoudre_lieu", "ban.service:resoudre_voie",
                             "dinum.geoapi.service:resoudre_epci"],
        "fenetre": 60, "mots_max_avant": 4, "part_ban_voie": 0.5,
        "connecteurs_ignores": ["de", "du", "des", "d", "la", "le", "les", "l"],
        "mots_outils": ["a", "au", "aux", "en", "dans", "sur", "sous", "pour", "par", "et", "ou", "avec", "entre", "vers", "chez", "depuis",
                        "est", "sont", "que", "qui", "dont", "il", "elle", "ils", "elles", "on", "nous", "vous", "je", "ce", "cette", "ces", "son", "sa", "ses", "leur", "leurs", "un", "une",
                        "the", "of", "and", "in", "at", "to", "on", "cf", "voir", "ex", "exemple", "notamment", "comme", "pres",
                        "proche", "nord", "sud", "est", "ouest", "centre"],
        "tetes_de_designation": ["commune", "communes", "ville", "villes", "village", "departement", "region", "pays", "canton",
                                 "arrondissement", "territoire", "agglomeration", "secteur", "bassin", "littoral", "cote", "cotes",
                                 "environs", "abords", "peripherie"],
        "tetes_d_epci": ["metropole", "communaute", "intercommunalite", "epci", "ca", "cc", "cu"],
        "mots_generiques_epci": ["urbaine", "agglomeration", "communes", "pays", "metropole", "communaute", "ca", "cc", "cu", "provence"],
        "points_cardinaux": ["nord", "sud", "est", "ouest"],
        "part_classe_tete": 0.2,
        "classes_par_tete": {"fleuve": ["Cours d'eau"], "riviere": ["Cours d'eau"], "ruisseau": ["Cours d'eau"], "torrent": ["Cours d'eau"],
                             "canal": ["Cours d'eau"], "etang": ["Plan d'eau", "Surface hydrographique"], "lac": ["Plan d'eau"],
                             "massif": ["Détail orographique"], "mont": ["Détail orographique"], "col": ["Détail orographique"],
                             "ile": ["Détail orographique", "Lieu-dit non habité"], "cap": ["Détail orographique"]},
        "tetes_de_lieu_complementaires": ["fleuve", "riviere", "lagune", "delta", "golfe", "rade", "baie", "cap", "ile", "massif",
                                          "vallee", "plaine", "etang", "lac", "mont", "pic", "col", "foret", "parc", "za", "zi", "zac", "zone"],
        "tetes_apres_le_nom": ["metropole", "agglomeration", "universite", "communaute"],
        "organisme_regex": r"\b(DIRM?|DREAL|DDTM?|DRIEA|DIR|Cerema|CEREMA|CETE|Cete|LRPC|Universit[ée]|Agence|Direction|Institut|Office|"
                           r"Observatoire|Chambre|Conseil|Pr[ée]fecture|Minist[èe]re|Service|Laboratoire|[ÉE]cole|Centrale|SNCF|RFF|RTE|EDF|"
                           r"Soci[ée]t[ée]|Compagnie|Association|F[ée]d[ée]ration|Groupement|Commission|Comit[ée]|Presses|Revue|Journal)\b",
        "organisme_dans_le_nom": {
            "effet": "un objet du gazetteer dont le nom meme designe un organisme (Direction..., Conseil..., Universite, Mairie de X, "
                     "Le conseil, L'institut) est cite comme acteur (auteur, commanditaire, affiliation, source), pas comme lieu : "
                     "decision acteur ; teste sur la forme lue et sur le nom englobant (premier mot apres l'article, ou dernier mot declare) ; les ecoles, "
                     "colleges, lycees et centres-villes restent des lieux (sites d'etude frequents)",
            "articles": ["le", "la", "les", "l"],
            "premiers_mots": ["direction", "dirm", "dir", "dreal", "ddt", "ddtm", "ddea", "driea", "drieat", "dreets", "prefecture",
                              "ministere", "universite", "institut", "agence", "office", "conseil", "chambre", "laboratoire", "service",
                              "observatoire", "tribunal", "mairie", "cerema", "cete", "lrpc", "commission", "comite", "association",
                              "federation", "syndicat", "inspection", "secretariat", "ademe", "onf"],
            "premiers_mots_composes": ["centre d etudes", "centre national", "cour des comptes", "cour d appel", "cour administrative",
                                       "cour europeenne", "cour de cassation", "hotel de region", "hotel du departement"],
            "derniers_mots": ["universite"]},
        "qualifiant_commune": {
            "effet": "« X (commune de Y) » : la commune Y designe le lieu ; un objet lu dans une autre commune (homonyme du gazetteer) "
                     "est recherche par son nom dans Y (remplace), sinon son identite n'est pas etablie",
            "regex": r"^\s*[(,]\s*(?:commune|ville)\s+(?:de\s+|du\s+|des\s+|d['’]\s*)([^()\n,;:]{2,60}?)\s*[),;:]",
            "communes_max": 3},
        "noms_repandus": {
            "effet": "un nom que portent communes_min communes ou plus (Hotel de Ville, Lion, Artois) ne designe un lieu que pres du "
                     "document : 1. le nom englobant a tete ordinaire (quartier, ZAC, parking : toute ville a les siens) n'est pas "
                     "cherche dans la France entiere ; 2. un objet a convergence faible, sans autre appui qu'une commune citee "
                     "ailleurs dans le document, ni dans le passage ni dans les communes principales, n'est pas etabli (hors carte)",
            "mesure": "corpus, 2026-12-23 : 2 605 mentions de 383 documents par la regle 2, environ 44 fausses sur 50 tirees "
                      "au hasard ; cours d'eau et reliefs exemptes (un seul objet s'y etend sur plusieurs communes)",
            "communes_min": 10,
            "categories_exemptees": ["toponymie:Cours d'eau", "toponymie:Plan d'eau", "toponymie:Détail hydrographique",
                                     "toponymie:Détail orographique"],
            "tetes_ordinaires": ["quartier", "za", "zac", "zi", "zone", "parc", "parking", "place", "carrefour", "giratoire", "rond", "point",
                                 "echangeur", "ecole", "college", "lycee", "creche", "gymnase", "stade", "complexe", "clinique", "ehpad",
                                 "residence", "immeuble", "cite", "lotissement", "domaine", "cimetiere", "eglise", "chapelle", "jardin",
                                 "square", "theatre", "salle", "centre", "pole", "site"]},
        "essais": 2, "delai_s": 20,
        "sigle_longueur_max": 6, "part_capitales_titre": 0.6,
        "civilite_avant": r"\b(M\.|Mme|Mmes|MM\.|Mlle|Mr|Dr|Pr|Me)\s+$",
        "tetes_composees": {"cours d eau": ["lieu", "fleuve"]},
        "score_ban_min": 0.6, "communes_max_voie": 3, "communes_max_emprise": 6, "departements_max": 4,
        "decisions": {"garde": "identite lue confirmee ou approchee", "remplace": "l'objet vise est le nom englobant ou l'homonyme du territoire",
                      "acteur": "le lieu qualifie un organisme (ou le nom de l'objet designe un organisme) : role acteur",
                      "non_etablie": "identite non etablie : hors carte, a verifier"}},
    "geofacts": {
        "contrat": "geofact/0.1 (contrats/geofact-0.1.schema.json)",
        "methode": "texte_geomind",
        "statuts": {"presomption_haute": ["commune", "confirme", "departage", "repris", "rattache"],
                    "a_verifier": ["non_evalue", "faible", "recoupe", "isole", "ambigu"],
                    "exclu": ["rejete_confirme", "infirme", "hors_territoire"],
                    "effet": "une identite ambigue (plusieurs entites distinctes) est a_verifier quel que soit l'etat de convergence ; "
                             "un territoire (pays, region, departement) resolu est presomption_haute"},
        "confiance_declaree": {"presomption_haute": 0.8, "presomption": 0.6, "a_verifier": 0.4, "exclu": 0.0},
        "plafonds": {"par_role_du_passage": {"figure": "presomption"},
                     "effet": "un lieu lu dans une figure (texte d'une carte ou d'un plan, transcrit par la vision) ne depasse pas "
                              "presomption : le modele de vision lit des textes, il ne decide pas d'un lieu ; le lieu ne vaut que "
                              "s'il se resout dans un referentiel"},
        "controle_codes": {
            "methodes": ["ocr", "vision"],
            "effet": "un code lu par un service (OCR, vision) doit correspondre au motif declare de son referentiel, porter le "
                     "code de l'objet resolu et avoir une position ; sinon le geofact est a_verifier (colonne controle_code : "
                     "ok, echec:motif, echec:code_different, echec:referentiel, echec:sans_position). Un texte de la couche "
                     "texte ou fourni par le client n'est pas controle : il est ecrit, pas lu",
            "regles": [
                {"referentiel": "route:bdtopo", "natures_exclues": ["route:pr", "route:section"],
                 "lu": r"(?<!\w)(?:R?(?P<type>[ANDM])\s?(?:n°\s?)?)?(?P<num>\d{1,4})(?!\d)",
                 "cible": r"^(?P<type>[ANDM])(?P<num>\d{1,4})"},
                {"referentiel": "route:bdtopo", "natures": ["route:pr", "route:section"],
                 "lu": r"(?P<pr>\d{1,3})\s?\+\s?(?P<abs>\d{1,4})", "cible": r"\|(?P<pr>\d{1,3})\+(?P<abs>\d{1,4})"},
                {"referentiel": "masse_eau:sandre", "lu": r"(?P<code>FR[A-Z]{0,2}[RLCTG]\d{2,5}[A-Za-z]?)",
                 "cible": r"(?P<code>FR[A-Z]{0,2}[RLCTG]\d{2,5}[A-Za-z]?)"},
                {"referentiel": "insee:commune", "si_lu": True, "lu": r"^\s*(?P<code>(?:\d{2}|2[AB])\d{3})\s*$",
                 "cible": r"^(?P<code>(?:\d{2}|2[AB])\d{3})$"}]},
        "confiance_note": "valeurs declarees en attendant la precision mesuree par strate (statut x role) sur echantillon juge",
        "roles_lieux": {
            "par_role_du_passage": {"affiliation": "affiliation", "edition": "affiliation", "citation": "citation",
                                    "bibliographie": "citation", "sommaire": "sommaire", "glossaire": "sommaire", "visas": "visa",
                                    "signature": "signature", "considerants": "contexte", "legende": "illustration",
                                    "figure": "illustration"},
            "enumeration": {"min": 3, "ecart_max": 8, "separateur": r"\s*(,|;|/|et|ou|-|–)\s*"},
            "par_categorie": {"organisme": "acteur"},
            "credit": {"fenetre": 40, "avant": r"(©|copyright|cr[ée]dits?(\s+photos?)?\s*:|photo\s*:|source\s+photo\s*:?)\s*[\w .’'-]{0,25}$",
                       "effet": "un lieu dans un credit (©IGN Paris, Photo : Nathalie St Pierre) n'est pas un lieu du document"},
            "adresse_editeur": {
                "avant": 90, "apres": 70, "seuil": 2,
                "motifs": [r"\bsi[èe]ge(\s+social)?\s*:", r"\bcedex\b", r"\bCS\s?\d{2,}", r"\bt[ée]l(?:[ée]phone)?\s*\.?\s*:?\s*\(?(\+33|0|33)",
                           r"\bt[ée]l[ée]copie\b|\bfax\b", r"\bsiret\b", r"\bwww\.", r"\b[ée]tablissement public\b", r"\b(BP|B\.P\.)\s?\d",
                           r"\bF-\d{5}\b", r"[\w.-]+@[\w-]+\.(fr|com|org|eu)\b", r"\bis[bs]n\b", r"\bbureau de vente\b", r"\ben vente (au|à|chez)\b",
                           r"\bprix\s*:\s*\d", r"\b[ée]ditions du\b", r"\bimpression\s*:", r"\bd[ée]p[ôo]t l[ée]gal\b"],
                "code_postal_avant": r"\b(F-)?\d{5}\s*$",
                "code_postal_apres": r"^[\s,.–-]{0,4}(F-)?\d{2}\s?\d{3}\s+[A-ZÉ]",
                "motifs_forts": [r"\bcedex\b", r"\bCS\s?\d{3,}", r"\b(BP|B\.P\.)\s?\d", r"\bsi[èe]ge(\s+social)?\s*:", r"\bbureau de vente\b",
                                 r"\bsiret\b", r"\bimprim[ée] (par|chez)\b", r"\bimpression\s*:", r"\bprint(ed by|ing plant|ing services?)\b"],
                "organisme_adresse_avant": r"\b(Certu|CERTU|Cerema|CEREMA|CETE|S[ée]tra|SETRA|Ifsttar|IFSTTAR|LCPC|Inrets|constructions publiques|"
                                           r"[ée]tudes techniques)\b[ \t]*[,–-]?[ \t]*\n?[ \t]*\d{1,4}[ \t]*(bis|ter)?[ \t]*,?[ \t]*$",
                "effet_organisme_adresse": "le nom d'un organisme du reseau scientifique et technique suivi d'un numero de rue juste avant le "
                                           "lieu (« Certu 9, rue Juliette Recamier ») : adresse de l'organisme, decide seul",
                "collections": r"\bcollection\s*:?\s*(r[ée]f[ée]rences|d[ée]bats|dossiers|rapports d['’][ée]tude|connaissances|essentiel|outils|"
                               r"expertises?|cahiers?)\b",
                "effet_marqueurs": "motifs_forts : un seul suffit (Cedex, CS, BP, siege social, bureau de vente, Siret : il n'y a pas de "
                                   "boite postale dans un lieu etudie) ; code postal juste avant ou juste apres le lieu et nom de collection "
                                   "d'editeur comptent chacun comme un marqueur",
                "lieu_d_edition": {"fenetre": 80, "apres": r"^\s*:\s*[A-ZÉ][^,.;:\n]{1,60},\s*(19|20)\d{2}\b"},
                "effet": "un lieu pris dans une adresse d'editeur, de diffuseur ou d'imprimeur (siege social, Cedex, CS, telephone, Siret, "
                         "bureau de vente, ISSN...) ou dans une mention d'edition (« Paris : ADEME, 2019 ») n'est pas un lieu du document : "
                         "role affiliation ou citation (couche exclue), decide a la mention et non au passage (le pied de page partage "
                         "souvent son passage avec du contenu) ; une commune dont toutes les mentions du document sont de ce type ne compte "
                         "pas comme territoire du document",
                "mesure": "prototype sur l'export du 2026-12-19 (couche principale) : 2 138 mentions sur 43 415 ; Bron 389/449, Cite des "
                          "mobilites 356/363, avenue Francois Mitterrand 239/275 (et ses homonymes mal situes a Metz, Nice, Strasbourg), "
                          "rue Antoine Charial 165/197, Sourdun, Bagneux (Setra) ; Lyon 97/406 (le reste : tunnel de Fourviere, "
                          "parc du Vallon, peripherique... vrais lieux)",
                "decision": "mainteneur 2026-12-19"},
            "citation_locale": {"fenetre": 100, "seuil": 2,
                                "motifs": [r"\bs\.\s?l\.", r"\bs\.\s?n\.", r"\bet al\.?", r"\bpp?\.\s?\d+", r"\bvol\.\s?\d", r"\bdoi\b",
                                           r"\b[A-ZÉ]{3,},\s+[A-ZÉ][a-zé]+,?\s+(19|20)\d{2}\.", r"\((19|20)\d{2}[a-z]?\)", r",\s+(19|20)\d{2}\.\s",
                                           r"\bin\s*:", r"\b(AJCT|AJDA|RDI|JCP)\b"],
                                "effet": "une reference bibliographique glissee dans un passage de corps : la mention est une citation"},
            "organisme": {"fenetre": 45,
                          "tete_avant": r"\b(DIRM?|DREAL|DDTM?|DRIEA|DIR|Cerema|CETE|Certu|CERTU|S[ée]tra|SETRA|Ifsttar|IFSTTAR|Inrets|LCPC|LRPC|Cour administrative d['’]appel|Tribunal administratif|[Ii]mprimerie|[ÉEée]ditions|[Ll]ibrairie|Laboratoire|Universit[ée]|Agence|Service|Direction(\s+(Territoriale|R[ée]gionale|D[ée]partementale|Interd[ée]partementale))?|Port autonome|Grand port maritime|Chambre|Institut|Observatoire|Office)\b(\s*/?\s*(?:d['’]|de\s+|du\s+)?(?!(?:sur|sous|à|a|dans|en|vers|entre|au|aux|par|pour|le|la|les|un|une|et|ou)\b)[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’-]*){0,2}\s*(de\s+(la\s+|l['’])?|du\s+|des\s+|d['’]|[-–]\s*)?$",
                          "noms_seuls": ["ifsttar", "certu", "setra", "cete", "lcpc", "inrets", "cerema", "ademe", "ineris", "brgm", "cstb",
                                         "anah", "anru", "irstea", "inrae", "ign", "meteo france", "sncf reseau", "voies navigables de france"],
                          "effet_noms_seuls": "un sigle ou nom d'organisme cite seul (Ifsttar, Certu, Ademe...) designe l'organisme, jamais le lieu "
                                              "homonyme de la BD TOPO (zone d'activite « Ifsttar ») : role acteur",
                          "effet": "un lieu dans le nom d'un organisme non territorial (DIRM Mediterranee, LRPC d'Aix, Universite d'Aix-Marseille) "
                                   "est un acteur, pas un lieu du document ; les collectivites (metropole, departement) gardent leur sens territorial",
                          "mesure": "jugement Claude de 55 geofacts (graine 2035) : 4 erreurs d'identite sur 12 viennent de noms d'organismes"},
            "titre": {"sauf_roles_du_passage": ["affiliation", "edition", "citation", "bibliographie"],
                      "effet": "un lieu nomme dans le titre du document est un territoire d'etude, meme lu dans un en-tete courant"},
            "entete": {"fenetre": 40, "min_passages": 3, "longueur_min": 40,
                       "effet": "contexte de mention repete dans 3 passages ou plus du meme document : en-tete ou pied de page ; "
                                "territoire_etude si le lieu est le territoire du document, sinon entete (couche exclue)"},
            "exemple": {"fenetre": 100, "indices": r"par exemple|exemples?\s*(de|d['’]|:)|[àa] l['’]instar|comme à|tel(le)?s?\s+que|"
                                                   r"notamment\s+(à|au|aux|en|dans|sur)|[àa] titre d['’](exemple|illustration)|"
                                                   r"[àa] titre de comparaison|(en|par) comparaison|comparativement|[àa] l['’]image d(e|u|es)\b|compar[ée]e?s?\s+(à|a|aux|avec)\s+(ceux|celles?|celui)\b|par rapport [àa] (ceux|celles?|celui)\b",
                        "effet": "un lieu precede d'un indice d'exemple ou de comparaison est un exemple ; « A titre », « A l'instar » sans accent "
                                 "(capitale non accentuee) comptent ; pas « comme a » ni « notamment a » (verbe avoir)"},
            "ordre": ["objet_reglemente", "territoire_etude", "site", "mention", "exemple", "enumeration", "contexte", "illustration",
                      "acteur", "entete", "credit", "signature", "visa", "affiliation", "citation", "sommaire"]},
        "couches_carte": {"principale": ["objet_reglemente", "territoire_etude", "site"],
                          "secondaire": ["mention", "exemple", "enumeration", "contexte", "illustration"],
                          "exclue": ["affiliation", "citation", "sommaire", "visa", "signature", "acteur", "entete", "credit"]},
        "citation": {"avant": 120, "apres": 120},
        "identifiants_ecosysteme": {"insee:commune": "adminexpress-cog:commune:{code}", "insee:departement": "adminexpress-cog:departement:{code}",
                                    "insee:region": "adminexpress-cog:region:{code}", "insee:pays": "insee:pays:{code}",
                                    "ign:bdtopo": "ign-bdtopo:objet:{code}", "ban": "ban:{code}", "siren:epci": "banatic:epci:{code}", "transport:gtfs": "transport-data-gouv:gtfs:{code}", "route:bdtopo": "ign-bdtopo:route:{code}",
                                    **{d["regle"]["referentiel"]: d["regle"]["diffusion"]["identite"] for d in DR.REFERENTIELS.values()},
                                    "document": "corpus:document:{code}",
                                    "source": "conventions de Strate (kb/build.py : adminexpress-cog:commune:INSEE, banatic:epci:SIREN)"},
        "relations_strate": {"territoire_etude": "etudie", "site": "localise", "objet_reglemente": "reglemente", "mention": "mentionne",
                             "exemple": "mentionne", "enumeration": "mentionne", "contexte": "mentionne", "illustration": "mentionne"},
        "meme_lieu": {"effet": "candidats de meme nom a moins de convergence.meme_lieu_m (meme regle que la convergence) : un seul "
                               "lieu a plusieurs objets (facettes), pas une ambiguite ; la facette principale est celle que designe la "
                               "tete de la mention (classes BD TOPO de la tete, famille voie -> BAN), les autres sont gardees (colonne "
                               "facettes, entites de l'export reliees par props.facettes / facette_de)", "distance": "convergence.meme_lieu_m"},
        "export": {"effet": "exporter_geofacts.py : chaque geometrie est lue une fois par entite (strate_entity) ; les contours "
                            "(communes, EPCI) sont simplifies a simplification_deg (topologie preservee) et arrondis a decimales ; "
                            "les features portent la geometrie de leur entite et sa cle (entity_key) ; carte : un point par entite ; "
                            "fichiers compresses (gzip) ; un objet (rue, route, cours d'eau, zone, plan d'eau...) porte son trace reel "
                            "BD TOPO (lignes, surfaces) quand il est acquis (acquerir_traces.py, cache declare traces.fichier), sinon le "
                            "point du gazetteer ; decision mainteneur 2026-12-19",
                   "simplification_deg": 0.0005, "simplification_territoire_deg": 0.01, "decimales": 6, "compression": "gzip",
                   "traces": {"fichier": "cache/traces/traces.jsonl", "simplification_deg": 0.00005, "sommets_max": 3000}}},
    "transport": {
        "effet": "c.transport : arrets et lignes de transport en commun lus dans les passages, resolus sur les reseaux GTFS "
                 "(transport.data.gouv.fr) qui couvrent le territoire du document ; un fait n'existe que si le nom lu designe un "
                 "arret ou une ligne du reseau (la tete seule ne suffit pas) ; c.geofacts remplace l'identite d'une mention "
                 "recouverte (« les stations Saint Charles » : l'arret du reseau, pas le lieu-dit BAN) et ajoute les lignes",
        "service": {"api": "https://transport.data.gouv.fr/api", "geoapi": "https://geo.api.gouv.fr"},
        "prefiltre": "(?i)(station|arr[êe]t|halte|terminus|gare|p[ôo]le d.[ée]change|ligne|m[ée]tro|tram|RER|BHNS)",
        "couverture": {"niveaux": ["commune", "epci", "departement", "region"], "niveaux_avec_association": ["departement", "region"],
                       "effet": "jeux dont le territoire declare (covered_area) couvre une commune du document, du plus fin au plus "
                                "large ; un niveau plus large n'est acquis que si le nom n'est pas trouve au niveau plus fin"},
        "acquisition": {"taille_max_mo": 150, "simplification_deg": 0.00005,
                        "ressources_ignorees": "r[ée]f[ée]rentiel complet|tous les r[ée]seaux|scolaire",
                        "effet": "un reseau GTFS est telecharge une fois, reduit (lignes, arrets desservis, traces simplifies) dans "
                                 "cache/transport/reseaux/<ressource>.json, le zip n'est pas garde ; une ressource « tous les reseaux » "
                                 "n'est pas prise quand le jeu publie aussi chaque reseau"},
        "lignes": {
            "formes": [
                r"\b[Ll]ignes?\s+(?:n°\s*)?(?P<refs>[A-Z]?\d{1,3}[A-Za-z]?(?:\s*(?:,|et|ou|/)\s*[A-Z]?\d{1,3}[A-Za-z]?)*)\s+(?:du|de\s+la|de|des)\s+(?P<mode>[Mm]étro|[Tt]ram(?:way)?|[Bb]us|BHNS|[Tt]rolleybus|[Cc]ars?|RER|TER|[Tt]éléphérique|[Ff]uniculaire)\b",
                r"\b[Ll]ignes?\s+(?:de\s+)?(?P<mode>[Mm]étro|[Tt]ram(?:way)?|[Bb]us|BHNS|RER|TER)\s+(?:n°\s*)?(?P<refs>[A-Z]?\d{1,3}[A-Za-z]?(?:\s*(?:,|et|ou|/)\s*[A-Z]?\d{1,3}[A-Za-z]?)*)\b",
                r"\b(?P<mode>[Mm]étro|[Tt]ramway|[Tt]ram|BHNS)\s+(?:ligne\s+)?(?P<refs>[A-Z]?\d{1,2}[A-Za-z]?)\b(?!\s*(?:%|km|m\b|ans|minutes|min\b|stations|lignes|arrêts))",
                r"\b(?P<mode>RER)\s+(?P<refs>[A-E])\b"],
            "modes_reseau_large": ["train"], "appui_document_min": 2,
            "effet_reseau": "une ligne presente dans plusieurs reseaux du territoire est prise dans le reseau qui porte deja au moins "
                            "appui_document_min autres faits surs du document (arrets, lignes) ; sinon le reseau qui a le plus de lignes, a verifier",
            "modes": {"metro": "metro", "tram": "tram", "tramway": "tram", "bus": "bus", "bhns": "bus", "trolleybus": "trolleybus",
                      "car": "bus", "cars": "bus", "rer": "train", "ter": "train", "telepherique": "telepherique", "funiculaire": "funiculaire"},
            "effet": "numero et mode lus ; le numero se compare sans la lettre du mode (M1 = 1 du metro, T2 = 2 du tram) ; une "
                     "enumeration (« lignes 1 et 2 du métro ») donne une ligne par numero"},
        "arrets": {
            "tetes": r"\b(?P<tete>[Ss]tations?|[Aa]rrêts?|[Hh]altes?|[Tt]erminus|[Gg]ares?|[Pp]ôles?\s+d['’]échanges?)(?:\s+(?:de|du)\s+(?:métro|tram(?:way)?|bus|car|RER|TER|SNCF|routière|maritime|multimodal))?(?:\s+(?:SNCF|TGV|routières?|multimodale?))?\s+(?:(?:de|du|des|d['’])\s*)?",
            "fenetre": 160, "fin_d_enumeration": r"[.;:!?\n(\[]", "separateurs": r",|\bet\b|\bou\b|/",
            "nom": r"(?:(?:la|le|les|l['’])\s*)?[A-ZÉÈÀÂÎÔÛÇ][\w'’.-]*(?:\s+(?:(?:de|du|des|la|le|les|d['’]|l['’]|sur|sous|en|aux?)\s*)?[A-ZÉÈÀÂÎÔÛÇ0-9][\w'’.-]*)*",
            "mots_generiques": ["metro", "gare", "station", "arret", "tram", "tramway", "pole", "echanges", "echange", "sncf", "quai", "bus",
                                "terminus", "halte", "multimodal", "la", "le", "les", "l", "de", "du", "des", "d"],
            "suffixe_mot_seul_min": 5, "meme_lieu_m": 400, "mot_seul_sans_association_min": 6,
            "noms_trop_generiques": ["nord", "sud", "est", "ouest", "centre", "centre ville", "hotel", "hotel de ville", "stade", "tgv", "mairie",
                                     "eglise", "ecole", "college", "lycee", "hopital", "poste", "port", "plage", "marche", "place", "parc", "pont",
                                     "village", "zone", "gare", "europe", "france", "republique", "liberation", "victoire", "arsenal", "prefecture",
                                     "universite", "campus", "aeroport", "cimetiere", "piscine", "chateau", "musee", "theatre", "bibliotheque",
                                     "source", "fontaine", "moulin", "bourg", "centre bourg"],
            "effet_noms_faibles": "on ne retire en tete d'un nom qu'un nom de commune (« gare de Marseille Saint-Charles ») ; un nom de commune, "
                                  "un nom trop generique ou un mot seul court, et tout arret pris dans un reseau departemental ou regional, "
                                  "exigent une association (ligne du passage, voie adjacente) ; une voie clot l'enumeration",
            "priorite_modes": ["metro", "tram", "train", "trolleybus", "bus", "ferry", "telepherique", "funiculaire"],
            "effet": "la tete (station, arret, halte, terminus, gare, pole d'echanges) vaut pour chaque nom de l'enumeration qui la "
                     "suit jusqu'a la fin de phrase ou une parenthese ; un morceau qui ne commence pas par un nom donne son dernier nom "
                     "propre (« selon les matchs Castellane ») ; « station d'épuration », « station de mesure » ne sont pas lues "
                     "(nom en minuscule) ; candidats a moins de meme_lieu_m = un seul lieu, montre par l'arret du mode le plus lourd"},
        "associations": {
            "ligne_du_passage": {"effet": "un arret lu dans un passage qui nomme une ligne est cherche d'abord parmi les arrets de cette ligne"},
            "voie_apres_arret": {
                "regex": r"\s*[,(–-]?\s*(?:situ[ée]e?s?\s+|sur\s+(?:la\s+|le\s+|l['’])?)?(?P<voie>(?:rue|avenue|av\.|boulevard|bd|cours|place|chemin|allée|quai|route|traverse|impasse)\s+(?:(?:de\s+la|de\s+l['’]|du|des|de|d['’])\s*)?[A-ZÉÈÀÂÎÔ][\w'’-]*(?:[\s-]+[A-ZÉÈÀÂÎÔ][\w'’-]*){0,3})",
                "distance_max_m": 400,
                "effet": "« arrêt X, rue Y » : parmi les arrets X du reseau, celui qui est a moins de distance_max_m de la voie BAN Y "
                         "d'une commune du document"}},
        "decision": "mainteneur 2026-12-19 ; principe : motif de "
                    "texte + association de motifs + territoire du document -> objet du referentiel correspondant"},
    "routes": {
        "effet": "c.routes : routes numerotees (autoroutes, nationales, departementales, metropolitaines) et points de repere lus \
dans les passages, resolus sur la BD TOPO (route_numerotee_ou_nommee, point_de_repere) ; une route departementale est celle \
du departement du passage puis du document ; c.geofacts remplace l'identite d'une mention recouverte (« Route Départementale \
643 » : la route, pas la voie BAN) et ajoute routes, PR et sections",
        "prefiltre_document": r"\b(?:RN|RD|RM)\s?\d|(?i:\bautoroutes?\s+A?\s?\d|\broutes?\s+(?:nationales?|d[ée]partementales?)\s+(?:n°\s?)?\d)|\b[lL]['’]\s?A\s?\d|\b[lL]a\s+[NDM]\s?\d",
        "prefiltre_passage": r"\b(?:RN|RD|RM|PR|A|N|D|M)\s?\d|(?i:autoroute|route\s+(?:nationale|d[ée]partementale))",
        "acquisition": {"simplification_deg": 0.00005, "processus": 4,
                        "effet": "une route est acquise une fois (objets par gestionnaire sans geometrie, tous ses PR) ; la \
geometrie d'un objet au premier besoin ; cache/routes"},
        "lecture": {
            "formes_sures": [[r"\b(?P<type>RN|RD|RM)\s?(?:n°\s?)?(?P<num>\d{1,4})(?P<suf>bis|ter|[a-hA-H](?!\w))?\b", None],
                             [r"(?i:\bautoroutes?)\s+(?:A\s?)?(?P<num>\d{1,3})\b", "A"],
                             [r"(?i:\broutes?\s+nationales?)\s+(?:n°\s?)?(?P<num>\d{1,4})\b", "N"],
                             [r"(?i:\broutes?\s+d[ée]partementales?)\s+(?:n°\s?)?(?P<num>\d{1,4})\b", "D"]],
            "formes_article": [[r"\b[lL]['’]\s?(?P<type>A)\s?(?P<num>\d{1,3})\b", None],
                               [r"\b[lL]a\s+(?P<type>N|D|M)\s?(?P<num>\d{1,4})(?P<suf>bis|ter|[a-hA-H](?!\w))?\b", None]],
            "forme_nue": r"\b(?P<type>A|N|D)\s?(?P<num>\d{1,4})\b",
            "enumeration": r"\s*(?P<sep>,|et|ou|/|\+|-|–)\s*(?:(?P<type>RN|RD|A|N|D)\s?(?P<num>\d{1,4})(?P<suf>bis|ter|[a-hA-H](?!\w))?\b|(?P<numnu>\d{1,4})(?=\s*(?:,|et\b|ou\b|\)|\.(?!\d)|;|$)))",
            "separateurs_sans_numero_seul": ["/", "+", "-", "–"],
            "mots_qui_precedent_exclus": r"(?i:\b(?:fiches?|panneaux?|annexes?|figures?|tableaux?|classes?|types?|normes?|NF|niveaux?|seuils?|zones?|actions?|mesures?|format|cat[ée]gories?|photos?|sc[ée]narios?|objectifs?|axes?|enjeux?|lots?|phases?|articles?|planches?|cartes?|pi[èe]ces?|plans?|tomes?|indices?|familles?|s[ée]ries?|groupes?|mod[èe]les?|nikon|canon|astm|en|parcelles?|section|b[âa]timents?|salles?|niveau|[ée]tages?|t[âa]ches?|[ée]tapes?|variantes?|options?|sites?|stations?|points?)\s*(?:n°\s*)?[:\-–]?\s*$)",
            "effet": "formes sures et avec article lues seules ; formes nues seulement si le document lit la meme route autrement \
(motif de document) ; un mot qui precede et designe autre chose ecarte la lecture (mesure du 2026-12-19 : fiche A1, \
panneau A14, NF, Nikon D300, niveau N1, CD49 = conseil departemental, donc CD non lu)"},
        "pr": {"motif": r"(?P<tete>\b(?:du|entre(?:\s+les)?)\s+)?(?P<pr1>\bPR)\s?(?P<a>\d{1,3})(?:\s?\+\s?(?P<aa>\d{1,4}))?(?:\s*(?:au|à|et|-|–)\s*(?P<pr2>(?:le\s+)?PR\s?)?(?P<b>\d{1,3})(?:\s?\+\s?(?P<bb>\d{1,4}))?)?(?!\d)",
               "ecart_max_intervalle": 60, "distance_pr_ligne_max_m": 150,
               "effet": "PR, PR + abscisse (metres portes le long de la route vers le PR suivant), intervalle de PR (section de route) ; \
PK non lu (chainage ferroviaire, fluvial ou de projet)"},
        "associations": {"route_apres_pr_max_car": 120, "part_route_du_document": 0.6,
                         "effet": "un PR appartient a la route lue avant lui dans le passage (43 % a moins de 200 caracteres), sinon \
juste apres, sinon a la route qui fait au moins part_route_du_document des lectures du document"},
        "territoire": {"departement_entre_parentheses": r"[A-ZÉÈ][\w'’-]+\s\((\d{2}|2[AB]|97[1-6])\)",
                       "marge_departement_m": 500, "longueur_min_dans_departement_m": 1000, "raccord_sans_departement_m": 50,
                       "type_de_route_par_lettre": {"A": "Autoroute", "N": "Nationale"},
                       "gestionnaires_exclus_route_entiere": r"Espagne|Italie|Suisse|Belgique|Allemagne|Luxembourg|Monaco|Andorre|Saint-Martin|Saint-Barth|Martinique|Guadeloupe|Guyane|R[ée]union|Mayotte|DFCI",
                       "effet": "departements du passage (communes et departements lus, « Urcel (02) »), puis du document ; une \
autoroute ou une nationale est la portion dans ces departements (contour ADMIN EXPRESS + marge ; les PR ne suffisent pas : \
code de departement des PR de la RN 7 de la DIR Centre-Est = 26 presque partout) ; hors de ce territoire, une autoroute est prise \
entiere (metropole), une nationale seulement pour un document sans territoire (ancien numero declasse : RN 112 devenue RD 612)"},
        "decision": "mainteneur 2026-12-19"},
    "scenes": {
        "effet": "scene d'un document (forme corpus) : ses lieux exportes ranges par role de lieu ; une scene par document, "
                 "lieux par reference (feature_id corpus), geometrie lue par le service ; texte deterministe (pas de LLM) ; "
                 "decision mainteneur 2026-12-18 « fais produire les scenes par geomind »",
        "calques": [["etudie", "emprise", ["territoire_etude"]], ["sites", "site", ["site"]],
                    ["exemples", "exemple", ["exemple", "illustration"]], ["mentions", "mention", ["mention", "enumeration"]]],
        "kind": "geomind", "groupes_max": 8, "noms_max": 3,
        "secteurs": {"distance_deg": 0.3, "etendue_max_deg": 0.5, "max": 12, "calques_ancres": ["etudie", "sites", "exemples"],
                     "effet": "un document dont les lieux forment plusieurs secteurs eloignes recoit, apres sa vue d'ensemble (idx 0), une "
                              "scene par secteur (idx 1..max), cadree sur ses propres lieux : lieux a moins de distance_deg l'un de l'autre "
                              "(lien simple) ; un lieu plus etendu que etendue_max_deg (departement, region, grand cours d'eau) reste dans "
                              "la vue d'ensemble ; un secteur n'existe que s'il contient un lieu etudie, un site ou un exemple (un groupe de "
                              "simples mentions ne merite pas une scene) ; secteurs ranges par poids (etudie 3, site 2, exemple 1, "
                              "mention 0,25)",
                     "source": "decoupage spatial "
                               "~25-30 km, 12 scenes au plus, scene seulement si un passage la motive (ici : tout lieu geomind vient "
                               "d'un passage, le garde-fou devient le role du lieu)",
                     "decision": "mainteneur 2026-12-19 « distinguer des scenes par document pour avoir des zooms selon ce qui "
                                 "etait trouve »"},
        "provenance": {"source": "geomind (lecture du document)", "statut": "presomption"}},
    "roles_passages": {
        "effet": "role de chaque passage dans son document ; un lieu ne vaut que par le role de la partie qui le porte",
        "genres": {"arrete": {"indice": r"arr[êe]t[ée]\s+(n\s?[°o]|municipal|pr[ée]fectoral|temporaire|permanent|portant)[\s\S]{0,4000}\bvu\b",
                              "visa": r"(^|\s)vu\s+(le|la|les|l['’]|son|sa)\b",
                              "considerant": r"\bconsid[ée]rant\b",
                              "debut_dispositif": r"\bARR[ÊE]TE\b|\bARR[ÊE]TONS\b|\b[Aa]rticle\s+(1er|1|premier)\b|\bARTICLE\s+(1ER|1|PREMIER)\b",
                              "signature": r"\bfait [àa] .{2,40}\b(le|, le)\b|\bampliation\b|\bcopie (sera |est )?adress[ée]e\b",
                              "source": "regles d'Audit_IISR (dates_arrete._dispositif, bornes_voie._dispositif) : seul le dispositif enonce la mesure"}},
        "titres_de_section": [
            ["sommaire", r"^(sommaire|table des mati[eè]res|contents|liste des (figures|tableaux|annexes|illustrations)|table des (figures|illustrations|tableaux))\b", 4],
            ["glossaire", r"^(glossaire|(liste |table )?des sigles|sigles( et (acronymes|abr[ée]viations))?|abr[ée]viations|acronymes)\b", 6],
            ["bibliographie", r"^(bibliograph|bibliography|r[ée]f[ée]rences( bibliographiques)?$|references$|pour aller plus loin|webographie|sources( documentaires)?$)", 30],
            ["annexe", r"^annexes?\b", 400],
            ["edition", r"^(remerciements|contacts?|colophon|cr[ée]dits|auteurs?|r[ée]dacteurs?|comit[ée] de (relecture|r[ée]daction)|mentions l[ée]gales)\b", 1]],
        "titre_de_contenu": r"^(\d+(\.\d+)*\s*[.)–-]?\s*)?[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’ -]{3,}",
        "motifs_du_passage": {
            "sommaire": {"motifs": [r"\.{6,}\s*\d+", r"…{3,}\s*\d+", r"(\s\.){5,}"], "seuil": 2},
            "affiliation": {"motifs": [r"\bauteurs?\s*:", r"\bresponsable du (rapport|projet|dossier)\b", r"\bt[ée]l\s*\.?\s*:?\s*(\+33|0)\s*\d",
                                       r"\bcourriel\b|\be-?mail\s*:", r"[\w.-]+@[\w-]+\.(fr|com|org|eu)\b", r"\bcedex\b",
                                       r"\b(commanditaire|r[ée]dacteurs?|relecteurs?|v[ée]rificateurs?)\s*:"], "seuil": 2},
            "citation": {"motifs": [r"\bet al\.?", r"\bproc(eedings)?\.?\s", r"\bisbn\b", r"\bdoi\s*:?\s*10\.", r"\bvol\.\s?\d", r"\bpp?\.\s?\d+",
                                    r"\b(c\.?\s?a\.?\s?a\.?|cour administrative d.appel|conseil d.[ée]tat|cour de cassation|tribunal administratif)\b",
                                    r"\(\s?(19|20)\d{2}\s?\)\s?[.,]", r"https?://"], "seuil": 4, "densite_min": 0.8,
                         "alternative": {"motifs": [r"\b[A-ZÉ][A-Za-zÀ-ÿ'-]+,?\s(?:[A-Z]\.\s?-?){1,3}[,;&]"], "seuil": 2},
                         "mesure": "controle graine 2031 : seuil 2 -> 15 passages de corps sur 25 (citations en ligne) ; liste d'auteurs : "
                                   "0 en corps, 4 en moyenne en bibliographie ; densite du corps <= 0,77 pour 100 caracteres"},
            "legende": {"motifs": [r"^\s*(figure|fig\.|tableau|photo|carte|illustration|sch[ée]ma)\s*n?[°o]?\s*\d+\s*[:–-]", r"\bsource\s*:\s", r"©"],
                        "seuil": 1, "longueur_max": 300}},
        "motif_prime_sur_region": {"annexe": True, "edition": False, "bibliographie": False, "sommaire": False, "glossaire": False},
        "role_declare": {"roles": ["figure"],
                         "effet": "un passage dont le corpus declare le role (colonne role de chunks, ecrite par l'ingestion : "
                                  "figure pour les textes d'une carte ou d'une figure lus par la vision) garde ce role"},
        "familles": {"contenu": ["corps", "annexe", "legende", "dispositif", "considerants", "preambule", "figure"],
                     "appareil": ["sommaire", "glossaire", "bibliographie", "citation", "edition", "affiliation", "visas", "signature"]},
        "statut": "motifs provisoires : controles par le LLM declare (role_passage@1) sur un echantillon stratifie, puis par jugement"},
    "passages_vectorises": {"longueur_min": 40, "longueur_max": 4000, "tranche": 20000,
                            "effet": "un passage de moins de 40 caracteres (en-tete, numero de page) n'est pas vectorise ; au-dela de 4000 "
                                     "caracteres le texte est borne ; un texte identique n'est vectorise qu'une fois"},
    "rag": {
        "perimetres": {"motif": "passages lus (c.lecture, documents lus)", "lexical": "tous les passages du corpus (BM25 "
                       "fts_main_chunks, 15 519 documents)", "vectoriel": "objets du graphe (c.vecteurs, un espace)",
                       "lecture": "documents lus par geomind (c.territoire_documents) : territoire, objets, convergence"},
        "espaces_vectoriels": {"service_llm:bge-m3:1024": "c.vecteurs (objets de geomind)",
                               "autre:qwen3-embedding-8b:1024-tronque": "documents du corpus (sidecar doc_embeddings.parquet) : meme "
                               "dimension, AUTRE espace, jamais compare a service_llm:bge-m3:1024"},
        "fusion": {"methode": "rrf", "k": 60},
        "reordonnancement": {"fournisseur": "service_llm", "candidats_max": 40},
        "plans": {
            "sens_d_expression": {"but": "estimer", "mode": "echantillon", "recuperateurs": [{"type": "motif", "lieu_lu": True}],
                                  "n": 6, "par_document": 1, "graine": 2029, "fenetre": [160, 120]},
            "recherche_passages": {"but": "repondre", "mode": "pertinence", "recuperateurs": [{"type": "lexical", "k": 300}],
                                   "reordonner": True, "n": 30, "par_document": 2}},
        "regle": "estimer = echantillon stratifie par document, jamais trie par pertinence (biais) ; repondre = fusion des rangs + "
                 "reordonnancement + plafond par document ; un score ne se compare qu'a l'interieur de son recuperateur ou de son espace"},
    "prompts": {
        "role_passage@1": {
            "consigne": "Tu lis des passages extraits de rapports techniques ou d'arretes francais. Pour chaque passage, donne son role "
                        "dans le document : 'corps' (le texte du rapport lui-meme), 'annexe' (contenu d'annexe), 'legende' (legende de "
                        "figure, de tableau ou de photo, credit), 'sommaire' (sommaire, table des matieres, liste de figures), 'glossaire' "
                        "(sigles, definitions), 'bibliographie' (liste de references), 'citation' (reference a une publication, une loi, "
                        "une decision de justice, un site web), 'affiliation' (auteurs, contacts, adresses, telephone, commanditaire), "
                        "'edition' (remerciements, credits, mentions d'edition), 'visas' (Vu le code..., Vu la loi...), 'considerants' "
                        "(Considerant que...), 'dispositif' (articles qui decident d'un arrete), 'signature' (Fait a..., signature, "
                        "ampliation). Reponds en JSON uniquement.",
            "categories": ["corps", "annexe", "legende", "sommaire", "glossaire", "bibliographie", "citation", "affiliation", "edition",
                           "visas", "considerants", "dispositif", "signature"],
            "reponse": {"classements": [{"id": "<id du passage>", "role": "<un des roles>"}]}},
        "sens_d_expression@1": {
            "consigne": "Tu analyses des rapports techniques francais. Pour chaque contexte, l'expression entre [[ ]] est suivie d'un nom "
                        "de lieu. Classe l'emploi de l'expression dans CE contexte : 'relation' si elle situe quelque chose par rapport "
                        "au lieu, au sens du predicat donne ; 'relation_autre' si c'est une relation spatiale mais d'un autre sens ; "
                        "'designation' si elle nomme ou designe le lieu lui-meme (la commune de X, la mairie de X, le port de X) ; "
                        "'autre' si l'emploi est figure, non spatial, ou si le texte est coupe. Reponds en JSON uniquement.",
            "categories": ["relation", "relation_autre", "designation", "autre"],
            "reponse": {"classements": [{"id": "<id du contexte>", "categorie": "relation|relation_autre|designation|autre"}],
                        "justification": "<une phrase>"}}},
    "fournisseurs_semantiques": {
        "service_llm": {"interrogation": {"base": "", "base_env": "GEOOCR_LLM_BASE", "cle_env": "GEOMIND_LLM_API_KEY",
                                     "limites": {"par_minute": 300, "par_jour": None, "paralleles": 6, "delai_s": 120},
                                     "modeles": {"embeddings": {"id": "bge-m3", "dimension": 1024, "lot": 64},
                                                 "llm": {"id": "gemma-4-31b-it"},
                                                 "rerank": {"id": "bge-reranker-v2-m3"}}},
                   "constat": "modeles listes par GET /v1/models le 2026-12-17 : bge-m3 (embeddings, contexte 8192), bge-reranker-v2-m3, "
                              "gemma-4-31b-it, gpt-oss-120b, deepseek-v4-flash-0731, ministral-3-8b-instruct-2512, lightonocr-3-4b, whisper-large-v3",
                   "limites_mesurees": "en-tetes de l'API le 2026-12-17 : x-ratelimit-limit-requests 500, reset 1m0s (500 requetes par "
                                       "MINUTE) ; lot d'embeddings de 64 au plus (HTTP 413 au-dela) ; aucune limite journaliere annoncee. "
                                       "Les 500/jour et 10/min d'un client (DAILY_LIMIT, MINUTE_LIMIT) sont des valeurs par "
                                       "defaut de son code, pas des limites d'ServiceLlm",
                   "note": "cle partageable : geomind se tient a 300 requetes par minute (marge) ; le compteur "
                           "journalier (cache/service_llm_quota.json) reste tenu pour information"},
        "regle": "un espace vectoriel = (fournisseur, modele, dimension) ; aucun repli silencieux vers un autre fournisseur ; les vecteurs "
                 "sont mis en cache par (espace, empreinte du texte) : seuls les textes nouveaux ou modifies sont revectorises"},
    "graphe_semantique": {
        "noeuds": [
            {"ensemble": "c.classes", "nom": "libelle", "texte": "{libelle} ({noeud})",
             "nettoyage": [["\\((bdtopo|osm|insee|bpe)[:]", "("], ["[_/=:]", " "]]},
            {"ensemble": "c.grammaire_noms", "nom": "tete", "texte": "{tete} : {exemples}"},
            {"ensemble": "c.predicats_textuels", "nom": "expression", "texte": "{expression}"},
            {"ensemble": "c.cles_de_lecture", "nom": "signatures", "texte": "{signatures} : {classe}"},
            {"ensemble": "c.patrons", "nom": "signature", "filtre": "documents >= 2", "texte": "{signature}"}],
        "nettoyage_commun": [["\\bNOM\\b|\\{[A-Z]\\}", "X"], ["\\b(compose|contexte|gabarit):", ""], [" -> ", " ; "],
                             ["\\[ponct:([^\\]]*)\\]", "\\1"], ["\\[trait_union\\]", "-"], ["#", ""]],
        "contenu_min": "[^\\W\\d_]{3,}",
        "texte_effet": "le texte vectorise est le CONTENU de l'objet (pas de gabarit de phrase commun, qui ecrase les ecarts) ; le type "
                       "reste dans l'espace du noeud ; un noeud sans mot de 3 lettres hors X (ponctuation, connecteur seul) n'est pas "
                       "vectorise : il serait proche de tout",
        "identite": "espace et cle des noeuds : identite declaree de chaque ensemble (jamais repetee ici)",
        "aretes": "sous-tables declarees de role arete des ensembles du graphe (source et cible : espace et champ declares)",
        "texte_max": 600,
        "effet": "le texte de description est ce qui est vectorise : il dit en clair ce qu'est l'objet ; son empreinte decide de la "
                 "revectorisation"},
    "propositions": {
        "expression_de_predicat": {"occurrences_min": 3, "documents_min": 2, "part_objet_lu_min": 0.3},
        "proposeurs_compiles": {"voisinage_vectoriel": "c.voisinages", "sens_d_expression@1": "c.sens_expressions",
                                "effet": "les entrees du journal de ces proposeurs sont des traces des premiers essais : la version "
                                         "compilee fait foi, elles sont ignorees"},
        "voisinage": {"familles": ["contexte"], "score_min": 0.8, "ecart_min": 0.03, "exclure": "[,;:()\\[\\]]",
                      "effet": "proposeur sans LLM : un patron proche (cosinus, espace vectoriel de c.vecteurs) d'une expression declaree, "
                               "et nettement plus proche de ce predicat que du suivant, est propose comme expression de ce predicat"},
        "effet": "une proposition (LLM, Claude, humain) n'est jamais un fait : corroboree par le corpus (ou un echantillon juge, ou "
                 "la geometrie), puis validee dans le journal, elle est promue en declaration ; provenance obligatoire (fournisseur, "
                 "modele, dimension des embeddings, version du prompt, empreinte du dossier)"},
    "sequences": {
        "marqueurs": {"annee": r"\b(1[89]|20)\d{2}\b",
                      "mesure": r"\b\d+([.,]\d+)?\s?(km|m|ha|km2|km²|m2|m²|m3|m³|mm|cm|%|€|k€|m€|hab\.?|habitants|logements|emplois|v[ée]h(icules)?\s?/\s?j(our)?)(?![\w])",
                      "puce": r"^\s*([-•–▪●■◦*]|\d+[.)]|[a-z][.)])\s"},
        "indices_de_role": ["citation_locale", "adresse_editeur"],
        "motifs_de_passage": ["sommaire", "affiliation", "citation", "legende"],
        "n_max": 3, "largeur_contexte": 2,
        "occurrences_min": 20, "documents_min": 5,
        "contexte_occurrences_min": 20,
        "test": {"part_documents_tenus_a_l_ecart": 0.2, "graine": 13},
        "parcours": {"fonctions_de_lieu": {"territoire_etude": "etude", "site": "etude", "exemple": "comparaison",
                                           "mention": "contexte", "enumeration": "contexte"},
                     "fonctions_de_passage": {"sommaire": "sommaire", "glossaire": "glossaire", "bibliographie": "bibliographie",
                                              "citation": "bibliographie", "annexe": "annexe", "edition": "edition",
                                              "affiliation": "edition"},
                     "priorite": ["etude", "comparaison", "contexte"], "lissage_passages": 3,
                     "effet": "parcours d'un document : la suite des fonctions de ses passages ; les lieux sans fonction "
                              "geographique (acteur, affiliation, credit, illustration, entete) et les passages sans lieu ne "
                              "coupent pas un segment ; un segment d'un passage entre deux segments de meme fonction y est fondu"},
        "relations": {"coordination": r" (et|ou|ni|mais|puis|ainsi que|de meme que|tandis que|alors que|contrairement a) ",
                      "effet_coordination": "un lieu separe de l'expression par une coordination appartient a une autre "
                                            "proposition (« Draguignan et sur la commune de Chateaudouble », « Etretat et a "
                                            "l'est de Fecamp ») : il n'est pas le sujet",
                      "interpose": r"\b((a|n|d|e)-?\d+[a-z]?|m-?\d{2,}|(rn|rd|cd|ex)\s?-?\d+[a-z]?)\b",
                      "effet_interpose": "un code de route non lu comme lieu entre le lieu et l'expression est le vrai sujet "
                                         "(« Orleans RN 143 entre Tours et Chateauroux », tableaux d'itineraires) : le lieu "
                                         "qui precede n'est pas le sujet ; une lettre seule doit etre collee au numero (A86, N79), car « a 50 km » "
                                         "normalise donnerait « a 50 » ; M (route metropolitaine, M6007) demande deux chiffres, pas « m2 »",
                      "familles_ponctuelles": ["pr", "voie", "transport"],
                      "predicats_sans_point_etendu": ["dans", "intersecte", "contact", "proximite", "distance_enoncee", "direction", "entre"],
                      "effet": "un lieu etendu (cours d'eau, route, zone) represente par un seul point ne verifie ni ne contredit "
                               "aucune relation : non_verifiable (representation_ponctuelle) ; mesure : « A21 sur la commune de Rieulay », "
                               "« RN 6 a l'est de Lyon » contredites a tort par un point de la route"},
        "effet": "l'enchainement des motifs reconnus porte du sens a trois echelles : entre motifs (L R L = relation enoncee "
                 "entre lieux), dans le passage (forme -> fonction du passage et role des lieux), dans le document (suite des "
                 "fonctions = parcours ; un changement de fonction = une coupure de sens). Les enchainements appris sont un "
                 "savoir sans identifiant de document ; sequences, relations et parcours restent dans l'espace",
        "source": "concept pose par l'utilisateur le 2026-12-19 (structure d'enchainement des regex = sens du paragraphe et du doc)"},
    "relations_enoncees": {
        "verification": {"dans": "dans", "traverse": "intersecte", "a_cheval_sur": "intersecte", "touche": "contact",
                         "le_long_de": "proximite", "rive": "proximite", "proche_de": "proximite", "face_a": "proximite",
                         "relief": "proximite", "a_l_intersection_de": "contact", "a_moins_de": "distance_enoncee",
                         "direction": "direction", "entre": "entre"},
        "tolerance_m": 10, "contact_m": 100, "proche_m": 500, "part_dans_min": 0.5, "distance_enoncee_marge": 1.25,
        "direction_demi_secteur_deg": 67.5, "entre_couloir_part": 0.25, "fenetre_sujet": 120,
        "effet": "une expression de relation (c.predicats_textuels) lue entre deux resultats est verifiee sur leurs geometries "
                 "reelles ; un candidat encore ambigu qui verifie la relation avec un resultat etabli recoit l'appui "
                 "geo:relation_enoncee ; amont/aval et PR ne sont pas verifies (sens d'ecoulement, referentiel routier)"},
    "cles_de_lecture": {"documents_min": 5, "part_succes_min": 0.75, "part_classe_min": 0.6, "tete_longueur_min": 3, "tetes_exclues": [],
                        "connecteurs": {"de": ["de", "du", "des", "d"], "a": ["a", "au", "aux"]},
                        "articles_contractes": {"du": "le", "des": "les", "au": "le", "aux": "les"},
                        "familles": {"commune": ["commune"], "territoire": ["territoire"], "toponymie": ["toponymie"]},
                        "classes_declarees": {"hydro": ["toponymie:Cours d'eau", "toponymie:Plan d'eau", "toponymie:Détail hydrographique"]},
                        "cles_declarees": [{"tetes": ["crue", "crues", "berge", "berges", "rive", "rives", "lit", "bassin", "versant", "embouchure",
                                                      "estuaire", "affluent", "affluents", "confluence", "confluent", "delta", "etiage", "debit",
                                                      "source", "sources", "meandre", "meandres", "vallee", "riverains", "ripisylve"],
                                            "connecteur": "de", "classe": "hydro",
                                            "effet": "« crues du Gapeau », « berges de l'Huveaune » : le nom est un cours d'eau ou un plan d'eau ; "
                                                     "l'article contracte est restitue (du = de le) ; sans candidat de cette classe, la cle ne fait rien"}],
                        "mots_max": 4, "formes_courtes_max": 12, "population_ville_dominante": 50000,
                        "abreviations": {"st": "saint", "ste": "sainte", "sts": "saints", "stes": "saintes"}, "part_classe_pour_restreindre_min": 0.95, "raisons_repechables": ["mot_courant", "homonyme_exterieur", "commune_hors_territoire", "sans_candidat"],
                        "effet": "un patron de contexte fort du plan (tete + connecteur, succes et classe dominante) devient une cle de lecture : "
                                 "il restitue l'article contracte (du = de le), repeche ou restreint la mention a la classe attendue, "
                                 "cherchee dans le referentiel entier de la classe (generique)"},
    "patrons": {"gabarit_repetitions_min": 3, "traits_caracteristiques": 8, "liens_max_par_document": 5, "similarite_min": 0.15,
                "effet": "patrons generiques (codes et nombres masques, aucune reference a un territoire) : compose, contexte, gabarit ; "
                         "un enchainement de patrons est un patron ; l'empreinte d'analyse d'un document = ses patrons et "
                         "enchainements ponderes par leur rarete (tf-idf), simhash ; liens entre documents par similarite d'empreinte"},
    "convergence": {
        "territoire_communal": {"part_principale": 0.2, "part_territoire_connu": 0.3},
        "communes_voisines_marge_m": 50, "voisinage_m": 3000, "lien_de_nom_m": 6000, "meme_lieu_m": 1500,
        "candidats_max": 50, "candidats_max_reprise": 500, "iterations_max": 4,
        "poids": {"geo:commune_principale": 1.0, "geo:commune_mentionnee": 0.5, "geo:commune_voisine": 0.5,
                  "geo:voisin_du_passage": 1.0, "geo:commune_du_passage": 1.0, "geo:lien_constate": 1.0, "nom:lien_de_nom_autre_chemin": 1.0, "nom:lien_de_nom_variante": 0.5,
                  "nom:sources_concordantes": 0.5, "id:meme_objet": 0.5,
                  "geo:relation_enoncee": 1.0,
                  "classe:patron": 0.5, "classe:profil_document": 0.5, "classe:voisins_passage": 0.5},
        "appuis_de_classe": {"effet": "seconde passe seulement (c.convergence_relue, appris de c.patrons de la premiere) et seulement "
                                      "pour departager des candidats de classes differentes : classe:patron = la classe est celle que "
                                      "la signature du compose trouve d'habitude dans le corpus ; classe:profil_document = la classe est "
                                      "frequente parmi les lieux etablis du document (hors la designation jugee) ; "
                                      "classe:voisins_passage = la classe est la plus representee parmi les lieux etablis du passage",
                             "actif": False,
                             "effet_actif": "desactive le 2026-12-18 : mesure defavorable (autant de pire que de mieux ; "
                                            "fait sortir de l'ambiguite des mentions sans bon candidat)",
                             "documents_min_patron": 5, "part_min_patron": 0.5, "observations_min_profil": 10,
                             "part_min_profil": 0.3, "voisins_min": 2},
        "seuil_confirme": 1.0, "marge": 0.5, "lien_constate_tolerance_m": 10, "lien_constate_surface_max_m2": 5000000,
        "lien_constate_longueur_max_m": 20000,
        "liens_constates": {"predicats": ["dans", "traverse", "a_cheval_sur", "touche", "proche_de"], "tolerance_m": 10,
                            "requetes_geometrie_max_par_document": 400,
                            "effet": "une fois les resultats remontes, leurs liens se constatent sur leurs geometries reelles (couche que "
                                     "designe la classe) ; un candidat en relation topologique avec un resultat etabli d'une autre "
                                     "designation en recoit un appui ; proche_de prend la distance du registre des predicats"},
        "reprise": {"raisons": ["mot_courant", "homonyme_exterieur"], "score_min": 2.0},
        "effet": "une proposition vaut par ce qui la recoupe : relations geographiques (commune du document par inclusion du point dans le "
                 "polygone, commune voisine, voisinage des autres resultats du passage), informelles des referentiels (un nom contient "
                 "l'autre a proximite, meme nom dans deux sources au meme endroit) et textuelles (forme incluse dans un objet compose "
                 "resolu : rattachee) ; l'identifiant commun n'est qu'une indication (poids 0,5). Le territoire communal etabli sert de "
                 "cle de lecture : une forme ecartee (mot courant, homonyme) est reprise si un objet du territoire la porte et que "
                 "d'autres resultats la recoupent ; sans aucun appui dans un territoire connu, une proposition est infirmee. On itere "
                 "jusqu'a stabilite."},
    "grammaire_interrogee": {
        "livrables_min": 2, "part_livrables_min": 0.0025, "fils": 4,
                             "effet_part_livrables_min": "une candidate doit etre vue dans part_livrables_min des livrables lus (2 sur 803 au "
                                                         "pilote) : le nombre de requetes suit le corpus, pas sa taille au carre",
                             "lettres_min": 3, "echantillon": 200, "echantillon_pages": 4, "tete_total_min": 20,
        "part_minuscule_min": 0.5, "part_connectee_min": 0.5, "part_classe_min": 0.2,
        "classes_non_informatives": ["Lieu-dit non habité", "Lieu-dit habité", "Itineraire autre"],
        "part_en_tete_min_organisme": 0.5, "categories_juridiques_publiques": ["4", "7"],
        "prepositions": ["a", "au", "aux", "en", "dans", "sur", "sous", "par", "pour", "vers", "de", "du", "des", "d", "l", "le", "la", "les"],
        "determinants": ["un", "une", "ce", "cet", "cette", "son", "sa", "ses", "leur", "leurs"],
        "mots_outils": ["dans", "sur", "sous", "par", "pour", "avec", "sans", "vers", "chez", "entre", "depuis", "pendant", "selon", "contre",
                        "que", "qui", "quoi", "dont", "celle", "celles", "celui", "ceux", "cette", "ces", "son", "sa", "ses", "leur", "leurs",
                        "notre", "votre", "comme", "mais", "donc", "car", "ainsi", "aussi", "plus", "moins", "tres", "tout", "tous", "toute", "toutes",
                        "est", "sont", "ont", "etait", "etre", "avoir", "fait", "faire", "ete", "une", "des", "aux", "cas"],
        "effet": "le corpus propose les tetes (mot devant un nom propre), les services disent ce qu'elles sont ; mots outils : classe grammaticale fermee. "
                  "Tete de lieu : ecrite en minuscule au fil du texte (un nom propre ne l'est pas), au moins tete_total_min noms en France, et soit "
                  "nommant ses objets avec un connecteur comme le corpus (part_connectee_min ; « l'ensemble de » n'est pas « Ensemble scolaire X ») et "
                  "avec une classe informative non negligeable ; echantillon trie par nom et etale sur echantillon_pages pages (le tri par cleabs "
                  "range par classe). Mot de predicat (indicateur seulement) : premier mot "
                  "lexical d'une expression declaree ; « au sud de » et « au carrefour de » ont la meme syntaxe, la BD TOPO tranche. Organisme : categorie juridique publique (4, 7) lue chez nous, le filtre "
                  "est_service_public du service n'etant pas strict"},
    "majuscule": {"exige_majuscule": True, "debut_de_phrase_ne_compte_pas_pour_un_mot_seul": True},
    "mots_courants": {"ratio_minuscule_sur_majuscule": 2.0, "mots_significatifs_max": 1,
                      "termes_techniques": ["Lambert", "Mercator", "WGS", "RGF", "NGF", "UTM", "IGN69", "Gauss"],
                      "effet_termes_techniques": "systemes de reference et de projection : toujours en majuscule, jamais des lieux "
                                                 "(Lambert 93 n'est pas le hameau Lambert)"},
    "homonymes": {"population_ville_dominante": 50000, "priorite": ["commune_du_territoire", "epci", "toponyme_local"],
                  "ville_dominante_hors_territoire": True,
                  "effet_hors_territoire": "une commune nommee hors du territoire du document est rejetee (homonymie), sauf une ville "
                                           "dominante (population_ville_dominante) au nom unique en France : retenue, categorie "
                                           "commune_hors_territoire ; un nom fait de seules initiales est un sigle, jamais lu comme lieu"},
    "prenoms": {"seuil_naissances": 100, "garde_article": True},
    "personnes": {
        "effet": "une mention de nom lue dans un nom de personne (prenom, initiale ou civilite juste avant ; « NOM, Prenom » ; "
                 "« Nom, J.-P. ») est rejetee a la lecture (raison personne:<indice>) : elle n'atteint ni la convergence ni la carte",
        "fenetre": 60,
        "civilite_avant": r"\b(M\.|Mme|Mmes|MM\.|Mlle|Mr|Dr|Pr|Me|Mgr)[ \t\u00a0]+$",
        "initiale": r"[A-Z]\.(?:-[A-Z]\.)?",
        "adresse_apres": r"[ \t\u00a0,]*\(?\d{5}\b",
        "sigle_avant": r"(?:[A-Z]\.){2,}[ \t\u00a0]*$",
        "initiales_exclues": ["J.-C."],
        "initiales_apres": r",[ \t\u00a0]*[A-Z]\.(?:[ \t\u00a0]*-?[ \t\u00a0]*[A-Z]\.){0,2}(?=[\s,;:()]|$)",
        "tetes_eponymes": ["lycee", "college", "ecole", "stade", "hopital", "gymnase", "salle", "residence", "cite", "fondation",
                           "musee", "theatre", "centre", "espace", "maison", "institut", "universite", "station", "gare", "pont",
                           "port", "tunnel", "parc", "jardin", "square", "quai", "rue", "avenue", "boulevard", "bd", "av", "place",
                           "allee", "impasse", "chemin", "cours", "promenade", "rond point", "groupe scolaire", "creche", "piscine",
                           "halle", "bibliotheque", "mediatheque", "clinique", "ehpad", "caserne", "bassin", "barrage"],
        "mots_saints": ["saint", "sainte", "st", "ste", "san", "santa", "notre"]},
    "organismes": {"prefixes": ["cerema", "dir", "dreal", "ddtm", "ddt", "dreets", "sncf", "edf", "rte", "enedis", "grdf",
                                "ademe", "onf", "ofb", "brgm", "inrae", "ifremer", "cnrs", "ird", "port autonome",
                                "grand port maritime", "conseil departemental", "conseil regional", "agence de l eau", "vnf",
                                "irstea", "meteo france", "setra", "certu", "cete"]},
    "pays": ["France", "Europe", "Italie", "Espagne", "Allemagne", "Belgique", "Suisse", "Angleterre", "Royaume-Uni", "Portugal",
             "Maroc", "Algérie", "Tunisie", "Afrique", "Asie", "Amérique", "Méditerranée", "Monaco", "Pays-Bas", "Grèce"],
    "communes_ignorees_territoire": {"longueur_min": 4, "variante_sans_article_initial": {"mots_restants_min": 2}},
    "territoire": {"poids_titre": 5, "local": {"part_min": 0.5, "mentions_min": 3, "part_min_si_titre": 0.3},
                   "multi": {"mentions_min": 3, "effet": "des departements recoupes (departements_du_territoire), aucun majoritaire : "
                                                         "le document se lit dans chacun"},
                   "statuts_lus": ["local", "multi", "national", "indetermine"],
                   "sujet_corpus": {"exclut_subject_source": "geomind",
                                       "effet": "le sujet ecrit par l'import geomind dans corpus n'est jamais relu comme preuve de territoire"},
                   "national_et_indetermine": {"departements": "communes nommees sans ambiguite + sujet du corpus",
                       "commune_sure": {"population_min": 2000, "population_min_si_nom_local_ailleurs": 20000,
                                        "effet": "nom unique en France, commune d'au moins 2 000 habitants, et d'au moins 20 000 si le "
                                                 "nom designe aussi un lieu non communal (Saone, Vieux-Port) ; mesure 2026-12-18 sur 3 "
                                                 "guides nationaux : ecarte Grand, Saone, Vieux-Port, Sotteville (forme courte), Baule"},
                       "effet": "un document national ou indetermine se lit dans les departements des communes qu'il nomme et qui sont "
                                "uniques en France (Lyon, Rouen), et de son sujet du corpus ; sans eux, seules les villes dominantes "
                                "au nom unique sont lues (commune_hors_territoire) ; decision mainteneur 2026-12-18 : tout le corpus"},
                   "departements_du_territoire": {"part_min": 0.1, "corroboration": {
                       "une_commune_suffit": True, "formes_distinctes_min": 2,
                       "effet": "un departement n'entre dans le territoire que s'il est recoupe : une commune nommee, ou deux formes distinctes "
                                "(« au Nord du chenal » seul ne fait pas du Nord un territoire du document) ; une forme incluse dans une "
                                "forme plus longue (Rhone dans Bouches-du-Rhone, Croix dans Croix-Sainte) lui est rattachee et ne compte pas seule"}},
                   "prenoms_exclus_pour_un_nom_d_un_mot": True,
                   "priorite_lecture_locale": {"part_pressentie_min": 0.3,
                                               "effet": "au second passage, un nom de commune exterieure qui est aussi un toponyme local du territoire pressenti ne compte plus pour l'exterieur"}},
    "identite_position_libelle": {"marge_m": 200},
    "tolerance": {"formule": "max(precision_a, precision_b) + marge_predicat",
                  "marges_m": {"intersecte": 2, "dans": 0, "a_moins_de": 0}, "a_moins_de_arbre_voie_m": 25},
    "grammaire_noms": {"connecteurs": ["de la", "de l", "des", "du", "de", "d", "la", "le", "les", "l", "a la", "a l", "au", "aux", "sur", "en"],
                       "tete_occurrences_min": 3, "tete_part_interne_max": 0.5, "commune_en_tete_occurrences_min": 20, "interne_occurrences_min_pour_juger": 10, "part_apres_connecteur_min": 0.5,
                       "part_final_ou_connecteur_min": 0.5, "connecteur_part_min": 0.02, "natures_max_par_tete": 5,
                       "tetes_du_lexique_des_classes": False, "lexique_part_interne_max_abs": 5, "departements_min": 2, "specifiques_seul_departement_min": 30,
                       "mots_grammaticaux": ["par", "dans", "sur", "sous", "pour", "avec", "sans", "en", "entre", "vers", "chez", "contre",
                                             "depuis", "pendant", "selon", "et", "ou", "mais", "donc", "car", "comme", "aupres", "dela",
                                             "but", "bien", "tres", "plus", "moins", "ainsi", "aussi", "apres", "avant", "au", "aux",
                                             "du", "des", "les", "une", "un", "ce", "cette", "ces", "son", "sa", "ses", "leur", "qui",
                                             "que", "dont"],
                       "effet_departements": "les seuils se jugent dans chaque departement (memes regles que le pilote 13) ; une tete est un "
                                             "usage commun a departements_min departements au moins : un mot propre a un seul departement "
                                             "(garlaban, vaccares, arsene) est un nom, pas une tete ; les tetes regionales (hent, chjassu, "
                                             "puech) restent ; une tete d'un seul departement est gardee si elle forme au moins specifiques_seul_departement_min noms "
                                             "distincts (gaudre)",
                       "effet": "une tete de nom est un premier mot que les referentiels emploient pour former des noms ; a l'interieur d'un nom, un mot de classe suit un connecteur et finit le nom ou precede un connecteur (avenue de la gare), un composant de nom suit directement un mot (rue saint jean) ou precede un nom (chemin du grand pin) ; les tetes venues du seul lexique des classes exigent un connecteur"},
    "composition": {"specifique_mots_max": 6, "specifique_sans_ancre_mots_max": 3, "specifique_exige_majuscule": True, "mots_supplementaires_max": 2,
                    "variantes_article": {"les": "des", "le": "du", "la": "de la", "l": "de l"},
                    "raccourci_mots_significatifs_min": 2,
                    "abreviations": {"ech": "echangeur", "av": "avenue", "bd": "boulevard", "bld": "boulevard", "ch": "chemin", "che": "chemin",
                                     "rte": "route", "imp": "impasse", "pl": "place", "all": "allee", "sq": "square", "crs": "cours",
                                     "qu": "quai", "res": "residence", "lot": "lotissement", "zi": "zone", "za": "zone", "rd": "route"},
                    "abreviations_dans_le_nom": {"st": "saint", "ste": "sainte", "sts": "saints", "ndame": "notre dame"},
                    "effet": "tete + connecteur + specifique en majuscule ; reference si le gazetteer porte ce nom (exact, ou tete identique et au plus 2 mots en plus), sinon objet compose ancre sur le specifique ; les mots en plus ne sont admis que s'ils forment ensemble un nom de commune (gare de Marseille Saint-Charles) ; le specifique se raccourcit librement pour un nom exact, et pour une ancre seulement s'il garde 2 mots significatifs ; une tete precedee d'un article ne coupe pas le nom (Berre-l'Etang) ; une commune hors 13 n'est ancre que si son departement est du territoire du document"},
    "classes_exclues": {"valeurs": ["autre", "sans objet", "indifferencie", "indifférencié"],
                        "prefixes_preset": ["type/", "address", "point", "line", "area", "relation", "@"]},
}


def P(id_, famille, signature, implementation, expressions, parametres=None, incertitude="faible"):
    return {"id": id_, "famille": famille, "signature": signature, "parametres": parametres or {},
            "implementation": implementation, "expressions": expressions, "incertitude_par_defaut": incertitude}


PREDICATS = [
    P("dans", "topologique", ["objet", "surface"], "within(a, buffer(b, tolerance))",
      ["sur la commune de {X}", "sur le territoire de {X}", "au sein de {X}", "à l'intérieur de {X}", "dans le périmètre de {X}",
       "dans le quartier de {X}", "dans le secteur de {X}", "sur le site de {X}", "dans la commune de {X}"]),
    P("traverse", "topologique", ["ligne", "objet"], "crosses(a, b)",
      ["traverse {X}", "traversant {X}", "traversent {X}", "franchit {X}", "franchissant {X}", "à la traversée de {X}",
       "en traversée de {X}"]),
    P("touche", "topologique", ["objet", "objet"], "touches(a, buffer(b, tolerance))",
      ["limitrophe de {X}", "limitrophes de {X}", "en limite de {X}", "en bordure de {X}", "riverain de {X}", "riverains de {X}",
       "jouxte {X}", "jouxtant {X}", "attenant à {X}", "contigu à {X}", "adjacent à {X}"]),
    P("a_cheval_sur", "topologique", ["objet", "surface"], "intersects(a, b) and not within(a, b)", ["à cheval sur {X}"]),
    P("proche_de", "metrique", ["objet", "objet"], "distance(a, b) <= d", ["à proximité de {X}", "à proximité immédiate de {X}",
      "près de {X}", "aux abords de {X}", "aux environs de {X}", "non loin de {X}", "dans le voisinage de {X}", "à côté de {X}"],
      parametres={"d_m": 500}, incertitude="forte"),
    P("a_moins_de", "metrique", ["objet", "objet"], "distance(a, b) <= N", ["à {N} m de {X}", "à {N} km de {X}",
      "à {N} mètres de {X}", "à {N} kilomètres de {X}", "à moins de {N} m de {X}", "à moins de {N} km de {X}"]),
    P("direction", "directionnel", ["objet", "objet"], "secteur angulaire de 90 degres centre sur la direction, depuis b",
      ["au nord de {X}", "au sud de {X}", "à l'est de {X}", "à l'ouest de {X}", "au nord-est de {X}", "au nord-ouest de {X}",
       "au sud-est de {X}", "au sud-ouest de {X}"], incertitude="moyenne"),
    P("face_a", "directionnel", ["objet", "objet"], "projection orthogonale sur b", ["face à {X}", "en face de {X}", "au droit de {X}"],
      incertitude="moyenne"),
    P("relief", "directionnel", ["objet", "objet"], "position relative sur le MNT", ["au pied de {X}", "en contrebas de {X}",
      "en surplomb de {X}", "au sommet de {X}", "en crête de {X}"], incertitude="moyenne"),
    P("en_amont_de", "reseau", ["objet", "objet_sur_reseau_hydrographique"], "parcours du reseau vers l'amont depuis la projection de b",
      ["en amont de {X}", "à l'amont de {X}"], parametres={"reseau": "ign.bdtopo.troncon_hydrographique"}, incertitude="moyenne"),
    P("en_aval_de", "reseau", ["objet", "objet_sur_reseau_hydrographique"], "parcours du reseau vers l'aval depuis la projection de b",
      ["en aval de {X}", "à l'aval de {X}"], parametres={"reseau": "ign.bdtopo.troncon_hydrographique"}, incertitude="moyenne"),
    P("rive", "reseau", ["objet", "cours_d_eau"], "cote de b par rapport au sens d'ecoulement", ["en rive droite de {X}",
      "en rive gauche de {X}", "sur les berges de {X}", "sur la rive de {X}"], incertitude="moyenne"),
    P("le_long_de", "reseau", ["objet", "ligne"], "distance(a, b) <= d et recouvrement le long de b",
      ["le long de {X}", "longeant {X}", "longe {X}", "en bord de {X}", "au bord de {X}", "en bordure de la {X}"],
      parametres={"d_m": 100}, incertitude="moyenne"),
    P("au_pr", "reseau", ["objet", "route"], "referencement lineaire PR + abscisse sur la route", ["au PR {N}", "PR {N}",
      "du PR {N} au PR {N}", "entre les PR {N} et {N}"], parametres={"referentiel": "ign.bdtopo.point_de_repere"}),
    P("a_l_intersection_de", "reseau", ["point", "ligne", "ligne"], "intersection(b1, b2)", ["à l'intersection de {X}",
      "au carrefour de {X}", "à l'échangeur de {X}", "au giratoire de {X}", "au rond-point de {X}", "au croisement de {X}"]),
    P("entre", "intervalle", ["objet", "objet", "objet"], "portion de reseau ou zone entre b1 et b2", ["entre {X} et {Y}"],
      incertitude="moyenne"),
]

for d in ENS:
    if d["id"] in NOMS and not d.get("noms"): d["noms"] = [{"champ": NOMS[d["id"]], "role": "principal"}]

# ---------------- geomind et espaces de lecture ----------------
# Un ensemble qui depend (directement ou non) d'une source que geomind ne declare pas -- le corpus d'un espace de lecture --
# appartient a la chaine de lecture : il est ecrit dans l'espace (ecrire_espace.py, qui declare son corpus), jamais ici.
_ids = {e["id"] for e in ENS}
LECTURE_IDS, _change = set(), True
while _change:
    _change = False
    for e in ENS:
        if e["id"] in LECTURE_IDS or e["id"] == "c.descripteurs": continue
        if any(x not in _ids or x in LECTURE_IDS for x in e.get("composition", {}).get("entrees", [])):
            LECTURE_IDS.add(e["id"]); _change = True
LECTURE = [e for e in ENS if e["id"] in LECTURE_IDS]

# Savoirs : appris par un espace sur son corpus, mais generiques (la langue des documents d'amenagement) ; publies dans
# geomind (geomind_pilote.py publier) et lus par le lecteur de textes (lire_texte.py) et la recherche (chercher.py).
# {ensemble de la chaine de lecture: tables publiees}
SAVOIRS = {"c.patrons": [""], "c.cles_de_lecture": [""], "c.grammaire_interrogee": [""], "c.predicats_textuels": ["", ".ancres"],
           "c.lecture": [".mots_courants"], "c.territoire_documents": [".noms_courants"], "c.graphe": ["", ".aretes"], "c.vecteurs": [""],
           "c.enchainements": [""]}


def savoir(e, tables):
    return {"id": e["id"], "titre": e["titre"], "nature": "savoir",
            "savoir": {"tables": tables, "produit_par": "chaine de lecture d'un espace (ecrire_espace.py)",
                       "publication": "geomind_pilote.py publier, lance dans l'espace (GEOMIND_ESPACE)",
                       # regles de lecture avec lesquelles le savoir a ete produit : un lecteur hors espace (lire_texte) les applique
                       "regles": e.get("composition", {}).get("regles", [])},
            "identite": e.get("identite", {}), "geometrie": AUCUNE, "operations": ["chercher"]}


CORPUS_LECTURE = "corpus.documents.source"   # identifiant du corpus dans LECTURE (premier espace) ; lecture_pour le remplace


def lecture_pour(corpus, cible=None):
    """Chaine de lecture d'un espace dont la source du corpus est `corpus`. cible : ne garder que ce dont cet ensemble depend
    (lui compris), sans les savoirs : un espace qui n'apprend pas (un document lu seul) les lit dans geomind. cible peut etre
    une liste : un savoir qui y figure est appris par l'espace (savoirs.DEFINITIONS, pour les publier)."""
    import copy
    L = copy.deepcopy(LECTURE)
    for e in L:
        c = e.get("composition", {})
        if "entrees" in c: c["entrees"] = [corpus if x == CORPUS_LECTURE else x for x in c["entrees"]]
    if cible is None: return L
    cibles = [cible] if isinstance(cible, str) else list(cible)
    par_id, garde, pile = {e["id"]: e for e in L}, set(), list(cibles)
    while pile:
        i = pile.pop()
        # un savoir dont la table principale est publiee (patrons, cles de lecture...) se lit dans geomind ; c.lecture et
        # c.territoire_documents ne publient qu'une table annexe : ils se compilent (avec les savoirs publies, apprend: false)
        if i in garde or i not in par_id or ("" in SAVOIRS.get(i, []) and i not in cibles): continue
        garde.add(i); pile += par_id[i].get("composition", {}).get("entrees", [])
    return [e for e in L if e["id"] in garde]


COEUR = [e for e in ENS if e["id"] not in LECTURE_IDS] + [savoir(e, SAVOIRS[e["id"]]) for e in LECTURE if e["id"] in SAVOIRS]
# c.descripteurs decrit tous les autres ensembles de geomind : il les a tous pour entrees (et se recompile quand l'un change)
for e in COEUR:
    if e["id"] == "c.descripteurs": e["composition"]["entrees"] = sorted(x["id"] for x in COEUR if x["id"] != "c.descripteurs")
# referentiels nommes : une regle par referentiel declare (declarations_referentiels.py)
REGLES.update({nom: d["regle"] for nom, d in DR.REFERENTIELS.items()})
# ingestion documentaire (ingestion/) : diagnostic des pages, rendu en image, OCR et vision par service, repli et cache
CONSIGNE_TRANSCRIPTION = ("Transcris fidelement tout le texte visible de cette page, dans l'ordre de lecture, en Markdown. N'invente rien, ne resume pas, ne commente pas, ne traduis pas. Si la page ne porte aucun texte, ne rends rien.")
CONSIGNE_FIGURES = ("Cette image est une page de document. Releve tous les textes ecrits dans ses cartes, plans, schemas et figures : "
                    "noms de lieux, de routes, de cours d'eau, de quartiers, legendes et titres de la figure. Un texte par ligne, "
                    "ecrit exactement comme sur l'image, sans rien inventer, completer ni corriger, sans commentaire. Ne recopie pas "
                    "les paragraphes de texte courant de la page. Si la page n'a ni carte ni figure, ne rends rien.")
REGLES["ingestion"] = {
    "note": 'ingestion documentaire (ingestion/) : diagnostic des pages, rendu en image, OCR par service avec repli et cache',
    "diagnostic": {'caracteres_min_a4': 100, 'surface_min_a4': 0.25, 'mots_min_qualite': 20, 'part_mots_min': 0.5, 'couverture_figuree': 0.5, 'constat': '100 caracteres par page A4 : seuil du client pour un PDF entier, ramene a la page et a sa surface'},
    "rendu": {'dpi': 200, 'format': 'jpeg', 'qualite': 85, 'constat': 'page A4 a 200 dpi : 1654 x 2339 px, 440 a 575 Ko en JPEG (601072, 2026-12-20)'},
    "ocr": {
        "paralleles": 4, "essais": 3, "attente_s": 5,
        "services": [
            {"nom": "service_llm", "base": "", "base_env": "GEOOCR_LLM_BASE", "cle_env": "GEOMIND_LLM_API_KEY", "modele": "lightonocr-3-4b", "consigne": None,
             "jetons_max": 4096, "delai_s": 120, "par_minute": 120,
             "constat": 'OCR : page de texte en 2,8 a 3,4 s, Markdown, tableaux compris (601072 p. 5 et 11, 13056 PADD) ; saute les cartes'},
            {"nom": "service_llm", "base": "", "base_env": "GEOOCR_LLM_BASE", "cle_env": "GEOMIND_LLM_API_KEY", "modele": "gemma-4-31b-it",
             "consigne": CONSIGNE_TRANSCRIPTION, "jetons_max": 4096, "delai_s": 180, "par_minute": 60,
             "constat": 'repli : modele de vision, lit aussi les textes des cartes (page de carte du 13056 en 3,0 s)'},
            {"nom": "service_vlm", "base": "", "base_env": "GEOOCR_VLM_BASE", "cle_env": "GEOOCR_VLM_API_KEY", "modele": "Qwen/Qwen2.5-VL-7B-Instruct",
             "consigne": CONSIGNE_TRANSCRIPTION, "jetons_max": 4096, "delai_s": 180, "par_minute": 30,
             "constat": 'non mesure : cle refusee (401) le 2026-12-20 ; modele de vision du client'}]},
    "vision": {
        "effet": "les textes des cartes et figures d'une page, transcrits par un modele de vision, forment un passage de role figure ; "
                 "le moteur les lit comme le reste, et un lieu n'en sort que s'il se resout dans un referentiel",
        "selection": {"images_signalees_par_ocr": 1, "couverture_images_min": 0.5, "traits_min": 500,
                      "effet": "page passee a l'OCR : le modele y a signale une image qu'il n'a pas transcrite ; page a couche "
                               "texte : ses images couvrent la moitie de la page, ou ses traits vectoriels dessinent un plan"},
        "longueur_max_ligne": 120, "separateur": " · ",
        "separateur_note": "ni fin de phrase pour la lecture (geomind_pilote.debut_de_phrase), ni separateur d'enumeration (routes, "
                           "roles_lieux) : avec « ; », chaque texte d'une carte ouvrait une phrase, et un nom d'un seul mot "
                           "(Saliers, Raphele, Gageron) etait ecarte par la regle des majuscules ; avec « , », « RD 50, 0, 3 » "
                           "se lirait comme une enumeration de routes",
        "commentaires": {"motifs": [r"(?i)^\(?\s*(?:l['’]image|cette (?:image|page)|la page|il n['’]y a|aucun(?:e)?\b|voici\b)"],
                         "effet": "une ligne ou le modele commente au lieu de transcrire est ecartee (13004 : « L'image ne "
                                  "contient ni carte, ni plan, ni schema, ni figure »)"},
        "fins_refusees": {"fins": ["length"],
                          "effet": "une reponse coupee par la limite de jetons est refusee en entier : sur les essais, c'est une "
                                   "generation en boucle qui invente des textes (601072 p. 14 : « Plan National pour la Culture, "
                                   "pour le Sport... », absents de la page)"},
        "paralleles": 2, "essais": 4, "attente_s": 20,
        "debit_note": "ServiceLlm a refuse 5 pages de 13004 en HTTP 429 avec 4 appels paralleles a 60 par minute : 2 paralleles, "
                      "20 par minute, 4 essais espaces de 20, 40 puis 60 s",
        "services": [
            {"nom": "service_llm", "base": "", "base_env": "GEOOCR_LLM_BASE", "cle_env": "GEOMIND_LLM_API_KEY", "modele": "gemma-4-31b-it",
             "consigne": CONSIGNE_FIGURES, "jetons_max": 2048, "delai_s": 180, "par_minute": 20,
             "constat": "a mesurer (L3)"},
            {"nom": "service_vlm", "base": "", "base_env": "GEOOCR_VLM_BASE", "cle_env": "GEOOCR_VLM_API_KEY", "modele": "Qwen/Qwen2.5-VL-7B-Instruct",
             "consigne": CONSIGNE_FIGURES, "jetons_max": 2048, "delai_s": 180, "par_minute": 30,
             "constat": "non mesure : cle refusee (401) le 2026-12-20"}]},
}


def ecrire_coeur():
    """Ecrit declarations/ (geomind seul) : les ensembles d'un espace n'y sont pas, les fichiers perimes sont retires."""
    (D / "ensembles").mkdir(parents=True, exist_ok=True)
    for f in (D / "ensembles").glob("*.json"): f.unlink()
    for e in COEUR:
        json.dump(e, open(D / "ensembles" / f"{e['id']}.json", "w"), ensure_ascii=False, indent=1)
    json.dump(REGLES, open(D / "regles.json", "w"), ensure_ascii=False, indent=1)
    json.dump(PREDICATS, open(D / "predicats.json", "w"), ensure_ascii=False, indent=1)
    json.dump({"paquets": DP.PAQUETS, "publication_savoirs": DP.PUBLICATION_SAVOIRS, "exclus": DP.EXCLUS},
              open(D / "paquets.json", "w"), ensure_ascii=False, indent=1)
    print(len(COEUR), "ensembles (dont", len(SAVOIRS), "savoirs),", len(REGLES), "regles,", len(PREDICATS), "predicats,",
          sum(len(p["expressions"]) for p in PREDICATS), "expressions ;", len(LECTURE), "ensembles de chaine de lecture (espaces)")


if __name__ == "__main__":
    ecrire_coeur()

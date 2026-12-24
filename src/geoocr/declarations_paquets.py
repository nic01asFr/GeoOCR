"""Paquets de donnees : ce qu'une installation telecharge au lieu de compiler (declarations/paquets.json).

Un paquet est une liste de fichiers du registre (chemins relatifs a GEOOCR_REGISTRE), construite depuis un registre compile
(geoocr donnees construire) et installee sur une autre machine (geoocr donnees installer). Chaque paquet porte son manifeste :
version, fichiers (octets, sha256), ensembles (empreinte, licence), sources amont (producteur, millesime, licence).

Champs d'une declaration :
- titre, version, requiert (paquets installes avec lui) ;
- ensembles : ensembles dont le paquet porte les index et les manifestes ; installes, ils sont figes (geomind_pilote ne les
  recompile pas : leurs sources brutes ne sont pas sur la machine) ;
- fichiers : motifs (glob) de fichiers du registre hors index (caches, profils de couches) ;
- services_locaux : le paquet porte l'index compile des services locaux (cache/services_locaux), servi cle par cle ;
- licence_par_fichier : licence lue dans chaque fichier JSON (champ), avec les licences acceptees (les autres fichiers restent
  hors du paquet et s'acquierent a la demande) ;
- licence : licence des fichiers hors ensembles (caches de services interroges), avec son producteur ;
- manifestes_seuls : ensembles dont le paquet ne porte que le manifeste (entree declaree, donnees non lues), et pourquoi ;
- licences_admises : ensemble dont la licence declaree (a determiner, variable) ne s'applique pas a son index, et pourquoi ;
- savoirs : le paquet porte des savoirs appris d'un corpus ; sa publication demande la decision de l'espace qui les a appris
  (decision_publication) et le respect de la regle de publication (regles.publication_savoirs).

Mesure (2026-12-20, registre de test, lecture de 3 documents, fichiers ouverts releves par leur date d'acces) : une lecture
ouvre 1,7 Go du registre, tout national (gazetteer, contours, index des services locaux, EPCI) ; la toponymie des departements,
la BPE et les vecteurs ne sont pas lus. Un paquet par departement n'aurait rien a porter pour la lecture : le noyau est
national. Les routes, les transports et les zonages s'acquierent a la demande (une route, un reseau, un zonage lu par un
document) : leurs paquets sont des caches prealables, facultatifs.
"""

LO = "Licence Ouverte 2.0"

PAQUETS = {
    "noyau": {
        "titre": "Referentiels compiles : gazetteer national, communes et territoires, grammaire des noms, services locaux",
        "version": "0.1.0",
        "requiert": [],
        # lus par une lecture (mesure) et entrees des ensembles d'un espace de lecture (espace d'un corpus)
        "ensembles": ["ban.service", "c.anti_lexique_prenoms", "c.classes", "c.communes_france", "c.gazetteer",
                      "c.grammaire_noms", "c.territoires_fr", "dinum.geoapi.departements", "dinum.geoapi.regions",
                      "dinum.geoapi.service", "ign.bdtopo.service", "inpn.patrinat.service", "insee.sirene.service",
                      "sandre.masses_eau.service", "transport.gtfs.service"],
        # contours des EPCI (export), etat des acquisitions par departement, profils des couches BD TOPO
        "fichiers": ["cache/departements/*/epci.parquet", "cache/departements/*/acquis.json", "sources/profil_bdtopo_*.json"],
        "services_locaux": True,
        # licence d'un ensemble admise dans ce paquet, et pourquoi : l'index porte autre chose que les donnees du service
        "licences_admises": {
            "transport.gtfs.service": "index de description du service (requetes, parametres, champs lus) : aucune donnee "
                                      "GTFS ; les reseaux, sous leur licence propre, sont dans le paquet transport"},
    },
    "savoirs": {
        "titre": "Savoirs de lecture appris d'un corpus : cles de lecture, grammaire interrogee, mots courants, predicats",
        "version": "0.2.0",
        "requiert": ["noyau"],
        # les savoirs qu'une lecture ouvre (mesure) ; c.patrons, c.graphe, c.vecteurs, c.enchainements n'y sont pas lus
        "ensembles": ["c.cles_de_lecture", "c.grammaire_interrogee", "c.lecture", "c.predicats_textuels",
                      "c.territoire_documents"],
        # entree declaree d'un ensemble de la lecture, dont les donnees ne sont pas lues : le paquet n'en porte que le manifeste
        "manifestes_seuls": {
            "c.patrons": "entree de c.convergence_relue ; ses donnees ne sont lues que si convergence.appuis_de_classe est "
                         "actif (inactif depuis le 2026-12-18) ; 1,38 million de ses lignes viennent de moins de 5 documents"},
        "fichiers": [],
        # colonnes de diagnostic que la lecture ne lit pas (lire_texte, identites : tete, motif, statut, dans_grammaire) ;
        # le paquet porte la table sans elles
        "colonnes_retirees": {
            "c.grammaire_interrogee": {
                "colonnes": ["sirene_exemples", "bdtopo_classes"],
                "pourquoi": "sirene_exemples : noms d'etablissements SIRENE donnes en exemple, dont des entrepreneurs "
                            "individuels ; bdtopo_classes : diagnostic des classes BD TOPO, en JSON long ; aucune n'est lue "
                            "par la lecture"}},
        # valeurs de texte plus longues que texte_max, jugees une a une : ce ne sont ni des passages ni des titres
        "textes_admis": {
            "c.lecture.mots_courants.parquet:forme": "1 nom d'organisme public (institut national superieur de formation "
                                                      "et de recherche pour l'education des jeunes handicapes...), pas un extrait"},
        # licence declaree « a determiner par livrable » : celle des documents du corpus ; elle ne s'applique pas a ces tables
        "licences_admises": {
            i: "savoir agrege sur le corpus : comptes, formes et tetes vues dans au moins 5 documents distincts, sans "
               "identifiant de document ni passage (regle publication_savoirs) ; publie sous la licence de la decision"
            for i in ["c.cles_de_lecture", "c.grammaire_interrogee", "c.lecture", "c.patrons", "c.predicats_textuels",
                      "c.territoire_documents"]},
        "savoirs": True,
        # decision de l'espace qui a appris ces savoirs (son responsable) : null tant qu'elle n'est pas prise
        "decision_publication": {"le": "2026-12-21", "par": "responsable du corpus d'apprentissage",
                                 "licence": LO,
                                 "portee": "savoirs agreges de ce paquet, sous la regle publication_savoirs",
                                 "corpus": "documents publics consultables sur https://doc.cerema.fr, etat de decembre 2026"},
    },
    "routes": {
        "titre": "Routes numerotees et points de repere deja acquis (BD TOPO), cache prealable",
        "version": "0.1.0",
        "requiert": ["noyau"],
        "ensembles": [],
        "fichiers": ["cache/routes/**/*"],
        "licence": {"licence": LO, "producteur": "IGN", "source": "https://data.geopf.fr/wfs/ows"},
    },
    "transport": {
        "titre": "Reseaux de transport en commun deja acquis (GTFS reduits : lignes, arrets), cache prealable",
        "version": "0.1.0",
        "requiert": ["noyau"],
        "ensembles": [],
        "fichiers": ["cache/transport/jeux.json", "cache/transport/epci_des_communes.json", "cache/transport/reseaux/*.json"],
        "licence": {"licence": LO, "producteur": "transport.data.gouv.fr / geo.api.gouv.fr",
                    "source": "https://transport.data.gouv.fr/api"},
        # chaque reseau porte la licence de son jeu ; sans licence ou sous licence propre, il reste a acquerir a la demande
        "licence_par_fichier": {"motif": "cache/transport/reseaux/*.json", "champ": "licence",
                                "acceptees": {"lov2": LO, "fr-lo": LO, "odc-odbl": "ODbL 1.0"}},
    },
    "zonages": {
        "titre": "Zonages naturels deja acquis (INPN : catalogue par code, contours), cache prealable",
        "version": "0.1.0",
        "requiert": ["noyau"],
        "ensembles": [],
        "fichiers": ["cache/zonages/**/*"],
        "licence": {"licence": LO, "producteur": "PatriNat (OFB, MNHN)", "source": "https://inpn.mnhn.fr"},
    },
    "traces": {
        "titre": "Traces BD TOPO deja acquis (lignes et surfaces des rues, cours d'eau, zones lus), cache prealable",
        "version": "0.1.0",
        "requiert": ["noyau"],
        "ensembles": [],
        # sans lui, un objet lu garde le point du gazetteer (export) : la lecture d'un document n'acquiert pas encore ses traces
        "fichiers": ["cache/traces/traces.jsonl"],
        "licence": {"licence": LO, "producteur": "IGN (BD TOPO)", "source": "https://data.geopf.fr/wfs/ows"},
    },
    "eau": {
        "titre": "Masses d'eau deja acquises (Sandre), cache prealable",
        "version": "0.1.0",
        "requiert": ["noyau"],
        "ensembles": [],
        "fichiers": ["cache/masses_eau/**/*"],
        "licence": {"licence": LO, "producteur": "Sandre (OFB)", "source": "https://www.sandre.eaufrance.fr"},
    },
}

# regle de publication d'un savoir (cadrage, section 12) : un savoir ne se publie que s'il vient d'au moins 5 documents
# distincts et ne porte ni identifiant de document ni passage
PUBLICATION_SAVOIRS = {
    "documents_min": 5,
    "colonnes_de_compte": ["documents", "livrables_corpus", "livrables"],
    "colonnes_interdites": r"^(livrable|livrable_id|document|document_id|doc_id|passage|passage_id|chunk|chunk_id|uri|url|titre)$",
    "texte_max": 120,
    "note": "texte_max : une valeur de texte plus longue que cela peut etre un passage ou un titre de document ; la regle "
            "refuse le paquet plutot que de juger le texte",
}

# jamais dans un paquet publie, quelle que soit la declaration (cadrage, section 9)
EXCLUS = {"motif": r"(^|[/._])dvf([/._]|$)", "raison": "DVF : diffusion des donnees de valeurs foncieres encadree"}

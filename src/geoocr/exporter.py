"""Export d'index geomind vers Grist / Atlas selon le contrat referentiel-table/0.1 (projet Widgets Grist/projects/referentiels).

Usage : python exporter.py <ensemble> [<ensemble> ...] [--limite N]
Pour chaque ensemble exportable (c.descripteurs) : export/<nom>/
  - descripteur.json    : le descripteur (valide contre contrats/referentiel-table.schema.json) ;
  - <table>.csv         : la table, colonnes de l'index gardees telles quelles (+ cle_geomind, + geometrie WKT EPSG:4326) ;
  - reglage_grist.json  : la ligne a poser dans Reglages_referentiels (cle « descripteur:<nom> », valeur = descripteur), comme le widget.
Rien n'est envoye : l'import dans Grist reste un geste de la personne (widget referentiels ou import CSV).
"""
import json, sys
from pathlib import Path

from . import descripteurs as DS
from . import geomind_pilote as GP

args = sys.argv[1:]
limite = None
if "--limite" in args:
    i = args.index("--limite"); limite = int(args[i + 1]); del args[i:i + 2]
ens = GP.charger()[0]
D = GP.lire("c.descripteurs").set_index("ensemble")
for e in args:
    lig = D.loc[e]
    if not lig.exportable:
        print(e, "non exportable :", lig.raison or lig.erreurs_schema); continue
    desc = json.loads(lig.descripteur)
    sortie = GP.REG / "export" / desc["nom"]; sortie.mkdir(parents=True, exist_ok=True)
    df = DS.table_exportee(ens[e], desc, GP.IDX / f"{e}.parquet", limite)
    df.to_csv(sortie / f"{desc['table']}.csv", index=False)
    json.dump(desc, open(sortie / "descripteur.json", "w"), ensure_ascii=False, indent=1)
    json.dump({"table": "Reglages_referentiels", "cle": f"descripteur:{desc['nom']}", "valeur": json.dumps(desc, ensure_ascii=False)},
              open(sortie / "reglage_grist.json", "w"), ensure_ascii=False, indent=1)
    print(e, "->", sortie, len(df), "lignes", "| cle", desc["cle"], "| libelle", desc.get("libelle"), "| geometrie", "geometrie" in desc,
          "|", lig.raison)

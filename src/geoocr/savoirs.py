"""Savoirs : ce qu'un espace a appris de son corpus, publie sans rien de ses documents, puis fusionne entre clients.

Cadrage, section 12 :
- publier : un savoir (une ligne d'un ensemble de savoirs) ne se publie que s'il s'appuie sur au moins `documents_min`
  documents distincts (declarations_paquets.PUBLICATION_SAVOIRS). Il ne porte ni identifiant de document, ni passage, ni
  texte long. Il porte son client d'origine et ses comptes : documents, occurrences, accords et desaccords des jugements des
  personnes (journal de l'espace) ;
- fusionner : les comptes de plusieurs clients s'additionnent. Un savoir sur lequel deux clients se contredisent (valeur
  differente, ou jugements contraires) passe a_juger et n'est pas applique. Un savoir appris ne remplace jamais une regle
  declaree ;
- la fusion rend aussi les tables des ensembles au schema du registre (index/), pretes pour une nouvelle version du paquet
  savoirs : chaque client choisit quand la prendre.

Format d'echange : savoir/0.1 (contrats/savoir-0.1.schema.json), une ligne JSON par savoir dans savoirs.jsonl.gz, et
manifeste.json (clients, versions, regle appliquee, bilan par ensemble).

Colonnes d'un savoir, par ensemble (DEFINITIONS) :
- cle : ce qui identifie le savoir d'un client a l'autre ;
- valeur : ce que le savoir affirme ; deux clients dont les valeurs different se contredisent ;
- sommes : comptes additionnes ; ponderes : parts moyennees, ponderees par un compte ; unions : listes « a | b » reunies ;
  distributions : comptes « etiquette:n | ... » additionnes ; json : comptes JSON additionnes ;
- service : colonnes tirees des services (BD TOPO, SIRENE), identiques pour tout corpus, recalculees par le registre : elles
  ne sont pas publiees ;
- les autres colonnes de la table sont des attributs : la fusion garde celui du client qui a le plus de documents.
"""
import collections, datetime, gzip, hashlib, json, re
from pathlib import Path

import pandas as pd

from . import __version__
from . import espaces as ES
from .chemins import REG

CONTRAT = "savoir/0.1"
SEP = " | "

DEFINITIONS = {
    "c.cles_de_lecture": {
        "table": "", "cle": ["tete", "connecteur"], "valeur": ["classe"], "documents": "documents", "occurrences": "occurrences",
        "sommes": ["documents", "occurrences"], "ponderes": {"part_succes": "occurrences", "part_classe": "occurrences"},
        "unions": ["signatures"], "jugements": "relecture"},
    "c.grammaire_interrogee": {
        "table": "", "cle": ["tete", "forme_interrogee"], "valeur": ["statut", "classe_dominante"],
        "documents": "livrables_corpus", "occurrences": "mentions_corpus",
        "sommes": ["mentions_corpus", "livrables_corpus"], "ponderes": {"part_minuscule": "mentions_corpus"},
        "unions": ["formes_lues"], "json": ["positions_corpus", "connecteurs"],
        "service": ["bdtopo_noms", "bdtopo_echantillon", "part_connectee", "part_classe_dominante", "bdtopo_classes",
                    "bdtopo_voies", "sirene_services_publics", "sirene_part_en_tete", "sirene_exemples", "motif"],
        # sans ses colonnes de service, la table fusionnee ne s'installe pas telle quelle : le registre les recalcule
        "installable": False},
    "c.enchainements": {
        "table": "", "cle": ["nature", "enchainement"], "valeur": ["role_lieu_dominant"], "documents": "documents",
        "occurrences": "occurrences", "sommes": ["occurrences", "documents"],
        "ponderes": {"part_role_lieu": "occurrences", "part_role_passage": "occurrences"},
        "distributions": ["roles_lieux", "roles_passage"],
        # dominant et part recalcules depuis la distribution fusionnee, quand elle existe
        "dominants": {"roles_lieux": ("role_lieu_dominant", "part_role_lieu"),
                      "roles_passage": ("role_passage_dominant", "part_role_passage")}},
    "c.patrons": {
        "table": "", "cle": ["famille", "signature"], "valeur": [], "documents": "documents", "occurrences": "occurrences",
        "sommes": ["documents", "occurrences"], "ponderes": {"part_succes": "occurrences"},
        "distributions": ["recettes_qui_marchent", "classes_trouvees", "suivis_le_plus_souvent_par"]},
}
# savoirs sans compte de documents par ligne : la regle de publication ne peut pas s'y verifier
SANS_COMPTE = {
    "c.predicats_textuels": "compte des occurrences des expressions declarees, sans compte de documents",
    "c.lecture": "mots courants (.mots_courants), sans compte de documents",
    "c.territoire_documents": "noms courants (.noms_courants), sans compte de documents",
    "c.graphe": "graphe du vocabulaire : textes de description, sans compte de documents",
    "c.vecteurs": "vecteurs des textes du graphe",
}


def regle():
    from .declarations_paquets import PUBLICATION_SAVOIRS
    return PUBLICATION_SAVOIRS


def canon(o):
    return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _maintenant():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _natif(v):
    """Valeur JSON d'une cellule (numpy, NA)."""
    if v is None or (isinstance(v, float) and v != v): return None
    if hasattr(v, "item"): return v.item()
    return v


def _elements(v):
    return [x.strip() for x in str(v or "").split("|") if x.strip()]


def _distribution(v):
    """« etiquette:n | ... » -> Counter ; l'etiquette peut contenir « : » (on coupe au dernier)."""
    c = collections.Counter()
    for x in _elements(v):
        e, _, n = x.rpartition(":")
        if e and n.strip().lstrip("-").isdigit(): c[e] += int(n)
    return c


def _ecrire_distribution(c, garder=None):
    items = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))
    return SEP.join(f"{e}:{n}" for e, n in (items[:garder] if garder else items))


# ------------------------------------------------------------------ accords et desaccords tires des jugements
def _accords_par_cle(T):
    """Accords et desaccords des cles de lecture : un jugement d'une personne sur une mention que la relecture a lue par une
    cle compte pour cette cle (juste : accord ; faux : desaccord ; partiel et ambigu ne comptent pas)."""
    from . import journal as JR
    if not JR.FICHIER.exists(): return {}
    par = JR.applicables()
    if not par: return {}
    f = ES.ESPACE / "index" / "c.relecture.parquet"
    if not f.exists(): return {}
    REL = pd.read_parquet(f, columns=["passage", "debut", "fin", "motif", "cle"],
                          filters=[("passage", "in", sorted({k[0] for k in par}))])
    sig = {}
    for t, c, ss in zip(T.tete, T.connecteur, T.signatures):
        for s in _elements(ss): sig[s] = (t, c)
    out = collections.defaultdict(lambda: [0, 0])
    for r in REL.itertuples():
        if not r.cle: continue
        k = sig.get(str(r.cle))
        for e in par.get((int(r.passage), int(r.debut), int(r.fin), str(r.motif)), []):
            if k is None: continue
            if e["verdict"] == "juste": out[k][0] += 1
            elif e["verdict"] == "faux": out[k][1] += 1
    return dict(out)


# ------------------------------------------------------------------ publication
def _colonnes_publiees(d, colonnes):
    return [c for c in colonnes if c not in set(d.get("service", []))]


def _trop_long(valeurs, d, texte_max):
    """Une valeur de texte plus longue que texte_max peut etre un passage ou un titre : le savoir n'est pas publie. Une liste
    (union, distribution) se juge element par element."""
    listes = set(d.get("unions", [])) | set(d.get("distributions", []))
    for c, v in valeurs.items():
        if not isinstance(v, str): continue
        if c in listes:
            if any(len(x) > texte_max for x in _elements(v)): return c
        elif len(v) > texte_max:
            return c
    return None


def publier(dossier_espace=None, vers=None, client=None):
    """Publie les savoirs de l'espace (le courant, ou dossier_espace) : savoirs.jsonl.gz et manifeste.json dans vers (par
    defaut <espace>/export/savoirs). Rend le manifeste."""
    precedent = ES.ESPACE
    if dossier_espace is not None: ES.basculer(Path(dossier_espace))
    try:
        if ES.ESPACE is None: raise RuntimeError("publier : aucun espace (les savoirs s'apprennent dans un espace)")
        if not ES.apprend(): raise RuntimeError("publier : cet espace n'apprend pas (apprend: false), il n'a pas de savoirs propres")
        cfg = ES.config(); client = client or cfg.get("nom") or ES.ESPACE.name
        R = regle(); interdites = re.compile(R["colonnes_interdites"])
        vers = Path(vers or ES.ESPACE / "export" / "savoirs"); vers.mkdir(parents=True, exist_ok=True)
        man = {"contrat": CONTRAT, "client": client, "espace": cfg.get("nom"), "version_geoocr": __version__, "regle": R,
               "publie_le": _maintenant(), "ensembles": {}, "non_publies": dict(SANS_COMPTE)}
        tmp = vers / "savoirs.jsonl.gz.tmp"
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
            for ens, d in DEFINITIONS.items():
                # l'index propre de l'espace seulement : un savoir que l'espace n'a pas appris est celui du registre
                idx = ES.ESPACE / "index"
                fichier = idx / f"{ens}{d['table']}.parquet"
                if not fichier.exists():
                    man["ensembles"][ens] = {"absent": True}; continue
                T = pd.read_parquet(fichier)
                colonnes = _colonnes_publiees(d, list(T.columns))
                bad = [c for c in colonnes if interdites.match(c)]
                if bad: raise ValueError(f"{ens} : colonnes interdites a la publication {bad}")
                acc = _accords_par_cle(T) if d.get("jugements") == "relecture" else {}
                fm = idx / f"{ens}.manifeste.json"
                manifeste = json.loads(fm.read_text()) if fm.exists() else {}
                bilan = collections.Counter()
                assez = T[d["documents"]].fillna(0) >= R["documents_min"]
                if (~assez).sum(): bilan["moins_de_documents_min"] = int((~assez).sum())
                for row in T.loc[assez, colonnes].itertuples(index=False):
                    v = {c: _natif(x) for c, x in zip(colonnes, row)}
                    long_ = _trop_long(v, d, R["texte_max"])
                    if long_:
                        bilan[f"texte_long:{long_}"] += 1; continue
                    cle = {c: v[c] for c in d["cle"]}
                    a, de = acc.get(tuple(cle[c] for c in d["cle"]), (0, 0))
                    comptes = {"documents": int(v[d["documents"]]), "occurrences": int(v.get(d["occurrences"]) or 0),
                               "accords": int(a), "desaccords": int(de)}
                    valeur = {c: v[c] for c in d["valeur"]}
                    s = {"contrat": CONTRAT, "ensemble": ens, "cle": cle, "valeur": valeur,
                         "attributs": {c: x for c, x in v.items() if c not in cle and c not in valeur},
                         "comptes": comptes, "statut": "publie",
                         "clients": [{"client": client, "valeur": valeur, "comptes": comptes}]}
                    f.write(json.dumps(s, ensure_ascii=False) + "\n"); bilan["publies"] += 1
                man["ensembles"][ens] = {"lignes": len(T), **dict(bilan), "colonnes": list(T.columns),
                                         "types": {c: str(t) for c, t in T.dtypes.items()},
                                         "non_publiees": [c for c in T.columns if c not in colonnes],
                                         "accords": sum(x[0] for x in acc.values()), "desaccords": sum(x[1] for x in acc.values()),
                                         "manifeste": manifeste.get("empreinte")}
        tmp.replace(vers / "savoirs.jsonl.gz")
        (vers / "manifeste.json").write_text(json.dumps(man, ensure_ascii=False, indent=1))
        return man
    finally:
        if dossier_espace is not None: ES.basculer(precedent)


def lire_publication(dossier):
    """Savoirs et manifeste d'une publication (ou d'une fusion)."""
    D = Path(dossier)
    man = json.loads((D / "manifeste.json").read_text())
    with gzip.open(D / "savoirs.jsonl.gz", "rt", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()], man


# ------------------------------------------------------------------ fusion
def declares(regles=None):
    """Cles des savoirs que fixe une regle declaree : un savoir appris ne les remplace pas."""
    if regles is None:
        regles = json.loads((REG / "declarations" / "regles.json").read_text()) if (REG / "declarations" / "regles.json").exists() \
            else json.loads((Path(__file__).parent / "declarations" / "regles.json").read_text())
    cl = regles.get("cles_de_lecture", {})
    return {"c.cles_de_lecture": {(t, c["connecteur"]) for c in cl.get("cles_declarees", []) for t in c["tetes"]}}


def contradiction(clients):
    """Raison pour laquelle des clients se contredisent sur un savoir, ou None : valeurs differentes, ou jugements contraires
    (un client a plus d'accords que de desaccords, un autre l'inverse)."""
    valeurs = {canon(c["valeur"]) for c in clients if c["valeur"]}
    if len(valeurs) > 1: return "valeurs differentes"
    pour = {c["client"] for c in clients if c["comptes"]["accords"] > c["comptes"]["desaccords"]}
    contre = {c["client"] for c in clients if c["comptes"]["desaccords"] > c["comptes"]["accords"]}
    if pour and contre and pour != contre: return "jugements contraires"
    return None


def _fusion_attributs(ens, d, lignes):
    """Une ligne au schema de la table, depuis les savoirs de plusieurs clients (meme cle, meme valeur)."""
    base = max(lignes, key=lambda s: s["comptes"]["documents"])
    out = {**base["cle"], **base["valeur"], **base["attributs"]}
    for c in d.get("sommes", []):
        out[c] = sum(int(s["attributs"].get(c, s["cle"].get(c)) or 0) for s in lignes)
    for c, poids in d.get("ponderes", {}).items():
        w = [(float(s["attributs"].get(c) or 0), float(s["attributs"].get(poids) or 0)) for s in lignes]
        tot = sum(p for _, p in w)
        out[c] = round(sum(x * p for x, p in w) / tot, 4) if tot else 0.0
    for c in d.get("unions", []):
        vus = []
        for s in lignes:
            for x in _elements(s["attributs"].get(c)):
                if x not in vus: vus.append(x)
        out[c] = SEP.join(sorted(vus))
    for c in d.get("distributions", []):
        tot = collections.Counter()
        longueurs = [len(_elements(s["attributs"].get(c))) for s in lignes]
        for s in lignes: tot += _distribution(s["attributs"].get(c))
        # une distribution tronquee (les plus frequents seulement) reste tronquee a la meme longueur
        garder = max(longueurs) if c == "suivis_le_plus_souvent_par" else None
        out[c] = _ecrire_distribution(tot, garder)
    for c in d.get("json", []):
        tot = collections.Counter()
        for s in lignes:
            try: tot.update({k: int(v) for k, v in json.loads(s["attributs"].get(c) or "{}").items()})
            except (ValueError, TypeError, AttributeError): pass
        out[c] = json.dumps(dict(sorted(tot.items(), key=lambda kv: -kv[1])), ensure_ascii=False)
    for dist, (dom, part) in d.get("dominants", {}).items():
        tot = _distribution(out.get(dist))
        if tot:
            e, n = sorted(tot.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            out[dom], out[part] = e, round(n / sum(tot.values()), 4)
    return out


def lire_decisions(fichier):
    """Decisions d'une personne sur des savoirs a juger : une ligne JSON {ensemble, cle, valeur, par, decide_le?}."""
    return [json.loads(l) for l in open(fichier, encoding="utf-8") if l.strip()]


def fusionner(publications, vers, regles=None, decisions=None):
    """Fusionne des publications (dossiers savoirs.jsonl.gz + manifeste.json, d'un client ou deja fusionnees) dans vers :
    savoirs.jsonl.gz (tous les savoirs, avec leur statut), a_juger.jsonl, index/<ensemble>.parquet (savoirs appliques, au
    schema du registre) et manifeste.json. decisions : une personne tranche un savoir a juger en choisissant la valeur d'un
    client ({ensemble, cle, valeur, par}) ; il est alors applique avec les comptes des clients de cette valeur (statut
    tranche). Rend le manifeste."""
    vers = Path(vers); (vers / "index").mkdir(parents=True, exist_ok=True)
    D = declares(regles)
    tranche = {(x["ensemble"], canon(x["cle"])): x for x in (decisions or [])}
    groupes, manifestes = collections.defaultdict(list), []
    for p in publications:
        savoirs, man = lire_publication(p)
        manifestes.append(man)
        for s in savoirs: groupes[(s["ensemble"], canon(s["cle"]))].append(s)
    colonnes, types = {}, {}
    for m in manifestes:
        for ens, e in m.get("ensembles", {}).items():
            if e.get("colonnes"):
                colonnes.setdefault(ens, e["colonnes"]); types.setdefault(ens, e.get("types", {}))
    bilan = collections.defaultdict(collections.Counter)
    appliques = collections.defaultdict(list)
    tmp = vers / "savoirs.jsonl.gz.tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f, open(vers / "a_juger.jsonl", "w", encoding="utf-8") as aj:
        for (ens, _), lignes in sorted(groupes.items()):
            d = DEFINITIONS[ens]
            clients = [c for s in lignes for c in s["clients"]]
            noms = sorted({c["client"] for c in clients})
            cle = lignes[0]["cle"]
            comptes = {k: sum(c["comptes"][k] for c in clients) for k in ("documents", "occurrences", "accords", "desaccords")}
            raison = contradiction(clients)
            decision = tranche.get((ens, canon(cle)))
            retenues = lignes
            if tuple(cle[c] for c in d["cle"]) in D.get(ens, set()):
                statut, raison = "regle_declaree", "une regle declaree fixe ce savoir"
            elif raison and decision:
                retenues = [s for s in lignes if canon(s["valeur"]) == canon(decision["valeur"])]
                if retenues:
                    statut = "tranche"
                    raison = f"{raison} ; tranche par {decision.get('par')} : {canon(decision['valeur'])}"
                else:
                    statut, retenues = "a_juger", lignes
                    raison = f"{raison} ; decision sans client de cette valeur"
            elif raison:
                statut = "a_juger"
            else:
                statut = "fusionne" if len(noms) > 1 else "publie"
            if statut in ("fusionne", "publie", "tranche"):
                ligne = _fusion_attributs(ens, d, [{"cle": s["cle"], "valeur": s["valeur"], "attributs": s["attributs"],
                                                     "comptes": s["comptes"]} for s in retenues])
                valeur = {c: ligne[c] for c in d["valeur"]}
                attributs = {c: v for c, v in ligne.items() if c not in cle and c not in valeur}
                appliques[ens].append(ligne)
            else:
                valeur, attributs = lignes[0]["valeur"], lignes[0]["attributs"]
            s = {"contrat": CONTRAT, "ensemble": ens, "cle": cle, "valeur": valeur, "attributs": attributs, "comptes": comptes,
                 "statut": statut, "clients": clients, **({"raison": raison} if raison else {})}
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
            if statut == "a_juger": aj.write(json.dumps(s, ensure_ascii=False) + "\n")
            bilan[ens][statut] += 1
            if len(noms) > 1: bilan[ens]["communs"] += 1
    tmp.replace(vers / "savoirs.jsonl.gz")
    tables = {}
    for ens, lignes in appliques.items():
        d = DEFINITIONS[ens]
        cols = [c for c in colonnes.get(ens, list(lignes[0])) if c not in set(d.get("service", []))]
        T = pd.DataFrame(lignes)[cols]
        for c, t in types.get(ens, {}).items():
            if c in T.columns:
                try: T[c] = T[c].astype(t)
                except (TypeError, ValueError): pass
        T = T.sort_values(d["cle"]).reset_index(drop=True)
        nom = f"{ens}{d['table']}.parquet"
        T.to_parquet(vers / "index" / nom, index=False)
        tables[nom] = {"lignes": len(T), "installable": d.get("installable", True),
                       "sha256": hashlib.sha256((vers / "index" / nom).read_bytes()).hexdigest()}
    man = {"contrat": CONTRAT, "fusion": True, "version_geoocr": __version__, "fusionne_le": _maintenant(),
           "clients": sorted({c for m in manifestes for c in ([m["client"]] if m.get("client") else m.get("clients") or [])}),
           "sources": [{"client": m.get("client"), "clients": m.get("clients"), "publie_le": m.get("publie_le") or m.get("fusionne_le"),
                        "version_geoocr": m.get("version_geoocr")} for m in manifestes],
           "regle": manifestes[0].get("regle") if manifestes else regle(),
           "ensembles": {ens: {**{k: e for k, e in (manifestes[0].get("ensembles", {}).get(ens) or {}).items()
                                  if k in ("colonnes", "types", "non_publiees")}, "bilan": dict(b)} for ens, b in bilan.items()},
           "tables": tables,
           "regles_de_fusion": {"comptes": "additionnes", "contradiction": "valeurs differentes, ou jugements contraires -> a_juger",
                                "regle_declaree": "un savoir appris ne remplace jamais une regle declaree"}}
    (vers / "manifeste.json").write_text(json.dumps(man, ensure_ascii=False, indent=1))
    return man

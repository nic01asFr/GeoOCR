"""Version publique du moteur pour la page : modules que la lecture charge, sans commentaires ni notes de travail.

Les noms propres a un corpus ou a un fournisseur viennent d'un fichier hors depot (termes.local.json) :
{"remplacer": [[motif, texte], ...], "retirer": [mot, ...], "interdits": motif}. Le moteur y perd les mots "retirer" de ses listes.
La construction echoue s'il reste un terme interdit."""
import ast, io, json, re, zipfile

MODULES = """__init__ chemins cles_lecture codes_communes convergence declarations_paquets declarations_referentiels declarations_services
donnees/__init__ donnees/construction ecrire_declarations espaces exporter_geofacts familles_lieux geofacts geomind_pilote grammaire
identites ingestion/__init__ ingestion/couche_texte ingestion/diagnostic ingestion/services ingestion/vision interroger journal lecteur
lire_document memoire normalisation parallele personnes referentiels_nommes relations_enoncees roles_passages routes sequences
services_locaux sortie transport""".split()
NOTES = re.compile(r"^(effet(_.*)?|texte_effet|mesure|constat|note|.*_note|limites_mesurees|pourquoi)$")


class _Alleger(ast.NodeTransformer):
    """Sans docstrings, sans notes dans les declarations, sans les mots a retirer des listes."""
    def __init__(self, notes, retirer): self.notes, self.retirer = notes, retirer

    def _corps(self, n):
        self.generic_visit(n)
        if n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str):
            n.body = n.body[1:] or [ast.Pass()]
        return n
    visit_Module = visit_FunctionDef = visit_ClassDef = visit_AsyncFunctionDef = _corps

    def visit_Dict(self, n):
        self.generic_visit(n)
        if self.notes:
            g = [(k, v) for k, v in zip(n.keys, n.values) if not (isinstance(k, ast.Constant) and isinstance(k.value, str) and NOTES.match(k.value)
                                                                  and isinstance(v, (ast.Constant, ast.JoinedStr)) and not isinstance(getattr(v, "value", ""), (int, float)))]
            n.keys, n.values = [k for k, _ in g], [v for _, v in g]
        return n

    def _liste(self, n):
        self.generic_visit(n)
        n.elts = [e for e in n.elts if not (isinstance(e, ast.Constant) and isinstance(e.value, str) and e.value.lower() in self.retirer)]
        return n
    visit_List = visit_Tuple = visit_Set = _liste


def _json(o, retirer):
    if isinstance(o, dict): return {k: _json(v, retirer) for k, v in o.items() if not (NOTES.match(k) and isinstance(v, str))}
    if isinstance(o, list): return [_json(x, retirer) for x in o if not (isinstance(x, str) and x.lower() in retirer)]
    return o


def construire(src, termes):
    """Octets de geoocr.zip. src : dossier du paquet geoocr ; termes : contenu de termes.local.json."""
    R, retirer = [(re.compile(m), t) for m, t in termes["remplacer"]], set(termes["retirer"])
    interdits = re.compile(termes["interdits"], re.I)

    def passer(t):
        for m, r in R: t = m.sub(r, t)
        return t
    sortie = {}
    for f in sorted(src.rglob("*")):
        if not f.is_file() or "__pycache__" in f.parts: continue
        rel = f.relative_to(src).as_posix()
        if f.suffix == ".py":
            # un module absent de la page reste un fichier vide : le moteur lit la liste et le texte de ses modules
            t = ast.unparse(_Alleger(rel.startswith(("declarations_", "ecrire_")), retirer).visit(ast.parse(f.read_text(encoding="utf-8")))) + "\n" if rel[:-3] in MODULES else ""
        elif f.suffix == ".json":
            t = json.dumps(_json(json.loads(f.read_text(encoding="utf-8")), retirer), ensure_ascii=False, indent=1)
        else: continue
        sortie["geoocr/" + passer(rel)] = passer(t)
    for n, t in sortie.items():
        m = interdits.search(n + "\n" + t)
        if m: raise SystemExit(f"terme a retirer dans {n} : ...{(n + chr(10) + t)[max(0, m.start() - 60):m.end() + 40]!r}")
        if n.endswith(".py"): ast.parse(t)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, t in sortie.items(): z.writestr(zipfile.ZipInfo(n, (2026, 1, 1, 0, 0, 0)), t, zipfile.ZIP_DEFLATED)
    return b.getvalue()

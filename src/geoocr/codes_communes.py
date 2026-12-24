"""Communes ecrites avec leur code INSEE : lignes de tableau (« 13007 AURIOL 2006 »), listes, « Auriol (13007) ».

Le code et le nom se confirment l'un l'autre : la commune est etablie quelles que soient la casse, la position dans la phrase
et le territoire du document. Un nombre seul, une annee ou un code postal dont le nom n'est pas celui de la commune de ce code
ne donnent rien.
"""
import collections
import re

from . import normalisation as V

CODE = re.compile(r"(?<![\w.,/-])(\d{4,5}|2[ABab]\d{3})(?![\w/-]|[.,]\d)")
ENTRE = re.compile(r"[\s|;:,()\[\]–-]*")
SAINT = {"st": "saint", "ste": "sainte", "sts": "saints", "stes": "saintes"}
CODE_FINAL = re.compile(r"(?<![\w.,/-])(\d{4,5}|2[ABab]\d{3})\s*$")
PORTEE = 90             # caracteres lus de part et d'autre du code

COLONNES = ["livrable_id", "passage", "debut", "fin", "code"]


def _mots(texte):
    """[(mot normalise, debut, fin)] : un mot par suite de lettres et de chiffres."""
    out = []
    for m in re.finditer(r"[^\W_]+", texte):
        for w in V.norm(m.group()).split(): out.append((SAINT.get(w, w), m.start(), m.end()))
    return out


class Lecteur:
    def __init__(self, communes):
        """communes : table c.communes_france (code, nom, typecom, parent)."""
        self.ecrits, self.vus = collections.defaultdict(set), {}
        for code, nom in zip(communes.code.astype(str), communes.nom.astype(str)): self.ecrits[code].add(nom)

    def noms(self, code):
        """Noms de la commune de ce code, en suites de mots, avec et sans l'article initial."""
        if code not in self.vus:
            out = set()
            for nom in self.ecrits.get(code, ()):
                mots = tuple(w for w, _, _ in _mots(nom))
                if mots: out.add(mots)
                if len(mots) > 1 and mots[0] in ("le", "la", "les", "l"): out.add(mots[1:])
            self.vus[code] = out
        return self.vus[code]

    def lire(self, texte, precedent=""):
        """[(debut, fin, code)] : etendue du nom, code de la commune. precedent : le morceau de texte d'avant, dont le dernier
        code peut avoir son nom au debut de celui-ci (ligne de tableau coupee par le decoupage en passages)."""
        fin = CODE_FINAL.search(precedent)
        if fin:
            tete = fin.group(1) + " "
            return [(a - len(tete), b - len(tete), c) for a, b, c in self.lire(tete + texte) if a >= len(tete)]
        out = []
        for m in CODE.finditer(texte):
            code = m.group(1).upper().zfill(5)
            noms = self.noms(code)
            if not noms: continue
            a = ENTRE.match(texte, m.end()).end()
            apres = [(w, a + d, a + f) for w, d, f in _mots(texte[a:a + PORTEE])]
            avant = [(w, d + max(0, m.start() - PORTEE), f + max(0, m.start() - PORTEE)) for w, d, f in _mots(texte[max(0, m.start() - PORTEE):m.start()])]
            for n in sorted(noms, key=len, reverse=True):
                k = len(n)
                if tuple(w for w, _, _ in apres[:k]) == n: bloc = apres[:k]
                elif (tuple(w for w, _, _ in avant[-k:]) == n
                      and ENTRE.fullmatch(texte, avant[-1][2], m.start())): bloc = avant[-k:]
                else: continue
                out.append((bloc[0][1], bloc[-1][2], code)); break
        return out


def lire_corpus(communes, chemin):
    """Faits {livrable_id, passage, debut, fin, code} de tous les passages, et {passage: texte} de ceux qui en portent."""
    import duckdb
    import pandas as pd
    lec, faits, textes = Lecteur(communes), [], {}
    con = duckdb.connect(chemin, read_only=True)
    for rid, lid, t, avant in con.execute("""select * from (select rowid as rid, livrable_id, text, lag(text) over (partition by
            livrable_id order by rowid) as avant from chunks) where regexp_matches(text, ?) or regexp_matches(avant, ?) order by rid""",
                                          [r"\b(\d{4,5}|2[ABab]\d{3})\b", r"\b(\d{4,5}|2[ABab]\d{3})\s*$"]).fetchall():
        for a, b, code in lec.lire(t or "", avant or ""):
            faits.append((str(lid), int(rid), a, b, code)); textes[int(rid)] = t
    con.close()
    return pd.DataFrame(faits, columns=COLONNES), textes

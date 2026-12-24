"""Normalisation des noms : minuscules sans accents ni ponctuation, avec la table des positions dans le texte
d'origine, et pluriels des formes (repris de l'analyse du departement 13, palmares13_v2)."""
import unicodedata

ARTICLES = {"le", "la", "les", "l", "du", "des", "de", "d", "en", "sur", "sous", "et", "a", "au", "aux"}
_cache = {}


def ncar(ch):
    r = _cache.get(ch)
    if r is None:
        d = unicodedata.normalize("NFKD", ch.lower())
        r = "".join(c for c in d if not unicodedata.combining(c) and ("a" <= c <= "z" or "0" <= c <= "9"))
        _cache[ch] = r
    return r


def norm(s):
    return " ".join("".join(ncar(c) or " " for c in str(s)).split())


def norm_map(texte):
    out, idx, esp = [" "], [0], True
    for i, ch in enumerate(texte):
        d = ncar(ch)
        if d:
            for c in d:
                out.append(c); idx.append(i)
            esp = False
        elif not esp:
            out.append(" "); idx.append(i); esp = True
    if not esp:
        out.append(" "); idx.append(len(texte))
    return "".join(out), idx


def pluriels(t):
    mots = t.split()
    def pl(m):
        if m.endswith(("s", "x", "z")): return m
        if m.endswith("al"): return m[:-2] + "aux"
        if m.endswith(("eau", "au", "eu")): return m + "x"
        return m + "s"
    out = {t, " ".join([pl(mots[0])] + mots[1:])}
    if len(mots) > 1:
        out.add(" ".join(pl(m) if m not in ARTICLES else m for m in mots))
    return out

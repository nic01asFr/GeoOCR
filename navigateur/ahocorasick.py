"""Remplacant en Python pur de pyahocorasick, pour l'usage qu'en fait GeoOCR : des formes bordees d'une espace, cherchees dans
un texte borde d'espaces. Rend les memes couples (fin, valeur), dans le meme ordre (fin croissante, forme la plus longue d'abord)."""


class Automaton:
    def __init__(self):
        self.valeurs, self.debuts = {}, set()

    def __len__(self):
        return len(self.valeurs)

    def add_word(self, forme, valeur):
        if len(forme) < 2 or forme[0] != " " or forme[-1] != " ":
            raise ValueError(f"forme non bordee d'espaces : {forme!r}")
        neuve = forme not in self.valeurs
        self.valeurs[forme] = valeur
        i = forme.find(" ", 1)
        while i >= 0:
            self.debuts.add(forme[:i + 1]); i = forme.find(" ", i + 1)
        return neuve

    def make_automaton(self):
        pass

    def iter(self, texte):
        espaces = [i for i, c in enumerate(texte) if c == " "]
        trouves = []
        for k, a in enumerate(espaces):
            for b in espaces[k + 1:]:
                forme = texte[a:b + 1]
                if forme not in self.debuts:
                    break
                if forme in self.valeurs:
                    trouves.append((b, a, self.valeurs[forme]))
        trouves.sort(key=lambda t: t[:2])
        return iter([(b, v) for b, _a, v in trouves])

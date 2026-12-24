"""Contexte de personne autour d'une mention, lu dans le texte brut : une mention lue dans un nom de personne n'est pas un lieu.

Indices (regle `personnes`) :
- prenom juste avant, accole par un espace (« Agathe Puget », « Jean-Pierre Rey ») : prenoms courants de l'INSEE ;
- initiale juste avant (« J. Rey », « J.-P. Rey » ; pas un sigle « C.A.A. ») ;
- civilite juste avant (« M. Roche », « Mme Puget ») ;
- forme bibliographique apres un nom en capitales (« ROCHE, Amelie ») ou suivi d'initiales (« Rey, J.-P. »).
Garde-fous : un nom suivi d'un code postal est une adresse ; precede d'un sigle a points, une juridiction (« C.A.A. ») ; le prenom n'est ni une commune ni un territoire ; il n'est pas lui-meme precede d'une tete de nom de lieu ou de
voie des referentiels (« avenue Victor Hugo », « lycee Marie Curie ») ni d'un saint (« Saint Jean Cap Ferrat ») ; un mot
relie par un trait d'union au prenom fait partie d'un toponyme (« Saint-Louis », « Marie-Galante »).
Generique : aucune reference a un territoire ; prenoms, communes, territoires et tetes viennent des ensembles du registre.
"""
import re
import unicodedata

ESPACES = "[ \t ]+"


def norm(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


class Personnes:
    def __init__(self, R, prenoms, communes, territoires, tetes_de_lieu):
        """R : regle `personnes` ; prenoms : formes de c.anti_lexique_prenoms ; communes : noms normalises de c.communes_france ;
        territoires : formes de c.territoires_fr ; tetes_de_lieu : tetes de c.grammaire_noms (lieux et voies)."""
        self.R = R
        self.prenoms = set(prenoms)
        self.exclus = set(communes) | set(territoires)
        self.tetes = set(tetes_de_lieu) | {norm(x) for x in R["tetes_eponymes"]} | {norm(x) for x in R["mots_saints"]}
        self.civilite = re.compile(R["civilite_avant"])
        self.initiale = re.compile(R["initiale"])
        self.adresse = re.compile(R["adresse_apres"])
        self.sigle = re.compile(R["sigle_avant"])
        self.initiales_exclues = set(R["initiales_exclues"])
        self.jeton_avant = re.compile(r"(?:^|(?<=[\s(«\"“/]))([^\W\d_][\w’'.-]*)" + ESPACES + "$")
        self.mot_avant = re.compile(r"([^\W\d_][\w’'-]*)[\s,]*$")
        self.prenom_apres = re.compile(r",[ \t ]*([^\W\d_][\w’'-]+)")
        self.initiales_apres = re.compile(R["initiales_apres"])

    def est_prenom(self, jeton):
        if not jeton[:1].isupper() or jeton.endswith("."):
            return False
        n = norm(jeton)
        if not n or n in self.exclus:
            return False
        return n in self.prenoms or all(p in self.prenoms for p in n.split())

    def raison(self, texte, a, b):
        """Raison (prenom_avant, initiale_avant, civilite, nom_prenom, nom_initiales) ou '' ; a, b : positions brutes."""
        if self.adresse.match(texte[b: b + 12]):
            return ""  # nom suivi d'un code postal : une adresse
        avant = texte[max(0, a - self.R["fenetre"]): a]
        if self.sigle.search(avant):
            return ""  # « C.A.A. Marseille » : une juridiction ou un organisme designe par son siege
        if self.civilite.search(texte[max(0, a - 12): a]):
            return "civilite"
        m = self.jeton_avant.search(avant)
        if m:
            jeton = m.group(1)
            nature = "initiale_avant" if self.initiale.fullmatch(jeton) and jeton not in self.initiales_exclues else "prenom_avant" if self.est_prenom(jeton) else ""
            if nature:
                w = self.mot_avant.search(avant[: m.start(1)])
                if not (w and norm(w.group(1)).split(" ")[-1] in self.tetes):
                    return nature
        apres = texte[b: b + 30]
        p = self.prenom_apres.match(apres)
        nom = texte[a:b]
        if p and len(nom) > 2 and nom.isupper() and self.est_prenom(p.group(1)):
            return "nom_prenom"
        if self.initiales_apres.match(apres):
            return "nom_initiales"
        return ""

    def marquer(self, mentions, textes):
        """mentions : sortie de _mentions_lot (positions dans le texte normalise) ; textes : passage -> texte brut.
        -> {(passage, debut): raison} pour les mentions de nom en contexte de personne."""
        from . import normalisation as V
        out, cache = {}, {}
        for rid, _lid, _page, deb, fin, _m, genre, _e in mentions:
            if genre != "nom":
                continue
            texte = textes.get(rid)
            if not texte:
                continue
            if rid not in cache:
                cache = {rid: V.norm_map(texte)[1]}
            idx = cache[rid]
            a, b = idx[deb], idx[fin - 1] + 1
            r = self.raison(texte, a, b)
            if r:
                out[(rid, deb)] = r
        return out

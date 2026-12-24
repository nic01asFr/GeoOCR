"""Etendue d'une mention : celle du nom qui a donne l'identite (sans reseau)."""
import pandas as pd

from geoocr.geofacts import etendre

T = "La Métropole Aix-Marseille-Provence comprend Aubagne."


def table(*mots): return pd.DataFrame([{"passage": 0, "debut": T.index(m), "fin": T.index(m) + len(m), "forme": m} for m in mots])


def test_la_mention_prend_le_nom_entier():
    G = table("Marseille", "Aubagne"); a = T.index("Métropole"); b = T.index(" comprend")
    etendre(G, [{"etendue": (a, b)}, {}], {0: T})
    assert list(G.forme) == ["Métropole Aix-Marseille-Provence", "Aubagne"]
    assert T[G.debut[0]:G.fin[0]] == G.forme[0]


def test_une_autre_mention_dans_le_nom_l_empeche():
    G = table("Marseille", "Aix")
    etendre(G, [{"etendue": (T.index("Métropole"), T.index(" comprend"))}, {}], {0: T})
    assert list(G.forme) == ["Marseille", "Aix"]

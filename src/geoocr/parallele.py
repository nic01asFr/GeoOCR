"""Repartition d'un calcul en lots, en processus fils (fork) seulement quand il y a de quoi les occuper.

Un corpus se lit en 48 lots sur 48 processus. Un document lu seul n'a que quelques centaines de passages : creer 48 processus
lui coute plus que sa lecture. carte() garde le MEME decoupage en lots dans les deux cas et ne change que leur execution
(processus fils ou boucle dans le processus courant) : le resultat ne depend pas du choix.

Seuil : GEOOCR_SEUIL_PARALLELE elements (5000 par defaut) ; en dessous, les lots tournent dans le processus courant.
"""
import multiprocessing as mp

from .chemins import variable

SEUIL = int(variable("SEUIL_PARALLELE") or 5000)
FORK = "fork" in mp.get_all_start_methods()      # absent sous Windows : les lots y tournent tous dans le processus courant


def en_processus(elements):
    """Les lots d'un calcul sur elements elements partent-ils en processus fils ?"""
    return FORK and elements >= SEUIL


def carte(fonction, lots, elements, processus=None):
    """[fonction(lot) for lot in lots], dans l'ordre des lots ; en processus fils (fork, processus : leur nombre, un par lot par
    defaut) si le calcul porte sur au moins SEUIL elements. Une fonction de lot ne doit rien ecrire dans l'etat du module :
    dans un processus fils, ce qu'elle y ecrirait serait perdu ; ici, il resterait."""
    lots = list(lots)
    if not en_processus(elements) or len(lots) < 2:
        return [fonction(l) for l in lots]
    with mp.get_context("fork").Pool(processus or len(lots)) as pool:
        return pool.map(fonction, lots)

"""Diagnostic d'une page : sa couche texte suffit-elle, ou la page doit-elle partir a l'OCR ; est-elle figuree.

Une page est « sans texte » si sa couche texte est vide, trop courte pour sa surface, ou de mauvaise qualite : trop peu de
ses mots ont la forme d'un mot (lettres, avec apostrophe ou trait d'union, ou nombre). La forme d'un mot tient lieu de
lexique : elle ecarte les couches texte faites de glyphes non decodes ou de caracteres isoles, sans dependre d'une langue.
Elle est « figuree » si ses images couvrent une grande part de la page (carte, plan, schema) ; la lecture des figures par
la vision vient avec le lot L3, le diagnostic le note des maintenant.
Seuils : regles.json, cle ingestion.diagnostic.
"""
import re

from .couche_texte import A4

MOT = re.compile(r"^(?:[^\W\d_]{2,}(?:['’-][^\W\d_]+)*|[^\W\d_]['’][^\W\d_]+|\d+(?:[.,]\d+)*)$")
PONCTUATION = ".,;:!?()[]{}«»\"'“”‘’…"


def diagnostiquer(texte, largeur, hauteur, couverture_images, regles):
    """{etat: texte | sans_texte, raison, caracteres, part_mots, couverture_images, figuree}."""
    caracteres = len("".join(texte.split()))
    surface = (largeur * hauteur) / A4 if largeur and hauteur else 1.0
    attendus = regles["caracteres_min_a4"] * max(surface, regles["surface_min_a4"])
    jetons = [t.strip(PONCTUATION) for t in texte.split()]
    jetons = [t for t in jetons if t]
    part = sum(1 for t in jetons if MOT.match(t)) / len(jetons) if jetons else 0.0
    if caracteres == 0:
        etat, raison = "sans_texte", "couche texte vide"
    elif caracteres < attendus:
        etat, raison = "sans_texte", f"couche texte trop courte ({caracteres} caracteres, {attendus:.0f} attendus pour la surface)"
    elif len(jetons) >= regles["mots_min_qualite"] and part < regles["part_mots_min"]:
        etat, raison = "sans_texte", f"couche texte de mauvaise qualite ({part:.0%} de mots)"
    else:
        etat, raison = "texte", None
    couverture = float(couverture_images or 0.0)
    return {"etat": etat, "raison": raison, "caracteres": caracteres, "part_mots": round(part, 3),
            "couverture_images": round(couverture, 3), "figuree": couverture >= regles["couverture_figuree"]}

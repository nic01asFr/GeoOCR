"""GeoOCR : lire les lieux d'un document et les identifier dans les referentiels publics.

    import geoocr
    lecture = geoocr.lire("rapport.pdf")
    document = geoocr.ingerer("rapport.pdf")          # document normalise, sans lecture
    espace = geoocr.Espace.ouvrir("mon_espace/")
    faits = geoocr.decrire((5.3698, 43.2965))            # ce qu'il y a en un lieu (fait/0.1)
"""
__version__ = "0.1.0.dev0"
__all__ = ["lire", "ingerer", "Lecture", "Espace", "Lecteur", "fusionner_savoirs", "decrire", "geocoder",
           "geocoder_inverse", "plus_proches", "__version__"]


def __getattr__(nom):
    # import paresseux : importer geoocr ne charge pas le moteur (pandas, duckdb...)
    if nom in ("lire", "ingerer", "Lecture", "Espace", "Lecteur", "fusionner_savoirs"):
        from . import api
        return getattr(api, nom)
    if nom in ("decrire", "geocoder", "geocoder_inverse", "plus_proches"):
        from . import description
        return getattr(description, nom)
    raise AttributeError(f"module 'geoocr' has no attribute {nom!r}")

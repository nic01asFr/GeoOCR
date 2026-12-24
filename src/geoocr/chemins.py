"""Chemins de GeoOCR : le package (code, declarations, contrats) et le registre (donnees compilees ou acquises).

- PAQUET : le dossier du package installe ; il porte le code, les declarations et les contrats, en lecture.
- REG : le registre, dossier de donnees hors du package : index/ (compiles), cache/ (sources acquises, reponses des
  services), sources/ (fichiers telecharges), journal/, out/, export/, lectures/. Il se choisit par la variable
  GEOOCR_REGISTRE (GEOMIND_REGISTRE est encore lue), par defaut ~/.geoocr/registre.
Les chemins relatifs des declarations (cache/..., sources/...) partent du registre.
"""
import os
from pathlib import Path

PAQUET = Path(__file__).resolve().parent


def variable(nom, defaut=None):
    """Variable d'environnement GEOOCR_<nom>, ou son ancien nom GEOMIND_<nom>."""
    return os.environ.get(f"GEOOCR_{nom}") or os.environ.get(f"GEOMIND_{nom}") or defaut


REG = Path(variable("REGISTRE") or Path.home() / ".geoocr" / "registre").resolve()

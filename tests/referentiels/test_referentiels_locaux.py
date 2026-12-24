"""Referentiels locaux : ajout d'un fichier et lecture d'un document, sans reseau ni paquet de donnees."""
import json

import pytest

from geoocr import referentiels_locaux as RL

CSV = "code,name,lon,lat\nKE-014,Lake Naivasha,36.35,-0.77\nKE-020,Mount Longonot,36.45,-0.91\nKE-031,Naro Moru,37.02,-0.16\nKE-040,Kisumu,34.76,-0.09\n"


def lu(d): return {(f["id"].split(":")[-1], m["texte"], m["reconnu_par"]) for f in d["features"] for m in f["properties"]["mentions"]}


@pytest.fixture
def poste(tmp_path):
    def f(texte, contenu=CSV, nom="sites.csv", **k):
        (tmp_path / nom).write_text(contenu, encoding="utf-8"); (tmp_path / "doc.txt").write_text(texte, encoding="utf-8")
        r = RL.ajouter(tmp_path / nom, registre=tmp_path / "reg", remplacer=True, **k)
        return r, lambda **z: RL.lire(tmp_path / "doc.txt", registre=tmp_path / "reg", **z)
    return f


def test_code_nom_et_mot(poste):
    r, lire = poste("Sampling at Lake Naivasha and site KE-020. The town of Kisumu was visited.\fMount Longonot again; lake naivasha is not a name here.", mots=["town"])
    assert (r["objets"], r["sans_position"], r["avis"]) == (4, 0, [])
    assert lu(lire()) == {("KE-014", "Lake Naivasha", "nom"), ("KE-020", "KE-020", "code"), ("KE-040", "town of Kisumu", "mot_nom"), ("KE-020", "Mount Longonot", "nom")}


def test_nom_d_un_mot_demande_un_mot(poste):
    r, lire = poste("Kisumu was visited.")
    assert "un seul mot" in r["avis"][0] and lu(lire()) == set()


def test_codes_en_chiffres(poste):
    csv = "code,nom,lon,lat\n1204,Les Aires,5.1,43.2\n77,Le Puits Neuf,5.2,43.3\n"
    r, lire = poste("En 1204 et 77 habitants. Le captage 1204 et le forage n° 77.", csv, mots=["captage", "forage"])
    assert lu(lire()) == {("1204", "captage 1204", "code"), ("77", "forage n° 77", "code")}
    assert "nombres" in poste("", csv)[0]["avis"][0]


def test_homonymes_et_zone(poste):
    csv = "code,nom,lon,lat\nA1,Grand Pré,5.0,43.0\nA2,Grand Pré,2.0,48.0\n"
    _, lire = poste("Le site de Grand Pré est suivi.", csv)
    assert [f["properties"]["ambigu"] for f in lire()["features"]] == [True]
    f, = lire(zone=(1, 47, 3, 49))["features"]
    assert (f["properties"]["code"], f["properties"]["ambigu"], f["geometry"]["coordinates"]) == ("A2", False, (2.0, 48.0))


def test_geojson_projete_et_duckdb(tmp_path):
    gpd, duckdb = pytest.importorskip("geopandas"), pytest.importorskip("duckdb")
    from shapely.geometry import box
    G = gpd.GeoDataFrame({"ref": ["Z-1"], "libelle": ["Zone des Paluds"]}, geometry=[box(5.6, 43.28, 5.62, 43.3)], crs=4326).to_crs(2154)
    G.to_file(tmp_path / "zones.gpkg", layer="z")
    assert RL.ajouter(tmp_path / "zones.gpkg", registre=tmp_path / "r")["colonne_code"] == "ref"
    con = duckdb.connect(str(tmp_path / "b.duckdb")); con.execute("create table pts as select 'P-7' as code, 'Pont Neuf' as nom, 'POINT (5.4 43.3)' as wkt"); con.close()
    with pytest.raises(RL.ReferentielInvalide, match="pts"): RL.ajouter(tmp_path / "b.duckdb", registre=tmp_path / "r")
    RL.ajouter(tmp_path / "b.duckdb", table="pts", registre=tmp_path / "r")
    (tmp_path / "d.txt").write_text("La Zone des Paluds, puis P-7.", encoding="utf-8")
    d = RL.lire(tmp_path / "d.txt", registre=tmp_path / "r")
    assert lu(d) == {("Z-1", "Zone des Paluds", "nom"), ("P-7", "P-7", "code")}
    assert 5.5 < next(f for f in d["features"] if f["id"].endswith("Z-1"))["geometry"]["coordinates"][0][0][0] < 5.7
    assert len(RL.lister(tmp_path / "r")) == 2 and RL.retirer("b", tmp_path / "r") and len(RL.lister(tmp_path / "r")) == 1
    json.dumps(d)


def test_refus_clairs(poste, tmp_path):
    with pytest.raises(RL.ReferentielInvalide, match="lon et lat"): poste("", "code,nom\nA,B C\n")
    with pytest.raises(RL.ReferentielInvalide, match="colonne du nom"): poste("", "a,lon,lat\nA,1,2\n")
    assert poste("", CSV + "KE-9,Hors Monde,999,0\n")[0]["sans_position"] == 1
    with pytest.raises(RL.ReferentielInvalide, match="remplacer"): RL.ajouter(tmp_path / "sites.csv", registre=tmp_path / "reg")


def test_mot_avant_ou_apres_le_nom(poste):
    csv = "code,name,lon,lat\n032,Nakuru,36.07,-0.3\n047,Nairobi City,36.82,-1.29\nW1,Oak Farm,36.0,-0.2\n"
    _, lire = poste("In Nakuru County, and Nairobi City County. The county of Nakuru has 032 wells; well: Oak Farm. A county is large.", csv, mots=["county", "well"])
    assert lu(lire()) == {("032", "Nakuru County", "nom_mot"), ("047", "Nairobi City County", "nom_mot"),
                          ("032", "county of Nakuru", "mot_nom"), ("W1", "well: Oak Farm", "mot_nom")}


def test_ligne_de_tableau(poste):
    _, lire = poste("13007 AURIOL 2006 2010\n11206 LIMOUX 2018\n34157 logements", "code;nom;lon;lat\n13007;Auriol;5,63;43,37\n34157;Mèze;3,6;43,42\n11206;Limoux;2,21;43,05\n")
    assert lu(lire()) == {("13007", "13007 AURIOL", "code_nom"), ("11206", "11206 LIMOUX", "code_nom")}


def test_publier_puis_rejoindre(poste, tmp_path):
    from geoocr import donnees as DO
    depot, ailleurs = tmp_path / "depot", tmp_path / "ailleurs"
    poste("")
    with pytest.raises(RL.ReferentielInvalide, match="licence"): RL.publier("sites", depot, registre=tmp_path / "reg")
    poste("At Lake Naivasha.", licence="CC BY 4.0")
    r = RL.publier("sites", depot, registre=tmp_path / "reg")
    with pytest.raises(RL.ReferentielInvalide, match="version"): RL.publier("sites", depot, registre=tmp_path / "reg")
    RL.publier("sites", depot, "0.2.0", registre=tmp_path / "reg")
    assert DO.installer([r["paquet"]], str(depot), ailleurs, journal=lambda m: None)[r["paquet"]]["version"] == "0.2.0"
    assert RL.lister(ailleurs)[0]["venu_de"] == str(depot) and DO.verifier(reg=ailleurs)[r["paquet"]]["modifies"] == []
    assert lu(RL.lire(tmp_path / "doc.txt", registre=ailleurs)) == {("KE-014", "Lake Naivasha", "nom")}
    RL.retirer("sites", ailleurs)
    assert RL.lister(ailleurs) == [] and DO.installes(ailleurs) == {}


@pytest.mark.parametrize("chemin", ["index/c.gazetteer.parquet", "referentiels/autre/regle.json", "../x", "referentiels/sites/../../x", "/etc/x", "C:/x"])
def test_un_referentiel_partage_reste_dans_son_dossier(chemin):
    from geoocr import donnees as DO
    with pytest.raises(DO.ErreurPaquet, match="refuse"): DO.controler_chemins("referentiel-sites", [{"chemin": chemin}])

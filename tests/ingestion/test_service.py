"""Service HTTP : redeposer un document deja lu rend sa lecture sans la refaire, et sans bloquer le service."""
import json
import threading

import pytest

pytest.importorskip("fastapi")

from geoocr import lire_document as LD
from geoocr import service as SE


def test_redepot_sans_interblocage(tmp_path, monkeypatch):
    monkeypatch.setattr(LD, "LECTURES", tmp_path)
    id_ = "912345678"
    D = tmp_path / id_
    D.mkdir()
    (D / "resume.json").write_text(json.dumps({"document": id_, "lieux": 3, "pages_a_extraire": []}))
    appels, rendu = [], {}

    def deposer():
        rendu["reponse"] = SE._en_file(id_, D, lambda: appels.append(1))

    t = threading.Thread(target=deposer, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive(), "le depot d'un document deja lu bloque le service"
    r = json.loads(rendu["reponse"].body)
    assert rendu["reponse"].status_code == 200 and r["etat"] == "fait" and r["lieux"] == 3
    assert SE.FILE.qsize() == 0 and not appels

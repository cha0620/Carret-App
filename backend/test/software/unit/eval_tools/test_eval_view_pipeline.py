"""eval/view_pipeline.py 공개용 옵션 (12-21) — private 태그 사진은 복사하지 않고 그 사진이 든 게시글은 통째로 뺀다."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parents[4] / "eval"


@pytest.fixture
def vp(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(EVAL_DIR))   # view_runs import
    spec = importlib.util.spec_from_file_location("carret_eval_view_pipeline", EVAL_DIR / "view_pipeline.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "HERE", tmp_path)
    monkeypatch.setattr(mod, "OUT", tmp_path / "out")
    return mod


def test_private_files_picks_only_tagged(vp, tmp_path):
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "dataset.json").write_text(json.dumps([
        {"file": "a.jpg", "edge_tags": ["private"]},
        {"file": "b.jpg", "edge_tags": ["blur"]},
        {"file": "c.jpg"},
    ]), encoding="utf-8")
    assert vp.private_files() == {"a.jpg"}


def test_private_files_missing_dataset_stops(vp):
    with pytest.raises(SystemExit):
        vp.private_files()


def test_withheld_post_dropped_whole(vp, tmp_path, monkeypatch):
    monkeypatch.setattr(vp, "HIDDEN", {"bike_p04.webp"})
    x = {"post": "bike", "main": "bike_p01.webp", "all": ["bike_p01.webp", "bike_p04.webp"], "result": "r.png"}
    assert vp._withheld(x)
    out = vp._case("run", tmp_path, x, {}, lambda s: "")
    assert "공개 금지 게시글" in out and "r.png" not in out and "bike_p01" not in out
    assert not vp._withheld({"post": "ok", "main": "ok_p01.webp", "all": ["ok_p01.webp"]})


def test_not_public_hides_nothing(vp):
    assert not vp._withheld({"main": "bike_p04.webp", "all": ["bike_p04.webp"]})

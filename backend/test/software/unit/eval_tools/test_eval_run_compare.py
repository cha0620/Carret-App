"""비교 실행 (12-22) — 돈 쓰기 전에 잡아야 하는 것."""
import importlib.util
import json
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[4] / "eval"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, EVAL / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def cmp(tmp_path, monkeypatch):
    mod = _load("run_compare")
    monkeypatch.setattr(mod, "RUNS", tmp_path)
    return mod


def test_every_test_photo_has_slot():
    # 12-21 에 slot 을 빠뜨려 run_posts 가 24개를 모두 건너뛸 뻔했다
    d = json.loads((EVAL / "data" / "dataset.json").read_text(encoding="utf-8"))
    test = [e for e in d if e.get("split") == "test"]
    assert all(e.get("slot") in ("product", "proof") for e in test)
    assert all((e["slot"] == "proof") == bool(e.get("proof_type")) for e in test)
    assert all(e["slot"] == "product" for e in test if e["post_index"] == 1)


def test_todo_skips_finished_and_keeps_empty(cmp, tmp_path):
    for rid, body in (("cmp-base-a", [{"post": "a"}]), ("cmp-app-a", [])):   # 빈 결과는 안 끝난 것
        (tmp_path / rid).mkdir()
        (tmp_path / rid / "posts.json").write_text(json.dumps(body))
    assert cmp.todo(["a", "b"]) == [("app", "a"), ("base", "b"), ("app", "b")]


def test_no_paid_call_without_yes(cmp, monkeypatch):
    monkeypatch.setattr(cmp, "problems", lambda d, p: [])
    monkeypatch.setattr("builtins.input", lambda _: "y")
    monkeypatch.setattr(cmp.subprocess, "run", lambda *a, **k: pytest.fail("허락 없이 실행"))
    monkeypatch.setattr("sys.argv", ["x", "--smoke"])
    assert cmp.main() == 1


def test_baseline_uses_first_product_photo():
    m = _load("run_baseline")
    d = [{"post": "a", "slot": "proof", "post_index": 1, "file": "1"}, {"post": "a", "slot": "product", "post_index": 3, "file": "3"},
         {"post": "a", "slot": "product", "post_index": 2, "file": "2"}]
    assert m.first_product(d, "a")["file"] == "2" and m.first_product(d, "b") is None


def test_blind_hides_method(tmp_path, monkeypatch):
    m = _load("label_honesty")
    monkeypatch.setattr(m, "RUNS", tmp_path)
    cs = []
    for run in ("cmp-base-shoes_nike", "cmp-app-shoes_nike"):
        (tmp_path / run).mkdir()
        (tmp_path / run / "posts.json").write_text(json.dumps([{"post": "shoes_nike"}]))
        cs.append({"id": run + "/x", "run": run, "inputs": [{"path": run, "fed": True, "name": "선 그림"}]})
    a, b = m.blinded(cs)
    assert a["blind"] and b["blind"] and a["inputs"] == b["inputs"] and len(a["inputs"]) == 5
    assert not any(x["fed"] for x in a["inputs"])

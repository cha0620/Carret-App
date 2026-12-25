"""정직함 라벨 도구 (10-11) — 저장 · 집계. 이미지 · 서버 없이."""
import importlib.util
import json
import sqlite3
from pathlib import Path

spec = importlib.util.spec_from_file_location("label_honesty", Path(__file__).parents[4] / "eval" / "label_honesty.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)


def test_save_label_keeps_only_known_flags_and_summary_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "LABELS", tmp_path / "labels.json")
    L.save_label("r/a", {"same": True, "evil": True, "memo": "x" * 900})
    L.save_label("r/b", {"changed": True, "added": True})
    L.save_label("r/c", {"unsure": True})
    got = L.load_labels()
    assert "evil" not in got["r/a"] and len(got["r/a"]["memo"]) == 500
    cases = [{"id": i} for i in ("r/a", "r/b", "r/c", "r/d")]
    assert L.summary(cases, got) == {"cases": 4, "labeled": 3, "unsure": 1, "same": 1, "differ": 1,
                                     "disclose": 0, "added": 1, "missing": 0, "changed": 1, "view_missing": 0}


def test_disclose_counts_as_same_and_is_dropped_when_different(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "LABELS", tmp_path / "labels.json")
    L.save_label("r/a", {"same": True, "disclose": True, "memo": "택 없어짐"})
    L.save_label("r/b", {"missing": True, "disclose": True})
    got = L.load_labels()
    assert got["r/a"]["disclose"] and not got["r/b"]["disclose"]
    s = L.summary([{"id": "r/a"}, {"id": "r/b"}], got)
    assert (s["same"], s["differ"], s["disclose"]) == (1, 1, 1)


def test_blinded_shows_each_results_own_post_when_run_has_many(tmp_path, monkeypatch):
    """한 실행에 게시글이 둘이면 각자 자기 상품 사진 (12-25: 셔츠 채점에 PS5 사진이 나갔다)."""
    monkeypatch.setattr(L, "RUNS", tmp_path)
    run, a, b, c = tmp_path / "r", "a" * 32, "b" * 32, "c" * 32
    run.mkdir()
    (run / "posts.json").write_text(json.dumps([{"post": "none_ps5", "main": "none_ps5_p01.webp"},
                                                {"post": "none_shirt", "main": "none_shirt_p01.webp"}]))
    with sqlite3.connect(run / "carret.db") as con:
        con.execute("create table originals (file_id text, original_name text)")
        con.executemany("insert into originals values (?, ?)", [(a, "none_ps5_p01.webp"), (b, "none_shirt_p01.webp")])
    got = {x["id"][2]: [i["name"] for i in x["inputs"]]
           for x in L.blinded([{"id": f"r/{f}_studio_white", "run": "r", "inputs": []} for f in (a, b, c)])}
    assert got["a"] and all(n.startswith("none_ps5_") for n in got["a"])
    assert got["b"] and all(n.startswith("none_shirt_") for n in got["b"])
    assert got["c"] == []

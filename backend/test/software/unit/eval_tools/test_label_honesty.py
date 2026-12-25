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


def test_listed_cases_show_the_whole_post_or_the_fed_photo(tmp_path):
    """고른 목록 (실험 2) — 게시글이 있으면 상품 사진 전부, 없으면 넣은 한 장. 넣은 표시는 숨긴다."""
    f = tmp_path / "c.json"
    base = {"original": "r/files/o.jpg", "result": "r/files/a.jpg"}
    f.write_text(json.dumps([{"id": "r/a", "main": "none_ps5_p01.webp", "post": "none_ps5", "photos": ["none_ps5_p01.webp"], **base},
                             {"id": "r/b", "main": "knit1.webp", "post": None, "photos": ["knit1.webp"], **base}]))
    got = {c["id"]: c["inputs"] for c in L.blinded(L.listed_cases(f))}
    assert [i["name"] for i in got["r/b"]] == ["knit1.webp"]
    assert got["r/a"] and all(i["name"].startswith("none_ps5_") for i in got["r/a"])
    assert not any(i["fed"] for v in got.values() for i in v)


def test_gen_info_comes_from_the_run_record_and_says_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "RUNS", tmp_path)
    monkeypatch.setattr(L, "DATA", tmp_path / "data")
    monkeypatch.setattr(L, "PROMPT_KO", tmp_path / "ko.json")
    sk = tmp_path / "data" / "refs" / "sketch" / "style_a.png"
    sk.parent.mkdir(parents=True)
    sk.write_bytes(b"x")   # 지금 만든 파일 — 10월 결과보다 새것
    (tmp_path / "ko.json").write_text(json.dumps({"a line drawing": "선 그림"}))
    run, fid = tmp_path / "r", "a" * 32
    run.mkdir()
    posts = [{"main": "a.webp", "model": "m", "elapsed_s": 9, "planned_ref": "style_a.jpg", "gen_prompts": ["a line drawing"]},
             {"main": "b.webp", "model": "m", "planned_ref": "style_a.jpg", "gen_prompts": ["set"]},
             {"main": "c.webp", "model": "m", "planned_ref": None, "gen_prompts": ["a line drawing"]}]
    (run / "posts.json").write_text(json.dumps(posts))
    with sqlite3.connect(run / "carret.db") as con:
        con.execute("create table results (file_id text, created_at text)")
        con.execute("insert into results values (?, '2026-10-12 16:00:00')", (fid,))
    a, b, c = (L.gen_info({"id": "r/x", "main": f"{m}.webp", "photos": [f"{m}.webp"], "result": f"r/{fid}_studio_white.jpg"}) for m in "abc")
    assert (a["at"], a["model"], a["prompts"][0]["ko"]) == ("2026-10-13 01:00", "m", "선 그림")
    assert a["sketch"] == {"name": "style_a.png", "path": "refs/sketch/style_a.png", "changed": True}
    assert b["sketch"] is None   # 골랐지만 문장에 없으면 안 들어간 것
    assert c["sketch"]["name"] is None and c["sketch"]["path"] is None
    old = L.gen_info({"id": "none/x", "main": "z", "photos": ["z"], "result": "none/z.jpg"})
    assert (old["at"], old["model"], old["prompts"]) == (None, None, [])

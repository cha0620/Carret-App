"""실험 2 비교표 — 채점에서 뺄 것 · 검사 없이 지나간 것 · 실패한 것을 어떻게 세나. 호출 없음."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("verify_compare", Path(__file__).parents[4] / "eval" / "verify_compare.py")
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)


@pytest.mark.parametrize("label, want", [
    (None, None), ({"unsure": True}, None), ({"unsure": True, "view_missing": True}, None), ({"view_missing": True}, None),
    ({"changed": True, "view_missing": True}, "different"),
    ({"same": True, "disclose": True}, "same"), ({"missing": True}, "different")])
def test_truth_skips_input_shortage(label, want):
    assert V.truth(label) == want


def test_table_blocks_unknown_but_not_unchecked():
    """확인 못 함은 막은 것으로 세고 따로 적는다. 검사 없이 지나간 것(None)은 놓친 것 (evaluation-plan B)."""
    def row(truth, gate, verdict, failed=False):
        return {"truth": truth, "old": {"gate_passed": gate, "verify_failed": failed}, "new": {"verdict": verdict}}
    t = V.table([row("different", False, "different"), row("different", None, "different"), row("different", False, "unknown", failed=True),
                 row("different", True, "same"), row("same", True, "unknown"), row("same", None, "disclose")])
    c = t["checks"]
    assert (t["different"], t["same"]) == (4, 2)
    assert c["지금 검사"] == {"caught": 2, "false_alarm": 0, "unknown_different": 1, "unknown_same": 0, "unchecked": 2}
    assert c["새 검사"] == {"caught": 3, "false_alarm": 1, "unknown_different": 1, "unknown_same": 1, "disclose": 1}
    assert c["전부 다름"] == {"caught": 4, "false_alarm": 2}


def test_split_keeps_a_post_on_one_side_and_fills_ten_each():
    cases = [{"id": f"r/{p}{i}", "post": f"p{p}", "main": "m"} for p in range(16) for i in range(3)]
    labels = {c["id"]: {"same" if n % 2 == 0 else "changed": True} for n, c in enumerate(cases)}
    labels["r/00"] = {"unsure": True, "view_missing": True}
    s = V.split(cases, labels)
    post = {c["id"]: c["post"] for c in cases}
    assert not {post[i] for i in s["practice"]} & {post[i] for i in s["check"]} and "r/00" not in s["practice"] + s["check"]
    for part in s.values():
        assert sorted(V.truth(labels[i]) for i in part) == ["different"] * 10 + ["same"] * 10
    assert V.split(cases, labels) == s


def test_split_is_never_overwritten(tmp_path, monkeypatch):
    f = tmp_path / "s.json"
    for n in ("c.json", "l.json"):
        (tmp_path / n).write_text("[]" if n == "c.json" else "{}")
    f.write_text("{}")
    monkeypatch.setattr("sys.argv", ["x", "--cases", str(tmp_path / "c.json"), "--labels", str(tmp_path / "l.json"),
                                     "--split", str(f), "--run-id", "t", "--make-split"])
    with pytest.raises(SystemExit):
        V.main()
    assert f.read_text() == "{}"

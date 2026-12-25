"""빠진 사진 요청 채점 (12-22) — 읽기는 가짜, 정답 구도도 가짜."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "eval"))
import sell_ask as S  # noqa: E402

LED = S.L.new("shoes", {"file": "x.jpg", "needs": ["두 짝"]})
POST = {"photos": {"a": {"slots": ["comp:두 짝"]}, "b": {"slots": ["face:heel"], "unsure": ["comp:두 짝"]}}}


def _read(*slots):
    return {"fits": [{"slot": s, "ok": True, "reason": ""} for s in slots], "defects": [], "facts": []}


def test_removing_a_slot_removes_unsure_photos_too():
    assert S.cases(POST, LED) == [(None, ["a", "b"]), ("face:heel", ["a"])]


def test_perfect_reading_scores_full():
    r = S.score(POST, LED, {"a": _read("comp:두 짝"), "b": _read("face:heel")})
    assert (r["hit"], r["holes"], r["again"], r["have"], r["wrong"]) == (2, 2, 0, 2, [])      # 뺀 것 1 + 원래 없는 밑창


def test_wrong_reading_is_counted_both_ways():
    r = S.score(POST, LED, {"a": _read("face:sole", "face:heel"), "b": _read()})
    assert r["again"] == 1 and r["have"] == 2                    # 두 짝은 있는데 또 요청
    assert r["hit"] == 0 and r["holes"] == 2                     # 밑창 · 뒤꿈치를 있다고 봐서 요청 안 함

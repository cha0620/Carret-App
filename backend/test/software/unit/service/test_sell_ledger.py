"""판매글 장부 (12-22) — 외부 호출 없음."""
import json

import pytest

from app.services import sell_ledger as L


def _filled():
    """하자 하나(모서리 찍힘, 근접 사진 p5)까지 다 찬 아이폰 11."""
    led = L.new("phone")
    L.photo(led, "front", "p1", True)
    L.photo(led, "back", "p4", True)
    L.answer(led, "model", "아이폰 11")
    L.answer(led, "storage", "128GB")
    L.answer(led, "power", "정상 작동")
    L.propose(led, "battery", "76%", "p6")
    L.confirm(led, "battery", True)
    L.answer(led, "repair", "없음")
    L.add_defect(led, "모서리", "찍힘", file_id="p5")
    L.confirm(led, "defect:1", True)
    L.answer(led, "defects", "done")
    return led


def _text(led):
    return " ".join(x["text"] for x in L.lines(led))


def test_asks_one_thing_at_a_time_in_order_until_ready():
    led, seen = L.new("phone"), []
    values = {"model": "아이폰 11", "storage": "128GB", "power": "정상 작동", "battery": 76, "repair": "없음", "defects": "done"}
    while (s := L.next_step(led)):
        seen.append(s["key"])
        assert led["asked"] == s["key"]
        if s["do"] == "photo":
            L.photo(led, s["key"], "p", True)
        else:
            L.answer(led, s["key"], values[s["key"]])
    assert seen == ["front", "back", "model", "storage", "power", "battery", "repair", "defects"]   # 선택 칸은 조르지 않는다
    assert L.ready(led) and L.progress(led) == (8, 8)


def test_required_photo_is_never_skipped():
    led = _filled()
    L.drop_photo(led, "p4")
    assert not L.ready(led) and L.next_step(led)["key"] == "back"
    with pytest.raises(ValueError):
        L.answer(led, "back", L.UNKNOWN)
    for i in range(L.HELP_AFTER):
        L.photo(led, "back", f"x{i}", False, "흐려요")
    s = L.next_step(led)
    assert s["key"] == "back" and s["help"] and s["ask"].startswith("흐려요")


def test_bad_photo_does_not_replace_good_one():
    led = _filled()
    L.photo(led, "front", "blur", False, "흐려요")
    assert L.ready(led) and led["entries"]["front"]["evidence"] == [{"by": "photo", "file_id": "p1"}]


def test_ai_reading_is_not_written_until_seller_confirms():
    led = _filled()
    led["entries"]["battery"] = L._empty()
    L.propose(led, "battery", 76, "p6")
    assert "76" not in _text(led) and not L.ready(led)
    assert L.next_step(led)["do"] == "confirm"
    L.confirm(led, "battery", False)
    assert led["entries"]["battery"]["status"] == "empty"


def test_photo_that_disagrees_with_seller_asks_instead_of_overwriting():
    led = _filled()
    L.answer(led, "battery", 90)
    L.propose(led, "battery", 76, "p6")
    s = L.next_step(led)
    assert s["do"] == "choose" and s["options"] == [90, 76]
    assert "90" not in _text(led)          # 어긋난 동안은 어느 값도 쓰지 않는다
    L.answer(led, "battery", 76)
    assert L.ready(led) and {"by": "photo", "file_id": "p6"} in led["entries"]["battery"]["evidence"]


def test_unknown_is_an_honest_answer_but_not_for_model():
    led = _filled()
    L.answer(led, "repair", L.UNKNOWN)
    assert L.ready(led) and "수리 이력: 판매자가 확인하지 못했어요." in _text(led) and "수리한 적이 없어요" not in _text(led)
    with pytest.raises(ValueError):
        L.answer(led, "model", L.UNKNOWN)


def test_seller_defect_needs_close_up():
    led = _filled()
    k = L.add_defect(led, "뒷면", "금")
    s = L.next_step(led)
    assert s["key"] == k and s["do"] == "photo" and "뒷면 금" in s["ask"]
    assert "금" not in _text(led)
    L.photo(led, k, "p9", True)
    assert L.ready(led) and "뒷면에 금" in _text(led)


def test_denied_defect_is_not_hidden_as_no_defect():
    led = _filled()
    L.drop_photo(led, "p5")
    led["entries"].pop("defect:1", None)
    assert "하자는 없어요" in _text(led)
    k = L.add_defect(led, "화면", "금", major=True, file_id="p1")
    L.confirm(led, k, False)
    assert L.ready(led) and "하자는 없어요" not in _text(led)
    assert L.cover_mode(led) == "real"
    assert L.add_defect(led, "화면", "금", file_id="p2") is None   # 아니라고 한 걸 또 묻지 않는다


def test_major_defect_uses_real_photo():
    led = _filled()
    assert L.cover_mode(led) == "generate"
    L.add_defect(led, "화면", "깨짐", major=True)
    assert L.cover_mode(led) == "real"


def test_dropping_photo_keeps_what_the_seller_confirmed():
    led = _filled()
    L.drop_photo(led, "p6")
    assert led["entries"]["battery"]["status"] == "confirmed" and led["entries"]["battery"]["evidence"] == [{"by": "seller"}]
    L.drop_photo(led, "p5")            # 하자는 남고 근접 사진만 다시 필요
    assert L.next_step(led)["key"] == "defect:1"


def test_every_line_has_evidence_and_ledger_is_json():
    led = json.loads(json.dumps(_filled(), ensure_ascii=False))
    ls = L.lines(led)
    assert L.ready(led) and ls and all(x["evidence"] for x in ls)
    assert next(x for x in ls if x["key"] == "defect:1")["evidence"][0] == {"by": "photo", "file_id": "p5"}


@pytest.mark.parametrize("v", ["", "abc", 0, 101, True, None])
def test_bad_battery_is_refused(v):
    with pytest.raises(ValueError):
        L.answer(L.new("phone"), "battery", v)


def test_josa():
    assert [L._josa(w, "이", "가") for w in ("찍힘", "까짐", "때", "76%")] == ["이", "이", "가", "이(가)"]
    assert [L._josa(w, "으로", "로") for w in ("찍힘", "얼룩", "때", "실")] == ["으로", "으로", "로", "로"]


def test_unsupported_kind():
    with pytest.raises(ValueError):
        L.new("shoes")

"""판매글 장부 (12-22) — 외부 호출 없음."""
import json

import pytest

from app.services import sell_ledger as L
from app.services.sell_specs import KINDS

FRONT, BACK = "comp:휴대폰 앞면 (화면)", "comp:휴대폰 뒷면 (카메라)"
REF = {"file": "style_iphone.jpg", "note": "겹쳐 세움", "needs": ["휴대폰 뒷면 (카메라)", "휴대폰 앞면 (화면)"]}


def _filled():
    """하자 하나(모서리 찍힘, 근접 사진 p5)까지 다 찬 아이폰 11."""
    led = L.new("phone", REF)
    L.photo(led, FRONT, "p1", True)
    L.photo(led, "face:screen", "p1", True)      # 한 장이 두 묶음을 다 채운다
    L.photo(led, BACK, "p4", True)
    L.photo(led, "face:side", "p3", True)
    L.answer(led, "model", "아이폰 11")
    L.answer(led, "storage", "128GB")
    L.answer(led, "power", "정상 작동")
    L.propose(led, "battery", "76%", "p6")
    L.confirm(led, "battery", True)
    L.answer(led, "repair", "없음")
    L.add_defect(led, "모서리", "찍힘", file_id="p5", close=True)      # 사용감 — 사진은 선택
    L.confirm(led, "defect:1", True)
    L.answer(led, "defects", "done")
    return led


def _text(led):
    return " ".join(x["text"] for x in L.lines(led))


def test_asks_one_thing_at_a_time_in_order_until_ready():
    led, seen = L.new("phone", REF), []
    values = {"model": "아이폰 11", "storage": "128GB", "power": "정상 작동", "battery": 76, "repair": "없음", "defects": "done"}
    while (s := L.next_step(led)):
        seen.append(s["key"])
        assert led["asked"] == s["key"]
        if s["do"] == "photo":
            L.photo(led, s["key"], "p", True)
        else:
            L.answer(led, s["key"], values[s["key"]])
    assert seen == [BACK, FRONT, "face:screen", "face:side", "model", "storage", "power", "battery", "repair", "defects"]   # 선택 칸은 조르지 않는다
    assert L.ready(led) and L.progress(led) == (10, 10)


def test_required_photo_is_never_skipped():
    led = _filled()
    L.drop_photo(led, "p4")
    assert not L.ready(led) and L.next_step(led)["key"] == BACK
    with pytest.raises(ValueError):
        L.answer(led, BACK, L.UNKNOWN)
    for i in range(L.HELP_AFTER):
        L.photo(led, BACK, f"x{i}", False, "흐려요")
    s = L.next_step(led)
    assert s["key"] == BACK and s["help"] and s["ask"].startswith("흐려요")


def test_bad_photo_does_not_replace_good_one():
    led = _filled()
    L.photo(led, FRONT, "blur", False, "흐려요")
    assert L.ready(led) and led["entries"][FRONT]["evidence"] == [{"by": "photo", "file_id": "p1"}]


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


def test_notable_defect_needs_close_up_but_wear_does_not():
    led = _filled()
    L.add_defect(led, "옆면", "잔흠집")
    assert L.ready(led) and L.badge(led) is None and "잔흠집" in _text(led)
    k = L.add_defect(led, "뒷면", "금", major=True)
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
    L.drop_photo(led, "p5")            # 사용감은 사진이 없어도 남는다
    assert L.ready(led) and "찍힘" in _text(led)


def test_dropping_close_up_of_a_notable_defect_asks_for_it_again():
    led = _filled()
    k = L.add_defect(led, "화면", "깨짐", major=True, file_id="p8", close=True)
    L.confirm(led, k, True)
    assert L.ready(led)
    L.drop_photo(led, "p8")
    s = L.next_step(led)
    assert not L.ready(led) and s["key"] == k and s["do"] == "photo"
    assert L.badge(led)["title"] == "(화면 깨짐)"              # 사진을 빼도 하자 표시는 남는다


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
        L.new("tank")


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_can_be_completed(kind):
    """12종 모두 장부가 만들어지고, 묻는 대로 답하면 끝난다. 순서는 구도용 → 하자용 → 사실."""
    led, groups = L.new(kind, {"file": "x.jpg", "needs": ["앞쪽 전체", "옆 띠지 (있으면)"]}), []
    while (s := L.next_step(led)):
        groups.append(s["group"])
        assert len(groups) < 30
        if s["do"] == "photo":
            L.photo(led, s["key"], "p", True)
        elif s["key"] == "defects":
            L.answer(led, "defects", "done")
        else:
            L.answer(led, s["key"], s["options"][0] if s["options"] and s["options"][0] != "몰라요" else "값")
    assert groups == sorted(groups, key=["composition", "defect", "fact"].index) and set(groups) == {"composition", "defect", "fact"}
    assert L.ready(led) and L.notes(led) == [] and L.lines(led)
    assert "comp:옆 띠지 (있으면)" in led["entries"]        # 선택 — 칸은 있고 조르지 않는다


def test_changing_composition_keeps_photos_and_answers():
    led = _filled()
    L.set_ref(led, {"file": "b.jpg", "needs": ["휴대폰 앞면 (화면)", "휴대폰 옆면"]})
    assert led["entries"][FRONT]["evidence"] == [{"by": "photo", "file_id": "p1"}] and BACK not in led["entries"]
    assert led["entries"]["battery"]["value"] == 76 and "defect:1" in led["entries"]
    assert L.next_step(led)["key"] == "comp:휴대폰 옆면"
    L.photo(led, "comp:휴대폰 옆면", "p3", True)             # 이미 있던 사진을 새 칸에 다시 쓴다
    assert L.ready(led) and L.cover_photos(led) == ["p1", "p3"]


@pytest.mark.parametrize("ref", [None, {"file": "x.jpg"}, {"file": "x.jpg", "needs": []}])
def test_missing_composition_is_said_out_loud(ref):
    led = L.new("shoes", ref)
    assert not [f for f in led["slots"] if f["group"] == "composition"] and len(L.notes(led)) == 1
    assert L.next_step(led)["group"] == "defect"


@pytest.mark.parametrize("v,text", [("좋음", "오래 가는"), ("빨리 닳음", "빨리 닳아요"), ("76%", "76%")])
def test_battery_takes_number_or_word(v, text):
    led = _filled()
    L.answer(led, "battery", v)
    assert text in _text(led)


def test_dead_phone_is_not_asked_for_a_lit_screen():
    led = L.new("phone")
    s = L.next_step(led)
    assert s["key"] == "face:screen" and s["can_say_off"]
    L.answer(led, "power", "안 켜짐")
    s = L.next_step(led)
    assert s["label"] == "꺼진 화면" and not s["can_say_off"]
    L.photo(led, "face:screen", "p1", True)
    L.answer(led, "power", "정상 작동")                     # 답을 고치면 꺼진 화면 사진으로는 모자라다
    assert led["entries"]["face:screen"]["status"] == "empty"


def test_defect_seen_from_afar_needs_close_up_after_confirm():
    led = _filled()
    k = L.add_defect(led, "뒷면", "긁힘", file_id="p4")
    s = L.next_step(led)
    assert s["do"] == "confirm_defect" and s["major"] is False
    assert L.badge(led) is None                               # 판매자가 확인하기 전엔 표시하지 않는다
    L.confirm(led, k, True, major=True)                       # AI 는 사용감, 판매자는 눈에 띈다고
    assert not L.ready(led) and "긁힘" not in _text(led) and L.next_step(led)["do"] == "photo"
    L.photo(led, k, "p9", True)
    assert L.ready(led) and "뒷면에 긁힘" in _text(led)


# ── 사진 읽은 결과를 장부에 ──

def _fit(slot, ok=True, reason=""):
    return {"slot": slot, "ok": ok, "reason": reason}


def test_reading_fills_several_slots_and_only_proposes_facts_and_defects():
    led = L.new("phone", REF)
    got = L.apply_reading(led, "p1", {
        "fits": [_fit(FRONT), _fit("face:screen"), _fit("없는 칸")],
        "facts": [{"key": "battery", "value": "76"}, {"key": "battery2", "value": "1"}, {"key": "power", "value": "정상 작동"}],
        "defects": [{"same": None, "where": "화면", "what": "금", "major": True, "close": False}]}, asked=FRONT)
    assert got == {"asked_ok": True, "filled": [FRONT, "face:screen"], "defects": ["defect:1"], "facts": ["battery"]}
    assert led["entries"]["battery"]["status"] == led["entries"]["defect:1"]["status"] == "proposed"
    assert led["entries"]["power"]["status"] == "empty"      # 작동은 사진으로 단정하지 않는다
    assert L.lines(led) == []


def test_reading_another_slot_is_kept_but_asked_is_asked_again():
    led = L.new("phone", REF)
    got = L.apply_reading(led, "p1", {"fits": [_fit(FRONT), _fit("face:side", False, "흐려요")]}, asked=BACK)
    assert got["asked_ok"] is False and got["filled"] == [FRONT]
    s = L.next_step(led)
    assert s["key"] == BACK and "안 보여요" in s["ask"]
    assert led["entries"]["face:side"]["tries"] == 0         # 달라고 하지 않은 칸은 실패로 치지 않는다


def test_reading_known_or_denied_defect():
    led = _filled()
    L.add_defect(led, "뒷면", "긁힘")
    L.apply_reading(led, "p8", {"defects": [{"same": "defect:2", "where": "뒤", "what": "흠", "close": True},
                                            {"same": "denied", "where": "화면", "what": "금", "close": True},
                                            {"same": None, "where": "", "what": "금"}]})
    assert L.ready(led) and "defect:3" not in led["entries"]


def test_dropping_photo_does_not_erase_unanswered_defect():
    led = _filled()
    k = L.add_defect(led, "화면", "금", major=True, file_id="p1")
    L.drop_photo(led, "p1")
    assert led["entries"][k]["status"] == "proposed" and L.cover_mode(led) == "real" and not L.ready(led)


def test_defect_can_grow_but_far_photo_is_not_a_close_up():
    led = _filled()
    L.add_defect(led, "뒷면", "긁힘")
    L.apply_reading(led, "p8", {"fits": [_fit("defect:2")], "defects": [{"same": "defect:2", "close": False, "major": True}]}, asked="defect:2")
    s = L.next_step(led)
    assert s["do"] == "confirm_defect" and s["again"] and s["major"] and L.cover_mode(led) == "real"
    L.confirm(led, "defect:2", True, major=True)
    assert not L.ready(led)
    assert "가까이 보이지 않아요" in L.next_step(led)["ask"]
    got = L.apply_reading(led, "p9", {"defects": [{"same": "defect:2", "close": True}]}, asked="defect:2")
    assert got["asked_ok"] and L.ready(led)
    L.drop_photo(led, "p9")
    assert not L.ready(led)                                   # 멀리서 찍은 p8 만 남는다


def test_trouble_is_never_written_next_to_no_defect():
    led = L.new("phone")
    L.answer(led, "power", "켜지지만 문제 있음")
    with pytest.raises(ValueError):                           # 무엇이 문제인지 적기 전엔 끝낼 수 없다
        L.answer(led, "defects", "done")
    assert L.badge(led)["text"] == "하자 있음 · 작동 문제"
    L.add_defect(led, "스피커", "소리 안 남", unseen=True)
    L.answer(led, "defects", "done")
    assert L.badge(led) == {"text": "하자 있음 · 스피커 소리 안 남", "title": "(스피커 소리 안 남)"}
    assert "하자는 없어요" not in _text(led)


def test_unseen_trouble_needs_no_photo_and_can_be_removed():
    led = _filled()
    k = L.add_defect(led, "스피커", "소리 안 남", major=True, unseen=True)
    assert L.ready(led) and "스피커: 소리 안 남" in _text(led) and L.cover_mode(led) == "real"
    L.remove_defect(led, k)
    assert L.cover_mode(led) == "generate" and led["denied"] == []
    L.remove_defect(led, "defect:1")                          # AI 가 본 것은 아니라고 한 것으로 남는다
    assert led["denied"] and "하자는 없어요" not in _text(led)


def test_confirmed_photo_is_not_swapped_and_answered_value_is_not_asked_again():
    led = _filled()
    L.apply_reading(led, "p9", {"fits": [_fit(BACK)], "facts": [{"key": "model", "value": "iPhone 11"}]}, asked="face:side")
    assert led["entries"][BACK]["evidence"][0]["file_id"] == "p4"
    assert L.next_step(led)["do"] == "choose"
    L.answer(led, "model", "아이폰 11")
    L.propose(led, "model", "IPHONE11", "p10")
    assert led["entries"]["model"]["conflict"] is None


def test_storage_takes_other_sizes():
    led = L.new("phone")
    L.propose(led, "storage", "256 gb", "p")
    assert led["entries"]["storage"]["value"] == "256GB"
    L.answer(led, "storage", "32GB")


def test_warning_next_to_a_value_is_confirmed_and_written_with_it():
    led = _filled()
    led["entries"]["battery"] = L._empty()
    L.apply_reading(led, "p6", {"facts": [{"key": "battery", "value": "100", "warning": "정품 배터리 확인 불가"}]})
    assert "정품 배터리 확인 불가" in L.next_step(led)["ask"] and "100" not in _text(led)
    L.confirm(led, "battery", True)
    assert "100%예요 (정품 배터리 확인 불가)." in _text(led)
    L.answer(led, "battery", 90)
    assert "확인 불가" not in _text(led)


def test_new_warning_on_an_answered_value_is_asked_once():
    led = _filled()
    L.propose(led, "battery", 76, "p7", "정품 확인 불가")
    assert L.next_step(led)["do"] == "confirm"
    L.confirm(led, "battery", False)
    L.propose(led, "battery", 76, "p8", "정품 확인 불가")
    assert L.ready(led) and "76%예요." in _text(led)


def test_changed_power_answer_reopens_a_finished_post():
    led = _filled()
    L.answer(led, "power", "켜지지만 문제 있음")
    assert not L.ready(led)
    s = L.next_step(led)
    assert s["key"] == "defects" and s["explain"]
    L.answer(led, "power", "안 켜짐")                          # 그 자체로 설명 — 화면 사진만 다시
    assert L.badge(led)["title"] == "(전원 안 켜짐)" and "defects" not in L.missing(led)


def test_seller_sets_level_and_is_asked_about_growth_only_once():
    led = _filled()
    k = L.add_defect(led, "화면", "금", major=True, file_id="p1")
    L.confirm(led, k, True, major=False)                      # AI 는 눈에 띈다고, 판매자는 사용감이라고
    assert L.ready(led) and L.badge(led) is None
    assert L.cover_mode(led) == "real"                        # 낮춰도 생성으로 가리지 않는다
    L.see_again(led, k, "p8", close=False, major=True)
    assert L.ready(led)                                       # 이미 정한 단계는 또 묻지 않는다


def test_growth_denied_keeps_the_defect_as_wear():
    led = _filled()
    L.see_again(led, "defect:1", "p8", close=False, major=True)
    assert L.next_step(led)["again"]
    L.confirm(led, "defect:1", False)
    assert L.ready(led) and led["entries"]["defect:1"]["value"]["major"] is False and led["denied"] == []


def test_lowered_then_removed_defect_still_uses_real_photo():
    led = _filled()
    k = L.add_defect(led, "화면", "금", major=True, file_id="p1")
    L.confirm(led, k, True, major=False)
    L.remove_defect(led, k)
    assert L.cover_mode(led) == "real"


def test_unseen_trouble_seen_in_a_photo_needs_the_photo():
    led = _filled()
    L.answer(led, "power", "켜지지만 문제 있음")
    k = L.add_defect(led, "화면", "줄 감", unseen=True)
    assert L.ready(led)
    L.see_again(led, k, "p8", close=False, major=True)
    L.confirm(led, k, True, major=True)
    assert L.next_step(led)["key"] == k and L.next_step(led)["do"] == "photo"
    L.add_defect(led, "화면", "줄 감", unseen=True)          # 다시 "안 보인다"고 적어 건너뛸 수 없다
    assert not L.ready(led)
    L.photo(led, k, "p9", True)
    assert L.ready(led)                                       # 무엇이 안 되는지는 이미 적었다


def test_same_defect_written_again_as_unseen_explains_the_trouble():
    led = _filled()
    k = L.add_defect(led, "스피커", "소리 안 남", major=True)
    L.answer(led, "power", "켜지지만 문제 있음")
    assert L.add_defect(led, "스피커", "소리 안 남", unseen=True) == k
    assert L.ready(led)

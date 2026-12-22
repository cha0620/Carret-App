"""app.services.ai.detector - 순수 함수 + `_call`(VLM 호출 래퍼) 트레이싱 투명성.

`_call` 은 공용 클라이언트 `app.core.vlm.get_client()` 를 쓰는데,
detector 모듈이 `from app.core.vlm import get_client` 로 이름을 가져오므로
`detector.get_client` 자체를 가짜 클라이언트를 돌려주는 함수로 바꿔치기해서
실제 네트워크 없이 검증한다.
"""
import json

import pytest

import app.core.tracing as tracing
from app.services.ai import detector
from app.services.ai.detector import (
    _box, _call, _usage, all_preserved, check_photo,
)


@pytest.fixture(autouse=True)
def disable_langfuse(monkeypatch):
    monkeypatch.setattr(tracing, "_client", None, raising=False)
    monkeypatch.setattr(tracing, "_disabled", True, raising=False)
    yield


# ── 순수 함수 (기존) ─────────────────────────────
def test_box_fixes_swapped_coords():                 # 회귀: 전치 사건
    b = _box({"x1": 600, "y1": 100, "x2": 300, "y2": 400})
    assert (b["x1"], b["y1"], b["x2"], b["y2"]) == (300, 100, 600, 400)


# ── _usage() 엣지 케이스 ─────────────────────────
class _Usage:
    def __init__(self, prompt=None, candidates=None, total=None):
        self.prompt_token_count = prompt
        self.candidates_token_count = candidates
        self.total_token_count = total


class _Resp:
    def __init__(self, usage_metadata=None):
        self.usage_metadata = usage_metadata


def test_usage_folds_thinking_tokens_into_output():
    """생각 토큰은 출력 단가로 청구되므로 output 에 합친다."""
    u = _Usage(prompt=10, candidates=5, total=115)
    u.thoughts_token_count = 100
    assert _usage(_Resp(usage_metadata=u)) == {"input": 10, "output": 105, "thoughts": 100, "total": 115}


# ── _call(): 가짜 VLM 클라이언트 ────────────────
class FakeModels:
    def __init__(self, text, usage_metadata=None):
        self._text = text
        self._usage_metadata = usage_metadata
        self.last_kwargs = None

    def generate_content(self, **kwargs):
        self.last_kwargs = kwargs
        return _Resp2(self._text, self._usage_metadata)


class _Resp2:
    def __init__(self, text, usage_metadata):
        self.text = text
        self.usage_metadata = usage_metadata


def _make_fake_get_client(text, usage_metadata=None):
    """detector.get_client 자리에 넣을 함수: 호출하면 `.models.generate_content(**kw)`
    를 갖는 가짜 클라이언트를 리턴."""
    models = FakeModels(text, usage_metadata)

    class _Client:
        def __init__(self):
            self.models = models

    client = _Client()
    return (lambda: client), models


def test_call_json_decode_error_returns_empty_dict(monkeypatch):
    import app.services.ai.detector as detector
    fake_get_client, _ = _make_fake_get_client("not valid json{{{")
    monkeypatch.setattr(detector, "get_client", fake_get_client)

    data = _call(b"imgbytes", "prompt text", "detect")

    assert data == {}


def test_check_photo_vlm_exception_open_fallback(monkeypatch):
    """VLM 호출 자체가 예외를 던져도 재생성 루프에 태우지 않도록 valid=True 로
    개방형 폴백."""
    import app.services.ai.detector as detector

    def _boom(*a, **kw):
        raise RuntimeError("network down")
    monkeypatch.setattr(detector, "_call", _boom)

    result = check_photo(b"imgbytes")

    assert result == {"valid": True, "reason": ""}


def test_from_box_2d_maps_gemini_order_to_xy():
    """box_2d 는 [ymin, xmin, ymax, xmax] — y 가 먼저 (가로세로 전치 버그 방지)."""
    from app.services.ai.detector import _from_box_2d
    c = _from_box_2d({"what": "bear", "preserved": True, "box_2d": [493, 125, 851, 615]})
    assert (c["x1"], c["y1"], c["x2"], c["y2"]) == (125, 493, 615, 851)
    assert "box_2d" not in c


def test_all_preserved_fails_when_fewer_checks_than_anchors():
    """VLM 이 빈 응답/일부만 답하면 확인 못 한 앵커가 있으니 통과가 아니다."""
    assert all_preserved([], expected=2) is False
    assert all_preserved([{"preserved": True}], expected=2) is False
    assert all_preserved([{"preserved": True}, {"preserved": True}], expected=2) is True


def test_verify_normalizes_string_bool_and_bad_boxes(monkeypatch):
    """"false" 문자열이 True 로 새면 게이트가 fail-open — bool 로 정규화, 못 쓰는 좌표는 지움."""
    from app.services.ai import detector
    monkeypatch.setattr(detector, "_call", lambda *a, **k: {"checks": [
        {"what": "stain", "preserved": "false"},
        {"what": 7, "preserved": "true", "x1": 1.5, "y1": 2, "x2": 3, "y2": 4},
        {"what": "no flag"},
        "junk",
    ]})
    checks = detector.verify_and_locate(b"img", [{"what": "a", "where": "b"}] * 3)
    assert [c["preserved"] for c in checks] == [False, True, False]
    assert checks[1]["what"] == "7" and "x1" not in checks[1]
    assert detector.all_preserved(checks, expected=3) is False


MALFORMED = [
    {},                              # JSON 파싱 실패 → _call 이 {} 반환
    {"defects": None},
    {"defects": "none"},
    {"defects": {"what": "stain"}},
    {"other": []},
    [],
    None,
    "defects",
]


# ── read_item_text(strict=...) : 가드용 결과 읽기 ──
@pytest.mark.parametrize("resp", [{}, {"texts": None},])
def test_read_item_text_strict_raises_without_texts_list(monkeypatch, resp):
    from app.services.ai import detector
    monkeypatch.setattr(detector, "_call", lambda *a, **k: resp)
    with pytest.raises(ValueError):
        detector.read_item_text(b"img", "shoe", strict=True)


# ── 호출 이름별 이미지 해상도 · 모델 (app.core.vlm) ──
from app.core.config import settings as _settings  # noqa: E402


@pytest.fixture()
def vlm_defaults(monkeypatch):
    """.env 덮어쓰기 없이 코드 기본값만."""
    monkeypatch.setattr(_settings, "vlm_media_resolution", {})
    monkeypatch.setattr(_settings, "vlm_models", {})
    monkeypatch.setattr(_settings, "VLM_MODEL", "base-model")


def test_call_uses_per_call_model_override(monkeypatch, vlm_defaults):
    import app.services.ai.detector as detector
    monkeypatch.setattr(_settings, "vlm_models", {"classify": "lite-model"})
    fake_get_client, models = _make_fake_get_client(json.dumps({"ok": True}))
    monkeypatch.setattr(detector, "get_client", fake_get_client)
    _call(b"i", "p", "classify")
    assert models.last_kwargs["model"] == "lite-model"
    _call(b"i", "p", "detect")
    assert models.last_kwargs["model"] == "base-model"


# ══ analyze(): 파이프라인 첫 단계 (VLM 1회, 예전 classify + detect) ══
_ANALYZE_FULL = {
    "item": "  electric shaver ", "considered": ["logo", " model text ", ""],
    "item_box_2d": [100, 200, 700, 800],
    "photo_type": "product", "wear_level": "none", "watermark": "background",
    "text_level": "simple",
    "marks": [{"what": " BRAUN ", "where": " front "}, {"what": "Series 9", "where": "side"}],
}


def _analyze_with(monkeypatch, resp):
    seen = []
    monkeypatch.setattr(detector, "_call",
                        lambda img, prompt, name="": seen.append((img, name)) or resp)
    return seen


def test_analyze_parses_full_response(monkeypatch):
    seen = _analyze_with(monkeypatch, _ANALYZE_FULL)
    out = detector.analyze(b"img")
    assert seen == [(b"img", "analyze")]          # VLM 1회, 호출 이름 "analyze"
    assert out == {
        "item": "electric shaver",
        "considered": ["logo", "model text"],       # 빈 문자열 제외, strip
        "anchors": [{"category": "print", "what": "BRAUN", "where": "front",
                     "on": "main", "size": "large"},
                    {"category": "print", "what": "Series 9", "where": "side",
                     "on": "main", "size": "large"}],   # on · size 없으면 main · large
        # box_2d = [ymin, xmin, ymax, xmax] → x1=xmin ...
        "item_box": {"x1": 200, "y1": 100, "x2": 800, "y2": 700},
        "photo_type": "product", "wear_level": "none", "watermark": "background",
        "text_level": "simple",
        "item_count": 1, "item_cut_off": False, "pieces_overlap": False, "objects": [],
    }


@pytest.mark.parametrize("raw", [None, "", "unknown",])
def test_analyze_unknown_values_fall_back_to_defaults(monkeypatch, raw):
    resp = {"marks": [], "photo_type": raw, "wear_level": raw, "watermark": raw, "text_level": raw}
    _analyze_with(monkeypatch, resp)
    out = detector.analyze(b"x")
    assert out["photo_type"] == "product"
    assert out["wear_level"] == "light"
    assert out["watermark"] == "none"
    assert out["text_level"] == "simple"


@pytest.mark.parametrize("resp", [
    {},                                   # JSON 깨짐 → _call 이 {} 반환
    {"item": "cup", "text_level": "none"},   # marks 키 없음
    {"marks": None},])
def test_analyze_without_marks_list_raises(monkeypatch, resp):
    _analyze_with(monkeypatch, resp)
    with pytest.raises(ValueError, match="marks"):
        detector.analyze(b"x")


def test_analyze_propagates_call_exceptions(monkeypatch):
    """_call 예외는 삼키지 않는다 — 재시도/detect_failed 판단은 pipeline.analyze 몫."""
    def boom(*a, **k):
        raise RuntimeError("vlm down")
    monkeypatch.setattr(detector, "_call", boom)
    with pytest.raises(RuntimeError):
        detector.analyze(b"x")


def test_analyze_null_what_is_dropped_like_empty(monkeypatch):
    """JSON null 은 빈 값 — 'None' 이라는 마크가 되면 안 된다 (_text: None → "")."""
    _analyze_with(monkeypatch, {"text_level": "none",
                                "marks": [{"what": None, "where": None}],
                                "considered": [None, "logo"]})
    out = detector.analyze(b"x")
    assert out["anchors"] == []
    assert out["text_level"] == "none"
    assert out["considered"] == ["logo"]


@pytest.mark.parametrize("raw", [
    # 예전 scene 값·옛 플래그 이름은 photo_type 으로 인정하지 않는다
    "partial_view", "single_item", "multiple_items",])
def test_analyze_photo_type_unknown_falls_back_to_product_and_logs(monkeypatch, caplog, raw):
    _analyze_with(monkeypatch, {"marks": [], "photo_type": raw})
    assert detector.analyze(b"x")["photo_type"] == "product"
    assert "photo_type 없음/모름" in caplog.text


def test_analyze_item_cut_off_missing_is_false(monkeypatch):
    """옛 프롬프트 응답(키 없음)은 예전 동작 — 잘리지 않은 것으로."""
    _analyze_with(monkeypatch, {"marks": []})
    assert detector.analyze(b"x")["item_cut_off"] is False


@pytest.mark.parametrize("texts", ["missing", None,])
def test_analyze_without_texts_list_leaves_key_out(monkeypatch, texts):
    """옛 프롬프트(texts 없음) · 이상한 값이면 키가 없다 — read_text 가 예전처럼 따로 읽는다."""
    resp = dict(_ANALYZE_FULL) if texts == "missing" else {**_ANALYZE_FULL, "texts": texts}
    _analyze_with(monkeypatch, resp)
    assert "item_texts" not in detector.analyze(b"img")


def test_analyze_parses_objects_for_sell_choice(monkeypatch):
    """10-03: 사진 속 물건 목록 — 사용자가 팔 물건을 고른다. 이름 · 박스가 이상한 항목은 뺀다."""
    _analyze_with(monkeypatch, {"marks": [], "objects": [
        {"what": " CD ", "box_2d": [100, 50, 900, 450], "for_sale": True},
        {"what": "CD", "box_2d": [100, 550, 900, 950]},                       # for_sale 없음 → True
        {"what": "keyboard", "box_2d": [0, 0, 80, 1000], "for_sale": False},
        {"what": "", "box_2d": [0, 0, 10, 10]}, {"what": "bad box", "box_2d": [1, 2]}, "junk",
        *({"what": f"o{i}", "box_2d": [0, 0, 10, 10]} for i in range(20))]})
    objs = detector.analyze(b"x")["objects"]
    assert objs[0] == {"what": "CD", "box": {"x1": 50, "y1": 100, "x2": 450, "y2": 900}, "for_sale": True,
                       "role": "main"}
    assert objs[1]["for_sale"] is True and objs[2] == {"what": "keyboard", "for_sale": False, "role": "main",
                                                        "box": {"x1": 0, "y1": 0, "x2": 1000, "y2": 80}}
    assert len(objs) == detector.MAX_OBJECTS and all(o["what"] for o in objs)


# ── 10-03: _parse_objects 직접 (위 analyze 경유 테스트와 겹치지 않는 경계) ──
from app.services.ai.detector import _parse_objects  # noqa: E402


@pytest.mark.parametrize("raw,expected", [
    (False, False), (True, True), (None, True),])
def test_parse_objects_for_sale_false_like_values(raw, expected):
    """for_sale 은 False · 0 · "false" 면 팔지 않는 물건, 없거나 그 밖이면 팔 물건 (기본 체크)."""
    out = _parse_objects([{"what": "a", "box_2d": [0, 0, 10, 10], "for_sale": raw}])
    assert out[0]["for_sale"] is expected




# ── confidence (10-04) ─────────────────────────
@pytest.mark.parametrize("conf,expected", [
    (0.8, 0.8), (1, 1.0), (True, None), ("0.9", None), (1.5, None),
])
def test_check_photo_keeps_only_valid_confidence(monkeypatch, conf, expected):
    monkeypatch.setattr(detector, "_call", lambda *a, **k: {
        "valid": True, "reason": "", "confidence": conf})
    out = check_photo(b"img")
    assert out.get("confidence") == expected
    if expected is not None:
        assert type(out["confidence"]) is float


# ── verify_combined (10-05): checks 깨지면 예외, added 만 깨지면 None ──
def test_verify_combined_parses_checks_and_added(monkeypatch):
    monkeypatch.setattr(detector, "_call_pair", lambda *a, **k: {
        "checks": [{"what": "ACME", "preserved": "true"}, "junk"],
        "added": [{"what": "H4", "where": "chest"}, {"what": ""}]})
    checks, added = detector.verify_combined(b"o", b"r", [{"what": "ACME", "where": "x"}])
    assert [c["preserved"] for c in checks] == [True]
    assert [a["what"] for a in added] == ["H4"]


@pytest.mark.parametrize("resp", [{}, {"checks": None, "added": []}, []])
def test_verify_combined_without_checks_raises(monkeypatch, resp):
    monkeypatch.setattr(detector, "_call_pair", lambda *a, **k: resp)
    with pytest.raises(ValueError):
        detector.verify_combined(b"o", b"r", [{"what": "a", "where": "b"}])


def test_verify_combined_bad_added_is_none(monkeypatch):
    monkeypatch.setattr(detector, "_call_pair", lambda *a, **k: {
        "checks": [{"what": "a", "preserved": True}], "added": "none"})
    assert detector.verify_combined(b"o", b"r", [{"what": "a", "where": "b"}])[1] is None


def test_prep_check_count_mismatch_raises(monkeypatch):
    _analyze_with(monkeypatch, {"checks": [{"visible": True}]})
    with pytest.raises(ValueError):
        detector.prep_check(b"x", ["box", "figure"])


def test_parse_objects_name_ko_only_when_present():
    out = _parse_objects([{"what": "a", "box_2d": [0, 0, 10, 10], "name_ko": "설명서"},
                          {"what": "b", "box_2d": [0, 0, 10, 10]}])
    assert out[0]["name_ko"] == "설명서" and "name_ko" not in out[1]


# ── photo_review (10-09) ──
def test_photo_review_parses_and_clamps(monkeypatch):
    """shows 40자 · missing 최대 4 · base 범위 밖이면 0 · with 는 중복 · base 제외 · 최대 2."""
    import json as _json
    import app.services.ai.detector as detector
    body = {"photos": [{"index": 1, "shows": "가" * 60}, {"index": 9, "shows": "x"}],
            "missing": [{"what": f"m{i}", "hint": "h"} for i in range(6)],
            "base": 7, "with": [0, 2, 2, 1, True]}
    fake_get_client, _ = _make_fake_get_client(_json.dumps(body))
    monkeypatch.setattr(detector, "get_client", fake_get_client)
    out = detector.photo_review([b"a", b"b", b"c"])
    assert out["photos"] == ["", "가" * 40, ""]
    assert len(out["missing"]) == 4 and out["base"] == 0 and out["with"] == [2, 1]


def test_photo_review_without_photos_raises(monkeypatch):
    import pytest
    import app.services.ai.detector as detector
    fake_get_client, _ = _make_fake_get_client("not json")
    monkeypatch.setattr(detector, "get_client", fake_get_client)
    with pytest.raises(ValueError):
        detector.photo_review([b"a"])


# ── sell_read (12-22) ──
SELL_ARGS = ("스마트폰", [{"key": "comp:앞면", "label": "앞면", "group": "composition"}, {"key": "face:side", "label": "옆면", "group": "defect"}],
             [{"key": "denied", "where": "화면", "what": "금"}], [{"key": "battery", "label": "배터리", "options": ["좋음"]}])


def test_sell_read_maps_ids_back_and_drops_unknown(monkeypatch):
    import json as _json
    import app.services.ai.detector as detector
    body = {"photos": [
        {"index": 1, "fits": [{"slot": "S2", "ok": False, "reason": "흐려요."}, {"slot": "S9", "ok": True}],
         "defects": [{"same": "D1", "where": "화면", "what": "금", "close": True}, "x"], "facts": [{"fact": "F1", "value": 76}, {"fact": "F7", "value": "a"}]},
        {"index": 0, "fits": [], "defects": [], "facts": []}]}
    fake, _ = _make_fake_get_client(_json.dumps(body))
    monkeypatch.setattr(detector, "get_client", fake)
    first, second = detector.sell_read([b"a", b"b"], *SELL_ARGS, sketch=b"s")
    assert first == {"fits": [], "defects": [], "facts": []}
    assert second == {"fits": [{"slot": "face:side", "ok": False, "reason": "흐려요"}],
                      "defects": [{"same": "denied", "where": "화면", "what": "금", "major": False, "close": True}],
                      "facts": [{"key": "battery", "value": "76", "warning": ""}]}


@pytest.mark.parametrize("text", ["not json", "[]", '{"photos": []}', '{"photos": [{"index": 0}]}',
                                  '{"photos": [{"index": 0}, {"index": 1}]}',
                                  '{"photos": [{"index": 0, "fits": [{"slot": "S1", "ok": "yes"}], "defects": [], "facts": []}, {"index": 1, "fits": [], "defects": [], "facts": []}]}'])
def test_sell_read_broken_or_partial_raises(monkeypatch, text):
    """한 장이라도 답이 없으면 실패로 — "안 보인다" 로 오해해 다시 찍으라고 하지 않게."""
    import app.services.ai.detector as detector
    fake, _ = _make_fake_get_client(text)
    monkeypatch.setattr(detector, "get_client", fake)
    with pytest.raises(ValueError):
        detector.sell_read([b"a", b"b"], *SELL_ARGS)


# ── composition_check (10-11) ──
def test_composition_check_parses_and_requires_ok(monkeypatch):
    """모델이 정답 구도로 못 만든다고 하면 어느 방면이 필요한지 — ok 가 bool 이 아니면 예외."""
    import json as _json
    import pytest
    import app.services.ai.detector as detector
    fake, _ = _make_fake_get_client(_json.dumps({"ok": False, "need": "앞에서 비스듬히 찍은 사진", "why": "옆면이 안 보여요"}))
    monkeypatch.setattr(detector, "get_client", fake)
    assert detector.composition_check([b"a"], b"ans") == {"ok": False, "need": "앞에서 비스듬히 찍은 사진", "why": "옆면이 안 보여요"}
    fake, _ = _make_fake_get_client(_json.dumps({"ok": "yes"}))
    monkeypatch.setattr(detector, "get_client", fake)
    with pytest.raises(ValueError):
        detector.composition_check([b"a"], b"ans")


# ── photo_review fit (10-11) ──
def _review(monkeypatch, body, answer=None):
    import json as _json
    fake_get_client, _ = _make_fake_get_client(_json.dumps({"photos": [], **body}))
    monkeypatch.setattr(detector, "get_client", fake_get_client)
    return detector.photo_review([b"a"], answer=answer)


def test_photo_review_fit_none_without_answer(monkeypatch):
    out = _review(monkeypatch, {"fit": {"ok": False, "need": "뒷면"}})
    assert out["fit"] is None


def test_photo_review_fit_false_keeps_need_truncated(monkeypatch):
    out = _review(monkeypatch, {"fit": {"ok": False, "need": "가" * 100}}, answer=b"ans")
    assert out["fit"] == {"ok": False, "need": "가" * 80}


def test_photo_review_fit_true_clears_need(monkeypatch):
    out = _review(monkeypatch, {"fit": {"ok": True, "need": "뒷면"}}, answer=b"ans")
    assert out["fit"] == {"ok": True, "need": ""}


def test_photo_review_fit_non_bool_ok_is_none(monkeypatch):
    out = _review(monkeypatch, {"fit": {"ok": "true", "need": "x"}}, answer=b"ans")
    assert out["fit"] is None


def test_photo_review_prompt_fit_only_with_answer():
    from app import prompts as P
    assert '"fit"' in P.photo_review_prompt(2, True)
    assert '"fit"' not in P.photo_review_prompt(2, False)




# ── photo_review: 정답 기준 더 필요한 사진 (10-11) ──
def test_photo_review_prompt_missing_is_for_answer_when_ref():
    """정답이 있으면 정답 글(note · layout · needs)이 들어가고 missing 은 "정답을 만들려면" 기준, 없으면 신뢰 기준."""
    from app.prompts import photo_review_prompt
    ref = {"note": "장난감 — 상자 뒤, 내용물 앞", "layout": "Stand the box at the back.", "needs": ["레고 상자 앞면"]}
    with_ans = photo_review_prompt(3, True, ref)
    assert "ANSWER photo: 장난감 — 상자 뒤, 내용물 앞" in with_ans and "Stand the box at the back." in with_ans
    assert "LINE DRAWING" in with_ans
    assert "- 레고 상자 앞면" in with_ans and "ANSWER photo will be redrawn" in with_ans
    assert "buyer can trust" not in with_ans
    plain = photo_review_prompt(3, False, ref)
    assert "buyer can trust" in plain and "ANSWER" not in plain

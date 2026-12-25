"""새 검사 same_product (12-25 실험 2) — 사진 전부 + 결과, 호출 1번. 실제 호출 없음."""
import json

import pytest

import app.core.tracing as tracing
from app.core.config import Settings, settings
from app.services.ai import detector
from app.services.pipeline import checks

ASKS = ("logo_text", "shape_parts", "color_material", "added", "count")


def _answer(**kw):
    return {"checks": [{"ask": a, "answer": kw.get(a, "same"), "what": "손잡이가 다름" if a in kw else "", "where": ""} for a in ASKS]}


@pytest.fixture()
def fake_vlm(monkeypatch):
    monkeypatch.setattr(tracing, "_disabled", True, raising=False)
    calls = []

    def _set(data):
        class Models:
            def generate_content(self, **kw):
                calls.append(kw)
                return type("R", (), {"text": json.dumps(data), "usage_metadata": None})()
        client = type("C", (), {"models": Models()})()
        monkeypatch.setattr(detector, "get_client", lambda: client)
        return calls
    return _set


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setattr(settings, "verify_same_product", True)
    monkeypatch.setattr(checks, "_extra_views", lambda s: [b"p2", b"p3"])
    monkeypatch.setattr(checks, "_verify_marks", lambda *a: pytest.fail("옛 검사를 불렀다"))


def test_off_by_default():
    assert Settings.model_fields["verify_same_product"].default is False


def test_one_call_with_every_photo_and_the_result(fake_vlm):
    calls = fake_vlm(_answer())
    assert detector.same_product([b"p1", b"p2", b"p3"], b"result")["verdict"] == "same"
    images = [p.inline_data.data for p in calls[0]["contents"] if not isinstance(p, str)]
    assert len(calls) == 1 and images == [b"p1", b"p2", b"p3", b"result"]


@pytest.mark.parametrize("answers, verdict", [
    ({"logo_text": "disclose"}, "disclose"),
    ({"logo_text": "disclose", "count": "unknown"}, "unknown"),
    ({"logo_text": "unknown", "shape_parts": "different"}, "different"),
])
def test_verdict_is_the_worst_answer(fake_vlm, answers, verdict):
    fake_vlm(_answer(**answers))
    assert detector.same_product([b"p"], b"r")["verdict"] == verdict


@pytest.mark.parametrize("bad", [{}, [], {"checks": []}, {"checks": _answer()["checks"][:4]}, _answer(count="maybe")])
def test_missing_or_odd_answer_is_an_error(fake_vlm, bad):
    fake_vlm(bad)
    with pytest.raises(ValueError):
        detector.same_product([b"p"], b"r")


@pytest.mark.parametrize("verdict, passed, failed", [
    ("same", True, False), ("disclose", True, False), ("different", False, False), ("unknown", False, True)])
def test_pipeline_checks_items_without_a_logo(monkeypatch, on, verdict, passed, failed):
    seen = []
    monkeypatch.setattr(detector, "same_product", lambda photos, r: seen.append((photos, r)) or {"verdict": verdict, "checks": []})
    out = checks._run_verify({"original": b"p1", "anchors": []}, b"r")
    assert seen == [([b"p1", b"p2", b"p3"], b"r")]
    assert (out["gate_passed"], out["verify_failed"]) == (passed, failed)


def test_call_failure_is_unknown_never_passed(monkeypatch, on):
    def boom(*a):
        raise TimeoutError
    monkeypatch.setattr(detector, "same_product", boom)
    out = checks._run_verify({"original": b"p", "anchors": []}, b"r")
    assert out["same_product"]["verdict"] == "unknown" and out["gate_passed"] is False and out["verify_failed"]

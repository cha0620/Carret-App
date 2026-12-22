"""판매글 장부 API (12-22) — /api/sell. 모델 호출 없음, 사진은 tmp_path."""
import io

import pytest
from PIL import Image

from app.api.routes import sell


def _jpg():
    b = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(b, "JPEG")
    return b.getvalue()


JPG = ("a.jpg", _jpg(), "image/jpeg")


@pytest.fixture(autouse=True)
def photo_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(sell, "PHOTO_DIR", tmp_path)
    monkeypatch.setattr(sell, "_sessions", {})


def _start(client):
    return client.post("/api/sell").json()["id"]


def _up(client, sid, key, f=JPG):
    return client.post(f"/api/sell/{sid}/photo", data={"key": key}, files={"file": f})


def _act(client, sid, **body):
    return client.post(f"/api/sell/{sid}/act", json=body)


def _up_ok(client, sid, key):
    """올리고 판매자가 [이 사진 맞아요]"""
    v = _up(client, sid, key).json()
    fid = v["step"]["file_id"]
    return _act(client, sid, do="photo_check", file_id=fid, yes=True).json(), fid


def test_full_flow_ready_with_evidence(client):
    sid = _start(client)
    _, fid = _up_ok(client, sid, "front")
    _up_ok(client, sid, "back")
    for k, v in [("model", "아이폰 13"), ("storage", "128GB"), ("power", "정상 작동"),
                 ("battery", "87"), ("repair", "없음")]:
        assert _act(client, sid, do="answer", key=k, value=v).status_code == 200
    _act(client, sid, do="defect", where="뒷면", what="흠집")
    v = _act(client, sid, do="defects_done").json()
    assert v["ready"] is False                      # 하자 근접 사진 전
    v, _ = _up_ok(client, sid, "defect:1")
    assert v["ready"] is True
    by_key = {line["key"]: line for line in v["lines"]}
    assert by_key["battery"]["evidence"] == [{"by": "seller"}]
    assert any(e["by"] == "photo" for line in v["lines"] for e in line["evidence"])
    assert client.get(f"/api/sell/{sid}/photo/{fid}").status_code == 200


def test_battery_out_of_range_400(client):
    sid = _start(client)
    assert _act(client, sid, do="answer", key="battery", value=300).status_code == 400


@pytest.mark.parametrize("key,f", [
    ("front", ("a.gif", b"GIF8", "image/gif")),   # 형식
    ("model", JPG),                                # 사진 칸 아님
])
def test_upload_rejected_400(client, key, f):
    sid = _start(client)
    assert _up(client, sid, key, f).status_code == 400


def test_retake_drops_photo_and_sets_retry(client):
    sid = _start(client)
    _, fid = _up_ok(client, sid, "front")
    v = _act(client, sid, do="retake", file_id=fid, reason="흐려요").json()
    assert fid not in v["photos"]
    slot = next(s for s in v["slots"] if s["key"] == "front")
    assert slot["status"] == "retry" and slot["photos"] == []
    assert v["ready"] is False


def test_unknown_sid_404(client):
    assert client.get("/api/sell/" + "0" * 32).status_code == 404


def test_unchecked_photo_does_not_fill_slot(client, tmp_path):
    """확인 전 사진은 칸을 채우지 않고, 다른 답도 막는다. [다시 찍을게요]면 파일까지 지운다 (리뷰 12-22)"""
    sid = _start(client)
    v = _up(client, sid, "front").json()
    fid = v["step"]["file_id"]
    assert v["step"]["do"] == "photo_check" and v["photos"][fid]["pending"] is True
    assert next(s for s in v["slots"] if s["key"] == "front")["settled"] is False
    assert _act(client, sid, do="answer", key="model", value="아이폰").status_code == 400
    assert _up(client, sid, "back").status_code == 400
    v = _act(client, sid, do="photo_check", file_id=fid, yes=False, reason="흐려요").json()
    assert fid not in v["photos"] and not list(tmp_path.glob(f"*{fid}*"))
    assert v["step"]["key"] == "front" and v["step"]["ask"].startswith("흐려요")


def test_photo_number_stable_after_retake(client):
    sid = _start(client)
    _, a = _up_ok(client, sid, "front")
    v, b = _up_ok(client, sid, "back")
    v = _act(client, sid, do="retake", file_id=a).json()
    assert v["photos"][b]["no"] == 2


def test_fake_image_rejected(client):
    sid = _start(client)
    assert _up(client, sid, "front", ("a.jpg", b"\xff\xd8x", "image/jpeg")).status_code == 400

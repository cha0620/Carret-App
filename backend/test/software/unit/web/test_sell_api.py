"""판매글 장부 API (12-22) — /api/sell. 모델은 가짜, 저장소는 test/conftest.py 의 임시 폴더."""
import io

import pytest
from PIL import Image

from app.api.routes import sell
from app.services.persistence import storage


def _jpg():
    b = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(b, "JPEG")
    return b.getvalue()


JPG = ("a.jpg", _jpg(), "image/jpeg")


FRONT, BACK = "comp:휴대폰 앞면 (화면)", "comp:휴대폰 뒷면 (카메라)"
REFS = [{"file": "style_iphone.jpg", "items": ["스마트폰"], "note": "겹쳐", "needs": ["휴대폰 뒷면 (카메라)", "휴대폰 앞면 (화면)"]},
        {"file": "style_iphone2.jpg", "items": ["스마트폰"], "note": "나란히", "needs": ["휴대폰 앞면 (화면)", "옆면"]}]


@pytest.fixture(autouse=True)
def refs(monkeypatch):
    """정답 목록은 git 밖이라 가짜로. 사진 읽기는 .env 와 상관없이 꺼 둔다."""
    monkeypatch.setattr(sell.style_refs, "load", lambda: [dict(e) for e in REFS])
    monkeypatch.setattr(sell.style_refs, "sketch_path", lambda f: f)
    monkeypatch.setattr(sell.style_refs, "sketch", lambda f: (f, b"png"))
    monkeypatch.setattr(sell.settings, "sell_read", False)


@pytest.fixture()
def reader(monkeypatch):
    """detector.sell_read 가짜 — rec["out"] 이 사진마다의 답, 예외면 실패."""
    rec = {"out": {}, "calls": []}

    def fake(images, kind, slots, defects, facts, sketch=None):
        rec["calls"].append({"n": len(images), "slots": [x["key"] for x in slots], "defects": defects, "sketch": sketch})
        if isinstance(rec["out"], Exception):
            raise rec["out"]
        return [{"fits": [], "defects": [], "facts": [], **rec["out"]} for _ in images]
    monkeypatch.setattr(sell.settings, "sell_read", True)
    monkeypatch.setattr(sell.detector, "sell_read", fake)
    return rec


def _start(client):
    return client.post("/api/sell").json()["id"]


def _up(client, sid, key, f=JPG):
    return client.post(f"/api/sell/{sid}/photo", data={"key": key}, files={"file": f})


def _act(client, sid, **body):
    return client.post(f"/api/sell/{sid}/act", json=body)


def _up_ok(client, sid, key, also=()):
    """올리고 판매자가 [이 사진 맞아요]"""
    v = _up(client, sid, key).json()
    fid = v["step"]["file_id"]
    return _act(client, sid, do="photo_check", file_id=fid, yes=True, keys=list(also)).json(), fid


def test_full_flow_ready_with_evidence(client):
    sid = _start(client)
    _, fid = _up_ok(client, sid, FRONT, also=["face:screen"])
    _up_ok(client, sid, BACK)
    _up_ok(client, sid, "face:side")
    for k, v in [("model", "아이폰 13"), ("storage", "128GB"), ("power", "정상 작동"),
                 ("battery", "87"), ("repair", "없음")]:
        assert _act(client, sid, do="answer", key=k, value=v).status_code == 200
    _act(client, sid, do="defect", where="뒷면", what="깨짐", major=True)
    v = _act(client, sid, do="defects_done").json()
    assert v["ready"] is False                      # 하자 근접 사진 전
    v, _ = _up_ok(client, sid, "defect:1")
    assert v["ready"] is True and v["badge"] == {"text": "하자 있음 · 뒷면 깨짐", "title": "(뒷면 깨짐)"}
    by_key = {line["key"]: line for line in v["lines"]}
    assert by_key["battery"]["evidence"] == [{"by": "seller"}]
    assert any(e["by"] == "photo" for line in v["lines"] for e in line["evidence"])
    assert client.get(f"/api/sell/{sid}/photo/{fid}").status_code == 200


def test_battery_out_of_range_400(client):
    sid = _start(client)
    assert _act(client, sid, do="answer", key="battery", value=300).status_code == 400


@pytest.mark.parametrize("key,f", [
    (FRONT, ("a.gif", b"GIF8", "image/gif")),   # 형식
    ("model", JPG),                                # 사진 칸 아님
])
def test_upload_rejected_400(client, key, f):
    sid = _start(client)
    assert _up(client, sid, key, f).status_code == 400


def test_retake_drops_photo_and_sets_retry(client):
    sid = _start(client)
    _, fid = _up_ok(client, sid, FRONT)
    v = _act(client, sid, do="retake", file_id=fid, reason="흐려요").json()
    assert fid not in v["photos"]
    slot = next(s for s in v["slots"] if s["key"] == FRONT)
    assert slot["status"] == "retry" and slot["photos"] == []
    assert v["ready"] is False


def test_unknown_sid_404(client):
    assert client.get("/api/sell/" + "0" * 32).status_code == 404


def test_unchecked_photo_does_not_fill_slot(client):
    """확인 전 사진은 칸을 채우지 않고, 다른 답도 막는다. [다시 찍을게요]면 파일까지 지운다 (리뷰 12-22)"""
    sid = _start(client)
    v = _up(client, sid, FRONT).json()
    fid = v["step"]["file_id"]
    assert v["step"]["do"] == "photo_check" and v["photos"][fid]["pending"] is True
    assert next(s for s in v["slots"] if s["key"] == FRONT)["settled"] is False
    assert _act(client, sid, do="answer", key="model", value="아이폰").status_code == 400
    assert _up(client, sid, BACK).status_code == 400
    v = _act(client, sid, do="photo_check", file_id=fid, yes=False, reason="흐려요").json()
    assert fid not in v["photos"] and storage.load_original(fid) is None
    assert v["step"]["key"] == FRONT and v["step"]["ask"].startswith("흐려요")


def test_photo_number_stable_after_retake(client):
    sid = _start(client)
    _, a = _up_ok(client, sid, FRONT)
    v, b = _up_ok(client, sid, BACK)
    v = _act(client, sid, do="retake", file_id=a).json()
    assert v["photos"][b]["no"] == 2


def test_fake_image_rejected(client):
    sid = _start(client)
    assert _up(client, sid, FRONT, ("a.jpg", b"\xff\xd8x", "image/jpeg")).status_code == 400


def test_session_survives_in_item_json(client):
    sid = _start(client)
    _, fid = _up_ok(client, sid, FRONT)
    item = sell.items._load(sid)
    assert item["photos"][0]["file_id"] == fid and item["sell"]["led"]["entries"][FRONT]["status"] == "confirmed"
    assert client.get(f"/api/sell/{sid}").json()["progress"][0] == 1
    assert client.get(f"/api/items/{sid}").status_code == 200      # 같은 JSON 을 쓰는 옛 길도 깨지지 않는다


def test_kinds_and_unknown_kind(client):
    assert len(client.get("/api/sell/kinds").json()["kinds"]) == 12
    v = client.post("/api/sell?kind=shoes").json()
    assert v["ref"] is None and v["notes"]                          # 정답 구도가 없으면 알린다
    assert client.post("/api/sell?kind=tank").status_code == 400


def test_use_existing_photo_and_change_ref(client):
    sid = _start(client)
    _, fid = _up_ok(client, sid, FRONT)
    v = _act(client, sid, do="ref", value="style_iphone2.jpg").json()
    assert v["step"]["key"] == "comp:옆면" and fid in v["step"]["reuse"] and v["step"]["sketch_url"].endswith("style_iphone2.png")
    v = _act(client, sid, do="use_photo", key="comp:옆면", file_id=fid).json()
    assert v["photos"][fid]["labels"] == ["휴대폰 앞면 (화면)", "옆면"]
    assert _act(client, sid, do="use_photo", key="comp:옆면", file_id="0" * 32).status_code == 400
    assert _act(client, sid, do="ref", value="nope.jpg").status_code == 400


def test_reader_fills_and_proposes(client, reader):
    reader["out"] = {"fits": [{"slot": BACK, "ok": True, "reason": ""}],
                     "defects": [{"same": None, "where": "뒷면", "what": "긁힘", "major": False, "close": False}]}
    sid = _start(client)
    v = _up(client, sid, BACK).json()
    assert reader["calls"][0]["sketch"] == b"png" and BACK in reader["calls"][0]["slots"]
    assert next(s for s in v["slots"] if s["key"] == BACK)["settled"] and "확인했어요" in v["message"]
    assert v["step"]["do"] == "confirm_defect" and v["step"]["file_id"] in v["photos"]
    v = _act(client, sid, do="confirm", key="defect:1", yes=False).json()
    assert v["message"] == "" and v["step"]["key"] == FRONT
    _up(client, sid, FRONT)
    assert reader["calls"][1]["defects"] == [{"key": "denied", "where": "뒷면", "what": "긁힘", "major": False, "unseen": False}]


@pytest.mark.parametrize("ai,body,badge", [
    (True, {}, True),                                      # major 를 안 보내면 AI 가 본 단계 그대로
    (True, {"major": False}, False),                       # 판매자가 사용감으로 낮춘다
    (False, {"major": True}, True),                        # 판매자가 눈에 띄는 하자로 올린다
])
def test_confirm_defect_level_reaches_badge(client, reader, ai, body, badge):
    reader["out"] = {"fits": [{"slot": BACK, "ok": True, "reason": ""}],
                     "defects": [{"same": None, "where": "뒷면", "what": "긁힘", "major": ai, "close": True}]}
    sid = _start(client)
    v = _up(client, sid, BACK).json()
    assert v["step"]["major"] is ai and v["badge"] is None      # 확인 전에는 표시하지 않는다
    v = _act(client, sid, do="confirm", key="defect:1", yes=True, **body).json()
    assert bool(v["badge"]) is badge


def test_reader_failure_changes_nothing_and_falls_back_to_seller(client, reader):
    reader["out"] = ValueError("깨짐")
    sid = _start(client)
    v = _up(client, sid, BACK).json()
    assert "확인하지 못했어요" in v["message"] and v["step"]["do"] == "photo_check" and v["progress"][0] == 0
    v = _act(client, sid, do="photo_check", file_id=v["step"]["file_id"], yes=True).json()
    assert v["progress"][0] == 1


def test_changing_ref_rereads_existing_photos(client, reader):
    reader["out"] = {"fits": [{"slot": FRONT, "ok": True, "reason": ""}]}
    sid = _start(client)
    _up(client, sid, FRONT)
    reader["out"] = {"fits": [{"slot": "comp:옆면", "ok": True, "reason": ""}, {"slot": "face:side", "ok": True, "reason": ""}]}
    v = _act(client, sid, do="ref", value="style_iphone2.jpg").json()
    done = {s["key"] for s in v["slots"] if s["settled"]}
    assert done == {FRONT, "comp:옆면"} and len(reader["calls"]) == 2


def _complete(client, major=False):
    sid = _start(client)
    _, fid = _up_ok(client, sid, FRONT, also=[BACK, "face:screen", "face:side"])
    for k, v in [("model", "아이폰 13"), ("storage", "128GB"), ("power", "정상 작동"), ("battery", "좋음"), ("repair", "없음")]:
        _act(client, sid, do="answer", key=k, value=v)
    if major:
        _act(client, sid, do="defect", where="화면", what="깨짐", major=True)
        _act(client, sid, do="use_photo", key="defect:1", file_id=fid)
    return sid, fid, _act(client, sid, do="defects_done").json()


@pytest.fixture()
def jobs(monkeypatch):
    """변환 작업 가짜 — 요청만 기록하고, finish 로 끝낸다."""
    sent = []

    def fake(req):
        sent.append(req)
        return {"job_id": sell.progress.create(req.file_id)[0].id}
    monkeypatch.setattr(sell.progress, "_jobs", {})
    monkeypatch.setattr(sell.transform, "start_transform_job", fake)
    return sent


def test_cover_job_survives_reload_and_belongs_to_its_inputs(client, jobs):
    sid, fid, v = _complete(client)
    assert v["ready"] and v["cover"]["can_make"]
    v = _act(client, sid, do="cover").json()
    assert v["cover"]["making"] and jobs[0].file_id == fid and jobs[0].ref_file == "style_iphone.jpg"
    assert _act(client, sid, do="cover").status_code == 400 and len(jobs) == 1        # 두 번 눌러도 한 번
    url = f"/storage/result/{fid}_x.jpg"
    job = sell.items._load(sid)["sell"]["cover_job"]["id"]
    sell.progress.finish(job, result={"result_url": url, "gate_passed": False})
    v = client.get(f"/api/sell/{sid}").json()
    assert not v["cover"]["making"] and v["cover"]["result"] == {"url": url, "passed": False}
    v = _act(client, sid, do="ref", value="style_iphone2.jpg").json()
    assert v["cover"]["result"] is None                                           # 구도가 바뀌면 옛 대표사진은 안 쓴다


@pytest.mark.parametrize("gate,valid,passed", [(True, True, True), (True, False, False), (True, None, False), (False, True, False)])
def test_cover_passes_only_when_both_checks_passed(client, jobs, gate, valid, passed):
    sid, fid, _ = _complete(client)
    _act(client, sid, do="cover")
    job = sell.items._load(sid)["sell"]["cover_job"]["id"]
    sell.progress.finish(job, result={"result_url": f"/storage/result/{fid}_x.jpg", "gate_passed": gate,
                                      "photo_check": {"valid": valid, "reason": ""}})
    assert client.get(f"/api/sell/{sid}").json()["cover"]["result"]["passed"] is passed


def test_cover_not_before_ready_and_lost_job_is_told(client, jobs):
    assert _act(client, _start(client), do="cover").status_code == 400 and not jobs
    sid, _, _ = _complete(client)
    _act(client, sid, do="cover")
    sell.progress._jobs.clear()                                                    # 서버가 다시 켜졌다
    v = client.get(f"/api/sell/{sid}").json()
    assert not v["cover"]["making"] and "만들지 못했어요" in v["message"]


def test_mpo_phone_photo_and_optional_reject_reason(client, reader):
    b = io.BytesIO()
    im = Image.new("RGB", (8, 8), "white")
    im.save(b, "MPO", save_all=True, append_images=[im])
    reader["out"] = {"fits": [{"slot": "face:inside", "ok": False, "reason": "흐려요"}]}
    sid = client.post("/api/sell?kind=shoes").json()["id"]
    v = _up(client, sid, "face:inside", ("a.jpg", b.getvalue(), "image/jpeg"))
    assert v.status_code == 200 and "흐려요" in v.json()["message"]


def test_major_defect_never_offers_generation(client):
    _, fid, v = _complete(client, major=True)
    assert v["ready"] and v["cover"] == {"mode": "real", "photos": [fid], "can_make": False, "making": False, "result": None}


def test_far_photo_is_shown_when_asking_but_not_offered_as_close_up(client, reader):
    sid = _start(client)
    v = _up(client, sid, FRONT).json()
    if v["step"]["do"] == "photo_check":
        v = _act(client, sid, do="photo_check", file_id=v["step"]["file_id"], yes=True).json()
    _act(client, sid, do="defect", where="뒷면", what="금")
    reader["out"] = {"fits": [{"slot": BACK, "ok": True, "reason": ""}],
                     "defects": [{"same": "defect:1", "where": "뒷면", "what": "금", "major": True, "close": False}]}
    v = _up(client, sid, BACK).json()
    far = max(v["photos"], key=lambda f: v["photos"][f]["no"])
    assert v["step"]["again"] and v["step"]["file_id"] == far       # 새로 크게 보인 사진을 보여 준다
    led = sell.items._load(sid)["sell"]["led"]
    for k, e in led["entries"].items():                             # 다른 칸은 다 찼다고 하고 근접 사진만 남긴다
        if k != "defect:1":
            e.update(status="confirmed", value=e["value"] or "x", reason="")
    item = sell.items._load(sid)
    item["sell"]["led"] = led
    sell.items._save(item)
    v = _act(client, sid, do="confirm", key="defect:1", yes=True, major=True).json()
    assert v["step"]["do"] == "photo" and far not in v["step"]["reuse"] and v["step"]["reuse"]

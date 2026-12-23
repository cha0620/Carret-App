"""판매글 채팅 API (12-22) — 장부(sell_ledger)를 HTTP 로.

사진 확인: settings.sell_read 가 켜져 있으면 올린 사진을 VLM 이 읽어(detector.sell_read, 유료) 칸을 채우고 하자 · 사실을 제안한다.
꺼져 있거나 실패하면 장부를 바꾸지 않고, **판매자가 [이 사진 맞아요]를 눌러야** 칸에 붙는다 (확인 전엔 pending) —
확인 안 된 사진으로 판매글이 완성되지 않게 (리뷰 12-22).

대화는 물건 JSON(storage items/<id>.json)의 "sell" 에 저장한다 — 하다가 그만둬도 이어서 한다. 사진은 보통 원본과 같은 자리라
대표사진은 지금 있는 변환 작업(transform.start_transform_job)으로 만든다 (유료, 판매자가 누를 때만). 작업 번호와 쓴 사진 · 구도를
같이 저장해서, 새로고침해도 결과를 받고 다른 사진으로 만든 결과를 지금 것으로 보여 주지 않는다.
"""
import io
import logging
import uuid
from datetime import datetime
from pathlib import Path as FsPath

from fastapi import APIRouter, File, Form, HTTPException, Path, UploadFile
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel

from app.api.routes import items, transform
from app.core.config import settings
from app.schemas.image import TransformRequest
from app.services.pipeline import progress
from app.services import sell_ledger as L
from app.services import style_refs
from app.services.ai import detector
from app.services.persistence import storage
from app.services.sell_specs import KINDS
from app.util.img_util import MAX_PIXELS

logger = logging.getLogger("carret.sell")
router = APIRouter()

MAX_BYTES = 15 * 1024 * 1024
MAX_PHOTOS = 30        # 대화 하나에 두는 사진 — 빼면 다시 올릴 수 있다
MAX_UPLOADS = 100      # 뺀 것까지 (사진 읽기 비용 상한)
REREAD_PHOTOS = 8      # 정답 구도를 바꿨을 때 다시 읽는 사진 상한 (비용)
FORMATS = {"JPEG", "MPO", "PNG", "WEBP"}
SID = r"^[a-f0-9]{32}$"


# ── 저장 ────────────────────────────────────────────────────────────

def _get(sid: str) -> dict:
    item = items._load(sid)
    if not item or "sell" not in item:
        raise HTTPException(404, "대화를 찾을 수 없어요 — 새로 시작해 주세요")
    return item


def _refs(kind: str) -> list[dict]:
    """이 종류의 정답 구도 — 선 그림이 있는 것만 (화면에 보여 주고 생성이 따르는 그림)."""
    word = KINDS[kind]["ref"]
    return [e for e in style_refs.load() if word in e.get("items", []) and style_refs.sketch_path(e["file"])]


def _sketch_url(file: str) -> str:
    return f"/api/refs/{FsPath(file).stem}.png"


def _ids(item: dict) -> list[str]:
    """확인이 끝난 사진 (올린 순서)."""
    return [p["file_id"] for p in item["photos"] if p["file_id"] != item["sell"]["pending"]]


# ── 화면에 줄 것 ────────────────────────────────────────────────────

def _cover(item: dict) -> dict:
    """대표사진 — 방식(생성 · 실제 사진), 쓸 사진, 만들 때 보낼 요청, 이미 만든 것."""
    led = item["sell"]["led"]
    mode, use = L.cover_mode(led), L.cover_photos(led)
    out = {"mode": mode, "photos": use, "can_make": False, "making": bool(item["sell"].get("cover_job")), "result": None}
    if mode == "generate" and use:
        ref = led["ref"]["file"] if led["ref"] else None
        out["can_make"] = True
        made = item["sell"].get("cover")
        if made and made["for"] == [use, ref]:       # 사진이나 구도가 바뀌면 옛 대표사진은 보여 주지 않는다
            out["result"] = {"url": made["url"], "passed": made["passed"]}
    return out


def _start_cover(item: dict) -> None:
    s, led = item["sell"], item["sell"]["led"]
    if not L.ready(led) or L.cover_mode(led) != "generate" or not L.cover_photos(led):
        raise ValueError("아직 대표사진을 만들 수 없어요")
    if s.get("cover_job"):
        raise ValueError("대표사진을 만드는 중이에요")
    use, ref = L.cover_photos(led), led["ref"]["file"] if led["ref"] else None
    job = transform.start_transform_job(TransformRequest(
        file_id=use[0], item_id=item["item_id"], extra_view_ids=use[1:] or None, ref_file=ref, mode="generate"))
    s["cover_job"] = {"id": job["job_id"], "for": [use, ref]}


def _collect_cover(item: dict) -> bool:
    """끝난 대표사진 작업의 결과를 옮겨 적는다. 바뀐 게 있으면 True."""
    s = item["sell"]
    job = s.get("cover_job")
    if not job:
        return False
    j = progress.get(job["id"])
    if j is not None and not j.result and not j.error:
        return False
    s["cover_job"] = None
    if j is not None and j.result:
        # 마크 검사와 사진 검사(잘림 · 가림)를 다 통과했을 때만 — 못 한 검사는 통과가 아니다 (12-23)
        passed = j.result.get("gate_passed") is True and (j.result.get("photo_check") or {}).get("valid") is True
        s["cover"] = {"passed": passed, "url": j.result["result_url"], "for": job["for"]}
        s["message"] = ""
    else:
        s["message"] = "대표사진을 만들지 못했어요 — " + (j.error["detail"] if j else "서버가 다시 켜졌어요. 다시 만들어 주세요")
    return True


def _view(item: dict) -> dict:
    s, sid = item["sell"], item["item_id"]
    led, pend = s["led"], s["pending"]
    specs = {key: L._spec(led, key) for key in led["entries"]}
    slots = [{"key": key, "label": f["label"], "type": f["type"], "group": f["group"], "need": f["need"], "ask": f["ask"],
              "free": bool(f.get("free")), "options": list(f.get("options", [])) + (["몰라요"] if f.get("can_unknown") else []),
              "value": e["value"], "status": e["status"], "settled": L._settled(led, key),
              "photos": [x["file_id"] for x in e["evidence"] if x["by"] == "photo"]}
             for (key, e), f in zip(led["entries"].items(), specs.values())]
    step = L.next_step(led)
    ref = led["ref"]
    if step and step["group"] == "composition" and ref:
        step["sketch_url"] = _sketch_url(ref["file"])
    if step and step["do"] == "photo":       # 이미 올린 사진에 찍혀 있으면 다시 찍지 않게
        far = {x["file_id"] for x in led["entries"][step["key"]]["evidence"] if x.get("wide")}     # 멀리 찍혀 다시 달라고 한 사진은 뺀다
        step["reuse"] = [f for f in _ids(item) if f not in far]
    if step and step["do"] in ("confirm", "confirm_defect"):      # 무엇을 보고 한 말인지 같이 보여 준다 — 다시 묻는 것이면 새로 본 사진
        seen = [x["file_id"] for x in led["entries"][step["key"]]["evidence"] if x["by"] == "photo"]
        if seen:
            step["file_id"] = seen[-1 if step.get("again") else 0]
    if pend:   # 올린 사진을 판매자가 확인하기 전 — 다른 것을 묻지 않는다
        key = s["pending_key"]
        lab = specs[key]["label"]
        step = {"key": key, "label": lab, "group": specs[key]["group"], "do": "photo_check", "file_id": pend,
                "options": ["이 사진 맞아요", "다시 찍을게요"], "why": "",
                "ask": f"{lab} 사진이 맞나요? 요청한 부분이 선명하게 다 보이는지 봐 주세요",
                # 한 장이 여러 칸을 채울 수 있다 — 같이 보이는 것을 판매자가 고른다
                "also": [{"key": x["key"], "label": x["label"]} for x in slots
                         if x["type"] == "photo" and x["key"] != key and not x["settled"] and x["status"] != "proposed"]}
    return {"id": sid, "kind": led["kind"], "kind_label": KINDS[led["kind"]]["label"], "step": step,
            "progress": list(L.progress(led)), "ready": L.ready(led) and not pend, "notes": L.notes(led),
            "message": s.get("message") or "", "reads_photos": settings.sell_read,
            "ref": {**ref, "sketch_url": _sketch_url(ref["file"])} if ref else None,
            "refs": [{"file": e["file"], "note": e.get("note") or "", "sketch_url": _sketch_url(e["file"])}
                     for e in _refs(led["kind"])],
            "cover": _cover(item), "badge": L.badge(led), "lines": L.lines(led), "slots": slots,
            "photos": {p["file_id"]: {"no": p["no"], "pending": p["file_id"] == pend,
                                      "labels": [x["label"] for x in slots if p["file_id"] in x["photos"]],
                                      "url": f"/api/sell/{sid}/photo/{p['file_id']}"} for p in item["photos"]}}


def _done(item: dict) -> dict:
    view = _view(item)      # next_step 이 asked 를 적으므로 보여 준 뒤에 저장한다
    items._save(item)
    return view


# ── 사진 읽기 (유료, settings.sell_read) ────────────────────────────

def _read(item: dict, fids: list[str]) -> dict[str, dict] | None:
    """사진들을 읽는다. 못 읽으면 None — 장부는 건드리지 않는다. 잠금 밖에서 부른다 (수 초)."""
    led = item["sell"]["led"]
    slots = [L._spec(led, k) for k in led["entries"]
             if L._spec(led, k)["type"] == "photo" and not L._is_defect(k)]
    known = [{"key": k, **e["value"]} for k, e in led["entries"].items() if L._is_defect(k)]
    known += [{"key": "denied", **d} for d in led["denied"]]
    facts = [f for f in led["slots"] if f.get("read")]
    sk = style_refs.sketch(led["ref"]["file"]) if led["ref"] else None
    try:
        images = [storage.load_original(f) for f in fids]
        if any(b is None for b in images):
            raise ValueError("원본을 못 읽음")
        got = detector.sell_read(images, KINDS[led["kind"]]["label"], slots, known, facts, sk[1] if sk else None)
        return dict(zip(fids, got))
    except Exception:
        logger.warning("판매글 사진 읽기 실패 — 판매자 확인으로", exc_info=True)
        return None


def _message(led: dict, got: dict, asked: str) -> str:
    """읽은 결과를 한두 마디로. 필수 칸을 다시 찍을 이유는 다음 질문에 붙으니 여기선 채운 것과, 묻지 않는 선택 칸의 이유만."""
    if got["asked_ok"] is False and not L._spec(led, asked)["need"]:
        return f"{L._spec(led, asked)['label']}: {led['entries'][asked]['reason']}"
    names = [L._spec(led, k)["label"] for k in got["filled"]]
    if not names:
        return ""
    if got["asked_ok"] is False:
        return f"요청한 사진은 아니지만 {', '.join(names)} 사진으로 쓸게요"
    return f"확인했어요 — {', '.join(names)}"


# ── API ─────────────────────────────────────────────────────────────

@router.get("/sell/kinds")
def kinds():
    return {"kinds": [{"key": k, "label": v["label"]} for k, v in KINDS.items()]}


@router.post("/sell")
def start(kind: str = "phone"):
    if kind not in KINDS:
        raise HTTPException(400, f"아직 지원하지 않는 물건: {kind}")
    refs = _refs(kind)
    # 물건 하나짜리 묶음으로 저장 — 대표사진 생성이 "같은 물건의 상품 사진"인지 확인하는 데 쓴다 (transform._checked_extra_views)
    item = {"item_id": uuid.uuid4().hex, "created": datetime.now().isoformat(timespec="seconds"), "photos": [],
            "objects": [], "user_edited": True,
            "sell": {"led": L.new(kind, refs[0] if refs else None), "pending": None, "pending_key": None, "count": 0}}
    return _done(item)


@router.get("/sell/{sid}")
def read(sid: str = Path(pattern=SID)):
    with items._lock(sid):
        item = _get(sid)
        return _done(item) if _collect_cover(item) else _view(item)


class Act(BaseModel):
    do: str                    # answer · choose · confirm · defect · defect_remove · defects_done · photo_check · use_photo · retake · ref · cover
    key: str = ""
    keys: list[str] = []       # photo_check: 같은 사진에 같이 보이는 칸
    value: str | int | None = None
    yes: bool = True
    where: str = ""
    what: str = ""
    major: bool | None = None  # 눈에 띄는 하자인가 — confirm 에서 None 이면 AI 가 본 단계 그대로
    unseen: bool = False       # 사진에 안 보이는 고장
    reason: str = ""
    file_id: str = ""


@router.post("/sell/{sid}/act")
def act(req: Act, sid: str = Path(pattern=SID)):
    reread = []
    with items._lock(sid):
        item = _get(sid)
        s = item["sell"]
        led = s["led"]
        s["message"] = ""
        try:
            if s["pending"] and req.do not in ("photo_check", "retake"):
                raise ValueError("올린 사진을 먼저 확인해 주세요")
            if req.do in ("answer", "choose"):
                L.answer(led, req.key, req.value)
            elif req.do == "confirm":
                L.confirm(led, req.key, req.yes, req.major)
            elif req.do == "defect":
                L.add_defect(led, req.where, req.what, major=bool(req.major), unseen=req.unseen)
            elif req.do == "defect_remove":
                L.remove_defect(led, req.key)
            elif req.do == "defects_done":
                L.answer(led, "defects", "done")
            elif req.do == "photo_check":   # 판매자가 올린 사진을 보고 확인
                fid = s["pending"]
                if not fid or fid != req.file_id:
                    raise ValueError("확인할 사진이 없어요")
                if req.yes:
                    for k in dict.fromkeys([s["pending_key"], *req.keys]):
                        L.photo(led, k, fid, True)
                    s.update(pending=None, pending_key=None)
                else:
                    _drop(item, fid, req.reason)
            elif req.do == "use_photo":     # 이미 올린 사진에 이 칸도 보인다
                if req.file_id not in _ids(item):
                    raise ValueError("그 사진이 없어요")
                L.photo(led, req.key, req.file_id, True)
            elif req.do == "retake":        # 이미 붙은 사진을 판매자가 돌려보냄
                if not any(p["file_id"] == req.file_id for p in item["photos"]):
                    raise ValueError("그 사진이 없어요")
                _drop(item, req.file_id, req.reason)
            elif req.do == "ref":
                ref = next((e for e in _refs(led["kind"]) if e["file"] == req.value), None)
                if ref is None:
                    raise ValueError("고른 정답 구도를 찾을 수 없어요")
                L.set_ref(led, ref)
                if settings.sell_read and any(k.startswith("comp:") for k in L.missing(led)):
                    reread = _ids(item)[-REREAD_PHOTOS:]
            elif req.do == "cover":         # 유료 — 판매자가 누를 때만
                _start_cover(item)
            else:
                raise ValueError(f"모르는 동작: {req.do}")
        except (ValueError, KeyError) as e:
            raise HTTPException(400, str(e).strip("'\""))
        view = _done(item)
    if not reread:
        return view
    got = _read(item, reread)      # 구도를 바꾸면 있는 사진을 새 칸에 맞춰 본다
    with items._lock(sid):
        item = _get(sid)
        led = item["sell"]["led"]
        if got and (led["ref"] or {}).get("file") == req.value:
            for fid, r in got.items():
                if fid in _ids(item):
                    L.apply_reading(led, fid, {"fits": [x for x in r["fits"] if x["slot"].startswith("comp:")
                                                        and led["entries"].get(x["slot"], {}).get("status") != "confirmed"]})
        return _done(item)


def _drop(item: dict, fid: str, reason: str) -> None:
    """사진을 빼고, 그 사진뿐이던 칸에 다시 찍을 이유를 남긴다. 칸이 사라졌으면(제안이던 하자) 남기지 않는다."""
    s = item["sell"]
    led = s["led"]
    lost = [k for k, e in led["entries"].items() if L._spec(led, k)["type"] == "photo"
            and any(x.get("file_id") == fid for x in e["evidence"])]
    if s["pending"] == fid:
        lost.append(s["pending_key"])
        s.update(pending=None, pending_key=None)
    item["photos"] = [p for p in item["photos"] if p["file_id"] != fid]
    L.drop_photo(led, fid)
    storage.delete("original", f"{fid}.jpg")
    for k in lost:
        if k in led["entries"]:
            L.photo(led, k, fid, False, reason or "다시 찍어 주세요")


@router.post("/sell/{sid}/photo")
def upload(sid: str = Path(pattern=SID), key: str = Form(...), file: UploadFile = File(...)):
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(400, "사진이 너무 커요 (15MB 까지)")
    try:   # 이름표가 아니라 내용이 사진인지
        with Image.open(io.BytesIO(data)) as im:
            if im.format not in FORMATS or im.width * im.height > MAX_PIXELS:
                raise ValueError
            im.verify()
    except Exception:
        raise HTTPException(400, "사진 파일을 읽을 수 없어요 — jpg · png · webp 만 받아요")
    with items._lock(sid):
        item = _get(sid)
        s = item["sell"]
        try:
            f = L._spec(s["led"], key)
            if f["type"] != "photo":
                raise ValueError(f"{f['label']} 은(는) 사진 칸이 아니에요")
            if s["pending"]:
                raise ValueError("올린 사진을 먼저 확인해 주세요")
            if len(item["photos"]) >= MAX_PHOTOS or s["count"] >= MAX_UPLOADS:
                raise ValueError(f"사진은 {MAX_PHOTOS}장까지예요 — 안 쓰는 사진을 빼 주세요")
        except (ValueError, KeyError) as e:
            raise HTTPException(400, str(e).strip("'\""))
        fid = uuid.uuid4().hex
        storage.save("original", f"{fid}.jpg", data)
        s["count"] += 1      # 번호는 올린 순서로 고정 — 빼도 안 당겨진다
        item["photos"].append({"file_id": fid, "source": "photo", "slot": "product", "object": "o1", "no": s["count"]})
        s.update(pending=fid, pending_key=key, message="")
        view = _done(item)
    if not settings.sell_read:
        return view
    got = _read(item, [fid])
    with items._lock(sid):
        item = _get(sid)
        s = item["sell"]
        if s["pending"] != fid:      # 읽는 사이에 판매자가 먼저 정했다
            return _view(item)
        if got is None:
            s["message"] = "사진을 자동으로 확인하지 못했어요 — 직접 봐 주세요"
        else:
            s.update(pending=None, pending_key=None)
            s["message"] = _message(s["led"], L.apply_reading(s["led"], fid, got[fid], asked=key), key)
        return _done(item)


@router.get("/sell/{sid}/photo/{fid}")
def photo(sid: str = Path(pattern=SID), fid: str = Path(pattern=SID)):
    if not any(p["file_id"] == fid for p in _get(sid)["photos"]):
        raise HTTPException(404, "사진이 없어요")
    data = storage.load_original(fid)
    if data is None:
        raise HTTPException(404, "사진이 없어요")
    return Response(data, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})

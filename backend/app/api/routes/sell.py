"""판매글 채팅 API (12-22) — 장부(sell_ledger)를 HTTP 로. 모델 호출 없음.

사진 확인 모델이 아직 없어서, 올린 사진은 **판매자가 [이 사진 맞아요]를 눌러야** 칸에 붙는다 (확인 전엔 pending).
확인 안 된 사진으로 판매글이 완성되지 않게 (리뷰 12-22). 다음 단계에서 사진 확인(유료)을 붙이면 ok · reason 을 모델이 먼저 정한다.

세션은 메모리에만 둔다 — 데모용. 서버를 다시 켜면 사라진다.
"""
import io
import re
import tempfile
import threading
import uuid
from pathlib import Path as FsPath

from fastapi import APIRouter, File, Form, HTTPException, Path, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from PIL import Image

from app.services import sell_ledger as L

router = APIRouter()

PHOTO_DIR = FsPath(tempfile.gettempdir()) / "carret_sell"
MAX_SESSIONS = 200
MAX_BYTES = 15 * 1024 * 1024
MAX_PHOTOS = 30   # 대화 하나에 올릴 수 있는 사진 (다시 찍은 것 포함)
EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
SID = r"^[a-f0-9]{32}$"

_lock = threading.Lock()
_sessions: dict[str, dict] = {}   # sid → {"led", "photos": {file_id: {"key", "ext", "no"}}, "pending", "count"}
# 최근에 쓴 대화가 뒤로 — 가득 차면 가장 오래 안 쓴 대화를 지운다


def _path(sid: str, fid: str, ext: str) -> FsPath:
    return PHOTO_DIR / f"{sid}_{fid}.{ext}"


def _unlink(sid: str, fid: str, p: dict) -> None:
    _path(sid, fid, p["ext"]).unlink(missing_ok=True)


def _evict() -> None:
    while len(_sessions) >= MAX_SESSIONS:
        old = next(iter(_sessions))
        s = _sessions.pop(old)
        for fid, p in s["photos"].items():
            _unlink(old, fid, p)


def _get(sid: str) -> dict:
    s = _sessions.pop(sid, None)
    if not s:
        raise HTTPException(404, "대화를 찾을 수 없어요 (서버를 다시 켰다면 새로 시작해 주세요)")
    _sessions[sid] = s   # 최근 사용으로
    return s


def _view(sid: str, s: dict) -> dict:
    led = s["led"]
    done, total = L.progress(led)
    slots = []
    for key, e in led["entries"].items():
        f = L._spec(led, key)
        slots.append({"key": key, "label": f["label"], "type": f["type"], "need": f["need"],
                      "status": e["status"], "settled": L._settled(key, e),
                      "photos": [x["file_id"] for x in e["evidence"] if x["by"] == "photo"]})
    step = L.next_step(led)
    pend = s["pending"]
    if pend:   # 올린 사진을 판매자가 확인하기 전 — 다른 것을 묻지 않는다
        p = s["photos"][pend]
        lab = L._spec(led, p["key"])["label"]
        step = {"key": p["key"], "label": lab, "do": "photo_check", "file_id": pend, "options": ["이 사진 맞아요", "다시 찍을게요"],
                "ask": f"{lab} 사진이 맞나요? 요청한 부분이 선명하게 다 보이는지 봐 주세요", "why": ""}
    return {"id": sid, "kind": led["kind"], "step": step, "progress": [done, total],
            "ready": L.ready(led), "cover": L.cover_mode(led), "lines": L.lines(led), "slots": slots,
            "photos": {fid: {"key": p["key"], "no": p["no"], "pending": fid == pend,
                             "url": f"/api/sell/{sid}/photo/{fid}"} for fid, p in s["photos"].items()}}


@router.post("/sell")
def start(kind: str = "phone"):
    try:
        led = L.new(kind)
    except ValueError as e:
        raise HTTPException(400, str(e))
    sid = uuid.uuid4().hex
    with _lock:
        _evict()
        _sessions[sid] = {"led": led, "photos": {}, "pending": None, "count": 0}
        return _view(sid, _sessions[sid])


@router.get("/sell/{sid}")
def read(sid: str = Path(pattern=SID)):
    with _lock:
        return _view(sid, _get(sid))


class Act(BaseModel):
    do: str                    # answer · confirm · choose · defect · defects_done · photo_check · retake
    key: str = ""
    value: str | int | None = None
    yes: bool = True
    where: str = ""
    what: str = ""
    major: bool = False
    reason: str = ""
    file_id: str = ""


@router.post("/sell/{sid}/act")
def act(req: Act, sid: str = Path(pattern=SID)):
    with _lock:
        s = _get(sid)
        led = s["led"]
        try:
            if s["pending"] and req.do not in ("photo_check", "retake"):
                raise ValueError("올린 사진을 먼저 확인해 주세요")
            if req.do in ("answer", "choose"):
                L.answer(led, req.key, req.value)
            elif req.do == "confirm":
                L.confirm(led, req.key, req.yes)
            elif req.do == "defect":
                L.add_defect(led, req.where, req.what, major=req.major)
            elif req.do == "defects_done":
                L.answer(led, "defects", "done")
            elif req.do == "photo_check":   # 판매자가 올린 사진을 보고 확인
                fid = s["pending"]
                if not fid or fid != req.file_id:
                    raise ValueError("확인할 사진이 없어요")
                if req.yes:
                    L.photo(led, s["photos"][fid]["key"], fid, True)
                    s["pending"] = None
                else:
                    _drop(sid, s, fid, req.reason)
            elif req.do == "retake":   # 이미 붙은 사진을 판매자가 돌려보냄
                if req.file_id not in s["photos"]:
                    raise ValueError("그 사진이 없어요")
                _drop(sid, s, req.file_id, req.reason)
            else:
                raise ValueError(f"모르는 동작: {req.do}")
        except (ValueError, KeyError) as e:
            raise HTTPException(400, str(e).strip("'\""))
        return _view(sid, s)


def _drop(sid: str, s: dict, fid: str, reason: str) -> None:
    """사진을 빼고 그 칸에 다시 찍을 이유를 남긴다. 칸이 사라졌으면(제안이던 하자) 이유는 남기지 않는다."""
    p = s["photos"].pop(fid)
    if s["pending"] == fid:
        s["pending"] = None
    L.drop_photo(s["led"], fid)
    _unlink(sid, fid, p)
    if p["key"] in s["led"]["entries"]:
        L.photo(s["led"], p["key"], fid, False, reason or "다시 찍어 주세요")


@router.post("/sell/{sid}/photo")
def upload(sid: str = Path(pattern=SID), key: str = Form(...), file: UploadFile = File(...)):
    ext = EXT.get(file.content_type or "")
    if not ext:
        raise HTTPException(400, "jpg · png · webp 사진만 받아요")
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(400, "사진이 너무 커요 (15MB 까지)")
    try:   # 이름표(content_type)가 아니라 내용이 사진인지
        with Image.open(io.BytesIO(data)) as im:
            if EXT.get(Image.MIME.get(im.format or "", "")) != ext:
                raise ValueError
            im.verify()
    except Exception:
        raise HTTPException(400, "사진 파일을 읽을 수 없어요")
    with _lock:
        s = _get(sid)
        try:
            f = L._spec(s["led"], key)
            if f["type"] != "photo":
                raise ValueError(f"{f['label']} 은(는) 사진 칸이 아니에요")
            if s["pending"]:
                raise ValueError("올린 사진을 먼저 확인해 주세요")
            if s["count"] >= MAX_PHOTOS:
                raise ValueError(f"사진은 {MAX_PHOTOS}장까지 올릴 수 있어요")
        except (ValueError, KeyError) as e:
            raise HTTPException(400, str(e).strip("'\""))
        fid = uuid.uuid4().hex
        PHOTO_DIR.mkdir(parents=True, exist_ok=True)
        _path(sid, fid, ext).write_bytes(data)
        s["count"] += 1
        s["photos"][fid] = {"key": key, "ext": ext, "no": s["count"]}   # 번호는 올린 순서로 고정 — 빼도 안 당겨진다
        s["pending"] = fid
        return _view(sid, s)


@router.get("/sell/{sid}/photo/{fid}")
def photo(sid: str = Path(pattern=SID), fid: str = Path(pattern=SID)):
    with _lock:
        p = _get(sid)["photos"].get(fid)
    if not p:
        raise HTTPException(404, "사진이 없어요")
    path = _path(sid, fid, p["ext"])
    if not re.fullmatch(r"[a-f0-9_]+\.(jpg|png|webp)", path.name) or not path.exists():
        raise HTTPException(404, "사진이 없어요")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})

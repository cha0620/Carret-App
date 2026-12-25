"""판매글 장부 (12-22) — 판매글을 완성하려면 무엇이 필요하고, 지금 무엇이 확인됐나.

채팅 · 판매글 · 완성 판단이 모두 이 장부 하나를 본다 (docs/sell-assistant.ko.md). 모델 호출이 없는 순수 규칙이다:
AI 는 사진을 읽어 **제안**만 하고(propose · photo · add_defect), 확정은 판매자가 한다. 끝낼지는 AI 가 아니라 ready() 가 정한다.

필요한 사진은 두 묶음이다 — 구도용(composition: 고른 정답 구도의 needs) · 하자용(defect: 물건별 면, sell_specs.KINDS).

장부는 JSON 으로 저장되는 dict 다:
  {"kind", "ref": 정답 구도 {"file", "note"} | None, "slots": [칸 설명], "entries": {key: 칸},
   "denied": [판매자가 아니라고 한 하자], "asked": 마지막으로 요청한 key}
칸 설명: {"key", "type": photo | fact, "group": composition | defect | fact, "need", "label", "ask", …}
  key      comp:<needs 글> · face:<면> · 사실 이름. 같은 needs 면 정답 구도가 달라도 같은 key 라 받은 사진이 그대로 이어진다
칸 하나: {"status", "value", "evidence": [근거], "tries", "reason", "conflict", "rejected": [판매자가 아니라고 한 값],
        "note": 값 옆에 붙은 경고 (배터리 화면의 "정품 확인 불가" …)}
  status   empty 아직 없음 · retry 사진이 왔지만 다시 필요 · proposed AI 가 읽음, 판매자 확인 전 ·
           confirmed 확인됨 · unknown 판매자가 모른다고 함 (사실 칸만)
  evidence {"by": "photo", "file_id"} | {"by": "seller"}. 하자가 멀리서 보인 사진은 "wide": true — 근접 사진으로 안 친다
하자는 세 단계다 (12-23 사용자): 없음 · 사용감 (major=False, 사진은 선택) · 눈에 띄는 하자 (major 이거나 unseen — 구매자가 글을 열기
전에 badge() 로 알리고, 실제 사진이 없으면 완성되지 않는다. 사진에 안 보이는 고장은 사진 대신 설명). 단계는 AI 가 제안하고 판매자가 정한다.
"""
from app.services.sell_specs import FACTS, KINDS

GROUP_RANK = {"composition": 3, "defect": 4, "fact": 5}   # 묻는 순서 (어긋남 0 · 제안 1 · 다시 찍기 2 다음)
UNKNOWN = "unknown"
TROUBLE = {("power", "켜지지만 문제 있음"), ("power", "안 켜짐"), ("ride", "문제 있음"), ("run", "멈춤 · 문제 있음")}
NEEDS_WORDS = TROUBLE - {("power", "안 켜짐")}      # 무엇이 문제인지 따로 적어야 하는 답 — "안 켜짐"은 그 자체로 설명이다
HELP_AFTER = 3   # 같은 사진을 이만큼 다시 찍으면 다른 도움을 준다 (필수 사진은 건너뛰지 않는다, 12-22 사용자)
POWER_OFF = "안 켜짐"
SCREEN_KEY = "face:screen"

SENTENCE = {"name": "{v}", "title": "{v}", "model": "{v}", "storage": "저장 용량은 {v}예요."}
CHOICE_SENTENCE = {("power", "정상 작동"): "전원이 켜지고 정상 작동해요.",
                   ("power", "켜지지만 문제 있음"): "전원은 켜지지만 작동에 문제가 있어요.",
                   ("power", POWER_OFF): "전원이 켜지지 않아요.",
                   ("ride", "정상 작동"): "브레이크와 변속이 정상 작동해요.", ("ride", "문제 있음"): "브레이크나 변속에 문제가 있어요.",
                   ("run", "정상 작동"): "시계가 정상으로 가요.", ("run", "멈춤 · 문제 있음"): "시계가 멈췄거나 작동에 문제가 있어요.",
                   ("battery", "좋음"): "배터리는 오래 가는 편이에요.", ("battery", "보통"): "배터리는 보통이에요.",
                   ("battery", "빨리 닳음"): "배터리가 빨리 닳아요.",
                   ("notes", "없음"): "안쪽에 필기가 없어요.", ("notes", "있음"): "안쪽에 필기가 있어요.",
                   ("washed", "세탁함"): "세탁했어요.", ("washed", "세탁 안 함"): "세탁은 하지 않았어요.",
                   ("repair", "없음"): "수리한 적이 없어요.", ("repair", "있음"): "수리한 적이 있어요."}


def _josa(word, with_final: str, without: str) -> str:
    """받침에 맞는 조사 — 한글이 아니면(76% · 128GB) 둘 다 적는다."""
    w = str(word)
    if not w or not "가" <= w[-1] <= "힣":
        return f"{with_final}({without})"
    final = (ord(w[-1]) - ord("가")) % 28
    return without if final == 0 or (without == "로" and final == 8) else with_final


def _comp_slots(ref: dict | None) -> list[dict]:
    """정답 구도의 needs → 구도용 칸. "(있으면)" 이 붙은 것은 선택."""
    return [{"key": f"comp:{n}", "type": "photo", "group": "composition", "need": "(있으면)" not in n, "label": n,
             "ask": f"{n} — 그림처럼 잘 보이게 찍어 주세요", "why": "대표사진에 지어내지 않고 그리려면 필요해요"}
            for n in dict.fromkeys((ref or {}).get("needs") or [])]


def _kind_slots(kind: str) -> list[dict]:
    out = [{"key": f"face:{k}", "type": "photo", "group": "defect", "need": need, "label": label, "ask": ask,
            "why": "상태를 미리 보면 믿고 사요"} for k, label, need, ask in KINDS[kind]["faces"]]
    for name in KINDS[kind]["facts"]:
        k = name.rstrip("?")
        out.append({"key": k, "type": "fact", "group": "fact", "need": not name.endswith("?"), **FACTS[k]})
    out.append({"key": "defects", "type": "fact", "group": "fact", "need": True, "label": "하자",
                "ask": "흠집이나 얼룩, 고장 난 곳이 있나요? 사진에 안 보이는 것도 알려 주세요"})
    return out


def _ref_info(ref: dict | None) -> dict | None:
    return {"file": ref["file"], "note": ref.get("note") or ""} if ref else None


def new(kind: str, ref: dict | None = None) -> dict:
    """ref 는 고른 정답 구도 항목 (style_refs.json). 없거나 needs 가 비면 구도용 칸 없이 — notes() 가 알린다."""
    if kind not in KINDS:
        raise ValueError(f"아직 지원하지 않는 물건: {kind}")
    slots = _comp_slots(ref) + _kind_slots(kind)
    return {"kind": kind, "ref": _ref_info(ref), "slots": slots, "entries": {f["key"]: _empty() for f in slots},
            "denied": [], "asked": None}


def set_ref(led: dict, ref: dict | None) -> None:
    """정답 구도를 바꾼다 — 구도용 칸만 다시. 같은 부위를 달라는 칸은 받은 사진을 그대로 쓰고, 하자 · 사실은 그대로."""
    comp = _comp_slots(ref)
    slots = comp + [f for f in led["slots"] if f["group"] != "composition"]
    old = led["entries"]
    entries = {f["key"]: old.get(f["key"]) or _empty() for f in slots}
    entries.update({k: e for k, e in old.items() if _is_defect(k)})
    led.update(ref=_ref_info(ref), slots=slots, entries=entries, asked=None)


def _empty() -> dict:
    return {"status": "empty", "value": None, "evidence": [], "tries": 0, "reason": "", "conflict": None, "rejected": [], "note": ""}


def _is_defect(key: str) -> bool:
    return key.startswith("defect:")


def _notable(d: dict) -> bool:
    """눈에 띄는 하자인가 — 안 보이는 고장(작동 문제)도 구매자가 미리 알아야 한다."""
    return bool(d["major"] or d.get("unseen"))


def _spec(led: dict, key: str) -> dict:
    if _is_defect(key) and key in led["entries"]:
        d = led["entries"][key]["value"]
        return {"key": key, "type": "photo", "group": "defect", "need": d["major"] and not d.get("unseen"), "label": f"{d['where']} {d['what']}",
                "ask": f"{d['where']} {d['what']} 부분을 가까이 찍어 주세요", "why": "하자를 미리 보면 믿고 사요"}
    for f in led["slots"]:
        if f["key"] == key:
            if key == SCREEN_KEY and _power_off(led):      # 안 켜지는 물건에 켜진 화면을 달라고 하지 않는다
                return {**f, "label": "꺼진 화면", "ask": "꺼진 채로 화면 전체가 보이게 정면에서 찍어 주세요"}
            return f
    raise KeyError(f"장부에 없는 칸: {key}")


def _power_off(led: dict) -> bool:
    e = led["entries"].get("power") or {}
    return e.get("status") == "confirmed" and e.get("value") == POWER_OFF


def _same(a, b) -> bool:
    """띄어쓰기 · 대소문자만 다른 값은 같은 값."""
    return "".join(str(a).split()).casefold() == "".join(str(b).split()).casefold()


def _value(f: dict, v):
    """사실 값 확인 — 틀린 값이 판매글까지 가지 않게."""
    if f["key"] == "battery" and v not in f["options"]:      # 숫자(76%)와 말(좋음 …) 둘 다 받는다
        if isinstance(v, bool):
            raise ValueError("배터리는 1 ~ 100 이나 좋음 · 보통 · 빨리 닳음이어야 해요")
        try:
            n = int(str(v).strip().rstrip("%"))
        except ValueError:
            raise ValueError("배터리는 1 ~ 100 이나 좋음 · 보통 · 빨리 닳음이어야 해요") from None
        if not 1 <= n <= 100:
            raise ValueError("배터리는 1 ~ 100 이나 좋음 · 보통 · 빨리 닳음이어야 해요")
        return n
    v = " ".join(str(v if v is not None else "").split())
    if f["key"] == "storage":
        v = v.replace(" ", "").upper()
    if not v:
        raise ValueError(f"{f['label']} 값이 비었어요")
    if f.get("options") and not f.get("free") and v not in f["options"]:
        raise ValueError(f"{f['label']}: {', '.join(f['options'])} 중 하나여야 해요")
    return v


# ── AI 가 하는 일: 제안 ─────────────────────────────────────────────

def propose(led: dict, key: str, value, file_id: str, note: str = "") -> None:
    """사진에서 읽은 사실. 판매자 확인 전이라 판매글에 쓰지 않는다. 이미 답한 값과 다르면 덮지 않고 충돌로 남긴다.
    note 는 값 옆의 경고 — 숫자만 쓰면 오해를 주므로 값과 같이 확인받고 같이 적는다."""
    f = _spec(led, key)
    if f["type"] != "fact" or key == "defects":
        raise ValueError(f"{key} 는 propose 로 채우지 않는다")
    v, e, ev = _value(f, value), led["entries"][key], {"by": "photo", "file_id": file_id}
    if any(_same(v, x) for x in e["rejected"]):      # 이미 아니라고 한 값은 다시 묻지 않는다
        return
    if e["status"] == "confirmed":
        if _same(e["value"], v):
            if ev not in e["evidence"]:
                e["evidence"].append(ev)
            if note and not _same(note, e["note"]) and not any(_same(note, x) for x in e["rejected"]):
                e.update(status="proposed", note=note, reask=True)      # 답한 값은 그대로, 경고만 새로 확인받는다
        else:
            e["conflict"] = {"value": v, "file_id": file_id}
        return
    e.update(status="proposed", value=v, evidence=[ev], note=note)


def photo(led: dict, key: str, file_id: str, ok: bool, reason: str = "") -> None:
    """사진 칸에 사진이 왔다. ok 는 사진 확인 결과 (요청한 면이 선명하게 다 보이나). 좋은 사진이 이미 있으면
    나중에 온 나쁜 사진이 지우지 않는다."""
    if _spec(led, key)["type"] != "photo":
        raise ValueError(f"{key} 는 사진 칸이 아니다")
    e = led["entries"][key]
    if _is_defect(key):       # 하자 칸의 status 는 "하자가 맞나", 근접 사진이 왔나는 evidence 로 본다
        if ok:
            # 멀리서 보인 사진은 남긴다 — 근접 사진을 빼도 하자가 보였다는 기록이 이어지게
            e["evidence"] = [x for x in e["evidence"] if x["by"] != "photo" or (x.get("wide") and x["file_id"] != file_id)]
            e["evidence"].append({"by": "photo", "file_id": file_id})
            e["reason"] = ""
        elif not _has_photo(e):
            e.update(reason=reason, tries=e["tries"] + 1)
        return
    if ok:
        e.update(status="confirmed", evidence=[{"by": "photo", "file_id": file_id}], reason="")
    elif e["status"] != "confirmed":
        e.update(status="retry", reason=reason, tries=e["tries"] + 1)


def _photo_ev(file_id: str, close: bool) -> dict:
    return {"by": "photo", "file_id": file_id, **({} if close else {"wide": True})}


def add_defect(led: dict, where: str, what: str, *, major: bool = False, file_id: str | None = None,
               close: bool = False, unseen: bool = False) -> str | None:
    """하자 하나. file_id 가 있으면 AI 가 사진에서 본 것(제안), 없으면 판매자가 말한 것(확정, 근접 사진은 따로 요청).
    close: 그 사진이 하자를 가까이 찍은 것인가 — 아니면 판매자가 맞다고 해도 근접 사진을 더 받는다.
    unseen: 사진에 안 보이는 고장 (소리 · 충전 …) — 판매자 말만으로 적고 근접 사진을 달라고 하지 않는다.
    판매자가 아니라고 한 하자를 AI 가 다시 꺼내면 무시한다 (None)."""
    where, what = " ".join(where.split()), " ".join(what.split())
    if not where or not what:
        raise ValueError("하자는 어디에 무엇인지 있어야 해요")
    d = {"where": where, "what": what, "major": bool(major), "unseen": bool(unseen and not file_id)}
    same = next((k for k, e in led["entries"].items() if _is_defect(k) and (e["value"]["where"], e["value"]["what"]) == (where, what)), None)
    if file_id:
        if any((x["where"], x["what"]) == (where, what) for x in led["denied"]):
            return None
        if same:
            see_again(led, same, file_id, close=close, major=major)
            return same
    elif same:
        e = led["entries"][same]
        e["status"] = "confirmed"
        e.pop("reask", None)
        e["value"]["major"] |= bool(major)
        if unseen:      # 무엇이 안 되는지는 적었다. 다만 사진에서 보인 하자를 "안 보인다"로 바꿔 사진을 건너뛰지는 못한다
            e["told"] = True
            e["value"]["unseen"] = bool(e["value"].get("unseen") or not e.get("ai"))
        return same
    n = 1 + max([int(k.split(":")[1]) for k in led["entries"] if _is_defect(k)], default=0)
    led["entries"][f"defect:{n}"] = {**_empty(), "value": d, "status": "proposed" if file_id else "confirmed",
                                     "ai": bool(file_id), "ai_major": bool(file_id and major), "evidence": [_photo_ev(file_id, close)] if file_id else [{"by": "seller"}]}
    return f"defect:{n}"


def see_again(led: dict, key: str, file_id: str, *, close: bool, major: bool) -> None:
    """이미 아는 하자를 AI 가 다른 사진에서 또 봤다. 처음으로 크다고 보면 단계를 다시 묻는다 —
    판매자가 이미 "사용감"이라고 정한 뒤면 또 묻지 않는다. 내리지는 않는다."""
    e = led["entries"][key]
    if major and e["value"].get("unseen"):      # 안 보인다던 고장이 사진에 크게 보였다 — 이제 실제 사진이 필요하다
        e["value"]["unseen"], e["told"] = False, True
    if major and not e["value"]["major"] and not e.get("ai_major"):
        e["value"]["major"] = True
        if e["status"] == "confirmed":
            e.update(status="proposed", reask=True)
    e["ai_major"] = bool(e.get("ai_major") or major)
    e["ai"] = True
    if close:
        photo(led, key, file_id, True)
    elif not any(x.get("file_id") == file_id for x in e["evidence"]):
        e["evidence"].append(_photo_ev(file_id, False))


def apply_reading(led: dict, file_id: str, reading: dict, asked: str | None = None) -> dict:
    """사진 한 장을 읽은 결과(detector.sell_read)를 장부에. 모르는 칸 · 틀린 값은 버린다.
    asked 는 방금 요청한 칸 — 이 사진에 없으면 다시 요청하고, 다른 칸을 채웠으면 그것도 받는다.
    반환 {"asked_ok": bool | None, "filled": [key], "defects": [key], "facts": [key]}"""
    fits = {}
    for x in reading.get("fits") or []:
        # 하자 근접은 fits 가 아니라 defects 의 close 로만 채운다
        if x["slot"] in led["entries"] and not _is_defect(x["slot"]) and _spec(led, x["slot"])["type"] == "photo":
            fits[x["slot"]] = x
    filled = []
    for k, x in fits.items():
        if x["ok"]:
            if k == asked or led["entries"][k]["status"] != "confirmed":      # 이미 확인된 사진을 몰래 바꾸지 않는다
                photo(led, k, file_id, True)
                filled.append(k)
        elif k == asked:                    # 요청하지 않은 칸이 덜 보인 건 다시 찍을 이유가 아니다
            photo(led, k, file_id, False, x.get("reason") or "잘 보이지 않아요")
    if asked and asked in led["entries"] and asked not in fits and not _is_defect(asked):
        photo(led, asked, file_id, False, "요청한 부분이 사진에 안 보여요")
    facts = []
    for x in reading.get("facts") or []:
        f = next((f for f in led["slots"] if f["key"] == x["key"] and f.get("read")), None)
        if f is None:
            continue
        try:
            propose(led, f["key"], x["value"], file_id, x.get("warning", ""))
        except ValueError:
            continue
        facts.append(f["key"])
    defects = []
    for x in reading.get("defects") or []:
        same = x.get("same")
        if same and _is_defect(same) and same in led["entries"]:
            see_again(led, same, file_id, close=x.get("close", False), major=x.get("major", False))
            if x.get("close") and same not in filled:
                filled.append(same)
            continue
        if same:                             # 판매자가 아니라고 한 것을 다시 봤다
            continue
        try:
            k = add_defect(led, x["where"], x["what"], major=x.get("major", False), file_id=file_id, close=x.get("close", False))
        except ValueError:
            continue
        if k and k not in defects:
            defects.append(k)
    if asked and _is_defect(asked) and asked not in filled and asked in led["entries"]:
        photo(led, asked, file_id, False, "하자가 가까이 보이지 않아요")
    return {"asked_ok": (asked in filled) if asked else None, "filled": filled, "defects": defects, "facts": facts}


# ── 판매자가 하는 일: 확정 ──────────────────────────────────────────

def answer(led: dict, key: str, value) -> None:
    """판매자의 답. 하자 칸(defects)은 하자를 다 말했다는 뜻으로 "done" 을 받는다."""
    f = _spec(led, key)
    if f["type"] != "fact":
        raise ValueError(f"{key} 는 답이 아니라 사진이 필요해요")
    e = led["entries"][key]
    if value == UNKNOWN:
        if not f.get("can_unknown"):
            raise ValueError(f"{f['label']} 은(는) 꼭 필요해요")
        e.update(status="unknown", value=None, evidence=[{"by": "seller"}], conflict=None)
        return
    if key == "defects":
        if value != "done":
            raise ValueError("하자는 add_defect 로 넣고 끝나면 done")
        if _unexplained(led):
            raise ValueError("작동에 문제가 있다고 하셨어요 — 무엇이 문제인지 [사진에 안 보이는 고장]으로 적어 주세요")
        e.update(status="confirmed", value="done", evidence=[{"by": "seller"}])
        return
    v = _value(f, value)
    was_off = _power_off(led)
    # 답이 사진에서 읽은 값과 같으면 그 사진도 근거로 남긴다
    seen = [x for x in e["evidence"] if x["by"] == "photo"] if e["value"] == v else []
    if e["conflict"] and e["conflict"]["value"] == v:
        seen = [{"by": "photo", "file_id": e["conflict"]["file_id"]}]
    elif e["conflict"]:
        e["rejected"].append(e["conflict"]["value"])
    e.update(status="confirmed", value=v, evidence=[*seen, {"by": "seller"}], conflict=None,
             note=e["note"] if _same(e["value"], v) else "")
    if was_off and not _power_off(led) and SCREEN_KEY in led["entries"]:
        led["entries"][SCREEN_KEY] = _empty()      # 꺼진 화면 사진은 켜진 화면을 대신하지 못한다


def confirm(led: dict, key: str, yes: bool, major: bool | None = None) -> None:
    """AI 제안에 [맞아요] / [아니에요]. 하자면 major 로 단계까지 정한다 (None 이면 AI 가 본 단계 그대로)."""
    e = led["entries"][key]
    if e["status"] != "proposed":
        raise ValueError(f"{key} 는 확인할 제안이 없다")
    if yes:
        e["status"] = "confirmed"
        if _is_defect(key) and major is not None:
            e["value"]["major"] = major
        if {"by": "seller"} not in e["evidence"]:
            e["evidence"].append({"by": "seller"})
        e.pop("reask", None)
    elif _is_defect(key) and e.pop("reask", None):      # 하자는 이미 맞다고 했다 — 눈에 띄는 정도는 아니라는 뜻
        e["status"], e["value"]["major"] = "confirmed", False
    elif _is_defect(key):
        _deny(led, key)
    elif e.pop("reask", None):      # 경고만 아니라고 했다
        e["rejected"].append(e["note"])
        e.update(status="confirmed", note="")
    else:
        led["entries"][key] = {**_empty(), "rejected": [*e["rejected"], e["value"]]}


def _deny(led: dict, key: str) -> None:
    """아니라고 한 하자로 옮긴다. AI 가 크게 본 적이 있으면 크다고 남긴다 (cover_mode 가 생성으로 가리지 않게)."""
    e = led["entries"].pop(key)
    led["denied"].append({**e["value"], "major": bool(e["value"]["major"] or e.get("ai_major"))})


def remove_defect(led: dict, key: str) -> None:
    """판매자가 잘못 적은 하자를 지운다. AI 가 사진에서 본 것이면 아니라고 한 것으로 남긴다."""
    if not _is_defect(key) or key not in led["entries"]:
        raise ValueError("그 하자가 없어요")
    if led["entries"][key].get("ai"):
        _deny(led, key)
    else:
        del led["entries"][key]


def drop_photo(led: dict, file_id: str) -> None:
    """판매자가 사진을 지웠다 — 그 사진이 근거이던 칸을 되돌린다. 판매자가 확인한 사실은 판매자 답으로 남는다."""
    for key, e in list(led["entries"].items()):
        if e["conflict"] and e["conflict"]["file_id"] == file_id:
            e["conflict"] = None
        left = [x for x in e["evidence"] if x.get("file_id") != file_id]
        if len(left) == len(e["evidence"]):
            continue
        e["evidence"] = left
        if not _is_defect(key) and not left:      # 하자는 사진을 빼도 남는다 — 확인 전이면 계속 묻는다
            led["entries"][key] = _empty()


# ── 판단: 다음에 무엇을, 끝났나 ─────────────────────────────────────

def _has_photo(e: dict) -> bool:
    return any(x["by"] == "photo" and not x.get("wide") for x in e["evidence"])


def _unexplained(led: dict) -> bool:
    """작동에 문제가 있다고만 하고 무엇이 문제인지는 아직 안 적었다."""
    ent = led["entries"]
    said = any(ent.get(k, {}).get("status") == "confirmed" and ent[k]["value"] == v for k, v in NEEDS_WORDS)
    return said and not any(_is_defect(k) and (e["value"].get("unseen") or e.get("told")) for k, e in ent.items())


def _settled(led: dict, key: str) -> bool:
    e = led["entries"][key]
    if e["conflict"] or e["status"] not in ("confirmed", "unknown"):
        return False
    if key == "defects":
        return not _unexplained(led)
    if _is_defect(key):       # 눈에 띄는 하자는 가까이 찍은 사진까지, 사용감은 사진 없이도
        return _has_photo(e) or bool(e["value"].get("unseen")) or not e["value"]["major"]
    return True


def _required(led: dict) -> list[str]:
    return [f["key"] for f in led["slots"] if f["need"]] + [k for k in led["entries"] if _is_defect(k)]


def missing(led: dict) -> list[str]:
    """완성하려면 남은 칸 — 필수, 그리고 선택이라도 확인을 기다리는 것 (제안 · 충돌)."""
    req = [k for k in _required(led) if not _settled(led, k)]
    return req + [k for k, e in led["entries"].items() if k not in req and (e["status"] == "proposed" or e["conflict"])]


def ready(led: dict) -> bool:
    return not missing(led)


def next_step(led: dict) -> dict | None:
    """다음에 할 일 **하나**. 순서: 어긋난 값 → AI 제안 확인 → 다시 찍어야 하는 사진 → 구도용 → 하자용(면 · 하자 근접) → 사실.
    다 찼으면 None. 요청한 칸을 asked 에 남긴다 — 다음 사진이 그 요청을 채웠는지 보려고."""
    left = missing(led)
    if not left:
        led["asked"] = None
        return None
    ent = led["entries"]

    def rank(k):
        e = ent[k]
        return 0 if e["conflict"] else 1 if e["status"] == "proposed" else 2 if e["reason"] else GROUP_RANK[_spec(led, k)["group"]]
    key = min(left, key=rank)          # min 은 같은 순위면 앞의 것 — 장부 순서가 지켜진다
    e, f = ent[key], _spec(led, key)
    led["asked"] = key
    step = {"key": key, "label": f["label"], "group": f["group"], "ask": f["ask"], "why": f.get("why", ""), "options": list(f.get("options", [])), "free": bool(f.get("free"))}
    if e["conflict"]:
        a, b = e["value"], e["conflict"]["value"]
        return {**step, "do": "choose", "options": [a, b], "ask": f"{f['label']}: 답하신 값은 {a}, 사진에는 {b}(으)로 보여요. 어느 쪽이 맞나요?"}
    if e["status"] == "proposed" and _is_defect(key):      # 하자는 맞는지와 단계를 한 번에 묻는다
        d, again = e["value"], bool(e.get("reask"))
        ask = (f"{f['label']}{_josa(f['label'], '이', '가')} 다른 사진에서는 더 커 보여요. 어느 정도인가요?" if again else
               f"사진에서 {f['label']}{_josa(f['label'], '으로', '로')} 보여요. 맞다면 어느 정도인가요?")
        return {**step, "do": "confirm_defect", "major": d["major"], "again": again, "ask": ask,
                "why": "눈에 띄는 하자는 구매자가 글을 열기 전에 알 수 있게 표시하고 실제 사진을 붙여요"}
    if e["status"] == "proposed":
        what = f"{f['label']} {e['value']}"
        return {**step, "do": "confirm", "options": ["맞아요", "아니에요"], "ask": f"사진에서 {what}{_josa(what, '으로', '로')} 보여요." + (f" 이런 안내도 있어요: {e['note']}." if e["note"] else "") + " 맞나요?"}
    if f["type"] == "photo":
        if e["reason"]:
            step["ask"] = f"{e['reason']}. {f['ask']}"
        off = key == SCREEN_KEY and "power" in ent and not _power_off(led)      # 안 켜지면 여기서 바로 말할 수 있게
        return {**step, "do": "photo", "help": e["tries"] >= HELP_AFTER, "can_say_off": off}
    if f.get("can_unknown"):
        step["options"].append("몰라요")
    if key == "defects" and _unexplained(led):
        return {**step, "do": "answer", "explain": True, "ask": "작동에 문제가 있다고 하셨어요. 어디가 어떻게 안 되는지 적어 주세요 (예: 스피커 · 소리 안 남)"}
    return {**step, "do": "answer"}


def progress(led: dict) -> tuple[int, int]:
    req = _required(led)
    return sum(_settled(led, k) for k in req), len(req)


def cover_mode(led: dict) -> str:
    """대표사진 만드는 법 — 큰 하자가 있으면 생성하지 않고 실제 사진 (real), 아니면 생성 (generate).
    판매자가 아니라고 했거나 사용감이라고 낮춘 큰 하자도 real: 사진에 보인 것을 생성으로 가리지 않는다."""
    major = any(e["value"]["major"] or e.get("ai_major") for k, e in led["entries"].items() if _is_defect(k)) or any(d["major"] for d in led["denied"])
    return "real" if major else "generate"


def cover_photos(led: dict) -> list[str]:
    """대표사진에 쓸 실제 사진 (최대 3) — 구도용 칸을 많이 채운 것부터, 구도용이 없으면 하자용 면에서."""
    for group in ("composition", "defect"):
        n: dict[str, int] = {}
        for f in led["slots"]:
            if f["group"] == group:
                for x in led["entries"][f["key"]]["evidence"]:
                    if x["by"] == "photo":
                        n[x["file_id"]] = n.get(x["file_id"], 0) + 1
        if n:
            return sorted(n, key=lambda k: -n[k])[:3]      # 같은 수면 칸 순서 (sorted 는 순서를 지킨다)
    return []


def badge(led: dict) -> dict | None:
    """구매자가 글을 열기 전에 보는 하자 표시 (12-23 사용자) — 눈에 띄는 하자만, 무엇인지까지.
    text 는 Carret 목록의 사진 위 배지, title 은 밖(당근 등)에 올릴 때 제목 뒤에 붙이는 말. 판매자가 확인한 것만."""
    ent = led["entries"]
    what = ["전원 안 켜짐"] if _power_off(led) else []
    what += [f"{e['value']['where']} {e['value']['what']}" for k, e in ent.items()
             if _is_defect(k) and e["status"] == "confirmed" and _notable(e["value"])]
    if not what and any(ent.get(k, {}).get("status") == "confirmed" and ent[k]["value"] == v for k, v in TROUBLE):
        what = ["작동 문제"]
    return {"text": "하자 있음 · " + " · ".join(what), "title": f"({', '.join(what)})"} if what else None


def notes(led: dict) -> list[str]:
    """완성됐어도 판매자가 알아야 할 것."""
    if not led["ref"]:
        return ["맞는 정답 구도가 없어서, 대표사진에 필요한 사진이 다 있는지는 확인하지 못했어요."]
    if not any(f["group"] == "composition" for f in led["slots"]):
        return ["이 정답 구도에 필요한 사진이 정해져 있지 않아서, 대표사진에 쓸 사진이 충분한지는 확인하지 못했어요."]
    return []


def lines(led: dict) -> list[dict]:
    """판매글 재료 — 확인된 것만, 문장마다 근거. [{"key", "text", "evidence"}]. 확인 전 제안은 들어가지 않는다."""
    out = []
    for f in led["slots"]:
        k, e = f["key"], led["entries"][f["key"]]
        if f["type"] != "fact" or k == "defects" or e["conflict"]:
            continue
        if e["status"] == "unknown":
            out.append({"key": k, "text": f"{f['label']}: 판매자가 확인하지 못했어요.", "evidence": e["evidence"]})
        elif e["status"] == "confirmed":
            v = e["value"]
            text = (f"배터리 성능 최대치는 {v}%예요." if k == "battery" and isinstance(v, int)
                    else CHOICE_SENTENCE.get((k, v)) or SENTENCE.get(k, f["label"] + ": {v}").replace("{v}", str(v)))
            if e["note"]:
                text = f"{text.rstrip('.')} ({e['note']})."
            out.append({"key": k, "text": text, "evidence": e["evidence"]})
    defects = [(k, e) for k, e in led["entries"].items() if _is_defect(k)]
    out += [{"key": k, "text": f"{e['value']['where']}: {e['value']['what']}" if e["value"].get("unseen") else
             f"{e['value']['where']}에 {e['value']['what']}{_josa(e['value']['what'], '이', '가')} 있어요.", "evidence": e["evidence"]}
            for k, e in defects if _settled(led, k)]
    done = led["entries"].get("defects", {})
    # "하자 없음" 은 판매자가 없다고 했고, AI 가 본 것도 없을 때만 (작동 문제도 하자다)
    trouble = any(led["entries"].get(k, {}).get("value") == v for k, v in TROUBLE)
    if done.get("status") == "confirmed" and not defects and not led["denied"] and not trouble:
        out.append({"key": "defects", "text": "판매자가 확인한 하자는 없어요.", "evidence": done["evidence"]})
    return out

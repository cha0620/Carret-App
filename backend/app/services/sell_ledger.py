"""판매글 장부 (12-22) — 판매글을 완성하려면 무엇이 필요하고, 지금 무엇이 확인됐나.

채팅 · 판매글 · 완성 판단이 모두 이 장부 하나를 본다 (docs/sell-assistant.ko.md). 모델 호출이 없는 순수 규칙이다:
AI 는 사진을 읽어 **제안**만 하고(propose · photo · add_defect), 확정은 판매자가 한다. 끝낼지는 AI 가 아니라 ready() 가 정한다.

장부는 JSON 으로 저장되는 dict 다:
  {"kind", "entries": {key: 칸}, "denied": [판매자가 아니라고 한 하자], "asked": 마지막으로 요청한 key}
칸 하나: {"status", "value", "evidence": [근거], "tries", "reason", "conflict"}
  status   empty 아직 없음 · retry 사진이 왔지만 다시 필요 · proposed AI 가 읽음, 판매자 확인 전 ·
           confirmed 확인됨 · unknown 판매자가 모른다고 함 (사실 칸만)
  evidence {"by": "photo", "file_id"} | {"by": "seller"}
"""

UNKNOWN = "unknown"
HELP_AFTER = 3   # 같은 사진을 이만큼 다시 찍으면 다른 도움을 준다 (필수 사진은 건너뛰지 않는다, 12-22 사용자)

# 순서 = 묻는 순서. need: 필수 / 선택. can_unknown: "몰라요" 를 답으로 받나
SPECS = {
    "phone": [
        {"key": "front", "type": "photo", "need": True, "label": "앞면",
         "ask": "앞면 전체가 보이게 한 장 찍어 주세요", "why": "화면 상태를 보고 사요"},
        {"key": "back", "type": "photo", "need": True, "label": "뒷면",
         "ask": "뒷면 전체가 보이게 한 장 찍어 주세요", "why": "색과 뒷면 상태를 보고 사요"},
        {"key": "model", "type": "fact", "need": True, "label": "모델", "ask": "어떤 모델인가요?"},
        {"key": "storage", "type": "fact", "need": True, "label": "용량", "ask": "저장 용량은 얼마인가요?",
         "options": ["64GB", "128GB", "256GB", "512GB", "1TB"], "can_unknown": True},
        {"key": "power", "type": "fact", "need": True, "label": "작동", "ask": "전원이 켜지고 정상으로 작동하나요?",
         "options": ["정상 작동", "켜지지만 문제 있음", "안 켜짐"]},
        {"key": "battery", "type": "fact", "need": True, "label": "배터리 성능",
         "ask": "배터리 성능 최대치는 몇 % 인가요? 설정 화면을 찍어 주셔도 돼요", "can_unknown": True},
        {"key": "repair", "type": "fact", "need": True, "label": "수리 이력", "ask": "수리하거나 배터리를 바꾼 적이 있나요?",
         "options": ["없음", "있음"], "can_unknown": True},
        {"key": "defects", "type": "fact", "need": True, "label": "하자", "ask": "흠집이나 고장 난 곳이 있나요?"},
        {"key": "side", "type": "photo", "need": False, "label": "옆면", "ask": "옆면도 한 장 있으면 좋아요"},
        {"key": "parts", "type": "fact", "need": False, "label": "구성품", "ask": "같이 드리는 구성품이 있나요?"},
    ],
}
SENTENCE = {"model": "{v}", "storage": "저장 용량은 {v}예요.", "battery": "배터리 성능 최대치는 {v}%예요.",
            "parts": "구성품: {v}"}
CHOICE_SENTENCE = {("power", "정상 작동"): "전원이 켜지고 정상 작동해요.",
                   ("power", "켜지지만 문제 있음"): "전원은 켜지지만 작동에 문제가 있어요.",
                   ("power", "안 켜짐"): "전원이 켜지지 않아요.",
                   ("repair", "없음"): "수리한 적이 없어요.", ("repair", "있음"): "수리한 적이 있어요."}


def _josa(word, with_final: str, without: str) -> str:
    """받침에 맞는 조사 — 한글이 아니면(76% · 128GB) 둘 다 적는다."""
    w = str(word)
    if not w or not "가" <= w[-1] <= "힣":
        return f"{with_final}({without})"
    final = (ord(w[-1]) - ord("가")) % 28
    return without if final == 0 or (without == "로" and final == 8) else with_final


def new(kind: str) -> dict:
    if kind not in SPECS:
        raise ValueError(f"아직 지원하지 않는 물건: {kind}")
    return {"kind": kind, "entries": {f["key"]: _empty() for f in SPECS[kind]}, "denied": [], "asked": None}


def _empty() -> dict:
    return {"status": "empty", "value": None, "evidence": [], "tries": 0, "reason": "", "conflict": None}


def _is_defect(key: str) -> bool:
    return key.startswith("defect:")


def _spec(led: dict, key: str) -> dict:
    if _is_defect(key) and key in led["entries"]:
        d = led["entries"][key]["value"]
        return {"key": key, "type": "photo", "need": True, "label": f"{d['where']} {d['what']}",
                "ask": f"{d['where']} {d['what']} 부분을 가까이 찍어 주세요", "why": "하자를 미리 보면 믿고 사요"}
    for f in SPECS[led["kind"]]:
        if f["key"] == key:
            return f
    raise KeyError(f"장부에 없는 칸: {key}")


def _value(f: dict, v):
    """사실 값 확인 — 틀린 값이 판매글까지 가지 않게."""
    if f["key"] == "battery":
        if isinstance(v, bool):
            raise ValueError("배터리는 1 ~ 100 이어야 해요")
        try:
            n = int(str(v).strip().rstrip("%"))
        except ValueError:
            raise ValueError("배터리는 1 ~ 100 이어야 해요") from None
        if not 1 <= n <= 100:
            raise ValueError("배터리는 1 ~ 100 이어야 해요")
        return n
    v = " ".join(str(v if v is not None else "").split())
    if not v:
        raise ValueError(f"{f['label']} 값이 비었어요")
    if f.get("options") and v not in f["options"]:
        raise ValueError(f"{f['label']}: {', '.join(f['options'])} 중 하나여야 해요")
    return v


# ── AI 가 하는 일: 제안 ─────────────────────────────────────────────

def propose(led: dict, key: str, value, file_id: str) -> None:
    """사진에서 읽은 사실. 판매자 확인 전이라 판매글에 쓰지 않는다. 이미 답한 값과 다르면 덮지 않고 충돌로 남긴다."""
    f = _spec(led, key)
    if f["type"] != "fact" or key == "defects":
        raise ValueError(f"{key} 는 propose 로 채우지 않는다")
    v, e, ev = _value(f, value), led["entries"][key], {"by": "photo", "file_id": file_id}
    if e["status"] == "confirmed":
        if e["value"] == v:
            if ev not in e["evidence"]:
                e["evidence"].append(ev)
        else:
            e["conflict"] = {"value": v, "file_id": file_id}
        return
    e.update(status="proposed", value=v, evidence=[ev])


def photo(led: dict, key: str, file_id: str, ok: bool, reason: str = "") -> None:
    """사진 칸에 사진이 왔다. ok 는 사진 확인 결과 (요청한 면이 선명하게 다 보이나). 좋은 사진이 이미 있으면
    나중에 온 나쁜 사진이 지우지 않는다."""
    if _spec(led, key)["type"] != "photo":
        raise ValueError(f"{key} 는 사진 칸이 아니다")
    e = led["entries"][key]
    if _is_defect(key):       # 하자 칸의 status 는 "하자가 맞나", 근접 사진이 왔나는 evidence 로 본다
        if ok:
            e["evidence"] = [x for x in e["evidence"] if x["by"] != "photo"] + [{"by": "photo", "file_id": file_id}]
            e["reason"] = ""
        elif not _has_photo(e):
            e.update(reason=reason, tries=e["tries"] + 1)
        return
    if ok:
        e.update(status="confirmed", evidence=[{"by": "photo", "file_id": file_id}], reason="")
    elif e["status"] != "confirmed":
        e.update(status="retry", reason=reason, tries=e["tries"] + 1)


def add_defect(led: dict, where: str, what: str, *, major: bool = False, file_id: str | None = None) -> str | None:
    """하자 하나. file_id 가 있으면 AI 가 사진에서 본 것(제안), 없으면 판매자가 말한 것(확정, 근접 사진은 따로 요청).
    판매자가 아니라고 한 하자를 AI 가 다시 꺼내면 무시한다 (None)."""
    where, what = " ".join(where.split()), " ".join(what.split())
    if not where or not what:
        raise ValueError("하자는 어디에 무엇인지 있어야 해요")
    d = {"where": where, "what": what, "major": bool(major)}
    same = next((k for k, e in led["entries"].items() if _is_defect(k) and (e["value"]["where"], e["value"]["what"]) == (where, what)), None)
    if file_id:
        if any((x["where"], x["what"]) == (where, what) for x in led["denied"]):
            return None
        if same:
            photo(led, same, file_id, True)
            return same
    elif same:
        led["entries"][same]["status"] = "confirmed"
        led["entries"][same]["value"]["major"] |= bool(major)
        return same
    n = 1 + max([int(k.split(":")[1]) for k in led["entries"] if _is_defect(k)], default=0)
    led["entries"][f"defect:{n}"] = {**_empty(), "value": d, "status": "proposed" if file_id else "confirmed",
                                     "evidence": [{"by": "photo", "file_id": file_id}] if file_id else [{"by": "seller"}]}
    return f"defect:{n}"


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
        e.update(status="confirmed", value="done", evidence=[{"by": "seller"}])
        return
    v = _value(f, value)
    # 답이 사진에서 읽은 값과 같으면 그 사진도 근거로 남긴다
    seen = [x for x in e["evidence"] if x["by"] == "photo"] if e["value"] == v else []
    if e["conflict"] and e["conflict"]["value"] == v:
        seen = [{"by": "photo", "file_id": e["conflict"]["file_id"]}]
    e.update(status="confirmed", value=v, evidence=[*seen, {"by": "seller"}], conflict=None)


def confirm(led: dict, key: str, yes: bool) -> None:
    """AI 제안에 [맞아요] / [아니에요]."""
    e = led["entries"][key]
    if e["status"] != "proposed":
        raise ValueError(f"{key} 는 확인할 제안이 없다")
    if yes:
        e["status"] = "confirmed"
        e["evidence"].append({"by": "seller"})
    elif _is_defect(key):
        led["denied"].append(e["value"])
        del led["entries"][key]
    else:
        led["entries"][key] = _empty()


def drop_photo(led: dict, file_id: str) -> None:
    """판매자가 사진을 지웠다 — 그 사진이 근거이던 칸을 되돌린다. 판매자가 확인한 사실은 판매자 답으로 남는다."""
    for key, e in list(led["entries"].items()):
        if e["conflict"] and e["conflict"]["file_id"] == file_id:
            e["conflict"] = None
        left = [x for x in e["evidence"] if x.get("file_id") != file_id]
        if len(left) == len(e["evidence"]):
            continue
        e["evidence"] = left
        if _is_defect(key):
            if e["status"] == "proposed":
                del led["entries"][key]
        elif not left:
            led["entries"][key] = _empty()


# ── 판단: 다음에 무엇을, 끝났나 ─────────────────────────────────────

def _has_photo(e: dict) -> bool:
    return any(x["by"] == "photo" for x in e["evidence"])


def _settled(key: str, e: dict) -> bool:
    if e["conflict"] or e["status"] not in ("confirmed", "unknown"):
        return False
    return _has_photo(e) if _is_defect(key) else True


def _required(led: dict) -> list[str]:
    return [f["key"] for f in SPECS[led["kind"]] if f["need"]] + [k for k in led["entries"] if _is_defect(k)]


def missing(led: dict) -> list[str]:
    """완성하려면 남은 칸 — 필수, 그리고 선택이라도 확인을 기다리는 것 (제안 · 충돌)."""
    req = [k for k in _required(led) if not _settled(k, led["entries"][k])]
    return req + [k for k, e in led["entries"].items() if k not in req and (e["status"] == "proposed" or e["conflict"])]


def ready(led: dict) -> bool:
    return not missing(led)


def next_step(led: dict) -> dict | None:
    """다음에 할 일 **하나**. 순서: 어긋난 값 → AI 제안 확인 → 방금 다시 찍어야 하는 사진 → 나머지를 장부 순서대로.
    다 찼으면 None. 요청한 칸을 asked 에 남긴다 — 다음 사진이 그 요청을 채웠는지 보려고."""
    left = missing(led)
    if not left:
        led["asked"] = None
        return None
    ent = led["entries"]

    def rank(k):
        e = ent[k]
        return 0 if e["conflict"] else 1 if e["status"] == "proposed" else 2 if e["reason"] else 3
    key = min(left, key=rank)          # min 은 같은 순위면 앞의 것 — 장부 순서가 지켜진다
    e, f = ent[key], _spec(led, key)
    led["asked"] = key
    step = {"key": key, "label": f["label"], "ask": f["ask"], "why": f.get("why", ""), "options": list(f.get("options", []))}
    if e["conflict"]:
        a, b = e["value"], e["conflict"]["value"]
        return {**step, "do": "choose", "options": [a, b], "ask": f"{f['label']}: 답하신 값은 {a}, 사진에는 {b}(으)로 보여요. 어느 쪽이 맞나요?"}
    if e["status"] == "proposed":
        what = f["label"] if _is_defect(key) else f"{f['label']} {e['value']}"
        return {**step, "do": "confirm", "options": ["맞아요", "아니에요"], "ask": f"사진에서 {what}{_josa(what, '으로', '로')} 보여요. 맞나요?"}
    if f["type"] == "photo":
        if e["reason"]:
            step["ask"] = f"{e['reason']}. {f['ask']}"
        return {**step, "do": "photo", "help": e["tries"] >= HELP_AFTER}
    if f.get("can_unknown"):
        step["options"].append("몰라요")
    return {**step, "do": "answer"}


def progress(led: dict) -> tuple[int, int]:
    req = _required(led)
    return sum(_settled(k, led["entries"][k]) for k in req), len(req)


def cover_mode(led: dict) -> str:
    """대표사진 만드는 법 — 큰 하자가 있으면 생성하지 않고 실제 사진 (real), 아니면 생성 (generate).
    판매자가 아니라고 한 큰 하자도 real: 사진에 보인 것을 생성으로 가리지 않는다."""
    major = any(e["value"]["major"] for k, e in led["entries"].items() if _is_defect(k)) or any(d["major"] for d in led["denied"])
    return "real" if major else "generate"


def lines(led: dict) -> list[dict]:
    """판매글 재료 — 확인된 것만, 문장마다 근거. [{"key", "text", "evidence"}]. 확인 전 제안은 들어가지 않는다."""
    out = []
    for f in SPECS[led["kind"]]:
        k, e = f["key"], led["entries"][f["key"]]
        if f["type"] != "fact" or k == "defects" or e["conflict"]:
            continue
        if e["status"] == "unknown":
            out.append({"key": k, "text": f"{f['label']}: 판매자가 확인하지 못했어요.", "evidence": e["evidence"]})
        elif e["status"] == "confirmed":
            text = CHOICE_SENTENCE.get((k, e["value"])) or SENTENCE[k].format(v=e["value"])
            out.append({"key": k, "text": text, "evidence": e["evidence"]})
    defects = [(k, e) for k, e in led["entries"].items() if _is_defect(k)]
    out += [{"key": k, "text": f"{e['value']['where']}에 {e['value']['what']}{_josa(e['value']['what'], '이', '가')} 있어요.", "evidence": e["evidence"]}
            for k, e in defects if _settled(k, e)]
    done = led["entries"].get("defects", {})
    # "하자 없음" 은 판매자가 없다고 했고, AI 가 본 것도 없을 때만
    if done.get("status") == "confirmed" and not defects and not led["denied"]:
        out.append({"key": "defects", "text": "판매자가 확인한 하자는 없어요.", "evidence": done["evidence"]})
    return out

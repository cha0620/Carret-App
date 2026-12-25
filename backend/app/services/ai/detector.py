"""하자 검출기 - VLM 의 손.

라이브 경로:
  analyze          : 원본 → 물건·아이덴티티 마크·사진 유형·하자 수준·워터마크·글자 수준 (VLM 1회)
  verify_and_locate: 결과 → 보존 여부 (좌표는 10-05 말풍선을 없애며 안 받는다)

  added_text       : 원본 · 생성본 비교 → 새로 생긴 글자 · 로고
  verify_combined  : 위 둘을 한 호출로 (settings.verify_combined)
  check_photo      : 생성본 구도 잘림 · 자막
  classify_views / group_objects : 여러 장 업로드 — 각도 · 물건별 묶기

공유: all_preserved / _box / _call / 검증 헬퍼
"""
import logging
import json

from google.genai import types

from app.core.tracing import gemini_usage as _usage
from app.core.tracing import observe
from app.core.vlm import get_client, image_part, parse_json, thinking
from app.core.vlm import model as vlm_model
from app import prompts as P
from app.prompts.presets import prompt_safe

logger = logging.getLogger("carret.detector")


# ── 공통 ─────────────────────────────────────────
def _call(image_bytes: bytes, prompt: str, name: str = "vlm_call") -> dict:
    """공통 VLM 호출 (temp 0 + JSON 모드)."""
    client = get_client()
    with observe(name, as_type="generation", model=vlm_model(name),
                 input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model(name),
            contents=[
                image_part(image_bytes, "image/jpeg", name),
                prompt,
            ],
            config=types.GenerateContentConfig(
                temperature=0,
                response_mime_type="application/json",
                thinking_config=thinking(name),
            ),
        )
        try:
            data = parse_json(resp.text)
        except json.JSONDecodeError:
            logger.warning(f"[detector] JSON 파싱 실패: {resp.text[:200]}")
            data = {}
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
        return data


def _from_box_2d(c: dict) -> dict:
    """Gemini 기본 박스 포맷 box_2d=[ymin, xmin, ymax, xmax] (0-1000) → x1/y1/x2/y2.

    Gemini 는 이 순서(y 먼저)로 학습돼 있어서, x1/y1/x2/y2 키로 달라고 하면
    가끔 y 값을 x 자리에 채워 넣는다(가로세로 전치) — 그래서 모델에게는
    익숙한 box_2d 로 받고 변환은 코드가 한다. box_2d 가 없으면(옛 프롬프트
    버전 응답) x1.. 키를 그대로 둔다."""
    b = c.get("box_2d")
    if not (isinstance(b, (list, tuple)) and len(b) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)):
        return c
    ymin, xmin, ymax, xmax = (int(round(v)) for v in b)
    out = {k: v for k, v in c.items() if k != "box_2d"}
    return {**out, "x1": xmin, "y1": ymin, "x2": xmax, "y2": ymax}


def _box(d: dict) -> dict:
    """좌표 정규화: 항상 x1<x2, y1<y2 (전치 회귀 방지)."""
    x1, x2 = sorted((int(d["x1"]), int(d["x2"])))
    y1, y2 = sorted((int(d["y1"]), int(d["y2"])))
    return {"x1": x1, "y1": y1, "x2": x2, "y2": y2}


# ── 라이브 경로 ──────────────────────────────────
def classify_views(images: list[bytes]) -> dict:
    """여러 장 → 물건 종류 + 사진마다 각도 · 가림 · 흐림 (VLM 1회, 낮은 해상도).

    반환: {"category", "item", "photos": [{"view", "occluded", "blurry", "item_visible"}]} — photos 는
    입력 순서와 같은 길이. 답이 빠진 사진은 view=None (각도를 모름 → 빈 면 계산에서 안 센다).
    호출 자체가 실패하면 예외 (호출부가 "각도를 못 봤다"로 처리)."""
    from app.services import coverage
    client = get_client()
    prompt = P.views_prompt(len(images))
    parts = []
    for i, img in enumerate(images):
        parts += [f"Photo {i}:", image_part(img, "image/jpeg", "views")]
    with observe("views", as_type="generation", model=vlm_model("views"), input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model("views"),
            contents=[*parts, prompt],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking("views")),
        )
        data = parse_json(resp.text)
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    if not isinstance(data, dict):
        raise ValueError(f"views: 응답 형식이 다름: {str(data)[:200]}")
    by_index = {}
    for p in data.get("photos") or []:
        idx = p.get("index") if isinstance(p, dict) else None
        if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(images):   # true 가 1 이 되지 않게
            by_index.setdefault(p["index"], p)
    photos = []
    for i in range(len(images)):
        p = by_index.get(i, {})
        photos.append({"view": coverage.norm_view(p.get("view")),
                       "occluded": p.get("occluded") is True,
                       "blurry": p.get("blurry") is True,
                       "item_visible": p.get("item_visible") is not False})
    return {"category": coverage.norm_category(data.get("category")),
            "item": _text(data.get("item")) or "object", "photos": photos}


def group_objects(images: list[bytes], slots: list[str | None] | None = None) -> dict:
    """여러 장 → 물건별 묶음 + 사진마다 각도 · 가림 · 흐림 (VLM 1회, 낮은 해상도) — 10-04, 업로드 단계.

    반환: listing.normalize 결과 {"objects": [...], "photos": [입력 순서, 사진마다 object · view · …]}.
    호출 자체가 실패하면 예외 (호출부가 "묶지 못했다"로 처리). classify_views 는 eval 이 한 장 각도에 쓴다.
    slots: 사진마다 판매자가 올린 칸 (product | proof, 10-05) — 프롬프트에 알려 주고, 종류는 normalize 가 칸대로 정한다."""
    from app.services import listing
    client = get_client()
    prompt = P.objects_prompt(len(images))
    parts = []
    for i, img in enumerate(images):
        box = " (seller put this in the PROOF section)" if slots and i < len(slots) and slots[i] == "proof" else ""
        parts += [f"Photo {i}{box}:", image_part(img, "image/jpeg", "objects")]
    with observe("objects", as_type="generation", model=vlm_model("objects"), input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model("objects"),
            contents=[*parts, prompt],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking("objects")),
        )
        data = parse_json(resp.text)
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    return listing.normalize(data, len(images), slots)


TEXT_LEVELS = ("none", "simple", "dense")
PHOTO_TYPES = ("document", "inside_view", "product")
WEAR_LEVELS = ("none", "light", "heavy")
WATERMARKS = ("none", "background", "on_item")


def _level(data: dict, key: str, allowed: tuple, default: str) -> str:
    """분류 값 하나 정규화 — 없거나 모르는 값이면 default (로그로 남겨 관측되게)."""
    v = str(data.get(key) or "").strip().lower()
    if v not in allowed:
        logger.warning(f"[analyze] {key} 없음/모름({data.get(key)!r}) → {default}")
        return default
    return v


def _text(v) -> str:
    """VLM 응답 값 → 프롬프트에 다시 넣어도 되는 문자열. null 은 "" ("None" 문자열이 되면
    빈 값 제외 규칙을 빠져나간다), 개행·따옴표·길이는 prompt_safe 로 — analyze 의 마크는 사진 속
    글자를 거의 그대로 옮긴 것이라 verify 프롬프트에 들어갈 때 지시문처럼 읽히면 안 된다."""
    return "" if v is None else prompt_safe(v)


# 물건 역할 (10-05): 본품 | 본구성품(빠지면 본품이 완전하지 않음) | 부가품(없어도 같은 상품 — 충전기 · 케이스 · 상자)
ROLES = ("main", "component", "accessory")


def components(images: list[bytes]) -> dict:
    """게시글 구성품 (10-09, lite 1회) — 기준(0) + 참고 사진을 같이 본다.
    반환: {"objects": [{what, name_ko?, box, for_sale, role, photo}], "contents_hidden": bool}.
    세트는 부품까지 쪼개고, 같은 부품은 한 번만. 응답이 깨지면 예외 (호출부가 전체 분석 결과로 대신)."""
    client = get_client()
    prompt = P.components_prompt(len(images))
    parts = []
    for i, img in enumerate(images):
        parts += [f"Photo {i}{' (base)' if i == 0 else ''}:", image_part(img, "image/jpeg", "components")]
    with observe("components", as_type="generation", model=vlm_model("components"), input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model("components"),
            contents=[*parts, prompt],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking("components")),
        )
        try:
            data = parse_json(resp.text)
        except json.JSONDecodeError:
            data = {}
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    raw = data.get("pieces") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise ValueError(f"components: 응답에 pieces 목록 없음: {str(data)[:200]}")
    objs = []
    for o in raw:
        parsed = _parse_objects([o], limit=1)
        if not parsed:
            continue
        ph = o.get("photo") if isinstance(o, dict) else None
        parsed[0]["photo"] = ph if isinstance(ph, int) and not isinstance(ph, bool) and 0 <= ph < len(images) else 0
        objs.append(parsed[0])
        if len(objs) >= MAX_PIECES:
            break
    return {"objects": objs, "contents_hidden": bool(data.get("contents_hidden") is True)}


def layout_plan(answer: bytes, photos: list[bytes], pieces: list[tuple[str, int]]) -> str:
    """세트 배치 문장 (10-09, VLM 1회) — 정답 사진의 배치를 판매자 구성품에 맞춘다. 좌표 · 이름 없이 한두 문장.
    정답 사진은 이 판단에만 쓰고 생성에는 넣지 않는다 (물건을 베낀다 — 사용자 규칙). 깨지면 예외."""
    client = get_client()
    prompt = P.layout_plan_prompt(pieces)
    parts = ["ANSWER photo (arrangement only):", image_part(answer, "image/jpeg", "layout_plan")]
    for i, b in enumerate(photos):
        parts += [f"Seller photo {i + 1}:", image_part(b, "image/jpeg", "layout_plan")]
    with observe("layout_plan", as_type="generation", model=vlm_model("layout_plan"), input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model("layout_plan"),
            contents=[*parts, prompt],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking("layout_plan")),
        )
        try:
            data = parse_json(resp.text)
        except json.JSONDecodeError:
            data = {}
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    # 배치는 문장 두어 개 — 글자 잠금 길이(TEXT_LOCK_MAX_CHARS)로 자르면 문장 중간에서 끊긴다 (10-10)
    text = prompt_safe(data.get("layout"), 400) if isinstance(data, dict) and data.get("layout") else None
    if not text:
        raise ValueError(f"layout_plan: 응답에 layout 없음: {str(data)[:200]}")
    return text


def photo_review(images: list[bytes], answer: bytes | None = None, ref: dict | None = None) -> dict:
    """사진마다 무엇이 보이나 + 더 필요한 사진 (10-09, VLM 1회) — 규칙 각도 라벨 · 필수 면 경고를 대신한다.
    반환: {"photos": [str (사진 순서)], "missing": [{"what", "hint"}], "base": int, "with": [int]} — base · with 는
    기준 사진 · 같이 넣을 사진 추천 (규칙 각도로 고르던 것을 대신). 깨지면 예외 (호출부가 규칙 경고로).
    10-11: "fit" — 정답이 있으면 정답 구도를 만들 사진이 다 있나 {"ok", "need"} (없거나 깨지면 None).
    ref 는 고른 정답 항목 (style_refs.json) — 정답 글(note · layout · needs)을 같이 넣고 missing 을 그 정답 기준으로.
    answer 는 정답의 **선 그림** (10-11 사용자: 생성이 따르는 그림 기준으로만 더 달라고 한다 — 원본 정답 사진엔 있어도
    선 그림에서 빠진 부분은 생성에 안 쓰이니 요청하지 않는다)."""
    client = get_client()
    prompt = P.photo_review_prompt(len(images), answer is not None, ref)
    parts = []
    for i, b in enumerate(images):
        parts += [f"Seller photo {i}:", image_part(b, "image/jpeg", "photo_review")]
    if answer is not None:
        parts += ["ANSWER line drawing:", image_part(answer, "image/png", "photo_review")]
    with observe("photo_review", as_type="generation", model=vlm_model("photo_review"), input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model("photo_review"), contents=[*parts, prompt],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking("photo_review")))
        try:
            data = parse_json(resp.text)
        except json.JSONDecodeError:
            data = {}
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    if not isinstance(data, dict) or not isinstance(data.get("photos"), list):
        raise ValueError(f"photo_review: 응답에 photos 없음: {str(data)[:200]}")
    shows = [""] * len(images)
    for p in data["photos"]:
        if isinstance(p, dict) and isinstance(p.get("index"), int) and 0 <= p["index"] < len(images):
            shows[p["index"]] = (_text(p.get("shows")) or "")[:40]
    missing = [{"what": (_text(m.get("what")) or "")[:40], "hint": (_text(m.get("hint")) or "")[:120]}
               for m in data.get("missing") or [] if isinstance(m, dict) and _text(m.get("what"))][:4]
    n = len(images)
    base = data.get("base") if isinstance(data.get("base"), int) and 0 <= data.get("base") < n else 0
    with_ = [i for i in (data.get("with") or []) if isinstance(i, int) and not isinstance(i, bool)
             and 0 <= i < n and i != base]
    # 정답 구도를 만들 사진이 다 있나 (10-11) — 정답이 있고 ok 가 bool 일 때만, 아니면 None (모르는 걸 안내로 띄우지 않는다)
    f = data.get("fit") if isinstance(data.get("fit"), dict) else None
    fit = ({"ok": f["ok"], "need": (_text(f.get("need")) or "")[:80] if f["ok"] is False else ""}
           if answer is not None and f is not None and isinstance(f.get("ok"), bool) else None)
    return {"photos": shows, "missing": missing, "base": base, "with": list(dict.fromkeys(with_))[:2],
            "fit": fit}


def sell_read(images: list[bytes], kind: str, slots: list[dict], defects: list[dict], facts: list[dict],
              sketch: bytes | None = None) -> list[dict]:
    """판매글 장부 채우기 (12-22, VLM 1회) — 사진 순서대로 [{"fits", "defects", "facts"}]. 장부(sell_ledger.apply_reading)가 읽는다.
    slots · facts 는 장부의 칸 설명, defects 는 [{"key": 장부 key 또는 "denied", "where", "what"}].
    모델에겐 S1 · D1 · F1 번호로 주고 여기서 key 로 되돌린다 — 모르는 번호는 버린다. 응답이 깨지면 예외."""
    client = get_client()      # 붙잡아 둔다 — .models 만 쓰면 동시에 처음 부를 때 연결이 닫힌다 (12-22 eval 13개 중 3개)
    prompt = P.sell_read_prompt(
        len(images), kind,
        [f["label"] + (" [drawing]" if f["group"] == "composition" and sketch else "") for f in slots],
        [f"{prompt_safe(d['where'], 40)} {prompt_safe(d['what'], 40)}" for d in defects],
        [f["label"] + (f" (one of: {', '.join(f['options'])})" if f.get("options") and f["key"] != "battery" else
                       " (maximum capacity %, number only)" if f["key"] == "battery" else "") for f in facts],
        sketch is not None)
    parts = []
    for i, b in enumerate(images):
        parts += [f"Seller photo {i}:", image_part(b, "image/jpeg", "sell_read")]
    if sketch is not None:
        parts += ["LINE DRAWING:", image_part(sketch, "image/png", "sell_read")]
    with observe("sell_read", as_type="generation", model=vlm_model("sell_read"), input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model("sell_read"), contents=[*parts, prompt],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking("sell_read")))
        data = parse_json(resp.text)
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    rows = data.get("photos") if isinstance(data, dict) else None
    by_index = {p["index"]: p for p in rows if isinstance(p, dict) and type(p.get("index")) is int} if isinstance(rows, list) else {}
    if not all(i in by_index for i in range(len(images))):      # 한 장이라도 빠지면 "안 보인다" 로 오해한다
        raise ValueError(f"sell_read: 응답에 빠진 사진이 있음: {str(data)[:200]}")
    if not all(isinstance(by_index[i].get(k), list) for i in range(len(images)) for k in ("fits", "defects", "facts")) or \
            not all(isinstance(x, dict) and isinstance(x.get("ok"), bool) for i in range(len(images)) for x in by_index[i]["fits"]):
        raise ValueError(f"sell_read: 응답 모양이 다름: {str(data)[:200]}")
    slot_of = {f"S{i}": f["key"] for i, f in enumerate(slots, 1)}
    defect_of = {f"D{i}": d["key"] for i, d in enumerate(defects, 1)}
    fact_of = {f"F{i}": f["key"] for i, f in enumerate(facts, 1)}

    def dicts(p, name):
        return [x for x in p[name] if isinstance(x, dict)]

    out = []
    for i in range(len(images)):
        p = by_index[i]
        out.append({
            "fits": [{"slot": slot_of[x["slot"]], "ok": x["ok"], "reason": (_text(x.get("reason")) or "")[:80].rstrip(".")}
                     for x in dicts(p, "fits") if str(x.get("slot")) in slot_of],
            "defects": [{"same": defect_of.get(str(x.get("same"))), "where": (_text(x.get("where")) or "")[:40],
                         "what": (_text(x.get("what")) or "")[:40], "major": x.get("major") is True,
                         "close": x.get("close") is True} for x in dicts(p, "defects")],
            "facts": [{"key": fact_of[x["fact"]], "value": (_text(x.get("value")) or "")[:80],
                       "warning": (_text(x.get("warning")) or "")[:80].rstrip(".")}
                      for x in dicts(p, "facts") if str(x.get("fact")) in fact_of and _text(x.get("value"))]})
    return out


def composition_check(images: list[bytes], answer: bytes) -> dict:
    """정답 구도로 만들 수 있나 (10-11, VLM 1회) — 반환 {"ok": bool, "need": str, "why": str}.
    판단은 모델이 판매자 사진 · 정답 사진을 보고 한다 (규칙 각도 X). 깨지면 예외."""
    client = get_client()
    prompt = P.composition_check_prompt(len(images) + 1)
    parts = []
    for i, b in enumerate(images):
        parts += [f"Seller photo {i}:", image_part(b, "image/jpeg", "composition_check")]
    parts += ["ANSWER photo:", image_part(answer, "image/jpeg", "composition_check")]
    with observe("composition_check", as_type="generation", model=vlm_model("composition_check"), input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model("composition_check"), contents=[*parts, prompt],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking("composition_check")))
        data = parse_json(resp.text)
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    if not isinstance(data, dict) or not isinstance(data.get("ok"), bool):
        raise ValueError(f"composition_check: 응답에 ok 없음: {str(data)[:200]}")
    return {"ok": data["ok"], "need": (_text(data.get("need")) or "")[:80], "why": (_text(data.get("why")) or "")[:160]}


def analyze(image_bytes: bytes) -> dict:
    """파이프라인 첫 단계 (VLM 1회) — 예전 classify + detect 를 합친 것.

    반환: {"item", "considered", "anchors"(아이덴티티 마크만, category="print"), "item_box",
           "photo_type", "wear_level", "watermark", "text_level", "item_count",
           "objects"(사진 속 물건 [{what, box, for_sale}] — 사용자가 팔 물건을 고른다), "item_texts"}
    하자는 목록으로 뽑지 않고 wear_level 로만 본다.
    응답에 marks 목록이 없으면(깨진 JSON → {}) 예외 — 빈 목록을 "지킬 게 없음"으로 읽으면
    검증 없이 통과한다 (detect strict 와 같은 이유). 모르는 분류 값은 보수적인 쪽으로:
    photo_type=product(생성 경로 — 예전 동작. 없는 필드면 로그가 남아 옛 프롬프트가 보인다),
    wear_level=light(생성은 하되 heavy 로 단정하지 않음), watermark=none,
    text_level=simple(읽은 글자를 버리지 않는 쪽)."""
    data = _call(image_bytes, P.analyze_prompt(), "analyze")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]   # 객체 하나를 목록으로 감싸 주는 응답 (classify 에서 본 적 있음)
    if not isinstance(data, dict) or not isinstance(data.get("marks"), list):
        raise ValueError(f"analyze: 응답에 marks 목록 없음: {str(data)[:200]}")
    anchors = [{"category": "print", "what": _text(m.get("what")),
                "where": _text(m.get("where")),
                # 10-05: 어느 물건 위 · 크기 — 모르는 값은 본품 · 큰 마크(엄격한 쪽, 예전 동작)
                "on": m.get("on") if m.get("on") in ROLES else "main",
                "size": "small" if m.get("size") == "small" else "large"}
               for m in data["marks"] if isinstance(m, dict)]
    anchors = [a for a in anchors if a["what"]]
    level = _level(data, "text_level", TEXT_LEVELS, "simple")
    if level == "none" and anchors:
        level = "simple"   # 한 응답 안의 모순 — 마크가 있으면 글자 보호를 끄지 않는다 (detect 와 같음)
    item_box = _from_box_2d({"box_2d": data.get("item_box_2d")})
    considered = data.get("considered") if isinstance(data.get("considered"), list) else []
    return {
        "item": _text(data.get("item") or None) or "object",   # 0·"" 등 거짓 값도 object (예전 동작)
        "considered": [_text(c) for c in considered if _text(c)][:8],
        "anchors": anchors,
        "item_box": _box(item_box) if _has_box(item_box) else None,
        "photo_type": _level(data, "photo_type", PHOTO_TYPES, "product"),
        "wear_level": _level(data, "wear_level", WEAR_LEVELS, "light"),
        "watermark": _level(data, "watermark", WATERMARKS, "none"),
        "text_level": level,
        "item_count": _count(data.get("item_count")),
        "item_cut_off": data.get("item_cut_off") is True,   # 물건이 사진 밖으로 잘림 — 없으면 False (예전 동작)
        "pieces_overlap": data.get("pieces_overlap") is True,   # 구성품끼리 겹쳐 가려짐 (10-10) — 없으면 False
        "objects": _parse_objects(data.get("objects")),
        # 물건 위 글자 (10-01, 글자 읽기 호출을 합침). 응답에 texts 목록이 없으면(옛 프롬프트) 키를 두지
        # 않는다 ("글자 없음"과 구분). 글자 수준이 simple 이 아니면 쓰지 않으니 비운다
        **({"item_texts": _parse_texts(data["texts"]) if level == "simple" else []}
           if isinstance(data.get("texts"), list) else {}),
    }


MAX_OBJECTS = 12


MAX_PIECES = 20   # 게시글 구성품 (보드게임 · 레고는 12개를 넘는다, 10-09)


def _parse_objects(raw, limit: int | None = None) -> list[dict]:
    """objects → [{"what", "box", "for_sale"}] — 사용자가 팔 물건을 고르는 목록 (10-03).
    이름이나 박스가 이상한 항목은 뺀다 (고를 수 없는 칸이 화면에 나오지 않게). 없으면 빈 목록."""
    out = []
    for o in raw if isinstance(raw, list) else []:
        if not isinstance(o, dict):
            continue
        what, box = _text(o.get("what")), _from_box_2d({"box_2d": o.get("box_2d")})
        if what and _has_box(box):
            obj = {"what": what, "box": _box(box), "for_sale": o.get("for_sale") not in (False, 0, "false", "False"),
                   "role": o.get("role") if o.get("role") in ROLES else "main"}
            name_ko = (_text(o.get("name_ko")) or "")[:20]
            if name_ko:
                obj["name_ko"] = name_ko   # 화면의 구성품 이름 (10-09) — 없으면 화면이 what 으로
            out.append(obj)
        if len(out) >= (limit or MAX_OBJECTS):
            break
    return out


def _count(v) -> int:
    """item_count → 1 이상 정수. 없거나 이상한 값이면 1 (예전 동작 — 한 개로 본다)."""
    if isinstance(v, bool):
        return 1
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return 1
    return n if n >= 1 else 1


def verify_and_locate(image_bytes, anchors, item="object", *, strict: bool = False) -> list:
    """결과 → 보존 여부 + 결과 좌표.
    strict=True (파이프라인 게이트): 깨진 응답({})을 "전부 사라짐"이 아니라
    호출 실패로 올린다 — 호출부가 "검증 불가"로 다루게."""
    data = _call(image_bytes, P.verify_prompt(anchors, item), "verify")
    if strict and not (isinstance(data, dict) and isinstance(data.get("checks"), list)):
        raise ValueError(f"verify: 응답에 checks 목록 없음: {str(data)[:200]}")
    raw = data.get("checks", []) if isinstance(data, dict) else []
    return [_clean_check(c) for c in raw if isinstance(c, dict) and _valid_check(c)]


_BOX_KEYS = ("x1", "y1", "x2", "y2")


def _clean_check(c: dict) -> dict:
    """VLM 응답 1개 → 게이트/말풍선이 믿고 쓸 수 있는 모양.
    what 은 문자열, preserved 는 진짜 bool ("false" 문자열이 True 로 새지 않게),
    좌표는 쓸 수 있을 때만 남기고 (정렬), 아니면 지운다 (엉뚱한 박스 방지)."""
    c = _from_box_2d(c)
    out = {k: v for k, v in c.items() if k not in _BOX_KEYS}
    out["what"] = str(c["what"]).strip()
    out["preserved"] = _as_bool(c.get("preserved", False))
    out.pop("confidence", None)
    out.update(_confidence(c))
    if _has_box(c):
        out.update(_box(c))
    return out


def all_preserved(checks: list, *, expected: int) -> bool:
    """게이트용: 하자 전부 살아있는가.

    expected = 확인을 요청한 앵커 수 (필수 — 빠뜨려서 빈 응답이 통과하지 않게).
    VLM 이 그보다 적게 답하면(빈 응답 포함) 빠진 항목은 확인 못 한 것 = 통과로
    치지 않는다. 앵커가 원래 없으면(expected=0) 빈 리스트 = 통과.
    한계: 개수만 본다 — 앵커 하나를 둘로 쪼개고 다른 하나를 빠뜨리면 못 잡는다."""
    if len(checks) < expected:
        return False
    return all(c.get("preserved") for c in checks) if checks else True


def _parse_texts(raw) -> list[dict]:
    """[{"text", "box_2d"}] → [{"text", x1..y2(있으면)}]. 빈 글자 · 이상한 항목은 뺀다 (null 도 "글자 없음")."""
    texts = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        text = str(t.get("text", "")).strip()
        if not text:
            continue
        t = _from_box_2d(t)
        texts.append({"text": text, **(_box(t) if _has_box(t) else {})})
    return texts


def check_photo(image_bytes: bytes) -> dict:
    """생성 결과가 '제대로 된 사진'인가 — 구도가 잘렸거나 자막/텍스트로 상품이
    가려졌으면 valid=False. 호출이 실패하거나 응답에 판정이 없으면 valid=None (확인 못 함) —
    통과로 치지 않는다 (12-23)."""
    try:
        data = _call(image_bytes, P.check_photo_prompt(), "check_photo")
        valid = {"true": True, "false": False}.get(str(data.get("valid")).strip().lower())
        if valid is None:      # 없거나 "unknown" 같은 답 — 판정이 아니다
            raise ValueError(f"응답에 valid 판정 없음: {str(data)[:200]}")
        return {
            "valid": valid,
            "reason": str(data.get("reason", "")).strip(),
            **_confidence(data),
        }
    except Exception as e:
        logger.warning(f"[check_photo] 실패 — 확인 못 함: {e}")
        return {"valid": None, "reason": ""}


def _confidence(d: dict) -> dict:
    """판단의 확신도 (0~1) — 프롬프트가 confidence 를 달라고 할 때만 온다 (Jev 처럼 확신도로 경로를
    가르는 실험 준비, 10-04). 지금은 기록만 하고 게이트는 보지 않는다. 숫자가 아니거나 범위 밖이면 뺀다."""
    v = d.get("confidence")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
        return {}
    return {"confidence": float(v)}


def _as_bool(v) -> bool:
    """VLM이 JSON 모드에서도 valid 를 "false" 문자열로 줄 수 있어 bool() 단순
    캐스팅은 위험 — 문자열이면 값 자체를 보고 판단."""
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "0", "no", "")
    return bool(v)


# ── 검증 헬퍼 ────────────────────────────────────
def _valid_check(c: dict) -> bool:
    """what 만 있으면 게이트 계산에 남긴다. 좌표가 없어도 — 보존됐는데 좌표만 빠진 항목을 여기서 버리면 앵커 수보다 답이 적어져
    all_preserved(expected=) 가 멀쩡한 결과를 실패로 판정한다."""
    return bool(str(c.get("what") or "").strip())


def _has_box(c: dict) -> bool:
    """0-1000 범위 정수 4개 + 넓이 있음 (x1==x2 나 y1==y2 인 퇴화 박스는 말풍선/가드 크롭에 못 씀)."""
    if not all(isinstance(c.get(k), int) and 0 <= c[k] <= 1000
               for k in ("x1", "y1", "x2", "y2")):
        return False
    return c["x1"] != c["x2"] and c["y1"] != c["y2"]


OTHER_VIEWS_NOTE = ("\n\nThe photos marked \"other angle\" show the SAME original item from other angles. "
                    "Anything visible in them counts as already in photo 1.")


def _call_pair(original: bytes, result: bytes, prompt: str, name: str, others: list[bytes] | None = None):
    """원본 · 생성본 두 장 비교 호출 (temp 0 + JSON). 파싱 실패는 예외 — 호출부가 "확인 못 함"으로.
    others: 같은 물건의 다른 각도 원본 (multi_view) — 거기 보이는 글자는 "원래 있던 것"으로."""
    client = get_client()
    extra = []
    for i, b in enumerate(others or [], 1):
        extra += [f"Photo 1 — other angle {i} (same original item):", image_part(b, "image/jpeg", name)]
    with observe(name, as_type="generation", model=vlm_model(name), input=prompt) as obs:
        resp = client.models.generate_content(
            model=vlm_model(name),
            contents=["Photo 1 (original):", image_part(original, "image/jpeg", name), *extra,
                      "Photo 2 (redrawn):", image_part(result, "image/jpeg", name),
                      prompt + (OTHER_VIEWS_NOTE if others else "")],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking(name)),
        )
        data = parse_json(resp.text)
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    return data


def _parse_added(raw) -> list[dict]:
    out = []
    for a in raw:
        what = _text(a.get("what")) if isinstance(a, dict) else ""
        if what:
            out.append({"what": what, "where": _text(a.get("where")), **_confidence(a)})
    return out


def added_text(original: bytes, result: bytes, others: list[bytes] | None = None) -> list[dict]:
    """원본에 없던 글자 · 로고가 생성본에 생겼나 (10-03, VLM 1회 · 두 장 비교).
    반환: [{"what", "where"}] — 없으면 빈 목록. 응답이 깨지면 예외 (호출부가 "확인 못 함"으로)."""
    data = (_call_pair(original, result, P.added_text_prompt(), "added_text", others) if others
            else _call_pair(original, result, P.added_text_prompt(), "added_text"))
    if not isinstance(data, dict) or not isinstance(data.get("added"), list):
        raise ValueError(f"added_text: 응답에 added 목록 없음: {str(data)[:200]}")
    return _parse_added(data["added"])


def verify_combined(original: bytes, result: bytes, anchors: list, item: str = "object") -> tuple[list, list]:
    """verify_and_locate(strict) + added_text 를 한 호출로 (10-05). 반환: (checks, added).
    checks 가 깨지면 예외 (= verify 실패). added 만 깨지면 None (없던 글자는 확인 못 함)."""
    data = _call_pair(original, result, P.verify_combined_prompt(anchors, item), "verify_combined")
    if not isinstance(data, dict) or not isinstance(data.get("checks"), list):
        raise ValueError(f"verify_combined: 응답에 checks 목록 없음: {str(data)[:200]}")
    checks = [_clean_check(c) for c in data["checks"] if isinstance(c, dict) and _valid_check(c)]
    added = _parse_added(data["added"]) if isinstance(data.get("added"), list) else None
    return checks, added


SAME_ASKS = ("logo_text", "shape_parts", "color_material", "added", "count")
SAME_ANSWERS = ("different", "unknown", "disclose", "same")   # 앞에 있을수록 전체 판정을 이긴다


def same_product(photos: list[bytes], result: bytes) -> dict:
    """생성에 쓴 상품 사진 전부와 결과를 같이 보고 같은 상품인지 (12-25, VLM 1회).
    반환: {"verdict": same | disclose | different | unknown, "checks": [{ask, answer, what, where}]}.
    전체 판정은 모델에게 묻지 않고 다섯 답에서 계산한다. 답이 하나라도 빠지거나 모르는 값이면 예외 (호출부가 "확인 못 함"으로)."""
    prompt = P.same_product_prompt()
    parts = []
    for i, b in enumerate(photos, 1):
        parts += [f"Seller photo {i}:", image_part(b, "image/jpeg", "same_product")]
    with observe("same_product", as_type="generation", model=vlm_model("same_product"), input=prompt) as obs:
        resp = get_client().models.generate_content(
            model=vlm_model("same_product"),
            contents=[*parts, "Redrawn photo:", image_part(result, "image/jpeg", "same_product"), prompt],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               thinking_config=thinking("same_product")),
        )
        data = parse_json(resp.text)
        if obs is not None:
            obs.update(output=data, usage_details=_usage(resp))
    raw = data.get("checks") if isinstance(data, dict) else None
    by = {c.get("ask"): c for c in raw if isinstance(c, dict)} if isinstance(raw, list) else {}
    if any(by.get(a, {}).get("answer") not in SAME_ANSWERS for a in SAME_ASKS):
        raise ValueError(f"same_product: 빠지거나 모르는 답: {str(data)[:200]}")
    checks = [{"ask": a, "answer": by[a]["answer"], "what": _text(by[a].get("what")), "where": _text(by[a].get("where"))}
              for a in SAME_ASKS]
    answers = {c["answer"] for c in checks}
    return {"verdict": next(v for v in SAME_ANSWERS if v in answers), "checks": checks}


def count_pieces(original: bytes, result: bytes, kinds: list[str]) -> list[int]:
    """생성본에 보이는 구성품 종류별 개수 (10-09, VLM 1회 · 두 장). kinds 순서대로 정수 목록.
    응답이 깨지면 예외 — 호출부가 "확인 못 함"(verify_failed)으로."""
    data = _call_pair(original, result, P.count_pieces_prompt(kinds), "count_pieces")
    counts = data.get("counts") if isinstance(data, dict) else None
    if not isinstance(counts, list) or len(counts) != len(kinds):
        raise ValueError(f"count_pieces: 응답 형식이 다름: {str(data)[:200]}")
    out = []
    for c in counts:
        n = c.get("count") if isinstance(c, dict) else None
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise ValueError(f"count_pieces: 개수가 정수가 아님: {c}")
        out.append(n)
    return out


def prep_check(image_bytes: bytes, things: list[str]) -> list[str]:
    """정답 사진의 준비물(자유 문장) 중 이 사진에 안 보이는 것 (10-05, VLM 1회). 빈 목록이면 다 있다.
    응답이 깨지면 예외 — 호출부가 "확인 못 함 = 이 정답은 안 씀"으로 (틀린 선 그림보다 없는 게 낫다)."""
    data = _call(image_bytes, P.prep_check_prompt(things), "prep_check")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    checks = data.get("checks") if isinstance(data, dict) else None
    if not isinstance(checks, list) or len(checks) != len(things):
        raise ValueError(f"prep_check: 응답 형식이 다름: {str(data)[:200]}")
    return [t for t, c in zip(things, checks) if not (isinstance(c, dict) and c.get("visible") is True)]

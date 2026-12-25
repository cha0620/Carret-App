"""원본 읽기 · 분석(analyze) · 게시글 구성품 목록 캐시."""
import logging
import json
from app.prompts.presets import get_preset
from app.services.ai import detector
from app.services.persistence import storage

from app.services.pipeline import progress
from app.services.pipeline.state import State
from app.services.pipeline.selection import apply_selection

logger = logging.getLogger("carret.pipeline")


# ── 노드 ─────────────────────────────────────────
def load(s: State) -> dict:
    original = storage.load_original(s["file_id"])
    if original is None:
        raise FileNotFoundError(s["file_id"])
    return {
        "original": original,
        "preset": get_preset(s["preset_key"], note=s.get("style_note") or ""),
    }


def _analysis_name(file_id: str) -> str:
    return f"{file_id}_analysis.json"


def _overlay_components(file_id: str, a: dict | None) -> dict | None:
    """분석의 objects 는 저장된 게시글 구성품 목록이 있으면 늘 그걸로 (10-09 리뷰: 한 곳만 진실).
    두 호출이 동시에 저장해도 읽을 때 맞추니 순서 경합이 없다.
    base_objects: 기준 사진 한 장만 본 원래 목록 — 사진 끝에 닿았는지는 이걸로 본다 (12-25 리뷰)."""
    if not a or a.get("detect_failed"):
        return a
    comps = load_components(file_id)
    if isinstance(comps, dict) and isinstance(comps.get("objects"), list):
        return {**a, "objects": comps["objects"], "base_objects": a.get("objects"), "contents_hidden": comps.get("contents_hidden", False)}
    return a


def load_analysis(file_id: str) -> dict | None:
    """저장해 둔 analyze 결과 — 업로드 직후 미리 분석(/api/analyze)했거나 같은 사진을 다른 무드로
    다시 변환할 때 VLM 을 또 부르지 않게. 원본은 file_id 마다 바뀌지 않는다. 깨졌으면 None."""
    try:
        data = storage.load("quality", _analysis_name(file_id))
        a = json.loads(data) if data else None
    except Exception:
        return None
    return _overlay_components(file_id, a)


def _components_name(file_id: str) -> str:
    return f"{file_id}_components.json"


def load_components(file_id: str) -> dict | None:
    try:
        data = storage.load("quality", _components_name(file_id))
        return json.loads(data) if data else None
    except Exception:
        return None


def components_for(file_id: str, original: bytes, extras: list[tuple[str, bytes]] | None = None) -> dict:
    """게시글 구성품 목록 (10-09) — 기준 사진 + 같이 넣는 참고 사진을 같이 본 하나의 목록.
    판매자가 고르는 번호(sell)와 세트 프롬프트 · 개수 게이트가 모두 이 목록을 쓴다. 같은 참고 사진 조합이면
    저장해 둔 걸 쓰고, 조합이 바뀌면 다시 본다. 전체 분석이 이미 저장돼 있으면 그 objects 도 이 목록으로 맞춘다.
    반환: {"objects", "contents_hidden", "extras"}."""
    ids = [fid for fid, _ in extras or []]
    cached = load_components(file_id)
    if isinstance(cached, dict) and cached.get("extras") == ids:
        return cached
    got = detector.components([original, *(b for _, b in extras or [])])
    out = {**got, "extras": ids}
    # 분석 파일은 건드리지 않는다 — load_analysis 가 읽을 때 이 목록을 덮는다 (경합 없음)
    try:   # 저장 실패로 변환이 깨지지 않게 (10-09 리뷰)
        storage.save("quality", _components_name(file_id), json.dumps(out, ensure_ascii=False).encode("utf-8"))
    except Exception as e:
        logger.warning(f"[components] 저장 실패(무시): {e}")
    return out


def analyze_original(file_id: str, original: bytes) -> dict:
    """analyze VLM 1회 → 결과. 성공하면 저장해 둔다. 실패는 detect_failed=True (저장 안 함)."""
    try:
        out = {**detector.analyze(original), "detect_failed": False}
    except Exception as e:
        logger.warning(f"[analyze] 실패: {e}")
        return {"item": "object", "considered": [], "anchors": [], "detect_failed": True,
                "text_level": None, "photo_type": None, "wear_level": None, "watermark": None}
    try:
        storage.save("quality", _analysis_name(file_id),
                     json.dumps(out, ensure_ascii=False).encode("utf-8"))
    except Exception as e:
        logger.warning(f"[analyze] 결과 저장 실패(무시): {e}")
    # 화면이 본 게시글 구성품 목록이 있으면 그걸로 — 판매자가 고른 번호가 같은 물건을 가리키게 (10-09)
    return _overlay_components(file_id, out)


def analyze(s: State) -> dict:
    """원본 분석 (VLM 1회) — 물건·아이덴티티 마크·사진 유형·하자 수준·워터마크·글자 수준·위치.
    저장해 둔 결과가 있으면 그걸 쓴다 (load_analysis).

    실패는 "지킬 것 없음"과 다르다 — 빈 앵커로 넘기면 verify 가 검사할 게 없다며
    게이트를 통과시킨다. 실패하면 다시 부르지 않고(12-23) detect_failed 로 남긴다 —
    생성은 하되 통과로 치지 않는다."""
    progress.publish(s.get("job_id"), "analyzing")
    cached = load_analysis(s["file_id"])
    fresh = cached is None or cached.get("detect_failed")
    out = analyze_original(s["file_id"], s["original"]) if fresh else cached
    # 고른 번호는 사용자가 본 분석(저장된 것)의 번호다 — 지금 새로 분석했다면 목록 순서가 다를 수 있어 쓰지 않는다
    sell = None if fresh else s.get("sell")
    if fresh and s.get("sell") is not None:
        logger.info("[analyze] 저장된 분석이 없어 고른 물건 번호를 쓰지 않음 (분석 판단대로)")
    return apply_selection(out, sell, s.get("answer_count"), s.get("mains") if sell is not None else None)

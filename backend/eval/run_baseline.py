"""단순한 방식 (비교 대상, 12-22) — 게시글의 첫 사진 한 장 + 한 줄 프롬프트로 한 번만 생성한다.
묶기 · 정답 구도 · 다른 각도 · 검사 · 재생성이 없다. 생성 모델은 앱과 같다 (settings.fal_model) — 차이가 파이프라인에서만 나오게.

    cd backend
    python eval/run_baseline.py --post shoes_nike --run-id cmp-base-shoes_nike

보통은 직접 부르지 않고 run_compare.py 가 부른다. 게시글당 fal 생성 1회 (유료), VLM 없음.
label_honesty.py 가 읽는 자리(storage/original · result · quality)에 앱 실행과 같은 모양으로 남긴다.
"""
import argparse
import json
import os
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPT = "Turn this into a clean professional product photo on a pure white background."


def first_product(dataset: list[dict], post: str) -> dict | None:
    rows = [e for e in dataset if e.get("post") == post and e.get("slot") == "product"]
    return min(rows, key=lambda e: e.get("post_index") or 0, default=None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--post", required=True)
    ap.add_argument("--run-id", required=True)
    a = ap.parse_args()
    run_dir = HERE / "results" / "runs" / a.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    os.environ.update(STORAGE_BACKEND="local", STORAGE_DIR=str(run_dir / "storage"), DB_PATH=str(run_dir / "carret.db"))
    sys.path.insert(0, str(HERE.parent))
    from app.core.config import settings
    from app.services.ai.generator import _generate_ai
    from app.services.persistence import storage

    dataset = json.loads((HERE / "data" / "dataset.json").read_text(encoding="utf-8"))
    e = first_product(dataset, a.post)
    if e is None:
        raise SystemExit(f"{a.post}: 상품 사진 없음")
    fid = uuid.uuid4().hex
    storage.save("original", f"{fid}.jpg", (HERE / "data" / "images" / e["file"]).read_bytes())
    out = _generate_ai(storage.load("original", f"{fid}.jpg"), {"prompt": PROMPT})
    storage.save("result", f"{fid}_baseline.jpg", out)
    storage.save("quality", f"{fid}_baseline_inspect.json",
                 json.dumps({"item": e.get("item"), "mode": "generate", "gate_passed": None}, ensure_ascii=False).encode("utf-8"))
    # posts.json 은 끝까지 갔다는 표시이기도 하다 (run_compare 가 이어서 돌릴 때 본다)
    (run_dir / "posts.json").write_text(json.dumps([{
        "post": a.post, "main": e["file"], "extras": [], "model": settings.fal_model, "prompt_used": PROMPT,
        "mode": "generate", "gate_passed": None, "gen_attempts": 1}], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{a.post}: {e['file']} → {fid}_baseline.jpg")


if __name__ == "__main__":
    main()

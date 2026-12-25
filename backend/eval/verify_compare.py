"""실험 2 (12-25) — 저장된 같은 결과 사진에 지금 검사와 새 검사(same_product)를 한 번씩. 유료 (Gemini).

    A="--cases <목록.json> --labels <채점.json> --split eval/data/verify_split_1225.json --run-id verify-1225"
    python eval/verify_compare.py $A --make-split              # 연습 · 확인으로 한 번 나눈다 (무료, 다시 못 바꾼다)
    python eval/verify_compare.py $A                           # 무엇을 몇 번 부를지만 (무료)
    python eval/verify_compare.py $A --limit 5 --yes           # 연습 5장 — 실제 비용을 잰다 (유료)
    python eval/verify_compare.py $A --part check --yes        # 확인 20장, 마지막에 한 번 (유료)
    python eval/verify_compare.py $A --report                  # 저장된 답으로 표만 (무료)

목록: [{id, main, photos(생성에 쓴 상품 사진 — 첫 장이 주 사진), result(runs/ 안 경로), inspect(runs/ 안 경로 | null)}].
지금 검사는 저장된 분석(inspect 의 마크)을 쓴다. 분석 기록이 없는 옛 사진은 analyze 를 한 번 더 부른다.
입력 부족 · 모르겠음(unsure)은 뺀다. 이미 받은 답은 다시 부르지 않는다.
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
RUNS = HERE / "results" / "runs"
IMAGES = HERE / "data" / "images"


def truth(label: dict | None) -> str | None:
    """사용자 채점 → same | different. 채점이 없거나 5번(입력 부족 · 모르겠음)이거나 6번만 눌렀으면 None (비교에서 뺀다)."""
    if not label or label.get("unsure") or not any(label.get(k) for k in ("same", "added", "missing", "changed")):
        return None
    return "same" if label.get("same") else "different"


def old_catches(r: dict) -> bool:
    """지금 검사가 막았나 — 탈락(호출 실패 포함). 검사 없이 지나간 것(None)은 놓친 것."""
    return r["gate_passed"] is False


def new_catches(r: dict) -> bool:
    """새 검사가 막았나 — 다름 · 확인 못 함 (통과가 아닌 것 전부, docs/evaluation-plan.ko.md B)."""
    return r["verdict"] in ("different", "unknown")


def table(rows: list[dict]) -> dict:
    """rows: [{truth, old, new}] → 검사마다 다름을 잡은 수 · 같음을 잘못 막은 수. "전부 다름" 도 같이.
    확인 못 함(호출 실패 포함)은 막은 것으로 세되 몇 장인지 따로 적는다."""
    diff, same = ([r for r in rows if r["truth"] == t] for t in ("different", "same"))
    checks = {"지금 검사": lambda r: old_catches(r["old"]), "새 검사": lambda r: new_catches(r["new"]), "전부 다름": lambda r: True}
    unknown = {"지금 검사": lambda r: bool(r["old"].get("verify_failed")), "새 검사": lambda r: r["new"]["verdict"] == "unknown"}
    out = {k: {"caught": sum(map(f, diff)), "false_alarm": sum(map(f, same))} for k, f in checks.items()}
    for k, f in unknown.items():
        out[k] |= {"unknown_different": sum(map(f, diff)), "unknown_same": sum(map(f, same))}
    out["지금 검사"]["unchecked"] = sum(r["old"]["gate_passed"] is None for r in rows)
    out["새 검사"]["disclose"] = sum(r["new"]["verdict"] == "disclose" for r in rows)
    return {"different": len(diff), "same": len(same), "checks": out}


def split(cases: list[dict], labels: dict, half: int = 10, tries: int = 3000) -> dict:
    """연습 · 확인으로 나눈다 — 게시글 단위(같은 상품이 양쪽에 없게), 각각 다름 half장 · 같음 half장까지.
    자동 검사 답은 보지 않는다. 모자라면 있는 만큼. 반환 {"practice": [id], "check": [id]}."""
    groups: dict = {}
    for c in cases:
        if t := truth(labels.get(c["id"])):
            groups.setdefault(c.get("post") or c["main"], {"different": [], "same": []})[t].append(c["id"])
    rnd, best = random.Random("verify-1225"), None
    for _ in range(tries):
        sides = ({"different": [], "same": []}, {"different": [], "same": []})
        for g in sorted(groups):
            side = rnd.choice(sides)
            for t, ids in groups[g].items():
                side[t] += ids
        # 확인 쪽이 먼저 차야 한다 — 결과는 확인에서만 나온다
        n = [min(half, len(s[t])) for s in (sides[1], sides[0]) for t in ("different", "same")]
        score = (min(n), sum(n), sum(n[:2]))
        if best is None or score > best[0]:
            best = (score, sides)
    pick = [sorted(sum((rnd.sample(ids, min(half, len(ids))) for ids in s.values()), [])) for s in best[1]]
    return {"practice": pick[0], "check": pick[1]}


class _Metered:
    """get_client 를 감싸 호출마다 토큰 · 시간을 적는다 — 첫 5장에서 실제 비용을 재려고 (계획 B)."""

    def __init__(self, client, log):
        self._client, self._log, self.models = client, log, self

    def generate_content(self, **kw):
        t = time.monotonic()
        resp = self._client.models.generate_content(**kw)
        u = resp.usage_metadata
        self._log.append({"in": u.prompt_token_count or 0, "sec": round(time.monotonic() - t, 1),
                          "out": (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)})
        return resp


def _state(c: dict, original: bytes) -> dict:
    """지금 검사가 읽는 분석 결과 — 저장된 것이 있으면 그대로."""
    from app.services.ai import detector
    if c.get("inspect"):
        s = json.loads((RUNS / c["inspect"]).read_text(encoding="utf-8"))
        keep = ("item", "anchors", "item_texts", "text_level", "watermark", "item_count", "detect_failed")
        return {k: s[k] for k in keep if k in s} | {"original": original, "mode": "generate"}
    return {**detector.analyze(original), "original": original, "mode": "generate"}


def run_case(c: dict) -> dict:
    from app.services.ai import detector
    from app.services.pipeline import checks
    from app.util import img_util
    photos = [img_util.normalize((IMAGES / p).read_bytes()) for p in c["photos"]]
    result = (RUNS / c["result"]).read_bytes()
    state = _state(c, photos[0])
    log = detector.get_client()._log   # 이 사진의 호출 기록만 나눠 담는다 (한 장씩 차례로)
    n0, t = len(log), time.monotonic()
    old = checks._verify_marks(state, result)
    old_s, n1, t = time.monotonic() - t, len(log), time.monotonic()
    try:
        new = detector.same_product(photos, result)
    except Exception as e:
        new = {"verdict": "unknown", "checks": [], "error": str(e)[:300]}
    return {"id": c["id"], "old": {**old, "sec": round(old_s, 1), "calls": log[n0:n1]},
            "new": {**new, "sec": round(time.monotonic() - t, 1), "calls": log[n1:]}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--labels", type=Path, required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--split", type=Path, default=None, help="나눈 목록 파일 (없으면 --make-split 으로 한 번 만든다)")
    ap.add_argument("--make-split", action="store_true", help="나눠서 저장만 — 이미 있으면 멈춘다")
    ap.add_argument("--part", choices=("practice", "check", "all"), default="practice",
                    help="all: 다름이 모자라 나누지 않을 때 — 방향만 본다, 합격 판정은 하지 않는다")
    ap.add_argument("--limit", type=int, default=0, help="이번에 부를 사진 수 (첫 5장에서 비용 재기)")
    ap.add_argument("--yes", action="store_true", help="실제로 부른다 (유료)")
    ap.add_argument("--report", action="store_true", help="저장된 답으로 표만")
    a = ap.parse_args()
    labels = json.loads(a.labels.read_text(encoding="utf-8"))
    cl = json.loads(a.cases.read_text(encoding="utf-8"))
    if a.part != "all" and not a.split:
        sys.exit("--split 이 필요하다")
    if a.make_split:
        if a.split.exists():
            sys.exit(f"{a.split} 이 이미 있다 — 나눈 뒤에는 바꾸지 않는다")
        a.split.write_text(json.dumps(split(cl, labels), ensure_ascii=False, indent=1), encoding="utf-8")
    if a.part != "all" and not a.split.exists():
        sys.exit("나눈 목록이 없다 — 채점이 끝나면 --make-split 부터")
    part = {c["id"] for c in cl} if a.part == "all" else set(json.loads(a.split.read_text(encoding="utf-8"))[a.part])
    use = [c for c in cl if c["id"] in part and truth(labels.get(c["id"]))]
    out = RUNS / a.run_id / f"answers_{a.part}.json"
    got = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    todo = [c for c in use if c["id"] not in got]
    n = {t: sum(truth(labels[c["id"]]) == t for c in use) for t in ("different", "same")}
    dropped = sum(bool(labels.get(c["id"])) and truth(labels[c["id"]]) is None for c in cl)
    print(f"[{a.part}] 다름 {n['different']}장 · 같음 {n['same']}장 (채점했지만 뺀 것: 입력 부족 · 모르겠음 {dropped}장)")
    todo = todo[:a.limit] if a.limit else todo
    print(f"부를 사진 {len(todo)}장 — 새 검사 {len(todo)}번, 지금 검사 최대 {len(todo)}번, 분석 {sum(not c.get('inspect') for c in todo)}번")
    if a.yes and todo:
        from app.core.vlm import get_client
        from app.services.ai import detector
        metered = _Metered(get_client(), [])
        detector.get_client = lambda: metered
        out.parent.mkdir(parents=True, exist_ok=True)
        for c in todo:   # 차례로 — 시간도 재니 서로 느려지지 않게
            got[c["id"]] = run_case(c)
            out.write_text(json.dumps(got, ensure_ascii=False, indent=1), encoding="utf-8")
    elif not a.report:
        return
    rows = [{"truth": truth(labels[c["id"]]), **got[c["id"]]} for c in use if c["id"] in got]
    print(json.dumps(table(rows), ensure_ascii=False, indent=1))
    for k in ("old", "new"):
        calls = [x for r in rows for x in r[k].get("calls", [])]
        secs = sorted(r[k]["sec"] for r in rows)
        print(f"{k}: 호출 {len(calls)}번 · 입력 {sum(x['in'] for x in calls)} · 출력 {sum(x['out'] for x in calls)} 토큰"
              f" · 시간 가운데 {secs[len(secs) // 2] if secs else 0}초, 제일 느린 것 {secs[-1] if secs else 0}초")
    for r in rows:
        bad = [f"{x['ask']}={x['answer']}: {x['what']} ({x['where']})" for x in r["new"]["checks"] if x["answer"] != "same"]
        print(f"{r['truth']:9} 지금 {r['old']['gate_passed']} · 새 {r['new']['verdict']} | {r['id'][:40]} | {' / '.join(bad)}")


if __name__ == "__main__":
    main()

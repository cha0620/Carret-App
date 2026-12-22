"""빠진 사진을 맞게 요청하나 (12-22) — 있는 게시글에서 사진을 일부러 빼고, 장부가 그것을 요청하는지 본다.

    cd backend
    python eval/sell_ask.py --check            # 정답표 · 사진 확인, 몇 문제인지 (무료)
    python eval/sell_ask.py --run              # 게시글마다 사진 읽기 1회 (유료, yes 를 받아야 시작. 끝난 게시글은 건너뜀)
    python eval/sell_ask.py --score            # 저장된 읽기로 채점 (무료)
    … --split test                             # 마지막에 한 번만. 기본은 dev

정답표 data/sell_slots.json — 사진마다 어느 칸을 채우나 (slots), 사람마다 다르게 볼 수 있는 칸 (unsure, 채점에서 뺀다).
by 가 claude-draft 면 사람이 확인하기 전이다. 사진을 빼는 문제는 여기서 자동으로 만든다: 채워진 필수 칸 하나마다
그 칸이 보이는 사진(unsure 포함)을 모두 빼고, 장부가 그 칸을 요청하면 맞음. 사진 읽기는 사진마다 따로 판단하므로 게시글당
한 번만 읽고, 빼는 것은 결과에서 뺀다 — 앱처럼 한 장씩 올릴 때와 조금 다를 수 있다.
"""
import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

from app.services import sell_ledger as L  # noqa: E402
from app.services import style_refs  # noqa: E402
from app.services.sell_specs import KINDS  # noqa: E402

TRUTH = HERE / "data" / "sell_slots.json"
OUT = HERE / "results" / "runs" / "sell_ask"
COST = 0.02      # 게시글당 대략(달러) — analyze 1장 실측 $0.005(10-09)에서 넉넉히 잡은 추정


def ledger(kind: str) -> dict:
    ref = next((e for e in style_refs.load() if KINDS[kind]["ref"] in e.get("items", [])), None)
    return L.new(kind, ref)


def required(led: dict) -> list[str]:
    return [f["key"] for f in led["slots"] if f["type"] == "photo" and f["need"]]


def cases(post: dict, led: dict) -> list[tuple[str | None, list[str]]]:
    """[(뺀 칸 | None, 남은 사진)] — 첫 문제는 아무것도 빼지 않은 것."""
    photos = post["photos"]
    out = [(None, list(photos))]
    for k in required(led):
        if any(k in p["slots"] for p in photos.values()):
            left = [f for f, p in photos.items() if k not in p["slots"] + p.get("unsure", [])]
            if left:                     # 남은 사진이 없으면 읽기와 상관없이 맞으므로 문제가 아니다
                out.append((k, left))
    return out


def asked(led: dict, reading: dict, photos: list[str]) -> set[str]:
    """이 사진들만 있을 때 장부가 요청하는 필수 사진 칸."""
    led = json.loads(json.dumps(led))
    for f in photos:
        L.apply_reading(led, f, reading[f])
    return {k for k in required(led) if not L._settled(k, led["entries"][k])}


def score(post: dict, led: dict, reading: dict) -> dict:
    """hit/holes 뺀 칸을 요청했나 · again/have 있는데 또 요청했나 · 틀린 것 목록. unsure 인 칸은 세지 않는다."""
    r = {"hit": 0, "holes": 0, "again": 0, "have": 0, "wrong": []}
    for hole, left in cases(post, led):
        got = asked(led, reading, left)
        if hole:
            r["holes"] += 1
            r["hit"] += hole in got
            if hole not in got:
                r["wrong"].append(f"요청 안 함: {hole} (사진을 뺐는데 있다고 봄)")
            continue
        for k in required(led):           # 또 요청 · 원래 없던 것은 빼지 않은 문제에서만 (같은 사진을 여러 번 세지 않게)
            ps = post["photos"].values()
            if any(k in p["slots"] for p in ps):
                r["have"] += 1
                r["again"] += k in got
                if k in got:
                    r["wrong"].append(f"또 요청함: {k}")
            elif not any(k in p.get("unsure", []) for p in ps):
                r["holes"] += 1
                r["hit"] += k in got
                if k not in got:
                    r["wrong"].append(f"요청 안 함: {k} (원래 없는데 있다고 봄)")
    return r


def problems(posts: dict) -> list[str]:
    out = []
    for name, p in posts.items():
        led = ledger(p["kind"])
        known = {f["key"] for f in led["slots"] if f["type"] == "photo"}
        if not led["ref"]:
            out.append(f"{name}: 정답 구도가 없다")
        for f, x in p["photos"].items():
            if not (HERE / "data" / "images" / f).is_file():
                out.append(f"{f}: 사진이 없다")
            out += [f"{f}: 모르는 칸 {k}" for k in x["slots"] + x.get("unsure", []) if k not in known]
    return out


def signature(p: dict) -> str:
    """읽을 때의 사진 · 칸 · 프롬프트 — 하나라도 바뀌면 옛 읽기로 채점하지 않는다."""
    from app.prompts import frag
    led = ledger(p["kind"])
    return hashlib.sha1(json.dumps([list(p["photos"]), led["slots"], led["ref"], frag("sell_read")],
                                   ensure_ascii=False).encode()).hexdigest()


def saved(name: str, p: dict) -> dict | None:
    try:
        d = json.loads((OUT / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d["photos"] if d.get("sig") == signature(p) else None


def read_post(name: str, p: dict) -> None:
    from app.services.ai import detector
    led = ledger(p["kind"])
    sk = style_refs.sketch(led["ref"]["file"])
    files = list(p["photos"])
    got = detector.sell_read([(HERE / "data" / "images" / f).read_bytes() for f in files], KINDS[p["kind"]]["label"],
                             [f for f in led["slots"] if f["type"] == "photo"], [], [f for f in led["slots"] if f.get("read")],
                             sk[1] if sk else None)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps({"sig": signature(p), "photos": dict(zip(files, got))}, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    for a in ("check", "run", "score"):
        ap.add_argument(f"--{a}", action="store_true")
    ap.add_argument("--split", choices=("dev", "test"), default="dev")
    a = ap.parse_args()
    posts = {k: v for k, v in json.loads(TRUTH.read_text(encoding="utf-8")).items() if v["split"] == a.split}
    bad = problems(posts)
    draft = sum(p["by"] == "claude-draft" for p in posts.values())
    print(f"{a.split} 게시글 {len(posts)}개 · 사진 {sum(len(p['photos']) for p in posts.values())}장 · "
          f"사진을 뺀 문제 {sum(len(cases(p, ledger(p['kind']))) - 1 for p in posts.values())}개 · 사람 확인 전 정답 {draft}개")
    if bad or not posts:
        print("\n".join(bad) or "정답표에 이 split 이 없다")
        return 1
    if a.run:
        todo = [n for n in posts if saved(n, posts[n]) is None]
        print(f"유료: 사진 읽기 {len(todo)}회, 약 ${COST * len(todo):.2f} (추정)")
        if todo and input("돌릴까요? yes: ").strip() != "yes":
            return 1

        def one(n):
            try:
                read_post(n, posts[n])
                return f"{n}: 끝"
            except Exception as e:
                return f"{n}: 실패 — {e}"
        with ThreadPoolExecutor(4) as ex:
            for line in ex.map(one, todo):
                print(line, flush=True)
    if a.run or a.score:
        total = {"hit": 0, "holes": 0, "again": 0, "have": 0}
        for n, p in posts.items():
            reading = saved(n, p)
            if reading is None:
                print(f"{n}: 아직 안 읽음 (또는 사진 · 칸 · 프롬프트가 바뀜)")
                continue
            r = score(p, ledger(p["kind"]), reading)
            for k in total:
                total[k] += r[k]
            print(f"{n}: 빠진 것 요청 {r['hit']}/{r['holes']} · 있는데 또 요청 {r['again']}/{r['have']}", *r["wrong"], sep="\n    ")
            # 하자는 수가 적어 사례로 본다
            print("    하자 정답:", ", ".join(p.get("defects", [])) or "없음", "| AI:",
                  ", ".join(f"{d['where']} {d['what']}({f.rsplit('_', 1)[-1].split('.')[0]}{' 근접' if d['close'] else ''})"
                            for f, x in reading.items() for d in x["defects"]) or "없음")
            print("    읽은 값:", ", ".join(f"{y['key']}={y['value']}" + (f" ⚠{y['warning']}" if y.get("warning") else "") + f"({f.rsplit('_', 1)[-1].split('.')[0]})"
                                            for f, x in reading.items() for y in x["facts"]) or "없음")
        print(f"합계: 빠진 것 요청 {total['hit']}/{total['holes']} · 있는데 또 요청 {total['again']}/{total['have']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

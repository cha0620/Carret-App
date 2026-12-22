"""단순한 방식 대 Carret 비교 실행 (12-22) — test 게시글을 두 방식으로 돌린다.

    cd backend
    python eval/run_compare.py --check       # 준비물만 확인 (무료)
    python eval/run_compare.py --smoke       # 게시글 3개만 두 방식으로 (유료)
    python eval/run_compare.py               # 24개 전부 — 이미 끝난 것은 건너뛴다 (유료)
    python eval/run_compare.py --status      # 어디까지 됐나 · Carret 자동 검사 결과 (무료)

유료 실행은 횟수와 예상 비용을 보여 주고 yes 를 받아야 시작한다. 게시글마다 따로 실행해서(run id = cmp-base-<post> ·
cmp-app-<post>) 하나가 죽어도 나머지는 돌고, 다시 부르면 안 끝난 것만 이어서 한다.
Carret 쪽 옵션은 앱 기본과 같다 (docs/how-it-works.ko.md: --set-prompt --ref-text --ref-sketch).

채점: python eval/label_honesty.py --all --blind --runs "cmp-*"
집계: python eval/label_honesty.py --all --runs "cmp-base-*" --summary   (그리고 "cmp-app-*")
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = HERE / "results" / "runs"
SMOKE = ("shoes_nike", "coat_time", "book_hackers")   # 상자 · 하자 / 옷 · 단추 / 글자
APP_FLAGS = ["--set-prompt", "--ref-text", "--ref-sketch"]
# 게시글당 대략(달러) — 생성 $0.010 은 09-29 실측, 앱은 생성 최대 2회 + 묶기 · 분석 · 검사 VLM 을 넉넉히 잡은 추정
COST = {"base": 0.01, "app": 0.05}


def test_posts(dataset: list[dict]) -> list[str]:
    return sorted({e["post"] for e in dataset if e.get("split") == "test" and e.get("post")})


def run_id(kind: str, post: str) -> str:
    return f"cmp-{kind}-{post}"


def rows(kind: str, post: str) -> list[dict]:
    try:
        return json.loads((RUNS / run_id(kind, post) / "posts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def todo(posts: list[str]) -> list[tuple[str, str]]:
    return [(k, p) for p in posts for k in ("base", "app") if not rows(k, p)]


def problems(dataset: list[dict], posts: list[str]) -> list[str]:
    """돈 쓰기 전에 — 빠진 사진 · 칸 · 키 · 선 그림."""
    out = []
    for p in posts:
        mine = [e for e in dataset if e.get("post") == p]
        if not any(e.get("slot") == "product" for e in mine):
            out.append(f"{p}: slot=product 사진이 없다 (dataset.json)")
        lost = [e["file"] for e in mine if not (HERE / "data" / "images" / e["file"]).is_file()]
        if lost:
            out.append(f"{p}: eval/data/images/ 에 사진 {len(lost)}장 없음 ({lost[0]} …)")
    sys.path.insert(0, str(HERE.parent))
    from app.core.config import reveal, settings
    from app.services import style_refs
    if not reveal(settings.fal_key):
        out.append("FAL_KEY 가 없다 (backend/.env)")
    if not reveal(settings.VLM_KEY):
        out.append("VLM_KEY 가 없다 (backend/.env)")
    refs = style_refs.load()
    if not refs:
        out.append(f"정답 목록이 없다 ({settings.style_ref_file}) — python eval/archive.py pull")
    lost = [e["file"] for e in refs if style_refs.sketch_path(e["file"]) is None]
    if lost:
        out.append(f"선 그림이 없는 정답 {len(lost)}개: {', '.join(lost[:5])}")
    return out


def status(posts: list[str]) -> None:
    for k, name in (("base", "단순한 방식"), ("app", "Carret")):
        done = [p for p in posts if rows(k, p)]
        print(f"{name}: {len(done)}/{len(posts)} 게시글")
    app = [r for p in posts for r in rows("app", p)]
    passed = sum(r.get("gate_passed") is True for r in app)
    failed = sum(r.get("gate_passed") is False for r in app)
    print(f"Carret 결과 {len(app)}장 — 자동 검사 통과 {passed} · 탈락 {failed} · 정답 구도 없음 {sum(not r.get('style_ref') for r in app)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--posts", default="", help="이 게시글만 (쉼표)")
    a = ap.parse_args()
    dataset = json.loads((HERE / "data" / "dataset.json").read_text(encoding="utf-8"))
    posts = [p for p in a.posts.split(",") if p] or (list(SMOKE) if a.smoke else test_posts(dataset))
    if a.status:
        status(posts)
        return 0
    bad = problems(dataset, posts)
    if bad:
        print("아직 돌릴 수 없다:\n  " + "\n  ".join(bad))
        return 1
    print(f"준비 완료 — 게시글 {len(posts)}개")
    if a.check:
        return 0
    jobs = todo(posts)
    if not jobs:
        print("모두 끝났다")
        status(posts)
        return 0
    n = {k: sum(x == k for x, _ in jobs) for k in COST}
    print(f"단순한 방식 {n['base']}개 + Carret {n['app']}개, 예상 약 ${sum(COST[k] * n[k] for k in COST):.2f} (추정)")
    if input("유료 호출입니다. 시작하려면 yes: ").strip().lower() != "yes":
        print("시작하지 않았다")
        return 1
    failed = []
    for i, (k, p) in enumerate(jobs, 1):
        print(f"[{i}/{len(jobs)}] {'단순한 방식' if k == 'base' else 'Carret'} · {p}", flush=True)
        cmd = ([str(HERE / "run_baseline.py"), "--post", p] if k == "base"
               else [str(HERE / "run_posts.py"), "--posts", p, *APP_FLAGS]) + ["--run-id", run_id(k, p)]
        r = subprocess.run([sys.executable, *cmd], cwd=HERE.parent)
        if r.returncode or not rows(k, p):
            failed.append(f"{k}:{p}")
            if len(failed) >= 3 and len(failed) == i:
                print("처음부터 3번 연속 실패 — 설정 문제로 보고 멈춘다")
                break
    status(posts)
    if failed:
        print(f"실패 {len(failed)}개: {', '.join(failed)} — 같은 명령을 다시 부르면 이것만 돈다")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

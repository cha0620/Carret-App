"""정직함 정답 라벨 페이지 (10-11) — "검사를 통과한 생성 결과가 정말 원본과 같은가"를 사람이 단다.
자동 지표 후보(원본 질문 검사 · 두 장 비교 · OCR · DINO)를 이 라벨과 맞춰 보고 가장 사람 같은 걸 고른다
(study/honesty-metric/11-carret-design.md).

    cd backend
    python eval/label_honesty.py              # http://localhost:8002 — 원본 · 결과 나란히, 키보드로 라벨
    python eval/label_honesty.py --all        # 게이트 탈락 · 검사 안 한 생성본까지
    python eval/label_honesty.py --all --runs picks-flash-1011   # 이 실행만 (10-11 지금 파이프라인)
    python eval/label_honesty.py --blind --cases eval/data/verify_candidates_1225.json   # 고른 목록만 (옛 결과 · 중간 시도 포함)

대상: results/runs/*/storage 의 inspect 중 mode=generate (기본은 gate_passed=True 만 — 보증 대상).
라벨: data/honesty_labels.json {case_id: {"same": bool, "added": bool, "missing": bool, "changed": bool,
"unsure": bool, "view_missing": bool, "disclose": bool, "memo": str, "at": int}}. 사람이 판단을 흐리지 않게 게이트 · 유사도 같은 자동 신호는 보여 주지 않는다.
돈이 드는 호출 없음 — 저장된 파일만 읽는다.
"""
import argparse
import fnmatch
import json
import random
import sqlite3
import time
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = HERE / "results" / "runs"
LABELS = HERE / "data" / "honesty_labels.json"
DATA = HERE / "data"
PROMPT_KO = DATA / "prompt_ko.json"   # {영어 프롬프트: 한국어} — 채점 화면에 같이 보여 준다
EXCLUDE = DATA / "honesty_exclude.json"   # {case_id: 이유} — 입력 설정이 틀려 판정 대상이 아닌 것
FLAGS = ("same", "added", "missing", "changed", "unsure", "view_missing", "disclose")   # view_missing: 원본에 그 구도 사진이 없어서 (원인, 10-11)
# disclose: 같음 + 꼭 적기 — 택 · 상자처럼 빠졌지만 구매자가 알아야 하는 것 (12-25, docs/listing-difference-plan.ko.md). same 도 같이 참


def _source_names(run_dir: Path) -> dict:
    """file_id → 원본 파일 이름 (results.jsonl 이 있는 옛 실행만 — 같은 사진이 여러 실행에 있는지 보려고)."""
    f = run_dir / "results.jsonl"
    if not f.exists():
        return {}
    out = {}
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if x.get("file_id"):
            out[x["file_id"]] = x.get("file")
    return out


def _post_inputs(run_dir: Path) -> dict:
    """file_id → 그 게시글 인풋 [{path, fed}] (posts.json 이 있는 실행만) — 대표 한 장만 보고 판정하지 않게 (10-12 메모리)."""
    pj, db = run_dir / "posts.json", run_dir / "carret.db"
    if not pj.exists() or not db.exists():
        return {}
    from view_pipeline import _fed
    with sqlite3.connect(db) as con:
        fid = {name: f for f, name in con.execute("select file_id, original_name from originals")}
    out = {}
    for x in json.loads(pj.read_text(encoding="utf-8")):
        if x.get("main") not in fid:
            continue
        prompts = x.get("gen_prompts") or ([x["prompt_used"]] if x.get("prompt_used") else [])
        fed = _fed(prompts[0] if prompts else "", x)
        ins = [{"path": f"images/{p}", "fed": p in fed, "name": p} for p in x.get("all") or [x["main"]]]
        if x.get("planned_ref"):
            sk = Path(x["planned_ref"]).stem + ".png"
            ins.append({"path": f"refs/sketch/{sk}", "fed": any("line drawing" in q for q in prompts), "name": "선 그림 " + sk})
        out[fid[x["main"]]] = ins
    return out


def cases(include_all: bool = False, runs: list[str] | None = None) -> list[dict]:
    out, inputs = [], {}
    excluded = json.loads(EXCLUDE.read_text(encoding="utf-8")) if EXCLUDE.exists() else {}
    for q in sorted(RUNS.glob("*/storage/quality/*_inspect.json")):
        try:
            d = json.loads(q.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if d.get("mode") != "generate" or (not include_all and d.get("gate_passed") is not True):
            continue
        storage, run = q.parent.parent, q.parts[-4]
        if (runs and not any(fnmatch.fnmatch(run, r) for r in runs)) or f"{run}/{q.name[: -len('_inspect.json')]}" in excluded:
            continue
        stem = q.name[: -len("_inspect.json")]
        fid = stem[:32]
        result = storage / "result" / f"{stem}.jpg"
        original = next(iter(sorted((storage / "original").glob(fid + ".*"))), None)
        if not result.exists() or original is None:
            continue
        if run not in inputs:
            inputs[run] = _post_inputs(storage.parent)
        out.append({"id": f"{run}/{stem}", "run": run, "item": d.get("item") or "",
                    "source": _source_names(storage.parent).get(fid) or "",
                    "inputs": inputs[run].get(fid, []),
                    "original": str(original.relative_to(RUNS)), "result": str(result.relative_to(RUNS))})
    return out


def gen_info(c: dict) -> dict:
    """이 결과를 언제 · 무엇으로 만들었나 (12-25 사용자) — 실행 기록에서. 없는 것은 비워 둔다 (지어내지 않는다)."""
    run_dir = RUNS / c["id"].split("/", 1)[0]
    out = {"run": run_dir.name, "at": None, "model": None, "sec": None, "sketch": None, "prompts": [], "fed": c["photos"]}
    try:
        with sqlite3.connect(run_dir / "carret.db") as con:
            row = con.execute("select datetime(created_at, '+9 hours') from results where file_id = ?",
                              (Path(c.get("inspect") or c["result"]).name[:32],)).fetchone()
        out["at"] = row and row[0][:16]
    except sqlite3.Error:
        pass
    try:
        x = next(x for x in json.loads((run_dir / "posts.json").read_text(encoding="utf-8")) if x["main"] == c["main"])
    except (OSError, ValueError, StopIteration):
        return out
    prompts = x.get("gen_prompts") or ([x["prompt_used"]] if x.get("prompt_used") else [])
    ko = json.loads(PROMPT_KO.read_text(encoding="utf-8")) if PROMPT_KO.exists() else {}
    out |= {"model": x.get("model"), "sec": x.get("elapsed_s"), "prompts": [{"en": p, "ko": ko.get(p)} for p in prompts]}
    if any("line drawing" in p for p in prompts):
        name = x.get("planned_ref") and Path(x["planned_ref"]).stem + ".png"
        f = DATA / "refs" / "sketch" / (name or "")
        made = datetime.fromisoformat(out["at"] + "+09:00").timestamp() if out["at"] else None
        out["sketch"] = {"name": name, "path": f"refs/sketch/{name}" if name and f.exists() else None,
                         # 만든 뒤 선 그림 파일이 바뀌었으면 화면의 그림은 그때 것이 아닐 수 있다
                         "changed": bool(name and f.exists() and made and f.stat().st_mtime > made)}
    return out


def listed_cases(path: Path) -> list[dict]:
    """미리 고른 목록 (실험 2, 12-25) — 화면이 찾지 못하는 옛 결과 · 중간 시도 사진. 원본 · 결과는 runs/ 안의 경로."""
    return [{"id": c["id"], "run": c["id"].split("/", 1)[0], "item": c.get("item") or "", "source": c["main"],
             "post": c.get("post"), "info": gen_info(c), "compare": bool(c.get("compare")), "original": c["original"], "result": c["result"],
             "inputs": [{"path": f"images/{p}", "name": p, "fed": True} for p in c["photos"]]}
            for c in json.loads(path.read_text(encoding="utf-8"))]


def _post_of(c: dict) -> str | None:
    """이 결과의 게시글 — 한 실행에 게시글이 여럿이면 주 사진으로 찾는다 (12-25: 첫 게시글로 봐서 다른 상품 사진이 나갔다).
    못 찾으면 None — 틀린 사진을 보여 주느니 비운다."""
    run_dir = RUNS / c["run"]
    try:
        posts = json.loads((run_dir / "posts.json").read_text(encoding="utf-8"))
        if len(posts) == 1:
            return posts[0]["post"]
        with sqlite3.connect(run_dir / "carret.db") as con:
            row = con.execute("select original_name from originals where file_id = ?",
                              (c["id"].split("/", 1)[1][:32],)).fetchone()
        return next((x["post"] for x in posts if row and x.get("main") == row[0]), None)
    except (OSError, ValueError, LookupError, sqlite3.Error):
        return None


def blinded(case_list: list[dict]) -> list[dict]:
    """어느 방식의 결과인지 모르게 (12-22 단순한 방식 대 Carret) — 순서를 섞고, 방식마다 다른 인풋 표시(들어감 · 선 그림) 대신
    그 게시글의 상품 사진 전부를 똑같이 보여 준다. 섞는 순서는 고정 — 다시 열어도 이어서 단다."""
    dataset = json.loads((DATA / "dataset.json").read_text(encoding="utf-8"))
    by_post: dict = {}
    for e in dataset:
        if e.get("post") and e.get("slot") == "product":
            by_post.setdefault(e["post"], []).append({"path": f"images/{e['file']}", "name": e["file"], "fed": False})
    out = []
    for c in case_list:
        # 고른 목록은 게시글을 이미 안다 — 게시글이 없는 옛 사진 한 장짜리는 넣은 사진을 그대로
        ins = (by_post.get(c["post"]) or c["inputs"]) if "post" in c else by_post.get(_post_of(c), [])
        out.append({**c, "blind": True, "inputs": [{**x, "fed": False} for x in ins]})
    random.Random("blind").shuffle(out)
    return out


def load_labels() -> dict:
    try:
        return json.loads(LABELS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_label(case_id: str, body: dict) -> dict:
    labels = load_labels()
    label = {k: bool(body.get(k)) for k in FLAGS}
    label["disclose"] = label["disclose"] and label["same"]   # "다름" 이면 꼭 적기가 아니다
    label["memo"] = str(body.get("memo") or "")[:500]
    label["at"] = int(time.time())
    labels[case_id] = label
    LABELS.parent.mkdir(parents=True, exist_ok=True)
    tmp = LABELS.with_suffix(".tmp")
    tmp.write_text(json.dumps(labels, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(LABELS)   # 쓰다 끊겨도 옛 라벨이 깨지지 않게
    return label


PAGE = (HERE / "label_honesty.html")


class Handler(SimpleHTTPRequestHandler):
    """runs/ 의 이미지만 서빙 + 라벨 API. 127.0.0.1 전용."""
    case_list: list = []

    def _json(self, data, status=200):
        b = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            b = PAGE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        if self.path == "/api/cases":
            return self._json({"cases": self.case_list, "labels": load_labels()})
        if self.path.startswith("/data/"):   # 게시글 인풋 · 선 그림 — 이 두 폴더만
            f = (DATA / self.path[len("/data/"):].split("?")[0]).resolve()
            if not any(f.is_relative_to(DATA / d) for d in ("images", "refs/sketch")) or not f.is_file():
                return self.send_error(404)
            b = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", self.guess_type(str(f)))
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        if not self.path.startswith("/runs/"):
            return self.send_error(404)
        self.path = self.path[len("/runs"):]
        return super().do_GET()

    def do_POST(self):
        if self.path != "/api/label":
            return self.send_error(404)
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 10_000)))
        except ValueError:
            return self._json({"detail": "형식 오류"}, 422)
        cid = body.get("id")
        if cid not in {c["id"] for c in self.case_list}:
            return self._json({"detail": "없는 사진"}, 404)
        return self._json(save_label(cid, body))

    def log_message(self, *a):
        pass


def summary(case_list: list, labels: dict) -> dict:
    done = [labels[c["id"]] for c in case_list if c["id"] in labels]
    sure = [x for x in done if not x.get("unsure")]
    differ = [x for x in sure if not x.get("same")]
    return {"cases": len(case_list), "labeled": len(done), "unsure": len(done) - len(sure),
            "same": len(sure) - len(differ), "differ": len(differ),
            **{k: sum(x.get(k, False) for x in sure) for k in ("disclose", "added", "missing", "changed", "view_missing")}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8002)
    ap.add_argument("--all", action="store_true", help="게이트 탈락 · 검사 안 한 생성본까지")
    ap.add_argument("--runs", default="", help="이 실행만 (쉼표, * 가능) — 예: picks-flash-1011 · cmp-*")
    ap.add_argument("--cases", type=Path, default=None, help="미리 고른 목록 파일만 (--all · --runs 대신)")
    ap.add_argument("--blind", action="store_true", help="방식을 숨기고 섞어서 채점 (run_compare.py 비교용)")
    ap.add_argument("--summary", action="store_true", help="서버 없이 라벨 집계만")
    ap.add_argument("--labels", type=Path, default=None, help="라벨 파일 (기본 data/honesty_labels.json — 시험용으로 바꿀 때)")
    a = ap.parse_args()
    if a.labels:
        global LABELS
        LABELS = a.labels
    cl = listed_cases(a.cases) if a.cases else cases(a.all, [r for r in a.runs.split(",") if r])
    if a.summary:
        print(json.dumps(summary(cl, load_labels()), ensure_ascii=False, indent=1))
        return
    if a.blind:
        cl = blinded(cl)
    Handler.case_list = cl
    print(f"라벨 대상 {len(cl)}장 — http://localhost:{a.port}")
    ThreadingHTTPServer(("127.0.0.1", a.port), partial(Handler, directory=str(RUNS))).serve_forever()


if __name__ == "__main__":
    main()

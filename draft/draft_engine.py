"""자동집필 영역 — InkOS 2.0 CLI(vendor/inkos2, 커밋 21bc2d2 + 로컬 패치 1줄)를 감싼다.

근거: docs/inkos2_검증.md §4. 작품 하나 = InkOS 프로젝트 하나(works/<작품>/inkos). 그 안의 책(book)이 원고다.
- 진행 로그는 stderr, --json 결과는 stdout. 실패하면 stdout 에 {"error": ...}, 종료 코드 1.
- InkOS 는 자기 LLM 클라이언트를 쓴다. 구독(claude -p) 모드가 없으므로 항상 API 키로 과금된다.
- 비용은 프로젝트의 .inkos/harness.sqlite (model-call-completed 의 response.usage) 로 센다.
"""
import json
import os
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from common import base, llm

CLI = base.ROOT / "vendor" / "inkos2" / "packages" / "cli" / "dist" / "index.js"
# 백만 토큰당 (입력, 출력, 캐시 읽기, 캐시 쓰기). InkOS(pi-ai)는 5분 캐시라 쓰기 = 입력 × 1.25
PRICE = {k: (p[0], p[1], p[2], p[0] * 1.25) for k, p in llm.PRICES.items()}
MODES = ("spot-fix", "polish", "rewrite", "rework", "anti-detect")


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def model():
    return llm.MODEL_IDS.get(base.load_settings()["roles"]["drafting"]["model"], "claude-sonnet-5-5")


def usage(root, since=""):
    """since(ISO 시각) 이후 InkOS 모델 호출의 토큰·비용 합계."""
    db = Path(root) / ".inkos" / "harness.sqlite"
    tot = {"calls": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "usd": 0.0}
    if not db.exists():
        return tot
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        rows = c.execute("select json_extract(payload_json,'$.response.model'), json_extract(payload_json,'$.response.usage') "
                         "from creative_episode_events where type='model-call-completed' and timestamp > ?", (since,)).fetchall()
    finally:
        c.close()
    for m, u in rows:
        u = json.loads(u or "{}")
        n = (u.get("input", 0), u.get("output", 0), u.get("cacheRead", 0), u.get("cacheWrite", 0))
        p = PRICE.get(llm.alias(m or ""), PRICE["sonnet"])
        tot["calls"] += 1
        for k, v in zip(("input", "output", "cache_read", "cache_write"), n):
            tot[k] += v
        tot["usd"] += sum(a * b for a, b in zip(n, p)) / 1e6
    tot["usd"] = round(tot["usd"], 4)
    return tot


def run(root, args, log, llm_call=False, max_usd=None):
    """node CLI 한 번. stderr 는 줄마다 log 로, stdout 은 JSON 으로 돌려준다.
    max_usd 가 있으면 실행 중 비용을 10초마다 보고 넘으면 프로세스를 끊는다."""
    if not CLI.exists():
        raise ValueError(f"InkOS 2.0 빌드가 없다: {CLI} (docs/inkos2_검증.md §1.2)")
    env = {**os.environ, "NO_COLOR": "1"}
    cmd = ["node", str(CLI)]
    if llm_call:
        key = llm.load_api_key(base.ROOT)
        if not key:
            raise ValueError("집필은 API 키가 필요하다 (~/claude/key.env 의 ANTHROPIC_API_KEY). InkOS 는 구독 모드를 쓰지 못한다")
        env["ANTHROPIC_API_KEY"] = key  # 하위 프로세스 환경에만 넣는다
        cmd += ["--service", "custom", "--base-url", "https://api.anthropic.com", "--api-format", "anthropic",
                "--model", model(), "--api-key-env", "ANTHROPIC_API_KEY"]
    cmd += args
    log("$ inkos " + " ".join(a if len(a) < 80 else a[:77] + "…" for a in args) + (f"   (LLM: API · {model()})" if llm_call else ""))
    t0 = _now()
    # stdin 을 막는다: 지시가 없으면 InkOS 가 stdin 을 EOF 까지 읽는데(cli/src/utils.ts:17), 서버의 stdin 은 끝나지 않아 영원히 멈춘다
    pr = subprocess.Popen(cmd, cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace", env=env)
    out = []
    th = threading.Thread(target=lambda: out.append(pr.stdout.read()), daemon=True)
    th.start()
    er = threading.Thread(target=lambda: [log(l.rstrip("\n")) for l in pr.stderr], daemon=True)
    er.start()
    while True:
        try:
            pr.wait(timeout=10)
            break
        except subprocess.TimeoutExpired:
            pass
        if llm_call and max_usd:
            u = usage(root, t0)["usd"]
            if u >= max_usd:
                pr.kill()
                log(f"비용 상한 ${max_usd} 에 닿아 InkOS 를 멈췄다 (이번 명령 ${u})")
    th.join(); er.join()
    text = (out[0] if out else "").strip()
    try:
        data = json.loads(text) if text else None
    except json.JSONDecodeError:
        data = None
        if text:
            log(text)
    if llm_call:
        u = usage(root, t0)
        log(f"사용량: 호출 {u['calls']} · 입력 {u['input']} · 출력 {u['output']} · 캐시 쓰기 {u['cache_write']} · 읽기 {u['cache_read']} · API 환산 ${u['usd']}")
    if pr.returncode != 0 or (isinstance(data, dict) and "error" in data):
        raise ValueError((data or {}).get("error") if isinstance(data, dict) else f"InkOS 종료 코드 {pr.returncode}")
    return data


def create_project(root, log=print):
    root = Path(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    run(root.parent, ["init", root.name, "--lang", "zh"], log)
    return root


def _book_dir(root, bid):
    d = (Path(root) / "works" / bid / "source").resolve()
    if Path(root).resolve() not in d.parents or not (d / "book.json").exists():
        raise ValueError("책이 없다: " + bid)
    return d


def create_book(root, p, log, max_usd=None):
    """책 생성. CLI 버그 두 가지를 여기서 메운다: --json 의 bookId 가 실제와 다르고, 분량 범위를 넘기지 않는다."""
    root = Path(root)
    (root / "inbox").mkdir(exist_ok=True)
    brief = root / "inbox" / f"brief-{int(time.time())}.md"
    base.wr(brief, p["brief"])
    before = {b["id"] for b in books(root)}
    run(root, ["book", "create", "--title", p["title"], "--genre", p.get("genre") or "other", "--platform", "other",
               "--target-chapters", str(int(p["chapters"])), "--chapter-words", str(int(p["words"])),
               "--brief", str(brief.relative_to(root)), "--lang", "zh", "--json"], log, True, max_usd)
    new = [b for b in books(root) if b["id"] not in before]
    if not new:
        raise ValueError("책이 만들어지지 않았다")
    bid = new[0]["id"]
    if p.get("min") and p.get("max"):
        f = _book_dir(root, bid) / "book.json"
        b = json.loads(base.rd(f))
        b["minChapterLength"], b["maxChapterLength"] = int(p["min"]), int(p["max"])
        base.wr(f, json.dumps(b, ensure_ascii=False, indent=2))
        log(f"분량 범위 {p['min']}~{p['max']}자를 book.json 에 적었다")
    return {"bookId": bid}


def run_cmd(root, p, log, max_usd=None):
    c, bid = p["cmd"], p.get("book")
    if c == "init":
        return {"root": str(create_project(root, log))}
    if c == "book_create":
        return create_book(root, p, log, max_usd)
    _book_dir(root, bid)
    if c == "write":
        a = ["write", "next", bid, "--count", str(int(p.get("count") or 1))]
        if p.get("words"):
            a += ["--words", str(int(p["words"]))]
        if (p.get("context") or "").strip():
            f = Path(root) / "inbox" / f"context-{int(time.time())}.md"
            f.parent.mkdir(exist_ok=True)
            base.wr(f, p["context"])
            a += ["--context-file", str(f.relative_to(root))]
        return run(root, a + ["--json"], log, True, max_usd)
    if c == "revise":
        if p.get("mode") not in MODES:
            raise ValueError("수정 방식: " + ", ".join(MODES))
        a = ["revise", bid] + ([str(int(p["chapter"]))] if p.get("chapter") else []) + ["--mode", p["mode"]]
        if (p.get("brief") or "").strip():
            a += ["--brief", p["brief"]]
        return run(root, a + ["--json"], log, True, max_usd)
    if c == "export":
        return run(root, ["export", bid, "--format", p.get("format") or "md", "--json"], log)
    raise ValueError("알 수 없는 집필 명령: " + c)


def books(root):
    out = []
    for bj in sorted(Path(root).glob("works/*/source/book.json")):
        b = json.loads(base.rd(bj))
        idx = bj.parent / "chapters" / "index.json"
        chs = json.loads(base.rd(idx)) if idx.exists() else []
        files = {int(f.name[:4]): f.name for f in (bj.parent / "chapters").glob("[0-9][0-9][0-9][0-9]_*.md")}
        b["chapters"] = [{k: c.get(k) for k in ("number", "title", "wordCount", "observations", "lengthSpec", "updatedAt")}
                         | {"file": files.get(c.get("number"))} for c in chs]
        out.append(b)
    return sorted(out, key=lambda b: b.get("createdAt", ""), reverse=True)


def status(root):
    root = Path(root)
    if not (root / "inkos.json").exists():
        return {"exists": False, "root": str(root)}
    return {"exists": True, "root": str(root), "books": books(root), "usage": usage(root), "model": model(),
            "cli": CLI.exists()}


def chapter(root, bid, n):
    d = _book_dir(root, bid) / "chapters"
    f = next(d.glob(f"{int(n):04d}_*.md"), None)
    if not f:
        raise ValueError(f"{n}장 파일이 없다")
    return {"book": bid, "number": int(n), "file": f.name, "text": base.rd(f)}

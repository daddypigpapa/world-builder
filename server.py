"""작업용 대시보드 서버. 표준 라이브러리만 쓴다.

실행: .venv\\Scripts\\python.exe server.py   →  http://127.0.0.1:8740
127.0.0.1 에만 바인딩한다 (0.0.0.0 은 이 PC 에서 곧 인터넷 공개다).
"""
import json
import queue
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from common import base, bridges, llm, llm_engine, works
from draft import draft_engine
from editing import editing_engine
from premise import premise_engine
from scenario import scenario_engine

HOST, PORT = "127.0.0.1", 8740
WEB = base.ROOT / "web"
EDITABLE = (".md", ".yaml", ".yml", ".json")
JOBS = {}
JOBQ = queue.Queue()  # ponytail: 작업 하나씩 직렬 실행 (볼트 쓰기 충돌 방지). 병렬 작업이 필요하면 볼트별 큐로.


def vault():
    return Path(base.load_settings()["vault"])


def scenario_root():
    """지금 작품의 시나리오 프로젝트 폴더. 연결되지 않았으면 오류."""
    wid = base.load_settings().get("work")
    d = works.get(wid).get("scenario_dir") if wid else ""
    if not d:
        raise ValueError("이 작품에 시나리오 프로젝트가 연결되지 않았다")
    return Path(d)


def scenario_status():
    wid = base.load_settings().get("work")
    d = works.get(wid).get("scenario_dir") if wid else ""
    return scenario_engine.status(d) if d else {"exists": False, "root": ""}


def drafting_root():
    wid = base.load_settings().get("work")
    d = works.get(wid).get("inkos_dir") if wid else ""
    if not d:
        raise ValueError("이 작품에 집필(InkOS) 프로젝트가 연결되지 않았다")
    return Path(d)


def drafting_status():
    wid = base.load_settings().get("work")
    d = works.get(wid).get("inkos_dir") if wid else ""
    return draft_engine.status(d) if d else {"exists": False, "root": ""}


def editing_ctx():
    """편집 영역: (작업 폴더 works/<작품>/editing, novelWriter 경로, 작품 제목)."""
    wid = base.load_settings().get("work")
    w = works.get(wid) if wid else {}
    return works.DIR / (wid or "_") / "editing", w.get("nw_path") or "", w.get("title") or wid or ""


def safe_path(rel):
    v = vault().resolve()
    p = (v / rel).resolve()
    if v not in p.parents and p != v:
        raise ValueError("볼트 밖 경로")
    if p.suffix not in EDITABLE:
        raise ValueError("편집할 수 없는 형식")
    return p


# ───────────── 작업 실행 ─────────────

def run_job(job):
    job["status"], job["started"] = "running", time.time()
    log = base.Log(lambda m: job["log"].append(m))
    p = job["params"]
    try:
        if job["kind"] == "scenario":  # 엔진은 하위 프로세스. LLM 명령만 실행기 안에서 백엔드를 만든다
            s = base.load_settings()
            rc = scenario_engine.run_cmd(scenario_root(), p["cmd"], p.get("backend") or s["backend"], log,
                                  s.get("max_usd"), bool(p.get("fresh")))
            job["result"] = {"cmd": p["cmd"], "rc": rc}
            job["status"] = "done" if rc in (0, 1) else "error"  # 엔진은 1 = 사람이 할 일이 남음(정상 종료)
            job["ended"] = time.time()
            return
        if job["kind"] == "drafting":  # InkOS 는 자기 LLM 클라이언트(항상 API 키)를 쓴다
            job["result"] = draft_engine.run_cmd(drafting_root(), p, log, base.load_settings().get("max_usd"))
            job["status"], job["ended"] = "done", time.time()
            return
        eng = llm_engine.Engine(vault(), p.get("backend"), log=log)
        if job["kind"] == "editing":
            log(f"[편집 · {p['cmd']}] 백엔드: {'구독 (claude -p)' if eng.kind == 'cli' else 'API'} · {eng.role('editing')[0]}")
            ws, nw, title = editing_ctx()
            if p.get("file") and not p.get("notes"):  # 집필 원고 사본 점검: 설정 노트 자리에 볼트 정전 요약을 넣는다
                p["notes"] = bridges.canon_digest(vault(), bool(p.get("include_draft")))[0]
            job["result"] = editing_engine.run_cmd(eng, ws, title, nw, p)
            job["usage"], job["status"], job["ended"] = eng.usage.to_dict(), "done", time.time()
            log(f"완료. 사용량: {json.dumps(eng.usage.by_model, ensure_ascii=False)} · API 환산 ${eng.usage.total_cost()}")
            return
        log(f"[{job['kind']}] 백엔드: {'구독 (claude -p)' if eng.kind == 'cli' else 'API'}")
        k = job["kind"]
        if k == "single":
            seed = {"type": p["type"], "name": p.get("name", ""), "notes": p.get("notes", ""),
                    "anchor": p.get("anchor", ""), "given": p.get("given") or {}}
            job["result"] = premise_engine.run_single(eng, seed)
        elif k == "batch":
            job["result"] = premise_engine.run_batch(eng, p.get("seeds") or premise_engine.parse_seeds(p.get("seeds_text", "")),
                                          int(p.get("rounds", 3)))
        elif k == "contradict":
            job["result"] = premise_engine.contradict(eng, max_new=int(p.get("max", 3)), refs=p.get("refs"),
                                           force=p.get("force"))
        elif k == "brainstorm":
            job["result"] = premise_engine.run_brainstorm(eng, p.get("cats"), p.get("per_lens"), p.get("lenses"),
                                               bool(p.get("batch")), p.get("stages", "all"))
        elif k == "bs_resume":  # 발산 뒤 멈춘 실행을 검토·조합부터 다시
            rdir = vault() / "brainstorm" / p["run"]
            if p.get("from") == "diverge":
                premise_engine.bs_diverge(eng, rdir, bool(p.get("batch")))
            if p.get("from") in ("diverge", "review"):
                premise_engine.bs_review(eng, rdir, bool(p.get("batch")))
            premise_engine.bs_combine(eng, rdir)
            prev = json.loads(base.rd(rdir / "usage.json")) if (rdir / "usage.json").exists() else None
            base.wr(rdir / "usage.json", json.dumps(eng.usage.to_dict() if not prev else
                                                  {"previous": prev, **eng.usage.to_dict()}, ensure_ascii=False))
            job["result"] = {"run": p["run"], "report": premise_engine.bs_report(rdir, eng.usage.to_dict())}
            log(job["result"]["report"])
        else:
            raise ValueError("알 수 없는 작업: " + k)
        job["usage"] = eng.usage.to_dict()
        job["status"] = "done"
        log(f"완료. 사용량: {json.dumps(eng.usage.by_model, ensure_ascii=False)}")
    except Exception as e:  # noqa: BLE001 — 작업 실패는 로그로 보여 준다
        job["status"], job["error"] = "error", str(e)
        job["log"].append("오류: " + str(e))
        job["log"].append(traceback.format_exc(limit=3))
    job["ended"] = time.time()


def worker():
    while True:
        run_job(JOBQ.get())


def submit(kind, params):
    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"id": jid, "kind": kind, "params": params, "status": "queued", "log": [], "result": None,
                 "created": time.time()}
    JOBQ.put(JOBS[jid])
    return JOBS[jid]


# ───────────── 조회 ─────────────

def state():
    s = base.load_settings()
    v = Path(s["vault"])
    ok = (v / "index.json").exists()
    idx = premise_engine.read_index(v) if ok else {"entities": [], "tensions": []}
    cnt = {k: sum(e["status"] == k for e in idx["entities"]) for k in ("canon", "draft", "apocrypha")}
    return {"settings": s, "vault_ready": ok, "counts": cnt,
            "tensions": {k: sum(t["status"] == k for t in idx["tensions"]) for k in ("open", "resolved", "kept")},
            "runs": premise_engine.list_runs(v)[:8] if ok else [],
            "types": premise_engine.schema_types(v) if ok else premise_engine.TYPES,
            "lenses": base.load_yaml(v / "brainstorm" / "lenses.yaml") if ok else {}}


def auth():
    out = {"api_key": bool(llm.load_api_key(base.ROOT))}
    try:
        b = llm.CliBackend(base.load_settings().get("claude_path") or None)
        st = b.auth_status()
        out["cli"] = {"path": b.exe, "loggedIn": st.get("loggedIn"), "authMethod": st.get("authMethod"),
                      "error": st.get("error")}
    except llm.LLMError as e:
        out["cli"] = {"loggedIn": False, "error": str(e)}
    return out


def entity(eid):
    st, p, d = premise_engine.find_entity(vault(), eid)
    if not p:
        raise ValueError("개체 없음: " + eid)
    return {"status": st, "path": p.relative_to(vault()).as_posix(), "raw": base.rd(p), **d}


def run_detail(rid):
    d = vault() / "brainstorm" / rid
    cfg = base.load_yaml(d / "config.yaml")
    reviews = {}
    for c in cfg["categories"]:
        p = d / "review" / f"{c['name']}.json"
        if p.exists():
            reviews[c["name"]] = json.loads(base.rd(p))
    f = lambda n: base.rd(d / n) if (d / n).exists() else None  # noqa: E731
    return {"id": rid, "config": cfg, "report": f("report.md"), "skeletons_md": f("skeletons.md"),
            "skeletons": json.loads(f("skeletons.json"))["skeletons"] if f("skeletons.json") else [],
            "reviews": reviews, "ideas": premise_engine.load_ideas(d), "validation": premise_engine.bs_validate(d),
            "seeds": premise_engine.seed_candidates(d), "usage": json.loads(f("usage.json")) if f("usage.json") else None}


def files():
    v = vault()
    out = [x for x in ("scenario.md", "brainstorm/lenses.yaml", "brainstorm/anchors.yaml", "index.json")
           if (v / x).exists()]
    out += [p.relative_to(v).as_posix() for p in sorted((v / "schemas").glob("*.yaml"))]
    return out


# ───────────── HTTP ─────────────

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        # default=str: 손으로 쓴 md 의 `generated: 2026-09-09` 는 yaml 이 date 로 읽는다
        b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def static(self, name):
        p = (WEB / name).resolve()
        if WEB.resolve() not in p.parents or not p.exists():
            return self.send(404, {"error": "없음"})
        img = {".png": "image/png", ".ico": "image/x-icon"}.get(p.suffix)
        if img:
            return self.send(200, p.read_bytes(), img)
        ct = {".html": "text/html", ".css": "text/css", ".js": "application/javascript"}.get(p.suffix, "text/plain")
        self.send(200, p.read_bytes(), ct + "; charset=utf-8")

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            r = u.path
            if r in ("/", "/studio", "/dashboard"):  # /dashboard 는 옛 주소 — 통합 화면으로 간다
                return self.static("studio.html")
            if r == "/graph":
                return self.static("premise_graph.html")
            if r == "/favicon.ico":
                return self.static("favicon.ico")
            if r.startswith("/web/"):
                return self.static(r[5:])
            data = {
                "/api/state": state, "/api/auth": auth, "/api/files": files, "/api/works": works.listing,
                "/api/scenario/status": scenario_status,
                "/api/scenario/file": lambda: {"path": q["path"], "text": base.rd(scenario_engine.safe_file(scenario_root(), q["path"]))},
                "/api/drafting/status": drafting_status,
                "/api/drafting/chapter": lambda: draft_engine.chapter(drafting_root(), q["book"], q["n"]),
                "/api/editing/status": lambda: editing_engine.status(*editing_ctx()[:2]),
                "/api/editing/doc": lambda: editing_engine.doc(editing_ctx()[1], q["handle"]),
                "/api/editing/output": lambda: {"path": q["path"], "text": base.rd(editing_engine.safe_output(editing_ctx()[0], q["path"]))},
                "/api/editing/diff": lambda: editing_engine.diff(editing_ctx()[1], q["from"], q["to"]),
                "/api/bridge/digest": lambda: dict(zip(("text", "count"), bridges.canon_digest(vault(), q.get("draft") == "1"))),
                "/api/index": lambda: premise_engine.read_index(vault()),
                "/api/entity": lambda: entity(q["id"]),
                "/api/runs": lambda: premise_engine.list_runs(vault()),
                "/api/run": lambda: run_detail(q["id"]),
                "/api/graph": lambda: premise_engine.graph_data(vault()),
                "/api/file": lambda: {"path": q["path"], "text": base.rd(safe_path(q["path"]))},
                "/api/jobs": lambda: sorted(({k: j[k] for k in ("id", "kind", "status", "created")} for j in JOBS.values()),
                                            key=lambda j: -j["created"]),
                "/api/job": lambda: {**JOBS[q["id"]], "log": JOBS[q["id"]]["log"][int(q.get("from", 0)):]},
            }.get(r)
            if not data:
                return self.send(404, {"error": "없음"})
            self.send(200, data())
        except Exception as e:  # noqa: BLE001
            self.send(400, {"error": str(e)})

    def do_POST(self):
        r = urlparse(self.path).path
        try:
            b = self.body()
            v = vault()
            if r == "/api/works":  # 작품 등록 (볼트를 바꾸지 않으므로 작업 중에도 된다)
                w = works.create(b["id"], b.get("title", ""), b.get("vault", ""))
                return self.send(200, w)
            if r == "/api/works/select":  # 작품 전환 = 볼트 전환. 작업 중에는 막는다
                if any(j["status"] in ("running", "queued") for j in JOBS.values()):
                    raise ValueError("실행 중인 작업이 끝난 뒤 작품을 바꾼다")
                works.select(b["id"])
                return self.send(200, state())
            if r == "/api/scenario/create":  # 새 프로젝트(works/<id>/scenario) 또는 기존 폴더 연결
                wid = base.load_settings()["work"]
                path = b.get("path") or str(works.DIR / wid / "scenario")
                if b.get("path") and not Path(path).exists():
                    raise ValueError("폴더가 없다: " + path)
                if not b.get("path"):
                    scenario_engine.create_project(path)
                works.update(wid, scenario_dir=str(Path(path).resolve()))
                return self.send(200, scenario_status())
            if r == "/api/drafting/create":  # 새 InkOS 프로젝트(works/<id>/inkos) 또는 기존 폴더 연결
                wid = base.load_settings()["work"]
                path = Path(b.get("path") or works.DIR / wid / "inkos")
                if b.get("path") and not (path / "inkos.json").exists():
                    raise ValueError("InkOS 프로젝트(inkos.json)가 없다: " + str(path))
                if not b.get("path") and not (path / "inkos.json").exists():
                    draft_engine.create_project(path, lambda m: None)
                works.update(wid, inkos_dir=str(path.resolve()))
                return self.send(200, drafting_status())
            if r == "/api/bridge":  # 영역 연계 (common/bridges.py). 받는 쪽 작업이 도는 중이면 막는다
                k, inc = b["kind"], bool(b.get("include_draft"))
                busy = {"to_scenario": "scenario", "to_drafting": "drafting"}.get(k)
                if busy and any(j["kind"] == busy and j["status"] in ("running", "queued") for j in JOBS.values()):
                    raise ValueError("받는 영역의 작업이 끝난 뒤 보낸다")
                if k == "to_scenario":
                    return self.send(200, bridges.to_scenario(v, scenario_root(), inc))
                if k == "to_drafting":
                    return self.send(200, bridges.to_drafting(v, drafting_root(), b["book"], inc))
                if k == "to_editing":
                    return self.send(200, bridges.to_editing(drafting_root(), b["book"], b["number"], editing_ctx()[0]))
                if k == "feedback":
                    dest = {"premise": v, "scenario": scenario_root()}[b["target"]]
                    text = base.rd(editing_engine.safe_output(editing_ctx()[0], b["report"]))
                    return self.send(200, bridges.feedback(dest, b["report"], b.get("excerpt") or text))
                raise ValueError("알 수 없는 연계: " + k)
            if r == "/api/editing/link":  # novelWriter 프로젝트 연결 (읽기 전용 — 스냅샷 git 커밋만 한다)
                path = Path(b["path"]).expanduser()
                if not (path / "nwProject.nwx").exists():
                    raise ValueError("novelWriter 프로젝트(nwProject.nwx)가 없다: " + str(path))
                works.update(base.load_settings()["work"], nw_path=str(path.resolve()))
                return self.send(200, editing_engine.status(*editing_ctx()[:2]))
            if r == "/api/editing/snapshot":
                ws, nw, _ = editing_ctx()
                if not nw:
                    raise ValueError("novelWriter 프로젝트가 연결되지 않았다")
                return self.send(200, editing_engine.snapshot(ws, nw, b.get("label", ""), b.get("report") or None))
            if r == "/api/scenario/file":
                if any(j["kind"] == "scenario" and j["status"] in ("running", "queued") for j in JOBS.values()):
                    raise ValueError("시나리오 명령이 도는 중에는 파일을 저장하지 않는다")
                p = scenario_engine.safe_file(scenario_root(), b["path"])
                text = b["text"].replace("\r\n", "\n")
                if p.exists() and b"\r\n" in p.read_bytes():  # 엔진이 Windows 에서 쓴 CRLF 파일은 CRLF 로 되돌려 쓴다
                    text = text.replace("\n", "\r\n")
                p.write_bytes(text.encode("utf-8"))
                return self.send(200, {"ok": True})
            if r == "/api/works/update":
                return self.send(200, works.update(b["id"], **{k: v for k, v in b.items() if k != "id"}))
            if r == "/api/settings":
                s = base.load_settings()
                for k in ("vault", "backend", "claude_path", "concurrency", "roles", "max_usd"):
                    if k in b:
                        s[k] = b[k]
                base.save_settings(s)
                return self.send(200, state())
            if r == "/api/init":
                premise_engine.init_vault(v)
                return self.send(200, state())
            if r == "/api/rebuild":
                with base.WRITE_LOCK:
                    return self.send(200, premise_engine.rebuild_index(v))
            if r == "/api/promote":
                try:
                    return self.send(200, premise_engine.promote(v, b["id"], confirm=bool(b.get("confirm"))))
                except premise_engine.NeedsConfirm as e:
                    return self.send(409, {"error": str(e), "confirm": True})
            if r == "/api/verify":
                errors, notes = premise_engine.verify(v)
                return self.send(200, {"errors": errors, "notes": notes})
            if r == "/api/discard":
                return self.send(200, premise_engine.discard(v, b["id"]))
            if r == "/api/tension":
                return self.send(200, premise_engine.set_tension_status(v, b["id"], b["status"]))
            if r == "/api/file":
                p = safe_path(b["path"])
                if p.parent.name == "canon" and not b.get("confirm_canon"):
                    raise ValueError("정전 파일 수정은 확인이 필요하다 (confirm_canon)")
                if p.suffix in (".yaml", ".yml"):
                    base.yaml.safe_load(b["text"])  # 문법 오류면 저장 전에 거부
                if p.suffix == ".json":
                    json.loads(b["text"])
                with base.WRITE_LOCK:
                    base.wr(p, b["text"])
                    if p.suffix == ".md" and p.parent.name in premise_engine.STATUS_DIRS.values():
                        premise_engine.rebuild_index(v)
                return self.send(200, {"ok": True})
            if r == "/api/schema/new":
                name = base.slugify(b["type"])
                src = v / "schemas" / f"{b.get('from', 'place')}.yaml"
                dst = v / "schemas" / f"{name}.yaml"
                if dst.exists():
                    raise ValueError("이미 있다: " + name)
                y = base.load_yaml(src)
                y["type"], y["description"] = name, b.get("description", "")
                base.wr(dst, base.dump_yaml(y))
                return self.send(200, {"path": f"schemas/{name}.yaml"})
            if r == "/api/export-graph":
                return self.send(200, {"path": str(premise_engine.export_graph(v))})
            if r == "/api/jobs":
                if b["kind"] == "batch" and int(b.get("params", {}).get("rounds", 3)) > 3:
                    raise ValueError("배치는 3라운드까지다 (4라운드부터는 검토 불가능한 양).")
                j = submit(b["kind"], b.get("params", {}))
                return self.send(200, {"id": j["id"]})
            self.send(404, {"error": "없음"})
        except Exception as e:  # noqa: BLE001
            self.send(400, {"error": str(e)})


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(errors="replace")
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    threading.Thread(target=worker, daemon=True).start()
    try:
        srv = ThreadingHTTPServer((HOST, port), H)
    except OSError as e:  # WinError 10013: 재부팅 뒤 Windows 가 포트 구간을 예약하면 난다 (2026-12-01: 8069~8168)
        sys.exit(f"포트 {port} 를 열 수 없다 ({e}).\n"
                 "예약 구간 확인: netsh interface ipv4 show excludedportrange protocol=tcp\n"
                 f"다른 포트로 실행: .venv\\Scripts\\python.exe server.py <포트>")
    print(f"설정 증식 엔진 대시보드: http://{HOST}:{port}  (그래프: /graph)", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()

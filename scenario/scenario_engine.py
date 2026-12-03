"""시나리오회의 영역 — topdown_scenario_creator 엔진(scenario-graph)을 감싼다.

엔진 스크립트는 하위 프로세스로 그대로 돌린다 (CLI 와 같은 결과를 내기 위해).
LLM 을 부르는 명령(plan draft, flow)은 scenario_runner.py 가 l3.call 을 통합 백엔드로 바꿔 끼운다.
사람이 답을 쓰는 md(start_plan·questions_pending·modify_plan·scene_rows)의 형식은 엔진 계약이라 손대지 않는다.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from common import base

RUNNER = Path(__file__).with_name("scenario_runner.py")
DEFAULT_ENGINE = Path.home() / "claude" / "topdown_scenario_creator" / "scenario-graph"
EDITABLE = (".md", ".json")
# 명령 → (스크립트, 인자 틀, LLM 사용?). {P}=프로젝트, {SEED}·{GRAPH}·{QS}=하위 경로
CMDS = {
    "run": ("engine/pipeline.py", ["run", "--project", "{P}"], False),
    "draft": ("engine/plan.py", ["draft", "{P}"], True),
    "dump": ("engine/plan.py", ["dump", "{P}"], False),
    "validate": ("engine/validate.py", ["{SEED}", "{GRAPH}"], False),
    "qsheet": ("engine/qsheet.py", ["{SEED}", "{GRAPH}", "--all", "{QS}"], False),
    "flow": ("engine/flow.py", ["{P}"], True),
    "rows_dump": ("tools/scene_rows.py", ["dump", "{P}"], False),
    "rows_apply": ("tools/scene_rows.py", ["apply", "{P}"], False),
}


def engine_dir():
    p = Path(base.load_settings().get("scenario_engine") or DEFAULT_ENGINE)
    if not (p / "engine" / "pipeline.py").exists():
        raise ValueError(f"시나리오 엔진을 찾지 못했다: {p} (설정의 scenario_engine 확인)")
    return p


def create_project(root):
    """빈 프로젝트를 만든다: input/기획서.md 를 엔진의 기획서 양식으로 시작한다."""
    root = Path(root)
    (root / "input").mkdir(parents=True, exist_ok=True)
    plan = root / "input" / "기획서.md"
    if not plan.exists():
        shutil.copy(engine_dir() / "planning_template.md", plan)
    return root


def _rel(root, p):
    return Path(p).relative_to(root).as_posix()


def status(root):
    root = Path(root)
    if not root.exists():
        return {"exists": False, "root": str(root)}
    prog_p = root / "state" / "progress.json"
    seed_p = root / "graph" / "seed.json"
    seed = json.loads(base.rd(seed_p)) if seed_p.exists() else {}
    scenes = []
    for f in sorted((root / "graph").glob("scenes_*.json")):
        d = json.loads(base.rd(f))
        scenes += d if isinstance(d, list) else d.get("scenes", [])
    files = {k: sorted(_rel(root, p) for p in (root / k).glob("*.md")) for k in ("input", "plan", "qsheets")}
    files["input"] += sorted(_rel(root, p) for p in (root / "input").glob("*.txt"))
    pending = root / "state" / "questions_pending.md"
    rows = root / "state" / "scene_rows.md"
    return {
        "exists": True, "root": str(root),
        "progress": json.loads(base.rd(prog_p)) if prog_p.exists() else None,
        "files": files,
        "pending": _rel(root, pending) if pending.exists() else None,
        "scene_rows": _rel(root, rows) if rows.exists() else None,
        "seed": {k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in seed.items() if not k.startswith("_")},
        "parts": [{"id": p.get("id"), "title": p.get("title")} for p in seed.get("parts", [])],
        "sequences": [{"id": s.get("id"), "part": s.get("part"), "title": s.get("title") or s.get("name")}
                      for s in seed.get("sequences", [])],
        "scenes": [{k: s.get(k) for k in ("id", "part", "sequence", "place", "entry", "exit", "characters", "year")}
                   for s in scenes],
    }


def safe_file(root, rel):
    root = Path(root).resolve()
    p = (root / rel).resolve()
    if root not in p.parents or p.suffix not in EDITABLE:
        raise ValueError("프로젝트 밖이거나 편집할 수 없는 형식")
    return p


def run_cmd(root, cmd, backend, log, max_usd=None, fresh=False):
    """엔진 명령 하나를 돌리고 출력을 줄 단위로 log 에 흘린다. 반환: 종료 코드."""
    if cmd not in CMDS:
        raise ValueError("알 수 없는 시나리오 명령: " + cmd)
    script, args, uses_llm = CMDS[cmd]
    root = Path(root).resolve()
    sub = {"{P}": str(root), "{SEED}": str(root / "graph" / "seed.json"), "{GRAPH}": str(root / "graph"),
           "{QS}": str(root / "qsheets")}
    argv = [sub.get(a, a) for a in args] + (["--fresh"] if fresh and uses_llm else [])
    cmdline = [sys.executable, "-u", str(RUNNER), "--engine", str(engine_dir()), "--backend", backend]
    if uses_llm and max_usd:
        cmdline += ["--max-usd", str(max_usd)]
    cmdline += ["--", script] + argv
    log(f"$ {script} {' '.join(args)}" + ("   (LLM: " + ("구독" if backend == "cli" else "API") + ")" if uses_llm else ""))
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(base.ROOT)}
    pr = subprocess.Popen(cmdline, cwd=str(engine_dir()), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace", env=env)
    for line in pr.stdout:
        log(line.rstrip("\n"))
    rc = pr.wait()
    log(f"(종료 코드 {rc})")
    return rc

"""편집 영역 — writing_with_ai(StoryDeck)의 기능을 통합 서버로 옮긴 것.

원칙(StoryDeck 그대로): novelWriter 프로젝트가 정본이고 읽기 전용이다. 허브가 거기에 하는 일은
git 커밋(내용 불변)과 .gitignore 추가뿐이다. 본문은 사람이 쓰고, AI 는 회의·기획·초안 시안·합평·점검만 한다.

바뀐 점:
- LLM 은 통합 백엔드(llm_engine.Engine, 구독/API)의 "editing" 역할 하나로 부른다. StoryDeck 의 Gemini 배정은 없앴다.
- 산출물은 작품 폴더 works/<작품>/editing/ 의 md(YAML 머리말). 스냅샷 기록은 그 안의 snapshots.json.
- GitPython 대신 git 명령을 직접 부른다. SQLite·FastAPI·작업 큐는 통합 서버 것을 쓴다.
프롬프트 14종은 editing/prompts/ (StoryDeck prompts/ 사본).
"""
import json
import re
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import yaml

from common import base, llm_engine
from editing import editing_nwreader

PROMPTS = Path(__file__).resolve().parent / "prompts"
TEXT = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False}
SUBDIRS = {"meeting": "00_meetings", "plan": "10_planning", "draft": "20_drafts", "review-report": "30_reviews", "import": "imports"}
IMPORT_EXTS = {".md", ".txt", ".json"}
MAX_IMPORT, MAX_DIFF = 40_000, 60_000
MEETING = {"ideator": "발상가", "critic": "비판자", "reader": "독자 대변인"}
PLAN_KINDS = {"synopsis": "시놉시스", "characters": "인물", "worldbuilding": "세계관", "structure": "구성안", "scene_card": "장면 카드"}
PERSONAS = {"structure": "구조 편집자", "genre": "장르 독자", "line": "문장 교열자", "continuity": "설정 검증관"}
DRAFT_STYLES = {"restrained": "절제·여백", "sensory": "감각·리듬", "dialogue": "대사 주도", "interior": "내면 독백"}
GITIGNORE = "# 창작 스튜디오가 추가 (novelWriter 임시 파일 제외)\n*.bak\n*.tmp\nmeta/\ncache/\n"


class EditError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ───────────── 산출물 md ─────────────

def _slug(text, maxlen=40):
    text = re.sub(r"\s+", "-", text.strip())
    return re.sub(r"[^0-9A-Za-z가-힣_-]", "", text)[:maxlen] or "untitled"


def write_output(ws, kind, title, fm, body):
    d = Path(ws) / SUBDIRS.get(kind, kind)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}_{_slug(title)}.md"
    fm = {**fm, "created_at": fm.get("created_at") or _now()}
    p.write_text(f"---\n{yaml.safe_dump(fm, allow_unicode=True, sort_keys=False).strip()}\n---\n{body.rstrip()}\n", encoding="utf-8")
    return str(p)


def read_frontmatter(path):
    m = re.match(r"^---\n(.*?)\n---\n", Path(path).read_text(encoding="utf-8", errors="replace"), re.DOTALL)
    try:
        return (yaml.safe_load(m.group(1)) or {}) if m else {}
    except yaml.YAMLError:
        return {}


def outputs(ws):
    """산출물 목록 (새 것 먼저)."""
    out = []
    for kind, sub in SUBDIRS.items():
        if kind == "import":
            continue
        for p in (Path(ws) / sub).glob("*.md"):
            fm = read_frontmatter(p)
            out.append({"kind": kind, "path": str(p.relative_to(ws).as_posix()), "name": p.stem[16:],
                        "created_at": str(fm.get("created_at", "")), "subtype": fm.get("subtype") or fm.get("kind") or fm.get("style_label") or ""})
    return sorted(out, key=lambda o: o["path"].split("/")[-1], reverse=True)


def imports_dir(ws):
    d = Path(ws) / SUBDIRS["import"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_imports(ws):
    return [{"name": p.name, "path": str(p), "ext": p.suffix.lower(), "size": p.stat().st_size,
             "modified": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")}
            for p in sorted(imports_dir(ws).iterdir()) if p.is_file() and p.suffix.lower() in IMPORT_EXTS]


def safe_context_paths(ws, refs):
    """맥락 파일은 작품 작업 폴더 안쪽만 (경로 traversal 차단)."""
    root, out = Path(ws).resolve(), []
    for ref in refs or []:
        try:
            p = (Path(ws) / ref).resolve()
        except OSError:
            continue
        if p.is_file() and root in p.parents:
            out.append(p)
    return out


def read_context_files(ws, refs):
    chunks = []
    for p in safe_context_paths(ws, refs):
        t = p.read_text(encoding="utf-8", errors="replace")
        chunks.append(f"=== {p.name} ===\n" + (t[:MAX_IMPORT] + "\n\n(…길어서 잘림)" if len(t) > MAX_IMPORT else t))
    return "\n\n---\n\n".join(chunks)


def safe_output(ws, rel):
    root = Path(ws).resolve()
    p = (root / rel).resolve()
    if root not in p.parents or p.suffix not in (".md", ".txt", ".json"):
        raise EditError("작업 폴더 밖이거나 읽을 수 없는 형식")
    return p


# ───────────── novelWriter 판독 → LLM 입력 ─────────────

def _bodies(proj, files):
    return "\n\n".join(f"### {f.name}\n{editing_nwreader.read_doc_body(proj, f.handle) or '(빈 문서)'}" for f in files)


def extract_target(proj, handle):
    """합평 대상: 라벨, 하위 본문, @char/@pov/@location/@mention 으로 역참조한 설정 노트."""
    files = editing_nwreader.subtree_files(proj, handle)
    if not files:
        raise EditError(f"대상 문서를 찾지 못함: {handle}")
    refs = {v for f in files for k in ("char", "pov", "location", "mention")
            for v in editing_nwreader.read_doc_meta(proj, f.handle).get(k, []) or []}
    idx = editing_nwreader.tag_index(proj)
    notes = [f"[{t}]\n{b}" for t in sorted(refs) if (h := idx.get(t)) and h != handle
             and (b := editing_nwreader.read_doc_body(proj, h))]
    return proj.items[handle].name, _bodies(proj, files), "\n\n".join(notes) or "(연결된 설정 노트 없음)"


def gather(proj, scope):
    """일관성 점검 대상: scope 하위(없으면 NOVEL 원고 전체) + @tag 를 가진 모든 설정 노트(대상 제외)."""
    if scope:
        files = editing_nwreader.subtree_files(proj, scope)
        if not files:
            raise EditError(f"대상 문서를 찾지 못함: {scope}")
        label = proj.items[scope].name
    else:
        files = sorted((i for i in proj.items.values() if i.type == "FILE" and i.klass == "NOVEL" and i.layout != "NOTE"),
                       key=lambda f: (f.root, f.order))
        label = f"{proj.title} 전체"
    hs = {f.handle for f in files}
    notes = [f"[{t}]\n{b}" for t, h in sorted(editing_nwreader.tag_index(proj).items()) if h not in hs
             and (b := editing_nwreader.read_doc_body(proj, h))]
    return label, _bodies(proj, files), "\n\n".join(notes) or "(연결된 설정 노트 없음)"


# ───────────── 스냅샷 (git) ─────────────

def _git(nw, *args, check=True):
    r = subprocess.run(["git", "-C", str(nw), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise EditError(f"git {args[0]} 실패: {r.stderr.strip()[:300]}")
    return r


def _repo(nw):
    nw = Path(nw)
    if not nw.is_dir():
        raise EditError(f"프로젝트 폴더 아님: {nw}")
    if not (nw / ".git").exists():
        _git(nw, "init", "-q")
        if not (nw / ".gitignore").exists():
            (nw / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        _git(nw, "config", "user.name", "창작 스튜디오")
        _git(nw, "config", "user.email", "studio@localhost")
    return nw


def is_clean(nw):
    return not _git(_repo(nw), "status", "--porcelain").stdout.strip()


def _index(ws):
    p = Path(ws) / "snapshots.json"
    return p, (json.loads(base.rd(p)) if p.exists() else [])


def snapshot(ws, nw, label="", report=None):
    """지금 상태를 커밋하고 기록한다. 변경이 없으면 마지막 커밋을 다시 쓴다(빈 커밋 없음).
    report: 이 퇴고가 반영한 합평 리포트(작업 폴더 상대 경로) — 변화 요약이 반영 여부를 본다."""
    nw = _repo(nw)
    label = label or f"snapshot {_now()}"
    if not is_clean(nw) or _git(nw, "rev-parse", "--verify", "HEAD", check=False).returncode:
        _git(nw, "add", "-A")
        _git(nw, "commit", "-q", "-m", label)
    h = _git(nw, "rev-parse", "HEAD").stdout.strip()
    try:
        stats = editing_nwreader.project_stats(nw)
    except editing_nwreader.NwReaderError:
        stats = {}
    s = {"id": uuid.uuid4().hex[:12], "git_hash": h, "label": label, "stats": stats, "created_at": _now(), "report": report}
    p, idx = _index(ws)
    p.parent.mkdir(parents=True, exist_ok=True)
    base.wr(p, json.dumps([s] + idx, ensure_ascii=False, indent=2))
    return s


def list_snapshots(ws):
    return _index(ws)[1]


def diff(nw, a, b):
    nw = _repo(nw)
    for h in (a, b):
        if _git(nw, "rev-parse", "--verify", "--quiet", f"{h}^{{commit}}", check=False).returncode:
            raise EditError(f"커밋 해석 실패: {h}")
    kinds = {"A": "added", "D": "deleted", "M": "modified", "R": "renamed"}
    files = []
    for line in _git(nw, "-c", "core.quotepath=off", "diff", "--name-status", a, b).stdout.splitlines():
        st, *paths = line.split("\t")
        files.append({"path": paths[-1], "change": kinds.get(st[0], "modified"),
                      "patch": _git(nw, "-c", "core.quotepath=off", "diff", a, b, "--", *paths).stdout})
    return {"from": a, "to": b, "files": files}


def linked_report_text(ws, to_hash):
    s = next((s for s in list_snapshots(ws) if s["git_hash"] == to_hash and s.get("report")), None)
    if not s:
        return None
    try:
        return safe_output(ws, s["report"]).read_text(encoding="utf-8", errors="replace")
    except (EditError, OSError):
        return None


# ───────────── LLM 파이프라인 ─────────────

def prompt(cat, name):
    return base.rd(PROMPTS / cat / f"{name}.md")


def ask(eng, cat, name, user, max_tokens=8000):
    return eng.call("editing", prompt(cat, name), "", user, TEXT, max_tokens)["text"].strip()


def par(eng, fns):
    """병렬 호출. ponytail: 통합 백엔드의 동시 실행 수만큼만."""
    with ThreadPoolExecutor(max(1, min(len(fns), eng.workers()))) as ex:
        return [f.result() for f in [ex.submit(fn) for fn in fns]]


def meeting(eng, ws, title, topic):
    roles = list(MEETING)
    eng.log("R1 독립 제안")
    r1 = dict(zip(roles, par(eng, [lambda r=r: ask(eng, "meeting", r, f"[안건]\n{topic}\n\n위 안건에 대한 당신의 독립적인 의견을 제시하세요.") for r in roles])))
    eng.log("R2 교차 반박")
    others = lambda me: "\n\n".join(f"[{MEETING[o]}]\n{r1[o]}" for o in roles if o != me)  # noqa: E731
    r2 = dict(zip(roles, par(eng, [lambda r=r: ask(eng, "meeting", r, f"[안건]\n{topic}\n\n[다른 참가자들의 의견]\n{others(r)}\n\n이를 읽고 당신의 의견을 반박하거나 발전시키세요.") for r in roles])))
    eng.log("R3 사회자 종합")
    tr = "\n\n".join([f"[{MEETING[r]} · 1차]\n{r1[r]}" for r in roles] + [f"[{MEETING[r]} · 2차]\n{r2[r]}" for r in roles])
    mod = ask(eng, "meeting", "moderator", f"[안건]\n{topic}\n\n[회의 전문]\n{tr}\n\n합의점·쟁점·작가가 결정해야 할 사항을 정리하세요.")
    body = "\n".join([f"# 회의록 · {topic}", "", "## 사회자 종합", mod, "", "---", "", "## 회의 전문", "\n### 1라운드 · 독립 제안"]
                     + [f"\n**{MEETING[r]}**\n\n{r1[r]}" for r in roles] + ["\n### 2라운드 · 교차 반박·발전"]
                     + [f"\n**{MEETING[r]}**\n\n{r2[r]}" for r in roles])
    return write_output(ws, "meeting", topic, {"type": "meeting", "work": title, "topic": topic}, body)


def plan(eng, ws, title, kind, instruction, refs=None):
    if kind not in PLAN_KINDS:
        raise EditError(f"알 수 없는 기획 종류: {kind}")
    ctx = read_context_files(ws, refs)
    text = ask(eng, "planning", kind, (f"[맥락]\n{ctx}\n\n" if ctx else "") + f"[지시]\n{instruction}")
    return write_output(ws, "plan", f"{kind}-{instruction[:20]}", {"type": "plan", "kind": kind, "work": title}, text)


def drafts(eng, ws, title, card, n=2):
    """장면 카드로 문체가 다른 시안 n개(2~4). 채택 개념 없음 — 본문은 작가가 novelWriter 에서 쓴다."""
    styles = list(DRAFT_STYLES)[:max(2, min(4, int(n)))]
    texts = par(eng, [lambda s=s: ask(eng, "drafting", s, f"[장면 카드]\n{card}") for s in styles])
    return [write_output(ws, "draft", f"{DRAFT_STYLES[s]}-{card[:16]}", {"type": "draft", "style": s, "style_label": DRAFT_STYLES[s], "work": title}, t)
            for s, t in zip(styles, texts)]


def file_target(ws, rel, notes):
    """집필에서 넘어온 사본(imports/) 을 대상으로: 라벨, 본문, 설정 노트(정전 요약)."""
    p = safe_output(ws, rel)
    return p.stem, re.sub(r"^<!--.*?-->\n", "", base.rd(p), flags=re.S), notes or "(연결된 설정 노트 없음)"


def review(eng, ws, title, nw, handle, target=None):
    label, text, notes = target or extract_target(editing_nwreader.parse_project(nw), handle)
    eng.log(f"{len(PERSONAS)}인 병렬 합평: {label}")
    user = lambda r: f"[합평 대상: {label}]\n\n{text}" + (f"\n\n[설정 노트(태그 데이터)]\n{notes}" if r == "continuity" else "")  # noqa: E731
    crit = dict(zip(PERSONAS, par(eng, [lambda r=r: ask(eng, "review", r, user(r)) for r in PERSONAS])))
    eng.log("사회자 종합")
    comb = "\n\n".join(f"## {PERSONAS[r]} 합평\n{crit[r]}" for r in PERSONAS)
    mod = ask(eng, "review", "moderator", f"[합평 대상]\n{label}\n\n[네 전문가의 개별 합평]\n{comb}")
    body = "\n".join([f"# {label} 합평 리포트", "", "## 종합 (사회자)", mod, "", "---", "", "## 전문가별 합평"]
                     + [f"\n### {PERSONAS[r]}\n\n{crit[r]}" for r in PERSONAS])
    return write_output(ws, "review-report", f"{label} 합평", {"type": "review-report", "work": title, "target": handle, "target_label": label}, body)


def consistency(eng, ws, title, nw, scope=None, target=None):
    label, text, notes = target or gather(editing_nwreader.parse_project(nw), scope)
    res = ask(eng, "review", "consistency", f"[검토 대상: {label}]\n\n{text}\n\n[설정 노트(태그 데이터)]\n{notes}", 4000)
    return write_output(ws, "review-report", f"{label} 일관성점검", {"type": "review-report", "subtype": "consistency", "work": title,
                        "target": scope, "target_label": label}, f"# {label} 일관성 점검\n\n{res}")


def diff_summary(eng, ws, title, nw, a, b):
    d = diff(nw, a, b)
    if not d["files"]:
        eng.log("두 스냅샷 사이에 변경이 없다")
        return None
    dt = "\n\n".join(f"=== {f['change']}: {f['path']} ===\n{f['patch']}" for f in d["files"])
    dt = dt[:MAX_DIFF] + "\n\n(…diff가 길어 잘림)" if len(dt) > MAX_DIFF else dt
    rep = linked_report_text(ws, b)
    res = ask(eng, "review", "diff_summary", f"[장별 diff: {a[:8]} → {b[:8]}]\n\n{dt}" + (f"\n\n[이 퇴고가 반영하려 한 합평 리포트]\n{rep}" if rep else ""))
    return write_output(ws, "review-report", f"변화요약-{a[:8]}-{b[:8]}", {"type": "review-report", "subtype": "diff-summary", "work": title,
                        "from": a, "to": b, "linked_report": bool(rep)}, f"# 퇴고 변화 요약 · {a[:8]} → {b[:8]}\n\n{res}")


def run_cmd(eng, ws, title, nw, p):
    c = p["cmd"]
    tgt = file_target(ws, p["file"], p.get("notes")) if p.get("file") else None
    need_nw = c == "diff_summary" or (c in ("review", "consistency") and not tgt)
    if need_nw and not nw:
        raise EditError("이 작품에 novelWriter 프로젝트가 연결되지 않았다")
    r = {"meeting": lambda: meeting(eng, ws, title, p["topic"]),
         "plan": lambda: plan(eng, ws, title, p["kind"], p["instruction"], p.get("refs")),
         "drafts": lambda: drafts(eng, ws, title, p["card"], p.get("n", 2)),
         "review": lambda: review(eng, ws, title, nw, p.get("handle"), tgt),
         "consistency": lambda: consistency(eng, ws, title, nw, p.get("scope") or None, tgt),
         "diff_summary": lambda: diff_summary(eng, ws, title, nw, p["from"], p["to"])}.get(c)
    if not r:
        raise EditError("알 수 없는 편집 명령: " + c)
    out = r()
    paths = out if isinstance(out, list) else [out] if out else []
    return {"cmd": c, "paths": [str(Path(x).relative_to(ws).as_posix()) for x in paths]}


def status(ws, nw):
    st = {"ws": str(ws), "nw": nw or "", "outputs": outputs(ws) if Path(ws).exists() else [],
          "imports": list_imports(ws) if Path(ws).exists() else [], "snapshots": list_snapshots(ws)}
    if nw:
        try:
            st["tree"] = editing_nwreader.project_tree(nw)
            st["stats"] = editing_nwreader.project_stats(nw)
        except editing_nwreader.NwReaderError as e:
            st["error"] = str(e)
    return st


def doc(nw, handle):
    proj = editing_nwreader.parse_project(nw)
    if handle not in proj.items:
        raise EditError("문서가 없다: " + handle)
    return {"handle": handle, "name": proj.items[handle].name, "meta": editing_nwreader.read_doc_meta(proj, handle),
            "text": editing_nwreader.read_doc_body(proj, handle)}

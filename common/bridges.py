"""영역 사이 연계 (통합설계 §3). 원칙: 상대 영역의 정본을 덮어쓰지 않는다. 넘긴 것엔 출처(영역·시각·원본 경로)를 남긴다.
정전 승격·후보 채택은 사람이 한다 — 여기서는 후보와 사본만 만든다.

1 설정 → 시나리오  정전(선택: 미확정) 개체를 기획서.md 의 표시된 블록으로 넣는다. 엔진은 기획서만 읽고(intake.py:243),
                    체크한 후보만 그래프에 반영한다. 다시 보내면 블록만 바뀐다.
2 설정 → 집필      정전 요약 md 를 InkOS 자료로 넣고 책에 연결한다(LLM 없음, draft/draft_inkos_bind.mjs).
3 시나리오 → 집필  Q-시트를 장 지시(context)로 쓴다 — 화면에서 고르면 집필 지시 칸에 채운다(서버 일 없음).
4 집필 → 편집      장 원고를 편집 작업 폴더 imports/ 에 사본으로 넣는다. 합평·점검이 그 사본을 대상으로 돈다.
5 편집 → 설정·시나리오  점검 결과에서 사람이 고른 부분을 각 영역의 feedback/ 함에 넣는다(채택은 사람이).
"""
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

from common import base
from draft import draft_engine
from editing import editing_engine
from premise import premise_engine

BIND = base.ROOT / "draft" / "draft_inkos_bind.mjs"
CORE = base.ROOT / "vendor" / "inkos2" / "packages" / "core" / "dist" / "index.js"
SKIP_FIELDS = ("anchor",)  # 실존 앵커는 머리말에만 둔다 (본문에 실존 이름 금지)


def _stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def entities(vault, include_draft=False):
    idx = premise_engine.read_index(Path(vault))
    ok = ("canon", "draft") if include_draft else ("canon",)
    es = idx["entities"].values() if isinstance(idx["entities"], dict) else idx["entities"]
    return sorted((e for e in es if e.get("status") in ok), key=lambda e: (e.get("status") != "canon", e.get("type", ""), e.get("name", "")))


def _tag(e):
    return "" if e.get("status") == "canon" else " (미확정)"


def canon_digest(vault, include_draft=False):
    """정전 요약 md — 집필 자료·편집 설정 노트로 쓴다."""
    es = entities(vault, include_draft)
    out = [f"# 설정 정전 요약", f"<!-- 출처: 설정증식 {Path(vault)} · {_stamp()} · 개체 {len(es)} -->", ""]
    for e in es:
        out.append(f"## {e['name']}{_tag(e)} — {e.get('type', '')}")
        out += [f"- {k}: {v}" for k, v in (e.get("fields") or {}).items() if k not in SKIP_FIELDS and v]
        out.append("")
    idx = premise_engine.read_index(Path(vault))
    res = [t for t in idx.get("tensions", []) if t.get("status") == "resolved" and t.get("device")]
    if res:
        out.append("## 해결된 모순 (지켜야 할 장치)")
        out += [f"- {t['id']}: {t['device']}" for t in res]
    return "\n".join(out).rstrip() + "\n", len(es)


# ── 1 설정 → 시나리오 ──

BEGIN, END = "<!-- 설정증식 연계 시작", "<!-- 설정증식 연계 끝 -->"


def _put_block(lines, header, block):
    """header 절 끝(다음 표제 앞)에 블록을 넣는다. 이미 있으면 그 블록만 바꾼다."""
    i = next((k for k, l in enumerate(lines) if l.strip().startswith(header)), None)
    if i is None:
        raise ValueError(f"기획서에 '{header}' 절이 없다")
    j = next((k for k in range(i + 1, len(lines)) if re.match(r"#{1,6} ", lines[k])), len(lines))
    b = next((k for k in range(i + 1, j) if lines[k].startswith(BEGIN)), None)
    if b is not None:
        e = next(k for k in range(b, j) if lines[k].startswith(END))
        return lines[:b] + block + lines[e + 1:]
    while j > i + 1 and not lines[j - 1].strip():
        j -= 1
    return lines[:j] + [""] + block + lines[j:]


def to_scenario(vault, scenario_root, include_draft=False):
    plan = Path(scenario_root) / "input" / "기획서.md"
    raw = plan.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    lines = raw.replace("\r\n", "\n").split("\n")
    es = entities(vault, include_draft)
    head = f"{BEGIN} ({_stamp()} · {Path(vault).name} · 다시 보내면 이 블록만 바뀐다) -->"
    people = [e for e in es if e.get("type") == "person"]
    others = [e for e in es if e.get("type") != "person"]
    brief = lambda e: "; ".join(f"{k} {v}" for k, v in list((e.get("fields") or {}).items())[:4] if k not in SKIP_FIELDS)  # noqa: E731
    lines = _put_block(lines, "### 등장인물", [head] + [f"- {e['name']} — {brief(e)}{_tag(e)}" for e in people] + [END])
    idx = premise_engine.read_index(Path(vault))
    rules = [f"- {t['device'].split('. ')[0].rstrip('.')}. (설정증식 {t['id']})" for t in idx.get("tensions", []) if t.get("status") == "resolved" and t.get("device")]
    lines = _put_block(lines, "### 절대 규칙", [head] + rules + [END])
    lines = _put_block(lines, "## 세계관 노트", [head] + [f"{e['name']}{_tag(e)}({e.get('type')}): {brief(e)}." for e in others] + [END])
    backup = Path(scenario_root) / "state" / "기획서.before-bridge.md"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_bytes(raw.encode("utf-8"))
    text = "\n".join(lines)
    plan.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
    return {"people": len(people), "others": len(others), "rules": len(rules), "backup": str(backup)}


# ── 2 설정 → 집필 ──

def to_drafting(vault, inkos_root, book, include_draft=False):
    text, n = canon_digest(vault, include_draft)
    if not n:
        raise ValueError("넘길 개체가 없다 (정전 0개 — 미확정 포함을 켜거나 설정증식에서 승격한다)")
    rel = Path("inbox") / f"canon-{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    (Path(inkos_root) / rel).parent.mkdir(parents=True, exist_ok=True)
    base.wr(Path(inkos_root) / rel, text)
    r = subprocess.run(["node", str(BIND), str(CORE), str(inkos_root), book, rel.as_posix(), "설정 정전 요약",
                        "세계관 사실 확인", "설정증식 정전 요약. 본문에 그대로 옮기지 말 것"],
                       cwd=str(inkos_root), stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise ValueError("InkOS 자료 연결 실패: " + (r.stderr.strip().splitlines() or ["?"])[-1])
    return {**json.loads(r.stdout.strip().splitlines()[-1]), "entities": n, "file": rel.as_posix()}


# ── 4 집필 → 편집 ──

def to_editing(inkos_root, book, number, editing_ws):
    c = draft_engine.chapter(inkos_root, book, number)
    d = editing_engine.imports_dir(editing_ws)
    name = f"inkos-{book}-{int(number):04d}.md"
    base.wr(d / name, f"<!-- 출처: 자동집필 {inkos_root} · {book} · {c['file']} · {_stamp()} -->\n{c['text']}")
    return {"file": f"imports/{name}"}


# ── 5 편집 → 설정·시나리오 ──

def feedback(target_dir, report, excerpt):
    d = Path(target_dir) / "feedback"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"편집점검-{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    base.wr(p, f"# 편집 점검 되먹임\n<!-- 출처: 편집 {report} · {_stamp()} · 채택 여부는 사람이 정한다 -->\n\n{excerpt.strip()}\n")
    return {"file": str(p)}

"""설정 증식 엔진(worldbuild-expander) — 볼트·색인·3기법·배치·브레인스토밍.

스킬(Claude Code 구독)과 대시보드(구독 `claude -p` 또는 API)가 같은 파일 구조를 쓴다.
CLI: `.venv\\Scripts\\python.exe wbx.py <명령> --vault <경로>` (명령 목록은 -h).
"""
import argparse
import json
import math
import random
import re
import shutil
import string
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import yaml

import llm

ROOT = Path(__file__).resolve().parent
DEFAULTS = ROOT / "defaults"
SETTINGS = ROOT / "settings.json"
TYPES = ["place", "person", "faction", "object", "practice", "event"]
TAGS = ["연료", "파생", "질감"]
STATUS_DIRS = {"canon": "canon", "draft": "draft", "apocrypha": "apocrypha"}
EVASIONS = re.compile(r"^(미정|TBD|추후\s*결정|불명|알 수 없음|unknown)\.?$", re.I)
CONTEXT_MAX_TOKENS = 60000
WRITE_LOCK = threading.Lock()  # ponytail: 볼트 쓰기 전역 잠금. 동시 작업이 많아지면 개체별 잠금으로.

DEFAULT_SETTINGS = {
    "vault": str(ROOT / "vault"),
    "backend": "cli",
    "claude_path": "",
    "concurrency": {"cli": 6, "api": 8},
    "roles": {  # 모델·effort 배분 (명세 §1 결정사항). effort 빈 값 = 모델 기본값.
        "expand": {"model": "sonnet", "effort": "medium"},
        "contradict": {"model": "opus", "effort": "medium"},
        "brainstorm": {"model": "haiku", "effort": "low"},
        "review": {"model": "sonnet", "effort": ""},
        "combine": {"model": "opus", "effort": "high"},
        "scenario": {"model": "opus", "effort": "medium"},  # 시나리오회의 엔진의 LLM 단계 (plan draft·flow)
        "editing": {"model": "sonnet", "effort": "medium"},  # 편집 영역 (회의·기획·합평·점검). StoryDeck 의 Gemini 배정 대신
        "drafting": {"model": "sonnet", "effort": ""},  # 자동집필(InkOS). 항상 API 키 과금, effort 는 InkOS 가 정한다
    },
}


# ───────────────────────── 공통 ─────────────────────────

def today():
    return date.today().isoformat()


def rd(p):
    return Path(p).read_text(encoding="utf-8")


def wr(p, text):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def load_yaml(p):
    return yaml.safe_load(rd(p)) or {}


def dump_yaml(d):
    return yaml.safe_dump(d, allow_unicode=True, sort_keys=False, width=1000)


def load_settings():
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    if SETTINGS.exists():
        user = json.loads(rd(SETTINGS))
        roles = {**s["roles"], **user.get("roles", {})}
        s.update(user)
        s["roles"] = roles
    return s


def save_settings(s):
    wr(SETTINGS, json.dumps(s, ensure_ascii=False, indent=2))


def est_tokens(text):
    """ponytail: 거친 추정 (한글 1자≈1.3토큰, 그 외 1.6자≈1토큰 — 2026-11-10 count_tokens 실측 703 대비 보정).
    정확히 재려면 count_tokens API."""
    hangul = len(re.findall(r"[가-힣ㄱ-ㆎ一-鿿]", text))
    return int(hangul * 1.3 + (len(text) - hangul) / 1.6)


def slugify(s, taken=()):
    s = re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")
    if not s:
        s = "ent-" + "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    base, i = s, 2
    while s in taken:
        s, i = f"{base}-{i}", i + 1
    return s


class Log:
    def __init__(self, sink=None):
        self.sink = sink or (lambda m: print(m, flush=True))

    def __call__(self, msg):
        self.sink(str(msg))


# ───────────────────────── 볼트 ─────────────────────────

def init_vault(v):
    v = Path(v)
    new = not (v / "index.json").exists()
    for d in ("canon", "draft", "apocrypha", "schemas", "brainstorm"):
        (v / d).mkdir(parents=True, exist_ok=True)
    for f in (DEFAULTS / "schemas").glob("*.yaml"):
        if not (v / "schemas" / f.name).exists():
            shutil.copy(f, v / "schemas" / f.name)
    for name, dst in (("lenses.yaml", "brainstorm/lenses.yaml"), ("anchors.yaml", "brainstorm/anchors.yaml"),
                      ("scenario.md", "scenario.md")):
        if not (v / dst).exists():
            shutil.copy(DEFAULTS / name, v / dst)
    if new:
        write_index(v, {"version": 1, "updated": today(), "entities": [], "tensions": []})
    git_init(v)
    return v


def git_init(v):
    """볼트를 git 저장소로 만든다 (백업·되돌리기용). 커밋은 사람이 한다. git 이 없으면 건너뛴다."""
    v = Path(v)
    if (v / ".git").exists() or not shutil.which("git"):
        return False
    import subprocess
    subprocess.run(["git", "init", "-q", str(v)], check=False)
    if not (v / ".gitignore").exists():
        wr(v / ".gitignore", ".trash/\n")
    return True


def read_index(v):
    p = Path(v) / "index.json"
    return json.loads(rd(p)) if p.exists() else {"version": 1, "updated": today(), "entities": [], "tensions": []}


def write_index(v, idx):
    idx["updated"] = today()
    wr(Path(v) / "index.json", json.dumps(idx, ensure_ascii=False, indent=2))
    write_tensions_md(v, idx["tensions"])


TENSION_BLOCK = re.compile(r"```yaml\n(.*?)\n```", re.S)


def write_tensions_md(v, tensions):
    """모순 기록의 마크다운 정본. index.json 이 망가져도 rebuild_index 가 여기서 복원한다."""
    out = ["# 모순 기록 (tensions)", "",
           "> index.json 의 tensions 와 같은 내용이다. 이 파일이 정본이다. 고치면 `wbx.py rebuild-index` 로 색인에 반영한다.", ""]
    for t in tensions:
        out += [f"## {t['id']} — {t.get('status', '')}", "", "```yaml", dump_yaml(t).strip(), "```", ""]
    wr(Path(v) / "tensions.md", "\n".join(out))


def read_tensions_md(v):
    p = Path(v) / "tensions.md"
    if not p.exists():
        return None
    return [yaml.safe_load(b) for b in TENSION_BLOCK.findall(rd(p))]


def load_schema(v, typ):
    p = Path(v) / "schemas" / f"{typ}.yaml"
    if not p.exists():
        if (DEFAULTS / "schemas" / f"{typ}.yaml").exists():
            shutil.copy(DEFAULTS / "schemas" / f"{typ}.yaml", p)
        else:
            raise ValueError(f"스키마 없음: schemas/{typ}.yaml — 가장 가까운 기존 파일을 복사해 만든다.")
    sch = load_yaml(p)
    bad = [f for f in sch.get("fields", []) if f.get("tag") not in TAGS]
    if bad:
        raise ValueError(f"{typ}.yaml 에 tag 가 없거나 잘못된 필드 {len(bad)}개 — 태그 없는 스키마는 금지.")
    return sch


def schema_types(v):
    return sorted(p.stem for p in (Path(v) / "schemas").glob("*.yaml"))


# ───────────────────────── 마크다운 원본 ─────────────────────────

FM = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.S)


def parse_md(text):
    text = text.replace("\r\n", "\n")
    m = FM.match(text)
    meta, body = (yaml.safe_load(m.group(1)) or {}, m.group(2)) if m else ({}, text)
    sections, cur = {}, None
    for line in body.split("\n"):
        h = re.match(r"^##\s+(.+?)\s*$", line)
        if h:
            cur = h.group(1)
            sections[cur] = []
        elif cur:
            sections[cur].append(line)
    fields = []
    for line in sections.get("구조화 필드", []):
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if len(cells) < 4 or cells[0] in ("필드", "") or set(cells[0]) <= set("-: "):
            continue
        fields.append({"key": cells[0], "value": cells[1], "tag": cells[2], "source": cells[3]})
    unresolved = [l[2:].strip() for l in sections.get("미해결", []) if l.startswith("- ")]
    narrative = "\n".join(sections.get("서술", [])).strip()
    extra = {k: "\n".join(v).strip() for k, v in sections.items() if k not in ("구조화 필드", "서술", "미해결")}
    return {"meta": meta, "fields": fields, "narrative": narrative, "unresolved": unresolved, "extra": extra}


def _cell(s):
    return str(s).replace("\n", " ").replace("|", "\\|")


def render_md(meta, fields, narrative, unresolved=(), extra=None):
    order = ["id", "name", "type", "status", "tier", "anchor", "by", "generated", "links", "tension",
             "confidence", "origin"]
    m = {k: meta[k] for k in order if k in meta}
    m.update({k: v for k, v in meta.items() if k not in m})
    fm = yaml.safe_dump(m, allow_unicode=True, sort_keys=False, default_flow_style=None, width=1000).strip()
    out = [f"---\n{fm}\n---\n", f"# {meta.get('name', meta.get('id'))}\n", "## 구조화 필드\n",
           "| 필드 | 값 | 태그 | 출처 |", "|---|---|---|---|"]
    out += [f"| {_cell(f['key'])} | {_cell(f['value'])} | {f['tag']} | {f.get('source', '생성')} |" for f in fields]
    out += ["", "## 서술\n", narrative.strip(), ""]
    for k, v in (extra or {}).items():
        out += [f"## {k}\n", v, ""]
    if unresolved:
        out += ["## 미해결\n"] + [f"- {u}" for u in unresolved] + [""]
    return "\n".join(out)


def coerce(v):
    s = str(v).strip()
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+", s):  # 천 단위 쉼표만 지운다 ("3, 5" 는 숫자가 아니다)
        s = s.replace(",", "")
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return str(v).strip()


def entity_files(v):
    v = Path(v)
    for status, d in STATUS_DIRS.items():
        for p in sorted((v / d).glob("*.md")):
            yield status, p


def rebuild_index(v):
    """마크다운이 원본이다. 개체는 md 에서 다시 만들고, tensions 는 기존 색인에서 유지한다."""
    v = Path(v)
    # 모순 기록은 index.json 과 tensions.md 중 나중에 고친 쪽을 쓴다 (스킬은 index.json 을, 사람은 md 를 고친다).
    # 색인이 없거나 망가졌으면 tensions.md 에서 복원한다.
    tensions, ip, tp = None, v / "index.json", v / "tensions.md"
    if ip.exists() and (not tp.exists() or ip.stat().st_mtime >= tp.stat().st_mtime):
        try:
            tensions = read_index(v).get("tensions", [])
        except json.JSONDecodeError:
            pass
    if tensions is None:
        tensions = read_tensions_md(v) or []
    ents = []
    for status, p in entity_files(v):
        d = parse_md(rd(p))
        m = d["meta"]
        eid = m.get("id") or p.stem
        tset = list(dict.fromkeys(list(m.get("tension") or []) +
                                  [t["id"] for t in tensions if eid in t.get("entities", [])]))
        ents.append({
            "id": eid, "name": m.get("name", eid), "type": m.get("type", ""), "status": status,
            "tier": m.get("tier", 3), "path": p.relative_to(v).as_posix(), "anchor": m.get("anchor", ""),
            "by": m.get("by", ""),
            "fields": {f["key"]: coerce(f["value"]) for f in d["fields"] if f["tag"] == "연료"},
            "links": list(m.get("links") or []), "tension": tset,
        })
    idx = {"version": 1, "updated": today(), "entities": ents, "tensions": tensions}
    write_index(v, idx)
    return idx


def verify(v):
    """LLM 없이 볼트 정합성을 검사한다. 파일은 고치지 않는다.
    반환: (errors, notes). errors 가 있으면 CLI 종료 코드 1. notes 는 참고(연료 값 대조 후보)."""
    v = Path(v)
    errors, notes = [], []
    md = {}  # id -> (status, path, parsed)
    for status, p in entity_files(v):
        d = parse_md(rd(p))
        eid = d["meta"].get("id") or p.stem
        if eid in md:
            errors.append(f"id 중복: {eid} ({md[eid][1].relative_to(v).as_posix()} / {p.relative_to(v).as_posix()})")
        md[eid] = (status, p, d)
    try:
        idx = read_index(v)
    except json.JSONDecodeError as e:
        return [f"index.json 해석 실패: {e}"], notes
    ix = {e["id"]: e for e in idx["entities"]}
    for eid in md.keys() - ix.keys():
        errors.append(f"색인에 없음: {eid} (rebuild-index 필요)")
    for eid in ix.keys() - md.keys():
        errors.append(f"md 없음: 색인의 {eid}")
    for eid, (status, p, _) in md.items():
        if eid in ix and ix[eid]["path"] != p.relative_to(v).as_posix():
            errors.append(f"경로 불일치: {eid} 색인={ix[eid]['path']} 실제={p.relative_to(v).as_posix()}")
    names = {}
    for eid, (status, _, d) in md.items():
        if status == "apocrypha":  # 이설은 같은 개체의 다른 판본이라 이름·링크 검사에서 뺀다
            continue
        n = d["meta"].get("name", eid)
        if n in names:
            errors.append(f"이름 중복: '{n}' ({names[n]}, {eid})")
        names[n] = eid
        for l in d["meta"].get("links") or []:
            if l not in md:
                errors.append(f"깨진 link: {eid} → {l}")
        typ = d["meta"].get("type")
        sp = v / "schemas" / f"{typ}.yaml"
        if not sp.exists():
            errors.append(f"스키마 없음: {eid} 유형 {typ}")
        else:
            k = len(load_yaml(sp).get("fields", []))
            if len(d["fields"]) != k:
                errors.append(f"필드 수: {eid} {len(d['fields'])}/{k}")
    for t in idx.get("tensions", []):
        for e in t.get("entities", []) + t.get("spawned", []):
            if e not in md:
                errors.append(f"모순 {t['id']} 이 없는 개체를 가리킴: {e}")
    fuel = {}
    for eid, (status, _, d) in md.items():
        if status == "apocrypha":
            continue
        for f in d["fields"]:
            if f["tag"] == "연료":
                fuel.setdefault(f["key"], []).append((eid, f["value"]))
    for key, vals in fuel.items():  # 같은 연료 키에 다른 값: 오류가 아니라 기법 C 의 대조 후보
        for i, (a, va) in enumerate(vals):
            for b, vb in vals[i + 1:]:
                if str(va).strip() != str(vb).strip():
                    notes.append(f"연료 대조 후보 [{key}]: {a}={va} ↔ {b}={vb}")
    return errors, notes


def find_entity(v, eid):
    for status, p in entity_files(v):
        d = parse_md(rd(p))
        if (d["meta"].get("id") or p.stem) == eid:
            return status, p, d
    return None, None, None


def update_draft(v, eid, fn):
    """draft 개체만 고친다. 정전은 사용자 지시 없이 고치지 않는다."""
    status, p, d = find_entity(v, eid)
    if status != "draft":
        return False
    fn(d)
    wr(p, render_md(d["meta"], d["fields"], d["narrative"], d["unresolved"], d["extra"]))
    return True


class NeedsConfirm(ValueError):
    """승격 전에 사람이 확인해야 할 문제가 있다. confirm=True 로 다시 부르면 진행한다."""


def promote_warnings(v, eid, d=None):
    if d is None:
        d = find_entity(v, eid)[2]
    w = []
    for t in read_index(v)["tensions"]:
        if eid in t.get("entities", []):
            if t.get("status") == "open":
                w.append(f"미해결 모순 {t['id']}")
            if t.get("canon_conflict"):
                w.append(f"정전 충돌 {t['id']}")
    if d and d["meta"].get("defect"):
        w.append("생성 결함: " + "; ".join(d["meta"]["defect"]))
    return w


def promote(v, eid, confirm=False):
    """사람만 호출한다 (대시보드 버튼 / CLI). Claude 는 자동 승격하지 않는다.
    미해결 모순·정전 충돌·생성 결함이 있으면 confirm=True 없이는 NeedsConfirm 을 낸다."""
    with WRITE_LOCK:
        status, p, d = find_entity(v, eid)
        if status != "draft":
            raise ValueError(f"{eid}: draft 가 아니다 ({status})")
        warn = promote_warnings(v, eid, d)
        if warn and not confirm:
            raise NeedsConfirm(f"확인 필요 — {eid}: " + " / ".join(warn))
        d["meta"]["status"] = "canon"
        dst = Path(v) / "canon" / p.name
        wr(dst, render_md(d["meta"], d["fields"], d["narrative"], d["unresolved"], d["extra"]))
        p.unlink()
        return rebuild_index(v)


def discard(v, eid):
    """draft 를 .trash/ 로 옮긴다 (복구 가능)."""
    with WRITE_LOCK:
        status, p, _ = find_entity(v, eid)
        if status not in ("draft", "apocrypha"):
            raise ValueError(f"{eid}: draft/apocrypha 만 폐기할 수 있다 ({status})")
        t = Path(v) / ".trash"
        t.mkdir(exist_ok=True)
        shutil.move(str(p), t / p.name)
        return rebuild_index(v)


def set_tension_status(v, tid, status):
    with WRITE_LOCK:
        idx = read_index(v)
        for t in idx["tensions"]:
            if t["id"] == tid:
                t["status"] = status
        write_index(v, idx)
        return idx


def canon_block(v, idx=None, summaries=False):
    """정전 고정 블록 — 이후 모든 생성 프롬프트에 넣는다 (Part A §6-3)."""
    idx = idx or read_index(v)
    lines = []
    for e in idx["entities"]:
        if e["status"] != "canon":
            continue
        f = "; ".join(f"{k}={val}" for k, val in e["fields"].items())
        s = ""
        if summaries:
            nar = parse_md(rd(Path(v) / e["path"]))["narrative"]
            s = " — " + re.split(r"(?<=[.다])\s", nar.strip(), maxsplit=1)[0][:120] if nar else ""
        lines.append(f"- [{e['id']}] {e['name']} ({e['type']}): {f}{s}")
    return "\n".join(lines) or "(정전 없음)"


def fuel_table(idx, statuses=("canon", "draft")):
    return "\n".join(f"- [{e['id']}] {e['name']} ({e['type']}, {e['status']}): " +
                     "; ".join(f"{k}={val}" for k, val in e["fields"].items())
                     for e in idx["entities"] if e["status"] in statuses) or "(개체 없음)"


def roster(idx):
    return "\n".join(f"- {e['id']} | {e['name']} | {e['type']} | {e['status']}" for e in idx["entities"]) or "(없음)"


# ───────────────────────── 엔진 (백엔드 공통) ─────────────────────────

class BudgetExceeded(llm.LLMError):
    pass


class Engine:
    def __init__(self, vault, backend=None, settings=None, log=None, max_usd=None):
        self.v = Path(vault)
        self.s = settings or load_settings()
        if backend is None or isinstance(backend, str):
            self.kind = backend or self.s["backend"]
            self.b = llm.make_backend(self.kind, ROOT, self.s.get("claude_path") or None)
        else:  # 백엔드 객체 직접 주입 (테스트용)
            self.b, self.kind = backend, backend.name
        if self.kind == "cli" and not self.b.auth_status().get("loggedIn"):
            raise llm.LLMError("구독 로그인이 필요하다. PowerShell 에서 `claude auth login` 을 실행한 뒤 다시 시도한다.")
        self.log = log or Log()
        self.usage = llm.Usage()
        self.max_usd = max_usd if max_usd is not None else self.s.get("max_usd")
        self.calls = 0  # 실제로 백엔드에 낸 호출 수

    def role(self, r):
        c = self.s["roles"][r]
        return c["model"], (c.get("effort") or None)

    def call(self, role, system, context, user, schema, max_tokens=16000, retries=1):
        model, effort = self.role(role)
        for attempt in range(retries + 1):
            self.check_budget()
            try:
                self.calls += 1
                data, u = self.b.call(model, effort, system, context, user, schema, max_tokens)
                self.usage.add(model, u)
                return data
            except (llm.LLMError, json.JSONDecodeError) as e:
                if attempt == retries:
                    raise
                self.log(f"  재시도 ({role}): {e}")

    def check_budget(self):
        """--max-usd: 누적(API 환산) 비용이 상한에 닿으면 새 호출을 내지 않는다. 병렬 호출도 이 검사를 거친다.
        ponytail: 이미 나간 호출은 끝까지 돈다 — 상한을 최대 '동시 실행 수 × 호출 1건' 만큼 넘을 수 있다."""
        if self.max_usd and self.usage.total_cost() >= float(self.max_usd):
            raise BudgetExceeded(f"비용 상한 ${self.max_usd} 도달 (누적 ${self.usage.total_cost()}) — 새 호출을 멈췄다")

    def workers(self):
        return int(self.s["concurrency"].get(self.kind, 6))


# ── 기법 A+B: 스키마 강제 + 실존 앵커 이식 ──

EXPAND_SYS = """너는 가공 세계관(TRPG·소설) 설정 증식 엔진이다. 정답이 없는 가공 개체의 빈칸을 채운다.
규칙:
1. 스키마의 모든 필드를 스키마 순서대로 채운다. '미정'·'TBD'·'추후 결정'·'불명' 같은 회피 답은 금지다. 모르면 지어낸다. 자신이 없으면 confidence 를 low 로 둔다.
2. 답은 한 줄로 구체적으로 쓴다. 숫자·연도·규모·고유명사를 쓴다. 형용사만으로 답하지 않는다.
3. 연료 필드: 다른 문서와 대조할 수 있는 숫자·연도·규모·소속으로 쓴다. 이 값들이 모순 탐지의 재료다.
4. 파생 필드: 반드시 이름 있는 다른 개체(사람·자리·조직·장소·문서·사건)를 부른다. 기존 개체 목록에 있으면 그 이름을 쓰고 links 에 그 id 를 넣는다. 없으면 새로 지어내고 derived 에 올린다(이름·유형·이유).
5. 실존 앵커 하나를 고른다(지정되면 그것). 그 지식 뭉치(친족 호칭, 의례 순서, 문서 양식, 도량형, 계절 노동 주기, 금기 목록, 계급 구조)를 통째로 끌어와 채운다. 그 다음 1~2개 항목을 의도적으로 뒤집는다. 뒤집은 내용을 flipped 에 쓴다. 뒤집기가 새 제도·새 갈등·새 개체를 낳게 한다.
6. 앵커의 실존 지명·민족명·종교명·인물명은 anchor 필드에만 쓴다. 필드 값·서술 본문에는 절대 쓰지 않는다.
7. 정전 블록의 사실과 모순되면 안 된다. 정전이 이긴다.
8. narrative: 질감 필드를 원료로 쓴 3~6단락 산문. 단락은 빈 줄로 나눈다.
9. 고유명사는 세계 안의 말처럼 짓는다. 필요하면 한자를 병기한다.
10. id 는 이름을 로마자로 옮긴 영문 소문자 kebab-case (예: kestrel-hold)."""

EXPAND_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["id", "name", "tier", "anchor", "flipped", "confidence", "links", "fields", "narrative", "derived"],
    "properties": {
        "id": {"type": "string"}, "name": {"type": "string"},
        "tier": {"type": "integer", "enum": [1, 2, 3]},
        "anchor": {"type": "string"}, "flipped": {"type": "string"},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "links": {"type": "array", "items": {"type": "string"}},
        "fields": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["key", "value", "tag", "source"],
            "properties": {"key": {"type": "string"}, "value": {"type": "string"},
                           "tag": {"type": "string", "enum": TAGS},
                           "source": {"type": "string", "enum": ["given", "생성"]}}}},
        "narrative": {"type": "string"},
        "derived": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "type", "why"],
            "properties": {"name": {"type": "string"}, "type": {"type": "string", "enum": TYPES},
                           "why": {"type": "string"}}}},
    },
}


def expand_prompt(v, idx, seed, sch):
    given = seed.get("given") or {}
    fl = "\n".join(f"{i + 1}. [{f['tag']}] {f['q']}" for i, f in enumerate(sch["fields"]))
    return f"""## 개체 씨앗
- 이름: {seed.get('name') or '(지어라)'}
- 유형: {seed['type']} — {sch.get('description', '')}
- 사용자가 준 값(given, 그대로 쓰고 source=given): {json.dumps(given, ensure_ascii=False) if given else '(없음)'}
- 메모: {seed.get('notes') or '(없음)'}
- 지정 앵커: {seed.get('anchor') or '(네가 고른다)'}

## 스키마 ({len(sch['fields'])}개 — fields 배열은 이 순서로 정확히 {len(sch['fields'])}개. key 는 표에 쓸 2~8자 짧은 이름)
{fl}

## 정전 고정 블록 (절대 모순 금지)
{canon_block(v, idx)}

## 기존 개체 목록 (id | 이름 | 유형 | 상태)
{roster(idx)}"""


def expand_defects(data, sch):
    warn = []
    if len(data["fields"]) != len(sch["fields"]):
        warn.append(f"필드 수 {len(data['fields'])}/{len(sch['fields'])}")
    ev = [f["key"] for f in data["fields"] if EVASIONS.match(str(f["value"]).strip())]
    if ev:
        warn.append("회피 답: " + ", ".join(ev))
    return warn


def expand_generate(eng, seed, idx):
    """필드 수가 스키마와 다르거나 회피어가 있으면 한 번 다시 생성한다. 그래도 틀리면 data['defect'] 를 붙인다."""
    sch = load_schema(eng.v, seed["type"])
    prompt = expand_prompt(eng.v, idx, seed, sch)
    data = eng.call("expand", EXPAND_SYS, "", prompt, EXPAND_SCHEMA)
    warn = expand_defects(data, sch)
    if warn:
        eng.log(f"  재생성 ({seed.get('name') or seed['type']}): {'; '.join(warn)}")
        data = eng.call("expand", EXPAND_SYS, "", prompt + "\n\n## 직전 응답의 결함 (반드시 고친다)\n- "
                        + "\n- ".join(warn), EXPAND_SCHEMA)
        warn = expand_defects(data, sch)
        if warn:
            data["defect"] = warn
    return data, warn


def expand_save(v, seed, data, origin=None):
    """생성 결과를 draft/<slug>.md 로 쓴다. 반환: id."""
    with WRITE_LOCK:
        idx = read_index(v)
        taken = {e["id"] for e in idx["entities"]}
        eid = slugify(data.get("id") or data.get("name"), taken)
        valid = taken
        meta = {"id": eid, "name": data["name"], "type": seed["type"], "status": "draft", "tier": data["tier"],
                "anchor": f"{data['anchor']} ({data['flipped']})" if data.get("flipped") else data["anchor"],
                "by": "schema-fill+anchor-graft", "generated": today(),
                "links": [l for l in data["links"] if l in valid and l != eid], "tension": [],
                "confidence": data["confidence"]}
        if origin:
            meta["origin"] = origin
        if data.get("defect"):
            meta["defect"] = data["defect"]  # 재생성해도 남은 결함. 승격 때 경고한다
        extra = {}
        if data.get("derived"):
            extra["파생 후보"] = "\n".join(f"- {d['name']} ({d['type']}): {d['why']}" for d in data["derived"])
        wr(Path(v) / "draft" / f"{eid}.md", render_md(meta, data["fields"], data["narrative"], [], extra))
        rebuild_index(v)
        return eid


def expand_many(eng, seeds):
    """여러 씨앗을 병렬 생성하고 순서대로 저장한다. 반환: [(seed, id, derived)]."""
    idx = read_index(eng.v)
    out = []

    def gen(seed):
        try:
            return seed, *expand_generate(eng, seed, idx), None
        except Exception as e:  # noqa: BLE001 — 한 씨앗 실패가 배치를 멈추지 않게
            return seed, None, [], e

    with ThreadPoolExecutor(max_workers=eng.workers()) as ex:
        for seed, data, warn, err in ex.map(gen, seeds):
            if err:
                eng.log(f"  ✗ {seed.get('name') or seed['type']}: {err}")
                continue
            eid = expand_save(eng.v, seed, data, seed.get("origin"))
            eng.log(f"  + {eid} ({data['name']}, {seed['type']})" + (f"  ⚠ {'; '.join(warn)}" if warn else ""))
            out.append((seed, eid, data.get("derived", [])))
    return out


# ── 기법 C: 모순 화해 ──

DEVICES = """| 충돌 | 1순위 화해 장치 | 파생되는 새 개체 |
| 숫자 불일치 (인구·연대·거리) | 역법 또는 도량형 개정 | 개정을 집행한 관청, 개정 반대파 |
| 같은 인물의 상충 행적 | 명칭 계승 — 이름이 실은 직위였음 | 역대 계승자 명부, 계승 심사 절차 |
| 권위 주장 중복 | 분열 / 이단 — 양쪽이 각자 정통 주장 | 분열 시점의 사건, 파벌 둘 |
| 용어·지명 불일치 | 오역 / 필사 오류 — 원본이 다른 언어 | 원본 문서, 그 필사자, 사어(死語) |
| 지리 모순 | 은폐 / 개작 — 한쪽이 기록을 고쳤음 | 개작 지시자, 원본을 숨긴 장소 |"""

CONTRA_SYS = f"""너는 가공 세계관의 모순 화해 담당이다. 텍스트가 아니라 구조를 만든다.
절차:
1. 연료 필드 색인을 대조해 충돌 쌍을 찾는다. 충돌이 없으면 두 개체의 연료 값 사이에 긴장을 일부러 만든다.
2. 두 주장을 둘 다 사실로 확정한다. 어느 쪽도 버리지 않는다.
3. 둘이 동시에 성립하는 중간 계층(device)을 발명한다.
4. 화해 결과로 새 개체가 나온다. spawn 에 1~2개를 올린다(이름·유형·이유).
5. 모순을 남기는 편이 세션 소재로 더 재미있으면 decision=keep 으로 두고 variants 에 두 판본(영문 소문자 variant 이름 + 요약)을 쓴다. 사람이 판단해야 하면 decision=open.
충돌 유형과 화해 우선순위:
{DEVICES}
금지: 정전(canon) 개체의 값은 바꾸지 않는다. 정전과 미확정이 충돌하면 미확정이 진다 — canon_conflict=true 로 표시하고 draft 쪽을 장치로 설명한다.
claims 는 정확히 두 개의 짧은 주장 문장. entities 는 색인에 있는 id 만 쓴다. 실존 지명·민족명·종교명은 쓰지 않는다."""

CONTRA_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["tensions"],
    "properties": {"tensions": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["ref", "claims", "entities", "kind", "canon_conflict", "decision", "device", "explanation",
                     "spawn", "variants"],
        "properties": {
            "ref": {"type": "string"}, "claims": {"type": "array", "items": {"type": "string"}},
            "entities": {"type": "array", "items": {"type": "string"}},
            "kind": {"type": "string", "enum": ["숫자 불일치", "상충 행적", "권위 중복", "용어 불일치", "지리 모순", "기타"]},
            "canon_conflict": {"type": "boolean"},
            "decision": {"type": "string", "enum": ["reconcile", "keep", "open"]},
            "device": {"type": "string"}, "explanation": {"type": "string"},
            "spawn": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["name", "type", "why"],
                "properties": {"name": {"type": "string"}, "type": {"type": "string", "enum": TYPES},
                               "why": {"type": "string"}}}},
            "variants": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["variant", "summary"],
                "properties": {"variant": {"type": "string"}, "summary": {"type": "string"}}}},
        }}}},
}


def next_tid(idx):
    n = max([int(t["id"][2:]) for t in idx["tensions"] if re.fullmatch(r"T-\d+", t["id"])] + [0])
    return f"T-{n + 1:03d}"


def contradict(eng, focus=None, max_new=3, refs=None, force=None):
    """기법 C. focus: 우선 대조할 id. refs: 다시 처리할 기존 tension id. force: 'reconcile'|'keep'.
    반환: {"tensions": [id...], "spawned": [id...], "canon_conflicts": n}"""
    idx = read_index(eng.v)
    ids = {e["id"] for e in idx["entities"]}
    if len(ids) < 2:
        eng.log("  모순 대조 생략: 개체가 2개 미만")
        return {"tensions": [], "spawned": [], "canon_conflicts": 0}
    open_t = [t for t in idx["tensions"] if t["status"] == "open"]
    ref_t = [t for t in idx["tensions"] if t["id"] in (refs or [])]
    task = (f"기존 모순 {', '.join(t['id'] for t in ref_t)} 를 처리한다. 각 항목의 ref 에 그 id 를 쓴다."
            + (f" decision 은 반드시 {force}." if force else "")) if ref_t else \
        (f"새 모순을 최대 {max_new}개 찾거나 만든다. ref 는 빈 문자열. "
         + (f"다음 개체를 우선 대조한다: {', '.join(focus)}. " if focus else "")
         + "이미 기록된 모순과 같은 쌍은 다시 내지 않는다.")
    user = f"""## 작업
{task}

## 연료 필드 색인 (정전·미확정)
{fuel_table(idx)}

## 이미 기록된 모순
{json.dumps([{k: t[k] for k in ('id', 'claims', 'entities', 'status', 'device')} for t in (ref_t or idx['tensions'])], ensure_ascii=False)}

## 미해결(open) 모순 수: {len(open_t)}"""
    data = eng.call("contradict", CONTRA_SYS, "", user, CONTRA_SCHEMA)
    made, spawned_all, derived_all, cc = [], [], [], 0
    for t in data["tensions"]:
        ents = [e for e in t["entities"] if e in ids]
        if not ents:
            continue
        cc += bool(t["canon_conflict"])
        decision = force or t["decision"]
        status = {"reconcile": "resolved", "keep": "kept", "open": "open"}[decision]
        with WRITE_LOCK:
            idx = read_index(eng.v)
            rec = next((x for x in idx["tensions"] if x["id"] == t["ref"]), None)
            if rec is None:
                rec = {"id": next_tid(idx), "claims": t["claims"][:2], "entities": ents, "status": status,
                       "device": None, "spawned": []}
                idx["tensions"].append(rec)
            rec.update({"status": status, "device": t["device"] if decision == "reconcile" else rec.get("device"),
                        "kind": t["kind"], "explanation": t["explanation"], "canon_conflict": t["canon_conflict"]})
            write_index(eng.v, idx)
        tid = rec["id"]
        made.append(tid)
        eng.log(f"  ⚡ {tid} [{t['kind']}] {' ↔ '.join(t['claims'][:2])} → {status}"
                + (f" ({t['device']})" if decision == "reconcile" else "") + (" ⚠정전 충돌" if t["canon_conflict"] else ""))
        for eid in ents:
            def mark(d, tid=tid, st=status, cl=t["claims"]):
                d["meta"]["tension"] = list(dict.fromkeys(list(d["meta"].get("tension") or []) + [tid]))
                line = f"{tid}: {' ↔ '.join(cl[:2])} → 화해 대기"
                if st == "open" and line not in d["unresolved"]:
                    d["unresolved"].append(line)
                if st != "open":
                    d["unresolved"] = [u for u in d["unresolved"] if not u.startswith(tid + ":")]
            with WRITE_LOCK:
                update_draft(eng.v, eid, mark)
        if decision == "keep":
            write_apocrypha(eng.v, tid, ents, t)
        if decision == "reconcile" and t["spawn"]:
            seeds = [{"name": s["name"], "type": s["type"], "origin": tid,
                      "notes": f"모순 {tid} 화해({t['device']})에서 파생: {s['why']}. 배경: {t['explanation']}"}
                     for s in t["spawn"][:2]]
            res = expand_many(eng, seeds)
            got = [eid for _, eid, _ in res]
            derived_all += [(eid, der) for _, eid, der in res]
            with WRITE_LOCK:
                idx = read_index(eng.v)
                for x in idx["tensions"]:
                    if x["id"] == tid:
                        x["spawned"] = list(dict.fromkeys(x.get("spawned", []) + got))
                write_index(eng.v, idx)
            spawned_all += got
    with WRITE_LOCK:
        rebuild_index(eng.v)
    return {"tensions": made, "spawned": spawned_all, "derived": derived_all, "canon_conflicts": cc}


def write_apocrypha(v, tid, ents, t):
    base = next((e for e in ents if find_entity(v, e)[0] == "draft"), ents[0])
    _, _, src = find_entity(v, base)
    for var in t["variants"][:2]:
        vid = f"{base}--{slugify(var['variant'])}"
        meta = dict(src["meta"]) if src else {"id": base, "name": base, "type": ""}
        meta.update({"id": vid, "name": f"{meta.get('name', base)} ({var['variant']})", "status": "apocrypha",
                     "tension": [tid], "by": "contradiction", "generated": today(), "origin": tid})
        with WRITE_LOCK:
            wr(Path(v) / "apocrypha" / f"{vid}.md",
               render_md(meta, src["fields"] if src else [], var["summary"], [],
                         {"이설 근거": f"{tid}: {' ↔ '.join(t['claims'][:2])}\n\n{t['explanation']}"}))


# ── 모드: 대화형(single) · 배치(batch) ──

def run_single(eng, seed):
    eng.log(f"대화형: {seed.get('name') or '(이름 생성)'} ({seed['type']})")
    res = expand_many(eng, [seed])
    if not res:
        raise RuntimeError("생성 실패")
    _, eid, derived = res[0]
    c = contradict(eng, focus=[eid], max_new=2)
    _, _, d = find_entity(eng.v, eid)
    return {"id": eid, "fields": d["fields"], "narrative": d["narrative"], "meta": d["meta"],
            "tensions": c["tensions"], "spawned": c["spawned"], "derived": derived,
            "usage": eng.usage.to_dict()}


def parse_seeds(text):
    """한 줄에 하나: `이름 | 유형 | 메모`. 유형이 없으면 place."""
    seeds = []
    for line in text.splitlines():
        line = line.strip().lstrip("-").strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        typ = parts[1] if len(parts) > 1 and parts[1] else "place"
        seeds.append({"name": parts[0], "type": typ, "notes": parts[2] if len(parts) > 2 else ""})
    return seeds


def run_batch(eng, seeds, rounds=3):
    if rounds > 3:
        raise ValueError("배치는 3라운드에서 멈춘다. 4라운드부터는 사람이 검토할 수 없는 양이 되고 "
                         "모순 정리 비용이 늘린 분량보다 커진다.")
    prio = {"practice": 0, "event": 1}
    queue = sorted(seeds, key=lambda s: prio.get(s["type"], 2))
    new_ids, t_all, cc = [], [], 0
    for r in range(1, rounds + 1):
        if not queue:
            eng.log(f"라운드 {r}: 확장할 후보 없음 — 종료")
            break
        eng.log(f"라운드 {r}: {len(queue)}개 확장 (기법 A+B)")
        res = expand_many(eng, queue)
        ids = [eid for _, eid, _ in res]
        eng.log(f"라운드 {r}: 모순 대조 (기법 C)")
        c = contradict(eng, focus=ids, max_new=max(1, math.ceil(len(ids) / 2)))
        t_all += c["tensions"]
        cc += c["canon_conflicts"]
        new_ids += ids + c["spawned"]
        names = {e["name"] for e in read_index(eng.v)["entities"]}
        cand, seen = [], set()
        for eid, der in [(eid, der) for _, eid, der in res] + c.get("derived", []):  # 화해 파생 개체의 파생 후보도 다음 라운드로
            for d in der:
                if d["name"] not in names and d["name"] not in seen:
                    seen.add(d["name"])
                    cand.append({"name": d["name"], "type": d["type"], "notes": d["why"], "origin": eid})
        queue = sorted(cand, key=lambda s: prio.get(s["type"], 2))[:max(2, len(ids))]  # 라운드당 약 1.5~2배
    return batch_report(eng, len(seeds), new_ids, t_all, cc, r)


def batch_report(eng, n_seeds, new_ids, t_ids, cc, rounds):
    idx = read_index(eng.v)
    open_t = [t["id"] for t in idx["tensions"] if t["status"] == "open"]
    ent = {e["id"]: e for e in idx["entities"]}
    rec = [i for i in new_ids if i in ent and ent[i]["tier"] == 1 and not ent[i]["tension"]]
    review = [f"{t['id']}" + (f" ({t.get('kind')})" if t.get("kind") else "")
              for t in idx["tensions"] if t["id"] in t_ids and t["status"] == "open"]
    text = (f"라운드 {rounds} 완료\n"
            f"  신규 개체    {len(new_ids)} (씨앗 {n_seeds} → 파생 {max(0, len(new_ids) - n_seeds)})\n"
            f"  미해결 모순  {len(open_t)}\n"
            f"  정전 충돌    {cc}" + ("  ← 먼저 처리 필요" if cc else "") + "\n\n"
            f"승격 추천 (tier 1, 모순 없음): {', '.join(rec) or '없음'}\n"
            f"검토 필요:   {', '.join(review) or '없음'}")
    eng.log(text)
    return {"report": text, "new": new_ids, "tensions": t_ids, "usage": eng.usage.to_dict()}


# ───────────────────────── 브레인스토밍 모드 (Part B) ─────────────────────────

def lens_short(lens):
    return re.split(r"[·\s/]", lens)[0]


def cat_short(cat):
    return cat.replace(" ", "")


def lens_file(cat, lens):
    return f"{cat}--{lens}.jsonl".replace("/", "_")


def new_run_id(v):
    base = Path(v) / "brainstorm"
    for ch in string.ascii_lowercase:
        rid = f"{today()}-{ch}"
        if not (base / rid).exists():
            return rid
    raise RuntimeError("오늘 실행 id 소진")


def build_context(v):
    """모든 하위 에이전트 공통 입력: scenario.md 원문 + 정전(이름·연료·한 줄 요약) + 미정전 이름 목록."""
    v = Path(v)
    idx = read_index(v)
    sc = rd(v / "scenario.md") if (v / "scenario.md").exists() else "(scenario.md 없음)"
    drafts = "\n".join(f"- {e['id']} | {e['name']} | {e['type']}" for e in idx["entities"]
                       if e["status"] != "canon") or "(없음)"
    ids = [e["id"] for e in idx["entities"]] + ["scenario"]
    return f"""# 브레인스토밍 컨텍스트

## 1. 시나리오 개요 (scenario.md)
{sc.strip()}

## 2. 정전 개체 (id · 이름 · 연료 필드 · 한 줄 요약) — 모순 금지
{canon_block(v, idx, summaries=True)}

## 3. 미정전 개체 (id | 이름 | 유형)
{drafts}

## 4. involves 에 쓸 수 있는 id
{', '.join(ids)}
(`scenario` = 특정 개체가 아니라 시나리오 개요 자체를 쓰는 경우)
""", ids


def bs_prepare(v, cats=None, per_lens=None, lenses=None, backend="cli", log=print):
    """B0. 실행 폴더·config.yaml·context.md 를 만든다. 60k 토큰 초과 시 중단."""
    v = Path(v).resolve()  # 하위 에이전트에 넘길 경로는 절대경로여야 한다
    lz = load_yaml(v / "brainstorm" / "lenses.yaml")
    rid = new_run_id(v)
    rdir = v / "brainstorm" / rid
    chosen = [c for c in lz["categories"] if not cats or c["name"] in cats]
    if lenses:  # 검증용: 특정 렌즈만 ("부문:렌즈" 목록)
        chosen = [{**c, "lenses": [l for l in c["lenses"] if f"{c['name']}:{l}" in lenses]} for c in chosen]
        chosen = [c for c in chosen if c["lenses"]]
    if not chosen:
        raise ValueError("선택된 부문·렌즈가 없다")
    ctx, ids = build_context(v)
    tok = est_tokens(ctx)
    if tok > CONTEXT_MAX_TOKENS:
        raise ValueError(f"context.md 추정 {tok} 토큰 > 상한 {CONTEXT_MAX_TOKENS}. 정전 요약을 줄이고 다시 실행한다.")
    s = load_settings()
    cfg = {"run_id": rid, "created": today(), "backend": backend,
           "per_lens": int(per_lens or lz.get("per_lens", 20)),
           "anchored_min": min(int(lz.get("anchored_min", 5)), math.ceil(int(per_lens or lz.get("per_lens", 20)) / 4)),
           "top_n": int(lz.get("top_n", 15)), "wild_n": int(lz.get("wild_n", 2)), "wild_min": int(lz.get("wild_min", 8)), "skeletons": int(lz.get("skeletons", 5)),
           "categories": chosen, "models": {k: s["roles"][k] for k in ("brainstorm", "review", "combine")},
           "inputs": ["scenario.md"] + [e["path"] for e in read_index(v)["entities"] if e["status"] == "canon"],
           "context_tokens_est": tok, "valid_ids": ids}
    wr(rdir / "config.yaml", dump_yaml(cfg))
    wr(rdir / "context.md", ctx)
    for d in ("raw", "review"):
        (rdir / d).mkdir(parents=True, exist_ok=True)
    log(f"B0 준비: {rid} — 부문 {len(chosen)}, 렌즈 {sum(len(c['lenses']) for c in chosen)}, "
        f"context.md 추정 {tok} 토큰")
    return rdir


def bs_tasks(rdir):
    """발산 작업 목록 — 스킬 모드에서 하위 에이전트에 넘길 지시 재료."""
    rdir = Path(rdir)
    cfg = load_yaml(rdir / "config.yaml")
    v = rdir.parent.parent
    anchors = load_yaml(v / "brainstorm" / "anchors.yaml").get("anchors", [])
    idx = read_index(v)
    open_t = [t for t in idx["tensions"] if t["status"] == "open"]
    rng = random.Random(cfg["run_id"])
    tasks = []
    for c in cfg["categories"]:
        for lens in c["lenses"]:
            tasks.append({
                "cat": c["name"], "lens": lens, "n": cfg["per_lens"], "anchor": rng.choice(anchors) if anchors else "",
                "anchored_min": cfg["anchored_min"], "banned": c.get("banned", []),
                "id_prefix": f"{cat_short(c['name'])}-{lens_short(lens)}-",
                "out": (rdir / "raw" / lens_file(c["name"], lens)).as_posix(),
                "tensions": [{k: t[k] for k in ("id", "claims", "entities")} for t in open_t]
                if "모순" in lens else []})
    return tasks


BS_SYS = """너는 TRPG 시나리오 아이디어 발산 담당이다. 양과 다양성이 목표다. 서로 다른 핵심 갈등을 가진 아이디어를 낸다.
규칙:
- title 20자 이내, pitch 2문장 이내. 짧게.
- involves: 컨텍스트 4절의 id 만 쓴다. 최소 1개. 설정에 묶이지 않은 일반론은 금지.
- pc_hook: PC 가 개입·선택할 지점 한 문장.
- new: 이 아이디어에 필요한 새 개체 이름(없으면 빈 배열).
- anchor_used: 주어진 실존 앵커의 제도·관습 1개를 빌려 와 1개를 뒤집었으면 true. 앵커의 실존 지명·민족명·종교명은 본문에 쓰지 않는다.
- 금지 목록의 상투 전개는 쓰지 않는다. 같은 렌즈 안에서 같은 갈등 구조를 반복하지 않는다.
- 정전과 모순되는 아이디어는 내지 않는다."""

BS_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ideas"],
             "properties": {"ideas": {"type": "array", "items": {
                 "type": "object", "additionalProperties": False,
                 "required": ["title", "pitch", "involves", "pc_hook", "new", "anchor_used"],
                 "properties": {"title": {"type": "string"}, "pitch": {"type": "string"},
                                "involves": {"type": "array", "items": {"type": "string"}},
                                "pc_hook": {"type": "string"},
                                "new": {"type": "array", "items": {"type": "string"}},
                                "anchor_used": {"type": "boolean"}}}}}}


def bs_task_prompt(t):
    s = (f"부문: {t['cat']} / 렌즈: {t['lens']} / 정확히 {t['n']}개\n"
         f"실존 앵커: {t['anchor']} — 이 앵커의 제도·관습을 1개 빌려 와 1개를 뒤집은 아이디어를 "
         f"{t['n']}개 중 최소 {t['anchored_min']}개 포함한다.\n"
         f"상투 전개 금지 목록: {' / '.join(t['banned'])}")
    if t["tensions"]:
        s += "\n미해결 모순(이 렌즈의 재료 — 이 모순을 누군가 알고 이용하는 음모로 만든다):\n" + \
             "\n".join(f"- {x['id']}: {' ↔ '.join(x['claims'])} ({', '.join(x['entities'])})" for x in t["tensions"])
    return s


def write_ideas(t, ideas):
    lines = []
    for i, it in enumerate(ideas[:t["n"]], 1):
        rec = {**it, "id": f"{t['id_prefix']}{i:03d}", "cat": t["cat"], "lens": t["lens"]}
        lines.append(json.dumps(rec, ensure_ascii=False))
    wr(t["out"], "\n".join(lines) + "\n")
    return len(lines)


def validate_lens(path, t, valid_ids):
    """B2: JSON 파싱·개수·involves 유효성·id 형식. 반환 (통과?, 문제 목록, 유효 개수)."""
    p = Path(path)
    if not p.exists():
        return False, ["파일 없음"], 0
    errs, ok, seen = [], 0, set()
    lines = [l for l in rd(p).splitlines() if l.strip()]
    for n, line in enumerate(lines, 1):
        try:
            r = json.loads(line)
        except json.JSONDecodeError as e:
            errs.append(f"{n}행 JSON 오류: {e}")
            continue
        miss = [k for k in ("id", "cat", "lens", "title", "pitch", "involves", "pc_hook", "new", "anchor_used")
                if k not in r]
        bad = [i for i in r.get("involves", []) if i not in valid_ids]
        if miss:
            errs.append(f"{n}행 필드 누락: {miss}")
        elif not r["involves"] or bad:
            errs.append(f"{n}행 involves 무효: {bad or '빈 배열'}")
        elif not re.fullmatch(re.escape(t["id_prefix"]) + r"\d{3}", str(r["id"])) or r["id"] in seen:
            errs.append(f"{n}행 id 형식/중복: {r['id']}")
        else:
            ok += 1
            seen.add(r["id"])
            if len(r["title"]) > 20:
                errs.append(f"{n}행 경고: title {len(r['title'])}자 (20자 초과)")
    hard = [e for e in errs if "경고" not in e]
    if ok != t["n"]:
        hard.append(f"유효 {ok}/{t['n']}")
    return not hard, errs + ([f"유효 {ok}/{t['n']}"] if ok != t["n"] else []), ok


def bs_validate(rdir):
    rdir = Path(rdir)
    cfg = load_yaml(rdir / "config.yaml")
    res = []
    for t in bs_tasks(rdir):
        ok, errs, n = validate_lens(t["out"], t, set(cfg["valid_ids"]))
        res.append({"cat": t["cat"], "lens": t["lens"], "ok": ok, "valid": n, "errors": errs[:8]})
    return res


def warm_then_parallel(eng, items, fn, done, cap=None):
    """첫 호출을 먼저 끝내 프롬프트 캐시(context.md)를 써 두고 나머지를 병렬로 돌린다.
    동시에 쏘면 전부 캐시 쓰기만 하고 읽기는 0이 된다 (2026-11-10 실측: 4건 동시 → cache_read 0)."""
    if not items:
        return
    first, rest = items[0], items[1:]
    done(first, lambda: fn(first))
    with ThreadPoolExecutor(max_workers=min(cap or 99, eng.workers())) as ex:
        futs = [(it, ex.submit(fn, it)) for it in rest]
        for it, f in futs:
            done(it, f.result)


def bs_diverge(eng, rdir, use_batch=False):
    """B1+B2. 렌즈별 호출 → raw/*.jsonl. 검증 실패한 렌즈만 1회 재실행."""
    rdir = Path(rdir)
    cfg = load_yaml(rdir / "config.yaml")
    ctx = rd(rdir / "context.md")
    valid = set(cfg["valid_ids"])
    tasks = bs_tasks(rdir)

    def clean(t, ideas):
        for it in ideas:  # 무효 id 는 떼어 내고, 남는 게 없으면 B2 에서 걸린다
            it["involves"] = [i for i in it.get("involves", []) if i in valid]
        return [it for it in ideas if it["involves"]]

    def one(t):
        data = eng.call("brainstorm", BS_SYS, ctx, bs_task_prompt(t), BS_SCHEMA, max_tokens=16000)
        return write_ideas(t, clean(t, data["ideas"]))

    for attempt in (1, 2):
        todo = [t for t in tasks if not validate_lens(t["out"], t, valid)[0]]
        if not todo:
            break
        eng.log(f"B1 발산 {'(재실행)' if attempt == 2 else ''}: {len(todo)}개 렌즈 × {cfg['per_lens']}개")
        if use_batch and eng.b.supports_batch:
            model, effort = eng.role("brainstorm")
            items = [(f"t{i}", dict(model=model, effort=effort, system=BS_SYS, context=ctx, user=bs_task_prompt(t),
                                    schema=BS_SCHEMA, max_tokens=16000)) for i, t in enumerate(todo)]
            eng.check_budget()
            out = eng.b.batch(items, log=eng.log)
            for i, t in enumerate(todo):
                r = out.get(f"t{i}")
                if isinstance(r, Exception) or r is None:
                    eng.log(f"  ✗ {t['cat']}›{t['lens']}: {r}")
                    continue
                eng.usage.add(model, r[1], batch=True)
                eng.log(f"  OK {write_ideas(t, clean(t, r[0]['ideas']))}  {t['cat']}›{t['lens']}")
        else:
            # ponytail: 부문별 6개씩 파도식이 아니라 동시 실행 한도(workers)로 흘려보낸다 — 효과는 같다.
            def done(t, f):
                try:
                    eng.log(f"  OK {f()}  {t['cat']}›{t['lens']}")
                except Exception as e:  # noqa: BLE001
                    eng.log(f"  ✗ {t['cat']}›{t['lens']}: {e}")
            warm_then_parallel(eng, todo, one, done)
    val = bs_validate(rdir)
    bad = [x for x in val if not x["ok"]]
    eng.log(f"B2 검증: 렌즈 {len(val) - len(bad)}/{len(val)} 통과" +
            ("" if not bad else " — 실패: " + ", ".join(f"{x['cat']}›{x['lens']}({x['valid']})" for x in bad)))
    return val


def load_ideas(rdir, cat=None):
    out = []
    for p in sorted((Path(rdir) / "raw").glob("*.jsonl")):
        for line in rd(p).splitlines():
            if line.strip():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not cat or r.get("cat") == cat:
                    out.append(r)
    return out


REVIEW_SYS = """너는 TRPG 시나리오 아이디어 부문 검토 담당이다. 기준이 정해진 작업이다. 기준대로 판정한다.
1. 군집화: 같은 핵심 갈등이면 한 군집. 모든 아이디어는 정확히 한 군집에 속한다. 군집마다 대표(rep) 1개.
2. 점수: 군집 대표만 매긴다. 4항목 각 1~5점, 합계 20점.
   novel(참신성) / bind(설정 결속: 기존 개체를 얼마나 쓰는가) / play(플레이성: PC 가 개입·선택할 여지) / spawn(파생력: 새 개체·모순을 낳는가). total 은 네 점수의 합.
   1~5 를 고르게 쓴다. 모든 대표에 3~4점만 주지 않는다. novel 5 는 입력 아이디어·정전 어디에도 비슷한 것이 없을 때만 준다.
   note 에는 가장 비슷한 기존 개체나 아이디어 id 를 쓴다 (없으면 '유사 없음').
3. 모순 검사: 정전과 충돌하면 rejected 에 넣고 reason 에 '정전 충돌: <개체 id> <무엇과>' 를 쓴다. 정전이 이긴다.
   미확정(draft) 개체와 충돌하면 탈락시키지 않는다. tension_candidates 에 기록한다 (claims 두 개, entities, from=아이디어 id).
4. 선별: top 에 total 상위 대표 id 를 군집 수의 절반(올림)만큼, 지정 개수 이내로, 높은 순으로. rejected 는 top 에 넣지 않는다.
note 는 한 줄. id 는 입력에 있는 것만 쓴다."""

REVIEW_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["clusters", "scored", "rejected", "tension_candidates", "top"],
    "properties": {
        "clusters": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["cid", "label", "members", "rep"],
            "properties": {"cid": {"type": "string"}, "label": {"type": "string"},
                           "members": {"type": "array", "items": {"type": "string"}}, "rep": {"type": "string"}}}},
        "scored": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "novel", "bind", "play", "spawn", "total", "note"],
            "properties": {"id": {"type": "string"}, "novel": {"type": "integer"}, "bind": {"type": "integer"},
                           "play": {"type": "integer"}, "spawn": {"type": "integer"},
                           "total": {"type": "integer"}, "note": {"type": "string"}}}},
        "rejected": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "reason"],
            "properties": {"id": {"type": "string"}, "reason": {"type": "string"}}}},
        "tension_candidates": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["claims", "entities", "from"],
            "properties": {"claims": {"type": "array", "items": {"type": "string"}},
                           "entities": {"type": "array", "items": {"type": "string"}}, "from": {"type": "string"}}}},
        "top": {"type": "array", "items": {"type": "string"}},
    },
}


def idea_line(r):
    return (f"{r['id']} | {r['title']} | {r['pitch']} | involves={','.join(r['involves'])} | "
            f"new={','.join(r.get('new', []))} | anchor={'Y' if r.get('anchor_used') else 'N'}")


def review_prompt(v, cat, ideas, top_n):
    idx = read_index(v)
    return f"""부문: {cat} / 아이디어 {len(ideas)}개 / 상위 {top_n}개 선별

## 정전 연료 필드 (충돌 → 탈락)
{fuel_table(idx, ('canon',))}

## 미확정 연료 필드 (충돌 → 모순 후보)
{fuel_table(idx, ('draft',))}

## 아이디어 (id | 제목 | 요약 | 관련 개체 | 새 개체 | 앵커)
""" + "\n".join(idea_line(r) for r in ideas)


def review_md(cat, rv, ideas):
    by = {r["id"]: r for r in ideas}
    sc = {s["id"]: s for s in rv["scored"]}
    out = [f"# {cat} 부문 검토", "",
           f"생성 {len(ideas)} · 군집 {len(rv['clusters'])} · 탈락 {len(rv['rejected'])} · "
           f"모순 후보 {len(rv['tension_candidates'])}", "", "## 상위", "",
           "| 순위 | id | 제목 | 참신 | 결속 | 플레이 | 파생 | 합계 |", "|---|---|---|---|---|---|---|---|"]
    for i, tid in enumerate(rv["top"], 1):
        s, r = sc.get(tid, {}), by.get(tid, {})
        out.append(f"| {i} | {tid} | {_cell(r.get('title', ''))} | {s.get('novel', '')} | {s.get('bind', '')} | "
                   f"{s.get('play', '')} | {s.get('spawn', '')} | {s.get('total', '')} |")
    out += ["", "## 이상치 (본선 밖에서 참신+파생 상위)", ""]
    out += [f"- ★ {tid} {r.get('title', '')} — 참신 {s.get('novel', '')} · 파생 {s.get('spawn', '')} · 합계 {s.get('total', '')}"
            for tid in rv.get("wild", []) for s, r in [(sc.get(tid, {}), by.get(tid, {}))]] or ["- 없음"]
    out += ["", "## 군집", ""] + [f"- **{c['label']}** ({len(c['members'])}) — 대표 {c['rep']}" for c in rv["clusters"]]
    out += ["", "## 탈락", ""] + ([f"- {x['id']}: {x['reason']}" for x in rv["rejected"]] or ["- 없음"])
    out += ["", "## 모순 후보", ""] + ([f"- {' ↔ '.join(x['claims'])} ({', '.join(x['entities'])}) ← {x['from']}"
                                     for x in rv["tension_candidates"]] or ["- 없음"])
    return "\n".join(out) + "\n"


def fix_review(rv, ideas, top_n, wild_n=2, wild_min=8):
    """점수 합계·상위 목록을 정규화한다. 본선(top)은 군집 수의 절반(올림)까지 — 군집 대표가 전부 통과하지 않게.
    이상치(wild)는 본선 밖에서 (novel+spawn) 상위 wild_n 개를 코드가 고른다 (하한 wild_min).
    상대 순위로 고른다 — 'novel 5점만' 같은 절대 문턱은 실호출에서 0건이었다 (2026-12-03, 5점을 아끼라는 지시 탓)."""
    top_n = min(top_n, max(1, math.ceil(len(rv["clusters"]) / 2)))
    ids = {r["id"] for r in ideas}
    rej = {x["id"] for x in rv["rejected"]}
    sc = {s["id"]: s for s in rv["scored"] if s["id"] in ids}
    for s in sc.values():
        s["total"] = s["novel"] + s["bind"] + s["play"] + s["spawn"]
    rv["scored"] = list(sc.values())
    rv["top"] = [t for t in dict.fromkeys(rv["top"]) if t in sc and t not in rej]
    if len(rv["top"]) < top_n:  # 모델이 덜 고르면 점수 순으로 채운다
        rest = sorted((s for s in sc.values() if s["id"] not in rej and s["id"] not in rv["top"]),
                      key=lambda s: -s["total"])
        rv["top"] += [s["id"] for s in rest[:top_n - len(rv["top"])]]
    rv["top"] = rv["top"][:top_n]
    odd = [s for s in sc.values() if s["id"] not in rej and s["id"] not in rv["top"]
           and s["novel"] + s["spawn"] >= wild_min]
    rv["wild"] = [s["id"] for s in sorted(odd, key=lambda s: (-(s["novel"] + s["spawn"]), -s["novel"]))[:wild_n]]
    return rv


def bs_review(eng, rdir, use_batch=False):
    """B3. 부문별 검토 → review/<부문>.json/.md"""
    rdir = Path(rdir)
    cfg = load_yaml(rdir / "config.yaml")
    jobs = [(c["name"], load_ideas(rdir, c["name"])) for c in cfg["categories"]]
    jobs = [(c, ids) for c, ids in jobs if ids]
    eng.log(f"B3 수렴: {len(jobs)}개 부문 검토")

    def save(cat, ideas, rv):
        rv = fix_review(rv, ideas, cfg["top_n"], cfg.get("wild_n", 2), cfg.get("wild_min", 8))
        wr(rdir / "review" / f"{cat}.json", json.dumps(rv, ensure_ascii=False, indent=2))
        wr(rdir / "review" / f"{cat}.md", review_md(cat, rv, ideas))
        eng.log(f"  {cat}: 군집 {len(rv['clusters'])} / 탈락 {len(rv['rejected'])} / 상위 {len(rv['top'])}"
                f" / 이상치 {len(rv['wild'])}")

    ctx = rd(rdir / "context.md")
    if use_batch and eng.b.supports_batch:
        model, effort = eng.role("review")
        items = [(f"r{i}", dict(model=model, effort=effort, system=REVIEW_SYS, context=ctx,
                                user=review_prompt(eng.v, c, ids, cfg["top_n"]), schema=REVIEW_SCHEMA,
                                max_tokens=32000)) for i, (c, ids) in enumerate(jobs)]
        eng.check_budget()
        out = eng.b.batch(items, log=eng.log)
        for i, (c, ids) in enumerate(jobs):
            r = out.get(f"r{i}")
            if isinstance(r, Exception) or r is None:
                eng.log(f"  ✗ {c}: {r}")
                continue
            eng.usage.add(model, r[1], batch=True)
            save(c, ids, r[0])
        return
    def call(job):
        c, ids = job
        return eng.call("review", REVIEW_SYS, ctx, review_prompt(eng.v, c, ids, cfg["top_n"]), REVIEW_SCHEMA, 32000)

    def done(job, f):
        try:
            save(job[0], job[1], f())
        except Exception as e:  # noqa: BLE001
            eng.log(f"  ✗ {job[0]}: {e}")
    warm_then_parallel(eng, jobs, call, done, cap=6)


COMBINE_SYS = """너는 TRPG 시나리오 설계자다. 서로 다른 부문에서 무작위로 뽑힌 아이디어 묶음 하나로 시나리오 뼈대 1개를 만든다. 가장 창작적인 단계다.
규칙:
- 묶음의 아이디어를 전부 쓴다. 따로 진행되는 옴니버스로 만들지 않는다. 모두가 한 사건의 다른 면이어야 하고, 하나를 빼면 이야기가 성립하지 않게 엮는다.
- ★ 이상치가 있으면 그 아이디어를 중심 갈등에 둔다. 이상치의 낯선 점을 무난하게 다듬지 않는다.
- 흐름: hook(도입 훅) → conflict(중심 갈등) → twist(중반 반전) → dilemma(클라이맥스 딜레마). 각 2~3문장.
- new_entities: 이 뼈대에 필요한데 아직 없는 개체 (배치 모드 씨앗 후보). 이름·유형·이유.
- canon_tensions: 이 뼈대가 건드리는 정전 개체나 모순 (id + 무엇이 걸리는지 한 줄).
- 정전과 모순되지 않는다. 실존 지명·민족명·종교명은 쓰지 않는다."""

SKELETON_SCHEMA = {"type": "object", "additionalProperties": False,
                   "required": ["title", "logline", "hook", "conflict", "twist", "dilemma",
                                "new_entities", "canon_tensions"],
                   "properties": {
                       "title": {"type": "string"}, "logline": {"type": "string"},
                       "hook": {"type": "string"}, "conflict": {"type": "string"},
                       "twist": {"type": "string"}, "dilemma": {"type": "string"},
                       "new_entities": {"type": "array", "items": {
                           "type": "object", "additionalProperties": False, "required": ["name", "type", "why"],
                           "properties": {"name": {"type": "string"}, "type": {"type": "string", "enum": TYPES},
                                          "why": {"type": "string"}}}},
                       "canon_tensions": {"type": "array", "items": {"type": "string"}}}}


def top_ideas(rdir):
    """부문별 본선(top) + 이상치(wild). 반환: [(아이디어, 합계 점수, 이상치 여부)]"""
    rdir = Path(rdir)
    cfg = load_yaml(rdir / "config.yaml")
    by = {r["id"]: r for r in load_ideas(rdir)}
    out = []
    for c in cfg["categories"]:
        p = rdir / "review" / f"{c['name']}.json"
        if not p.exists():
            continue
        rv = json.loads(rd(p))
        sc = {s["id"]: s for s in rv["scored"]}
        out += [(by[i], sc.get(i, {}).get("total", 0), w) for w, ids in ((False, rv["top"]), (True, rv.get("wild", [])))
                for i in ids if i in by]
    return out


def top_line(r, sc, wild):
    return (f"{r['id']} | {r['cat']} | {sc}{' ★이상치' if wild else ''} | {r['title']} | {r['pitch']} | {r['pc_hook']} | "
            f"{','.join(r['involves'])} | {','.join(r.get('new', []))}")


def combine_groups(run_id, tops, k):
    """뼈대 k개용 아이디어 묶음(최대 3개). run_id 로 재현 가능한 무작위.
    묶음끼리 아이디어가 겹치지 않고, 부문은 가능한 한 다르고, 이상치가 남아 있으면 묶음마다 1개 먼저 넣는다.
    상위안이 모자라면 묶음 수가 k 보다 적다."""
    rng = random.Random(f"{run_id}combine")
    wild = [t for t in tops if t[2]]
    main = [t for t in tops if not t[2]]
    rng.shuffle(wild)
    rng.shuffle(main)
    groups = []
    for _ in range(k):
        g = [wild.pop()] if wild else []
        for same_cat_ok in (False, True):  # 다른 부문 먼저, 모자라면 같은 부문으로 채운다
            for pool in (main, wild):
                while len(g) < 3:
                    cats = {t[0]["cat"] for t in g}
                    x = next((t for t in pool if same_cat_ok or t[0]["cat"] not in cats), None)
                    if x is None:
                        break
                    pool.remove(x)
                    g.append(x)
        if not g:
            break
        groups.append(g)
    return groups


def skeletons_md(sk, ideas_by):
    out = ["# 시나리오 뼈대", ""]
    for n, s in enumerate(sk, 1):
        out += [f"## {n}. {s['title']}", "", f"> {s['logline']}", "",
                "- 사용 아이디어: " + ", ".join(f"{i}({ideas_by[i]['title']})" if i in ideas_by else i
                                           for i in s["ideas"]), "",
                f"**도입 훅** — {s['hook']}", "", f"**중심 갈등** — {s['conflict']}", "",
                f"**중반 반전** — {s['twist']}", "", f"**클라이맥스 딜레마** — {s['dilemma']}", "",
                "**필요한 새 개체 → 배치 모드 씨앗 후보**", ""]
        out += [f"- {e['name']} | {e['type']} | {e['why']}" for e in s["new_entities"]] or ["- 없음"]
        out += ["", "**걸리는 정전·모순**", ""] + ([f"- {x}" for x in s["canon_tensions"]] or ["- 없음"]) + [""]
    return "\n".join(out)


def bs_combine(eng, rdir):
    """B4. 상위안을 무작위 묶음으로 강제 결합 → 묶음마다 뼈대 1개 (호출도 묶음마다 1회).
    한 호출이 뼈대 전부를 내면 뼈대끼리 닮고 가장 무난한 조합으로 수렴한다 — 그래서 묶음은 코드가 정한다.
    → skeletons.md (+ skeletons.json: 대시보드·그래프용 기계 판독본)."""
    rdir = Path(rdir)
    cfg = load_yaml(rdir / "config.yaml")
    tops = top_ideas(rdir)
    if not tops:
        raise RuntimeError("검토 결과(review/*.json)가 없다")
    groups = combine_groups(cfg["run_id"], tops, cfg["skeletons"])
    eng.log(f"B4 조합: 상위안 {len(tops)}개 (이상치 {sum(t[2] for t in tops)}) → 묶음 {len(groups)}개, 묶음마다 뼈대 1개")
    ctx = rd(rdir / "context.md")
    head = "## 아이디어 묶음 (id | 부문 | 점수 | 제목 | 요약 | PC 훅 | 관련 개체 | 새 개체)\n"
    sk = {}

    def call(g):
        return eng.call("combine", COMBINE_SYS, ctx, head + "\n".join(top_line(*t) for t in g), SKELETON_SCHEMA, 8000)

    def done(g, f):
        try:
            s = f()
        except Exception as e:  # noqa: BLE001 — 묶음 하나 실패가 나머지를 멈추지 않게
            eng.log(f"  ✗ 묶음 {', '.join(t[0]['id'] for t in g)}: {e}")
            return
        s["ideas"] = [t[0]["id"] for t in g]  # 묶음은 코드가 정했다 — 모델이 바꾸지 못한다
        sk[id(g)] = s
        ncat = len({t[0]["cat"] for t in g})
        if ncat < 3:
            eng.log(f"  ⚠ 뼈대 '{s['title']}' 는 {ncat}개 부문만 섞었다 (상위안 부족)")
    warm_then_parallel(eng, groups, call, done)
    data = {"skeletons": [sk[id(g)] for g in groups if id(g) in sk]}
    if not data["skeletons"]:
        raise RuntimeError("뼈대를 하나도 만들지 못했다")
    if len(data["skeletons"]) != cfg["skeletons"]:
        eng.log(f"  ⚠ 뼈대 {len(data['skeletons'])}개 (요청 {cfg['skeletons']}개)")
    by = {t[0]["id"]: t[0] for t in tops}
    wr(rdir / "skeletons.json", json.dumps(data, ensure_ascii=False, indent=2))
    wr(rdir / "skeletons.md", skeletons_md(data["skeletons"], by))
    return data


def seed_candidates(rdir):
    p = Path(rdir) / "skeletons.json"
    if not p.exists():
        return []
    seen, out = set(), []
    for s in json.loads(rd(p))["skeletons"]:
        for e in s["new_entities"]:
            if e["name"] not in seen:
                seen.add(e["name"])
                out.append(e)
    return out


def bs_report(rdir, usage=None):
    """B5. 집계 → report.md. 스킬 모드에서도 같은 함수로 만든다."""
    rdir = Path(rdir)
    cfg = load_yaml(rdir / "config.yaml")
    ideas = load_ideas(rdir)
    by = {r["id"]: r for r in ideas}
    per = {len(c["lenses"]) for c in cfg["categories"]}
    nlens = per.pop() if len(per) == 1 else f"{sum(len(c['lenses']) for c in cfg['categories'])}"
    clusters = rejected = tc = wild = 0
    firsts = []
    canon_rej = 0
    for c in cfg["categories"]:
        p = rdir / "review" / f"{c['name']}.json"
        if not p.exists():
            continue
        rv = json.loads(rd(p))
        clusters += len(rv["clusters"])
        rejected += len(rv["rejected"])
        canon_rej += sum("정전" in x["reason"] for x in rv["rejected"])
        tc += len(rv["tension_candidates"])
        wild += len(rv.get("wild", []))
        if rv["top"]:
            sc = {s["id"]: s["total"] for s in rv["scored"]}
            t = rv["top"][0]
            firsts.append(f"{c['name']} \"{by.get(t, {}).get('title', t)}\" ({sc.get(t, '?')}점)")
    sk = json.loads(rd(rdir / "skeletons.json"))["skeletons"] if (rdir / "skeletons.json").exists() else []
    uniq = f"{clusters / len(ideas) * 100:.0f}%" if ideas else "-"
    if usage is None and (rdir / "usage.json").exists():
        usage = json.loads(rd(rdir / "usage.json"))
    text = (f"브레인스토밍 {cfg['run_id']} 완료\n"
            f"  생성   {len(ideas)} ({len(cfg['categories'])}부문 × {nlens}렌즈 × {cfg['per_lens']})\n"
            f"  군집   {clusters}  (고유율 {uniq})\n"
            f"  탈락   {rejected}  (정전 충돌 {canon_rej})\n"
            f"  모순 후보 {tc}\n"
            f"  이상치 {wild}\n\n"
            f"부문별 1위: {' / '.join(firsts) or '-'}\n"
            + (f"시나리오 뼈대 {len(sk)}개 → skeletons.md\n" if sk else "시나리오 뼈대: 조합 전 (검토·조합 단계 남음)\n")
            + f"배치 모드 씨앗 후보 {len(seed_candidates(rdir))}개")
    if usage:
        text += f"\n\n사용량: {json.dumps(usage.get('by_model', usage), ensure_ascii=False)}" + \
                (f"\nAPI 환산 비용 약 ${usage.get('total_cost_usd')}" if usage.get("total_cost_usd") else "")
    wr(rdir / "report.md", "# 실행 보고\n\n```\n" + text + "\n```\n")
    return text


def run_brainstorm(eng, cats=None, per_lens=None, lenses=None, use_batch=False, stages="all", rdir=None):
    """B0~B5 전체. stages: all | diverge (발산·검증만)."""
    rdir = Path(rdir) if rdir else bs_prepare(eng.v, cats, per_lens, lenses, eng.kind, eng.log)
    try:
        bs_diverge(eng, rdir, use_batch)
        if stages == "all":
            bs_review(eng, rdir, use_batch)
            bs_combine(eng, rdir)
    finally:
        wr(rdir / "usage.json", json.dumps(eng.usage.to_dict(), ensure_ascii=False, indent=2))
    text = bs_report(rdir, eng.usage.to_dict())
    eng.log(text)
    return {"run": rdir.name, "report": text, "usage": eng.usage.to_dict()}


def list_runs(v):
    base = Path(v) / "brainstorm"
    out = []
    for d in sorted((p for p in base.glob("*") if p.is_dir()), reverse=True):
        if not (d / "config.yaml").exists():
            continue
        cfg = load_yaml(d / "config.yaml")
        out.append({"id": d.name, "created": cfg.get("created"), "backend": cfg.get("backend"),
                    "ideas": len(load_ideas(d)), "reviewed": len(list((d / "review").glob("*.json"))),
                    "skeletons": (d / "skeletons.json").exists(), "report": (d / "report.md").exists()})
    return out


# ───────────────────────── 그래프 데이터 ─────────────────────────

def graph_data(v):
    v = Path(v)
    idx = read_index(v)
    nodes, edges = [], []
    ids = {e["id"] for e in idx["entities"]}
    for e in idx["entities"]:
        d = parse_md(rd(v / e["path"]))
        nodes.append({**e, "origin": d["meta"].get("origin"), "confidence": d["meta"].get("confidence"),
                      "narrative": d["narrative"][:600], "allfields": d["fields"]})
        edges += [{"source": e["id"], "target": l, "kind": "link"} for l in e["links"] if l in ids]
    for t in idx["tensions"]:
        es = [x for x in t["entities"] if x in ids]
        edges += [{"source": a, "target": b, "kind": "tension", "tid": t["id"], "status": t["status"]}
                  for i, a in enumerate(es) for b in es[i + 1:]]
        edges += [{"source": x, "target": s, "kind": "spawn", "tid": t["id"]} for x in es for s in t.get("spawned", [])
                  if s in ids]
    runs = []
    for r in list_runs(v)[:10]:
        d = v / "brainstorm" / r["id"]
        cfg = load_yaml(d / "config.yaml")
        reviews = {}
        for c in cfg["categories"]:
            p = d / "review" / f"{c['name']}.json"
            if p.exists():
                rv = json.loads(rd(p))
                reviews[c["name"]] = {"top": rv["top"], "wild": rv.get("wild", []), "scores": {s["id"]: s["total"] for s in rv["scored"]},
                                      "clusters": [{"label": x["label"], "members": x["members"], "rep": x["rep"]}
                                                   for x in rv["clusters"]],
                                      "rejected": [x["id"] for x in rv["rejected"]]}
        sk = json.loads(rd(d / "skeletons.json"))["skeletons"] if (d / "skeletons.json").exists() else []
        runs.append({"id": r["id"], "categories": cfg["categories"],
                     "ideas": [{k: x.get(k) for k in ("id", "cat", "lens", "title", "pitch", "involves", "new")}
                               for x in load_ideas(d)], "reviews": reviews, "skeletons": sk})
    return {"vault": str(v), "nodes": nodes, "edges": edges, "tensions": idx["tensions"], "runs": runs,
            "updated": idx.get("updated")}


def export_graph(v):
    """그래프 페이지를 데이터와 함께 한 파일로 볼트에 쓴다 (서버 없이 열람·공유용)."""
    html = rd(ROOT / "web" / "graph.html")
    css, js = rd(ROOT / "web" / "theme.css"), rd(ROOT / "web" / "theme.js")
    html = html.replace('<link rel="stylesheet" href="/web/theme.css">', f"<style>{css}</style>")
    html = html.replace('<script src="/web/theme.js"></script>', f"<script>{js}</script>")
    import base64  # 서버 없이 열리는 파일이므로 파비콘을 data URI 로 넣는다
    ico = "data:image/png;base64," + base64.b64encode((ROOT / "web" / "favicon.png").read_bytes()).decode()
    html = html.replace('<link rel="icon" href="/web/favicon.ico" sizes="any">\n', "")
    html = html.replace('href="/web/favicon.png"', f'href="{ico}"').replace('<link rel="apple-touch-icon" href="/web/apple-touch-icon.png">\n', "")
    data = json.dumps(graph_data(v), ensure_ascii=False, default=str).replace("</", "<\\/")
    html = html.replace("<!--WB_DATA-->", f"<script>window.WB_DATA={data};</script>")
    out = Path(v) / "graph.html"
    wr(out, html)
    return out


# ───────────────────────── CLI ─────────────────────────

def main(argv=None):
    for s in (sys.stdout, sys.stderr):  # cp949 콘솔에서 —·⚡ 한 글자에 죽지 않게
        try:
            s.reconfigure(errors="replace")
        except AttributeError:
            pass
    ap = argparse.ArgumentParser(prog="wbx", description="설정 증식 엔진")
    ap.add_argument("--vault", help="볼트 경로 (기본: settings.json)")
    ap.add_argument("--backend", choices=["cli", "api"], help="cli=구독(claude -p) / api=API 키")
    ap.add_argument("--max-usd", type=float, help="누적 비용(API 환산 $) 상한. 닿으면 새 호출을 멈춘다")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("rebuild-index")
    sub.add_parser("verify", help="LLM 없이 정합성 검사. 오류가 있으면 종료 코드 1")
    p = sub.add_parser("promote"); p.add_argument("id")
    p.add_argument("--yes", action="store_true", help="미해결 모순·정전 충돌·결함 경고를 확인하고 승격")
    p = sub.add_parser("expand"); p.add_argument("--type", required=True); p.add_argument("--name", default="")
    p.add_argument("--notes", default=""); p.add_argument("--given", nargs="*", default=[], help="키=값")
    p = sub.add_parser("batch"); p.add_argument("seeds_file"); p.add_argument("--rounds", type=int, default=3)
    p = sub.add_parser("contradict"); p.add_argument("--max", type=int, default=3)
    p = sub.add_parser("brainstorm"); p.add_argument("--cats", nargs="*"); p.add_argument("--lenses", nargs="*")
    p.add_argument("--per-lens", type=int); p.add_argument("--batch", action="store_true")
    p.add_argument("--config", help="run.yaml (cats/lenses/per_lens/batch 키)")
    p = sub.add_parser("prepare", help="스킬 모드 B0: 실행 폴더·context.md 생성 후 작업 목록 출력")
    p.add_argument("--cats", nargs="*"); p.add_argument("--lenses", nargs="*"); p.add_argument("--per-lens", type=int)
    p = sub.add_parser("tasks"); p.add_argument("run")
    p = sub.add_parser("validate"); p.add_argument("run")
    p = sub.add_parser("report"); p.add_argument("run")
    p = sub.add_parser("review-fix", help="스킬 모드 B3 뒤: review/*.json 정규화 + .md 렌더"); p.add_argument("run")
    p = sub.add_parser("tops", help="스킬 모드 B4 입력: 부문별 상위안 목록 (★ = 이상치)"); p.add_argument("run")
    p = sub.add_parser("groups", help="스킬 모드 B4 입력: 뼈대마다 강제 결합할 아이디어 묶음"); p.add_argument("run")
    p = sub.add_parser("render-skeletons", help="스킬 모드 B4 뒤: skeletons.json → skeletons.md"); p.add_argument("run")
    sub.add_parser("export-graph")
    a = ap.parse_args(argv)
    s = load_settings()
    v = Path(a.vault or s["vault"])

    def run_dir(r):
        return Path(r) if Path(r).is_dir() else v / "brainstorm" / r

    if a.cmd == "init":
        print(init_vault(v))
    elif a.cmd == "rebuild-index":
        idx = rebuild_index(v)
        print(f"개체 {len(idx['entities'])}, 모순 {len(idx['tensions'])}")
    elif a.cmd == "promote":
        try:
            promote(v, a.id, confirm=a.yes)
        except NeedsConfirm as e:
            print(f"{e}\n확인했으면 --yes 를 붙여 다시 실행한다.")
            sys.exit(2)
        print(f"{a.id} → canon")
    elif a.cmd == "verify":
        errors, notes = verify(v)
        for n in notes:
            print("  참고 " + n)
        for e in errors:
            print("  오류 " + e)
        print(f"verify: 오류 {len(errors)} / 참고 {len(notes)}")
        sys.exit(1 if errors else 0)
    elif a.cmd == "prepare":
        rdir = bs_prepare(v, a.cats, a.per_lens, a.lenses, "skill")
        print(json.dumps({"run": rdir.as_posix(), "tasks": bs_tasks(rdir)}, ensure_ascii=False, indent=1))
    elif a.cmd == "tasks":
        print(json.dumps(bs_tasks(run_dir(a.run)), ensure_ascii=False, indent=1))
    elif a.cmd == "validate":
        res = bs_validate(run_dir(a.run))
        print(json.dumps(res, ensure_ascii=False, indent=1))
        sys.exit(0 if all(x["ok"] for x in res) else 1)
    elif a.cmd == "report":
        print(bs_report(run_dir(a.run)))
    elif a.cmd == "review-fix":
        rdir = run_dir(a.run)
        cfg = load_yaml(rdir / "config.yaml")
        for c in cfg["categories"]:
            p = rdir / "review" / f"{c['name']}.json"
            if p.exists():
                ideas = load_ideas(rdir, c["name"])
                rv = fix_review(json.loads(rd(p)), ideas, cfg["top_n"], cfg.get("wild_n", 2), cfg.get("wild_min", 8))
                wr(p, json.dumps(rv, ensure_ascii=False, indent=2))
                wr(rdir / "review" / f"{c['name']}.md", review_md(c["name"], rv, ideas))
                print(f"{c['name']}: 군집 {len(rv['clusters'])} / 탈락 {len(rv['rejected'])} / 상위 {len(rv['top'])}"
                      f" / 이상치 {len(rv['wild'])}")
            else:
                print(f"{c['name']}: review 없음")
    elif a.cmd == "tops":
        for t in top_ideas(run_dir(a.run)):
            print(top_line(*t))
    elif a.cmd == "groups":
        rdir = run_dir(a.run)
        cfg = load_yaml(rdir / "config.yaml")
        for n, g in enumerate(combine_groups(cfg["run_id"], top_ideas(rdir), cfg["skeletons"]), 1):
            print(f"## 묶음 {n}\n" + "\n".join(top_line(*t) for t in g) + "\n")
    elif a.cmd == "render-skeletons":
        rdir = run_dir(a.run)
        data = json.loads(rd(rdir / "skeletons.json"))
        by = {r["id"]: r for r in load_ideas(rdir)}
        wr(rdir / "skeletons.md", skeletons_md(data["skeletons"], by))
        print(rdir / "skeletons.md")
    elif a.cmd == "export-graph":
        print(export_graph(v))
    else:
        eng = Engine(v, a.backend, s, max_usd=a.max_usd)
        if a.cmd == "expand":
            given = dict(g.split("=", 1) for g in a.given)
            print(json.dumps(run_single(eng, {"type": a.type, "name": a.name, "notes": a.notes, "given": given}),
                             ensure_ascii=False, indent=1)[:4000])
        elif a.cmd == "batch":
            run_batch(eng, parse_seeds(rd(a.seeds_file)), a.rounds)
        elif a.cmd == "contradict":
            print(contradict(eng, max_new=a.max))
        elif a.cmd == "brainstorm":
            c = load_yaml(a.config) if a.config else {}
            run_brainstorm(eng, a.cats or c.get("cats"), a.per_lens or c.get("per_lens"),
                           a.lenses or c.get("lenses"), a.batch or c.get("batch", False))


if __name__ == "__main__":
    main()

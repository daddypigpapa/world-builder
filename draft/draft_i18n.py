"""InkOS 2.0 (vendor/inkos2) 중국어 → 한국어 번역 왕복 도구. 구글 시트에서 번역한다.

    python draft/draft_i18n.py extract            # i18n/inkos_zh.csv 생성 (시트로 가져갈 파일)
    python draft/draft_i18n.py apply <번역.csv>    # 검증 → 원본 백업 → 소스에 반영 → 재빌드 → 보고서
    python draft/draft_i18n.py apply <번역.csv> --dry-run   # 검증·보고만
    python draft/draft_i18n.py restore [백업이름]   # 반영 전으로 되돌리고 재빌드 (기본: 가장 최근 백업)
    python draft/draft_i18n.py status             # 남은 중국어 줄 수

단위: 같은 문자열 = CSV 한 행. 반영하면 모든 파일의 같은 문자열이 함께 바뀐다(프롬프트와 판정 코드가 어긋나지 않게).
대상: packages/core/src·cli/src 의 .ts 문자열 리터럴(주석 제외), core/skills 의 .md 줄. 테스트·studio 는 제외.
가림 토큰: ${…}·이스케이프(\\n 등)·md 인라인 코드·줄머리 표식은 ⟦1⟧⟦2⟧… 로 가린다. 번역문에 같은 토큰이 정확히 한 번씩 있어야 반영한다.
"""
import argparse
import csv
import json
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INKOS = ROOT / "vendor" / "inkos2"
OUT = ROOT / "draft" / "i18n"
TARGETS = [("packages/core/src", ".ts"), ("packages/cli/src", ".ts"), ("packages/core/skills", ".md")]
HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
TOK = re.compile(r"⟦\s*(\d+)\s*⟧")
REGEX_PREV = set("(,=:[!&|?{};+-*%<>~^")
REGEX_KW = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do", "yield", "await"}
MATCHERS = re.compile(r"(includes|startsWith|endsWith|indexOf|lastIndexOf|split|replace|replaceAll|match|matchAll|test|search|RegExp|has|get)\s*\(\s*$|(===|!==|==|!=)\s*$|\bcase\s+$")
NUMERALS = set("零〇○一二三四五六七八九十百千万")
# 번역이 들어와도 무시한다: 기존 책의 폴더 이름, 정규식이 다시 읽는 장·집 제목 형식 (정규식·코드 섞임·판정용 행도 무시)
PROTECT = {"主要角色", "次要角色", "第⟦1⟧卷", "第⟦1⟧章", "第 ⟦1⟧ 章", "第⟦1⟧回", "第⟦1⟧章 ⟦2⟧",
           "# 第⟦1⟧章 ⟦2⟧", "## 第⟦1⟧集 标题", "## 第⟦1⟧集 ⟦2⟧"}
CODEISH = re.compile(r"function\s*\(|=>|\)\s*\{|;\s*\n|</?[a-z]+[ >]")
CSV_HEAD = ["id", "종류", "원문", "한국어", "횟수", "위치", "주의"]


def rd(p):
    with open(p, encoding="utf-8", newline="") as f:  # 줄바꿈 원형 유지 (CRLF 파일도 그대로)
        return f.read()


def files():
    for d, ext in TARGETS:
        for p in sorted((INKOS / d).rglob(f"*{ext}")):
            s = p.as_posix()
            if not any(x in s for x in ("__tests__", ".test.", "/test/", "/tests/", ".spec.")):
                yield p


# ───────────── TS 어휘 분석: 문자열·템플릿·정규식 리터럴의 위치 ─────────────

def lex(src):
    """(종류, 시작, 끝) — 끝은 닫는 구분자 뒤. 템플릿 안 ${} 식 속 리터럴도 따로 나온다."""
    out, i, n = [], 0, len(src)
    stack = []  # 템플릿 ${ 깊이: 각 원소 = 중괄호 깊이

    def prev_sig(k):
        j = k - 1
        while j >= 0 and src[j] in " \t\r\n":
            j -= 1
        if j < 0:
            return "", ""
        m = re.search(r"[A-Za-z_$][\w$]*$", src[max(0, j - 20):j + 1])
        return src[j], (m.group(0) if m else "")

    def template(k):  # k = 여는 ` 다음. 반환: 닫는 ` 다음 위치
        nonlocal i
        j = k
        while j < n:
            c = src[j]
            if c == "\\":
                j += 2
                continue
            if c == "`":
                return j + 1
            if c == "$" and j + 1 < n and src[j + 1] == "{":
                j = code(j + 2, closing="}")
                continue
            j += 1
        return n

    def code(k, closing=None):  # 코드 구간을 읽는다. closing 이 있으면 짝 맞는 } 다음 위치 반환
        depth, j = 0, k
        while j < n:
            c = src[j]
            if c == "/" and j + 1 < n and src[j + 1] == "/":
                j = src.find("\n", j)
                j = n if j < 0 else j
                continue
            if c == "/" and j + 1 < n and src[j + 1] == "*":
                e = src.find("*/", j + 2)
                j = n if e < 0 else e + 2
                continue
            if c in "'\"":
                s = j
                j += 1
                while j < n and src[j] != c and src[j] != "\n":
                    j += 2 if src[j] == "\\" else 1
                j += 1
                out.append(("str", s, j))
                continue
            if c == "`":
                s = j
                j = template(j + 1)
                out.append(("tpl", s, j))
                continue
            if c == "/":
                pc, word = prev_sig(j)
                if pc == "" or pc in REGEX_PREV or word in REGEX_KW:
                    s, j, cls = j, j + 1, False
                    while j < n and src[j] != "\n":
                        if src[j] == "\\":
                            j += 2
                            continue
                        if src[j] == "[":
                            cls = True
                        elif src[j] == "]":
                            cls = False
                        elif src[j] == "/" and not cls:
                            break
                        j += 1
                    j += 1
                    while j < n and src[j].isalpha():
                        j += 1
                    out.append(("re", s, j))
                    continue
            if closing:
                if c == "{":
                    depth += 1
                elif c == "}":
                    if depth == 0:
                        return j + 1
                    depth -= 1
            j += 1
        return n

    code(0)
    return sorted(out, key=lambda t: t[1])


def tpl_parts(body):
    """템플릿 본문(백틱 안) → [(text|expr|esc, 문자열)]"""
    parts, j, buf, n = [], 0, "", len(body)
    while j < n:
        c = body[j]
        if c == "\\":
            parts += [("text", buf), ("esc", body[j:j + 2])]
            buf, j = "", j + 2
            continue
        if c == "$" and j + 1 < n and body[j + 1] == "{":
            depth, k = 0, j + 2
            sub = lex(body[j + 2:])  # 식 안 리터럴 건너뛰기용
            skip = {s + j + 2: e + j + 2 for _, s, e in sub}
            while k < n:
                if k in skip:
                    k = skip[k]
                    continue
                if body[k] == "{":
                    depth += 1
                elif body[k] == "}":
                    if depth == 0:
                        break
                    depth -= 1
                k += 1
            parts += [("text", buf), ("expr", body[j:k + 1])]
            buf, j = "", k + 1
            continue
        buf += c
        j += 1
    parts.append(("text", buf))
    return [p for p in parts if p[1]]


def str_parts(body):
    parts, last = [], 0
    for m in re.finditer(r"\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", body, re.S):
        parts += [("text", body[last:m.start()]), ("esc", m.group(0))]
        last = m.end()
    parts.append(("text", body[last:]))
    return [p for p in parts if p[1]]


def mask(parts):
    """→ (가린 문자열, 토큰 목록). 토큰 번호는 1부터."""
    s, toks = "", []
    for k, v in parts:
        if k == "text":
            s += v
        else:
            toks.append(v)
            s += f"⟦{len(toks)}⟧"
    return s, toks


MD_CODE = re.compile(r"`[^`]*`")
MD_HEAD = re.compile(r"^(\s*(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s*|\|\s*)?)")


def md_parts(line):
    parts, last = [], 0
    h = MD_HEAD.match(line).group(1)
    if h:
        parts.append(("lead", h))
        last = len(h)
    for m in MD_CODE.finditer(line, last):
        parts += [("text", line[last:m.start()]), ("code", m.group(0))]
        last = m.end()
    parts.append(("text", line[last:]))
    return [p for p in parts if p[1]]


def units(p):
    """파일 하나의 번역 단위: (종류, 시작, 끝, 가린 키, 토큰, 주의)"""
    src = rd(p)
    if p.suffix == ".md":
        pos = 0
        for line in src.split("\n"):
            core = line.rstrip("\r")
            if HAN.search(core):
                k, t = mask(md_parts(core))
                yield ("md", pos, pos + len(core), k, t, "")
            pos += len(line) + 1
        return
    for kind, s, e in lex(src):
        raw = src[s:e]
        if not HAN.search(raw):
            continue
        if kind == "re":
            yield ("정규식", s, e, raw, [], "정규식 — 비우면 그대로 둔다. 이 정규식이 읽는 문자열을 번역하면 함께 고쳐야 한다")
            continue
        body = raw[1:-1]
        parts = tpl_parts(body) if kind == "tpl" else str_parts(body)
        if not any(k == "text" and HAN.search(v) for k, v in parts):
            continue  # 중국어가 ${} 식 안에만 있다 → 그 안 리터럴이 따로 나온다
        k, t = mask(parts)
        if CODEISH.search(k):
            yield ("템플릿" if kind == "tpl" else "문자열", s, e, k, t, "코드 섞임 — 번역 비권장(비워 두면 그대로)")
            continue
        note = "판정용 — 코드가 이 문자열로 비교·검색한다. 같은 말을 쓰는 프롬프트와 함께 바뀌는지 확인" if MATCHERS.search(src[max(0, s - 40):s]) else ""
        yield ("템플릿" if kind == "tpl" else "문자열", s, e, k, t, note)


# ───────────── extract ─────────────

def extract(args):
    rows = {}
    for p in files():
        rel = p.relative_to(INKOS).as_posix()
        src = rd(p)
        for kind, s, e, key, toks, note in units(p):
            r = rows.setdefault(key, {"종류": kind, "원문": key, "횟수": 0, "위치": [], "주의": set()})
            r["횟수"] += 1
            r["위치"].append(f"{rel}:{src.count(chr(10), 0, s) + 1}")
            if note:
                r["주의"].add(note)
            if kind != r["종류"]:
                r["주의"].add(f"종류 혼재({r['종류']}/{kind})")
    OUT.mkdir(exist_ok=True)
    path = Path(args.out) if args.out else OUT / "inkos_zh.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEAD)
        for i, r in enumerate(sorted(rows.values(), key=lambda r: (r["위치"][0].split(":")[0], int(r["위치"][0].split(":")[1]))), 1):
            locs = r["위치"]
            w.writerow([i, r["종류"], r["원문"], "", r["횟수"], " ".join(locs[:3]) + (f" 외 {len(locs) - 3}" if len(locs) > 3 else ""),
                        " / ".join(sorted(r["주의"]))])
    kinds = defaultdict(int)
    for r in rows.values():
        kinds[r["종류"]] += 1
    print(f"{path} — {len(rows)}행 ({', '.join(f'{k} {v}' for k, v in kinds.items())}), 글자 {sum(len(k) for k in rows):,}")


# ───────────── apply ─────────────

def unmask(tr, toks):
    return TOK.sub(lambda m: toks[int(m.group(1)) - 1], tr)


def check(key, tr, kind):
    """번역문 검증. 반환: 오류 문자열 또는 None"""
    if re.match(r"=|#(NAME\?|VALUE!|REF!|N/A|DIV/0!|ERROR!|NUM!|NULL!)", tr):
        return "수식·오류값이 남았다 (시트에서 값만 붙여넣기 후 내보내기)"
    m = re.match(r"[A-Za-z_][\w-]*:", key)  # 스킬 frontmatter 키(description: 등)는 번역하면 스킬을 못 읽는다
    if m and not tr.startswith(m.group()):
        return f"앞머리 키 '{m.group()}' 가 바뀌었다"
    want = sorted(TOK.findall(key))
    got = sorted(TOK.findall(tr))
    if [int(x) for x in want] != [int(x) for x in got]:
        return f"가림 토큰 불일치 (원문 {len(want)}개, 번역 {len(got)}개)"
    return None


def escape_for(kind, text, quote):
    if kind == "템플릿":
        return text.replace("`", "\\`").replace("${", "\\${")
    if kind == "문자열":
        return text.replace("\r\n", "\n").replace("\n", "\\n").replace(quote, "\\" + quote)
    if kind == "md":
        return re.sub(r"\s*\n\s*", " ", text)
    return text


def apply_file(p, table):
    """table: 키 → 가린 번역문. 반환: (새 소스, 바꾼 수)"""
    src = rd(p)
    us = list(units(p))
    # 뒤에서부터 바꾼다. 템플릿 안 ${} 속 리터럴은 부모보다 뒤에서 시작하므로 먼저 바뀐다 → 부모는 다시 쪼개서 토큰을 얻는다.
    spans = [[s, e] for _, s, e, *_ in us]
    count = 0
    for idx in sorted(range(len(us)), key=lambda i: -us[i][1]):
        kind, s, _, key, _, _ = us[idx]
        e = spans[idx][1]
        if key not in table:
            continue
        raw = src[s:e]
        if kind == "md":
            new = unmask(table[key], [v for k, v in md_parts(raw) if k != "text"])
            new = escape_for("md", new, "")
        elif kind == "정규식":
            new = table[key]
        else:
            q, body = raw[0], raw[1:-1]
            parts = tpl_parts(body) if kind == "템플릿" else str_parts(body)
            _, toks = mask(parts)
            new = q + unmask(escape_for(kind, table[key], q), toks) + q
        if new == raw:
            continue
        delta = len(new) - len(raw)
        src = src[:s] + new + src[e:]
        for j, sp in enumerate(spans):  # 이 구간을 품은 부모의 끝을 민다
            if j != idx and sp[0] < s and sp[1] >= e:
                sp[1] += delta
        spans[idx][1] = s + len(new)
        count += 1
    return src, count


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or "원문" not in rows[0] or "한국어" not in rows[0]:
        raise SystemExit("CSV 머리줄에 '원문'·'한국어' 열이 있어야 한다 (extract 가 만든 형식 그대로)")
    return rows


def build(log):
    cmd = ["npx", "-y", "pnpm@9.15.9", "--filter", "@actalk/inkos-core", "--filter", "@actalk/inkos", "build"]
    log("$ " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=INKOS, capture_output=True, text=True, encoding="utf-8", errors="replace", shell=sys.platform == "win32", stdin=subprocess.DEVNULL)
    tail = (r.stdout + r.stderr).strip().splitlines()[-15:]
    ok = r.returncode == 0
    if ok:
        v = subprocess.run(["node", str(INKOS / "packages/cli/dist/index.js"), "--version"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        ok, tail = v.returncode == 0, tail + [f"--version → {v.stdout.strip() or v.stderr.strip()}"]
    return ok, tail


def apply(args):
    rows = read_csv(args.csv)
    # 시트는 원문 앞뒤 공백을 지우고 "- …" 를 수식(#NAME?)으로 바꾼다 → id 로 extract 원본을 되살리고, 깨진 행은 거른다
    orig = OUT / "inkos_zh.csv"
    ids = {r["id"]: r for r in read_csv(orig)} if orig.exists() else {}
    flat = lambda s: " ".join(s.split())  # noqa: E731
    table, bad, empty, same, kept = {}, [], 0, 0, []
    for r in rows:
        key, tr = r["원문"], (r.get("한국어") or "").strip("\ufeff")
        if not tr.strip():
            empty += 1
            continue
        if r.get("id") in ids:
            o = ids[r["id"]]
            if flat(o["원문"]) != flat(key):
                bad.append((r["id"], "시트에서 원문이 깨졌다 (번역도 믿을 수 없다)", key[:60]))
                continue
            key, r = o["원문"], {**r, "종류": o["종류"], "주의": o["주의"]}
        if r.get("종류") == "정규식" or re.search("코드 섞임|판정용", r.get("주의", "")) or key in PROTECT or key in NUMERALS:
            kept.append(r.get("id"))
            continue
        tr = key[:len(key) - len(key.lstrip())] + tr.strip() + key[len(key.rstrip()):]  # 원문의 앞뒤 공백 유지
        if tr == key:
            same += 1
            continue
        err = check(key, tr, r.get("종류", ""))
        if err:
            bad.append((r.get("id"), err, key[:60]))
            continue
        table[key] = tr
    changes = {}
    for p in files():
        new, c = apply_file(p, table)
        if c:
            changes[p] = (new, c)
    report = [f"# InkOS 번역 반영 보고 ({datetime.now():%Y-%m-%d %H:%M})", "",
              f"- CSV {len(rows)}행: 반영 대상 {len(table)} · 빈 칸 {empty} · 원문과 같음 {same} · 검증 실패 {len(bad)} · 보호(번역 무시) {len(kept)}",
              f"- 바뀌는 파일 {len(changes)}개, 바뀌는 리터럴·줄 {sum(c for _, c in changes.values())}곳"]
    if bad:
        report += ["", "## 검증 실패 (반영하지 않음)"] + [f"- id {i}: {e} — `{k}`" for i, e, k in bad]
    # 판정 위험: 번역 안 한 정규식이 번역된 문자열과 2글자 이상 한자를 공유
    tr_keys = [k for k in table if HAN.search(k)]
    risky = []
    for r in rows:
        if r.get("종류") == "정규식" and r["원문"] not in table:
            chars = set(HAN.findall(r["원문"])) - NUMERALS
            hit = [k for k in tr_keys if len(chars & set(HAN.findall(k))) >= min(2, len(chars))]
            if hit:
                risky.append(f"- id {r['id']} `{r['원문'][:70]}` ↔ 번역된 행 {len(hit)}개 (예: `{hit[0][:40]}`)")
    if risky:
        report += ["", "## 확인 필요: 번역하지 않은 정규식이 번역된 문자열을 읽는다", "출력 형식이 바뀌어 판정이 깨질 수 있다. 정규식 행에도 번역을 넣거나 그 문자열 번역을 비운다."] + risky
    print("\n".join(report))
    if args.dry_run or not changes:
        return
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bdir = OUT / "backup" / stamp
    for p, (new, _) in changes.items():
        rel = p.relative_to(INKOS)
        (bdir / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, bdir / rel)
        p.write_text(new, encoding="utf-8", newline="")
    (bdir / "_manifest.json").write_text(json.dumps([p.relative_to(INKOS).as_posix() for p in changes], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n원본 백업: {bdir}")
    ok, tail = (True, ["(--no-build)"]) if args.no_build else build(print)
    report += ["", f"## 빌드: {'성공' if ok else '실패'}", "```", *tail, "```", "", f"백업: `{bdir}` — 되돌리기: `python draft/draft_i18n.py restore {stamp}`"]
    (OUT / f"apply-{stamp}.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(tail))
    print(f"보고서: {OUT / f'apply-{stamp}.md'}")
    if not ok:
        print("빌드 실패 — 되돌리려면: python draft/draft_i18n.py restore " + stamp)
        sys.exit(1)


def restore(args):
    base = OUT / "backup"
    names = sorted(p.name for p in base.iterdir()) if base.exists() else []
    if not names:
        raise SystemExit("백업이 없다")
    bdir = base / (args.name or names[-1])
    for rel in json.loads((bdir / "_manifest.json").read_text(encoding="utf-8")):
        shutil.copy2(bdir / rel, INKOS / rel)
    print(f"{bdir.name} 의 원본으로 되돌렸다")
    if not args.no_build:
        ok, tail = build(print)
        print("\n".join(tail))
        sys.exit(0 if ok else 1)


def status(args):
    n = sum(1 for p in files() for _ in units(p))
    print(f"남은 번역 단위(리터럴·줄): {n}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract"); e.add_argument("--out"); e.set_defaults(f=extract)
    a = sub.add_parser("apply"); a.add_argument("csv"); a.add_argument("--dry-run", action="store_true"); a.add_argument("--no-build", action="store_true"); a.set_defaults(f=apply)
    r = sub.add_parser("restore"); r.add_argument("name", nargs="?"); r.add_argument("--no-build", action="store_true"); r.set_defaults(f=restore)
    s = sub.add_parser("status"); s.set_defaults(f=status)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = ap.parse_args()
    args.f(args)


if __name__ == "__main__":
    main()

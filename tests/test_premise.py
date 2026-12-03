"""LLM 없이 엔진 전체 흐름을 검증한다: `.venv\\Scripts\\python.exe test_wbx.py`
가짜 백엔드가 스키마에 맞는 응답을 돌려주고, 파일 구조·색인·검증·보고서를 확인한다."""
import json
import re
import shutil
import tempfile
from pathlib import Path

from common import base, llm_engine, works
from draft import draft_engine
from premise import premise_engine
from scenario import scenario_engine


class Fake:
    name = "fake"
    supports_batch = False

    def __init__(self):
        self.n = 0

    def call(self, model, effort, system, context, user, schema, max_tokens=16000):
        self.n += 1
        u = {"input": 100, "output": 50}
        if system is premise_engine.EXPAND_SYS:
            k = int(re.search(r"정확히 (\d+)개", user).group(1))
            name = re.search(r"- 이름: (.+)", user).group(1)
            name = f"가짜{self.n}" if name.startswith("(") else name
            tags = re.findall(r"^\d+\. \[(.+?)\]", user, re.M)
            return {"id": f"fake-{self.n}", "name": name, "tier": 1, "anchor": "앵커", "flipped": "뒤집음",
                    "confidence": "medium", "links": ["fake-1"],
                    "fields": [{"key": f"필드{i}", "value": str(400 + i), "tag": tags[i], "source": "생성"}
                               for i in range(k)],
                    "narrative": "첫 단락이다.\n\n둘째 단락.", "derived": [{"name": f"파생{self.n}", "type": "person",
                                                                        "why": "세금을 걷는 자"}]}, u
        if system is premise_engine.CONTRA_SYS:
            ids = re.findall(r"^- \[([a-z0-9-]+)\]", user, re.M)
            return {"tensions": [{"ref": "", "claims": ["인구 412명", "곡물 900명분"], "entities": ids[:2],
                                  "kind": "숫자 불일치", "canon_conflict": False, "decision": d,
                                  "device": "역법 개정", "explanation": "설명",
                                  "spawn": [{"name": "역법청", "type": "faction", "why": "개정 집행"}],
                                  "variants": [{"variant": "old", "summary": "옛 판본"}, {"variant": "new", "summary": "새 판본"}]}
                                 for d in ("reconcile", "keep")]}, u
        if system is premise_engine.BS_SYS:
            k = int(re.search(r"정확히 (\d+)개", user).group(1))
            ideas = [{"title": f"아이디어{i}", "pitch": "요약.", "involves": ["scenario", "없는-id"] if i else ["없는-id"],
                      "pc_hook": "훅", "new": ["새개체"], "anchor_used": i < 5} for i in range(k + 1)]
            return {"ideas": ideas}, u
        if system is premise_engine.REVIEW_SYS:
            ids = re.findall(r"^(\S+-\d{3}) \|", user, re.M)
            return {"clusters": [{"cid": "C01", "label": "묶음", "members": ids, "rep": ids[0]}],
                    "scored": [{"id": i, "novel": 5 if i == ids[2] else 3, "bind": 3, "play": 3, "spawn": 3,
                                "total": 0, "note": ""} for i in ids],
                    "rejected": [{"id": ids[-1], "reason": "정전 충돌: x"}],
                    "tension_candidates": [], "top": ids[:2]}, u
        if system is premise_engine.COMBINE_SYS:
            ids = re.findall(r"^(\S+-\d{3}) \|", user, re.M)
            assert 1 <= len(ids) <= 3, ids  # 묶음 하나당 호출 1회
            return {"title": "뼈대", "logline": "한 줄", "hook": "h", "conflict": "c", "twist": "t", "dilemma": "d",
                    "new_entities": [{"name": "새개체", "type": "place", "why": "w"}], "canon_tensions": []}, u
        raise AssertionError("알 수 없는 호출")


def main():
    import sys
    sys.stdout.reconfigure(errors="replace")  # cp949 콘솔에서 — 한 글자에 죽지 않게
    tmp = Path(tempfile.mkdtemp())
    v = premise_engine.init_vault(tmp / "vault")
    eng = llm_engine.Engine(v, Fake(), base.DEFAULT_SETTINGS, base.Log(lambda m: None))

    premise_engine.run_single(eng, {"type": "faction", "name": "가시 기사단"})  # 개체 1개면 모순 대조를 건너뛴다
    assert not premise_engine.read_index(v)["tensions"]
    # 대화형: 생성 → md 왕복 → 색인 연료 필드 → 모순 → 파생
    r = premise_engine.run_single(eng, {"type": "place", "name": "케스트렐 요새", "given": {"인구": "412"}})
    st, p, d = premise_engine.find_entity(v, r["id"])
    assert st == "draft" and len(d["fields"]) == 30, (st, len(d["fields"]))
    idx = premise_engine.read_index(v)
    e = next(x for x in idx["entities"] if x["id"] == r["id"])
    assert e["links"] == ["fake-1"] or r["id"] == "fake-1", e["links"]
    assert len(e["fields"]) == 9 and e["fields"]["필드0"] == 400, e["fields"]  # 연료 9개, 숫자 변환
    assert len(idx["tensions"]) == 2 and {t["status"] for t in idx["tensions"]} == {"resolved", "kept"}
    assert any(t["spawned"] for t in idx["tensions"]), "화해에서 파생 개체가 나와야 한다"
    assert list((v / "apocrypha").glob("*--old.md")), "유지 판본이 apocrypha 에 있어야 한다"

    # md 파싱 왕복: 파이프 문자 이스케이프
    md = premise_engine.render_md({"id": "a", "name": "A"}, [{"key": "k", "value": "x|y", "tag": "연료", "source": "given"}], "본문")
    assert premise_engine.parse_md(md)["fields"][0]["value"] == "x|y"

    # 정전 승격: 이동 + 이후 정전 블록에 등장, draft 아닌 것은 거부
    premise_engine.promote(v, r["id"])
    assert (v / "canon" / f"{r['id']}.md").exists() and r["id"] in premise_engine.canon_block(v)
    try:
        premise_engine.promote(v, r["id"]); raise AssertionError("정전 재승격은 거부돼야 한다")
    except ValueError:
        pass

    # 정전 md 는 모순 처리에서 수정되지 않는다
    before = (v / "canon" / f"{r['id']}.md").read_text(encoding="utf-8")
    premise_engine.contradict(eng, max_new=1)
    assert (v / "canon" / f"{r['id']}.md").read_text(encoding="utf-8") == before

    # 배치: 3라운드 상한
    try:
        premise_engine.run_batch(eng, [{"name": "x", "type": "event"}], rounds=4); raise AssertionError
    except ValueError:
        pass
    br = premise_engine.run_batch(eng, premise_engine.parse_seeds("의식 | practice\n장터 | place"), rounds=2)
    assert "라운드 2 완료" in br["report"], br["report"]

    # 색인 재생성: md 가 원본, tensions 유지
    n = len(premise_engine.read_index(v)["tensions"])
    premise_engine.rebuild_index(v)
    assert len(premise_engine.read_index(v)["tensions"]) == n

    # 브레인스토밍: 부문 2 × 렌즈 1 × 6개
    res = premise_engine.run_brainstorm(eng, lenses=["관계:채무·은혜", "음모:미해결 모순 활용"], per_lens=6)
    rdir = v / "brainstorm" / res["run"]
    val = premise_engine.bs_validate(rdir)
    assert all(x["ok"] and x["valid"] == 6 for x in val), val  # 무효 id 정리 + 개수 맞춤
    line = json.loads((rdir / "raw" / "관계--채무·은혜.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert line["id"] == "관계-채무-001" and line["involves"] == ["scenario"], line
    rv = json.loads((rdir / "review" / "관계.json").read_text(encoding="utf-8"))
    # 군집 1개 → 본선 1개(절반 올림). novel 5 인 본선 밖 안은 이상치. 탈락 안은 어디에도 없다
    assert rv["scored"][0]["total"] == 12 and len(rv["top"]) == 1 and rv["rejected"][0]["id"] not in rv["top"]
    assert rv["wild"] == ["관계-채무-003"], rv["wild"]
    assert "## 이상치" in (rdir / "review" / "관계.md").read_text(encoding="utf-8")
    # 강제 결합: 묶음끼리 아이디어가 겹치지 않고, 묶음마다 이상치가 먼저 들어간다
    sks = json.loads((rdir / "skeletons.json").read_text(encoding="utf-8"))["skeletons"]
    used = [i for s in sks for i in s["ideas"]]
    assert sks and len(used) == len(set(used)) == 4, used  # 본선 2 + 이상치 2 = 4개를 전부 한 번씩
    assert {sks[0]["ideas"][0], sks[1]["ideas"][0]} == {"관계-채무-003", "음모-미해결-003"}, sks
    assert "이상치 2" in res["report"], res["report"]
    assert "생성   12" in res["report"] and (rdir / "report.md").exists(), res["report"]
    assert premise_engine.seed_candidates(rdir)[0]["name"] == "새개체"

    # 그래프 데이터 + 단일 파일 내보내기
    g = premise_engine.graph_data(v)
    assert g["nodes"] and any(e["kind"] == "tension" for e in g["edges"]) and g["runs"][0]["skeletons"]
    out = premise_engine.export_graph(v)
    assert "window.WB_DATA=" in out.read_text(encoding="utf-8")

    # 폐기는 .trash 로 이동 (복구 가능)
    did = next(x["id"] for x in premise_engine.read_index(v)["entities"] if x["status"] == "draft")
    premise_engine.discard(v, did)
    assert list((v / ".trash").glob("*.md"))

    shutil.rmtree(tmp)
    print(f"OK — 가짜 호출 {eng.b.n}회, 모든 검사 통과")


def test_flow():
    main()


def _vault():
    tmp = Path(tempfile.mkdtemp())
    return premise_engine.init_vault(tmp / "vault")


def _eng(v, backend=None, **kw):
    return llm_engine.Engine(v, backend or Fake(), base.DEFAULT_SETTINGS, base.Log(lambda m: None), **kw)


def test_verify_reports_broken_link_and_duplicate_name():
    v = _vault()
    eng = _eng(v)
    premise_engine.run_single(eng, {"type": "place", "name": "같은 이름"})
    assert premise_engine.verify(v)[0] == []  # 정상 볼트: 오류 없음
    a = next(v.glob("draft/*.md"))
    d = premise_engine.parse_md(a.read_text(encoding="utf-8"))
    d["meta"]["links"] = ["없는-개체"]
    a.write_text(premise_engine.render_md(d["meta"], d["fields"], d["narrative"]), encoding="utf-8")
    d["meta"].update({"id": "copy-of-a", "links": []})
    (v / "draft" / "copy-of-a.md").write_text(premise_engine.render_md(d["meta"], d["fields"], d["narrative"]), encoding="utf-8")
    premise_engine.rebuild_index(v)
    errors, _ = premise_engine.verify(v)
    assert any("깨진 link" in e for e in errors) and any("이름 중복" in e for e in errors), errors
    assert len(errors) == 2, errors
    import subprocess, sys as _s
    r = subprocess.run([_s.executable, "-m", "premise", "--vault", str(v), "verify"], cwd=str(base.ROOT),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 1 and "Traceback" not in r.stderr, r.stderr
    shutil.rmtree(v.parent)


def test_max_usd_stops_new_calls():
    v = _vault()
    eng = _eng(v, max_usd=0.01)  # Fake 1회 = sonnet 100/50 토큰 ≈ $0.0007
    seeds = [{"type": "place", "name": f"장소{i}"} for i in range(40)]
    premise_engine.expand_many(eng, seeds)
    n = eng.calls
    assert eng.usage.total_cost() >= 0.01 and n < 40, (n, eng.usage.total_cost())
    try:
        eng.call("expand", "x", "", "y", {})
        raise AssertionError("상한 뒤 호출은 막혀야 한다")
    except llm_engine.BudgetExceeded:
        pass
    assert eng.calls == n  # 상한 뒤 호출 수가 늘지 않는다
    shutil.rmtree(v.parent)


class ShortFields(Fake):
    """필드를 하나 빼고 돌려주는 백엔드."""
    def call(self, *a, **k):
        data, u = super().call(*a, **k)
        if "fields" in data:
            data["fields"] = data["fields"][:-1]
        return data, u


def test_field_count_retry_and_defect_mark():
    v = _vault()
    b = ShortFields()
    eng = _eng(v, b)
    premise_engine.expand_many(eng, [{"type": "place", "name": "결함 장소"}])
    assert b.n == 2  # 첫 호출 + 재시도 1회
    st, p, d = premise_engine.find_entity(v, "fake-2")
    assert st == "draft" and d["meta"]["defect"] == ["필드 수 29/30"], d["meta"]
    shutil.rmtree(v.parent)


def test_promote_requires_confirm_on_canon_conflict():
    v = _vault()
    eng = _eng(v)
    premise_engine.run_single(eng, {"type": "place", "name": "A"})
    r = premise_engine.run_single(eng, {"type": "place", "name": "B"})
    idx = premise_engine.read_index(v)
    idx["tensions"].append({"id": "T-900", "claims": ["x", "y"], "entities": [r["id"]], "status": "resolved",
                            "device": "d", "spawned": [], "canon_conflict": True})
    premise_engine.write_index(v, idx)
    try:
        premise_engine.promote(v, r["id"])
        raise AssertionError("확인 없이 승격되면 안 된다")
    except premise_engine.NeedsConfirm as e:
        assert "정전 충돌 T-900" in str(e)
    assert premise_engine.find_entity(v, r["id"])[0] == "draft"
    premise_engine.promote(v, r["id"], confirm=True)
    assert premise_engine.find_entity(v, r["id"])[0] == "canon"
    shutil.rmtree(v.parent)


def test_tensions_restored_from_md_after_index_loss():
    v = _vault()
    eng = _eng(v)
    premise_engine.run_single(eng, {"type": "place", "name": "A"})
    premise_engine.run_single(eng, {"type": "place", "name": "B"})
    n = len(premise_engine.read_index(v)["tensions"])
    assert n > 0
    (v / "index.json").unlink()
    premise_engine.rebuild_index(v)
    assert len(premise_engine.read_index(v)["tensions"]) == n
    assert (v / ".git").exists() == bool(shutil.which("git"))
    import time
    time.sleep(0.05)
    idx = premise_engine.read_index(v)  # 스킬처럼 index.json 을 직접 고치면 rebuild 가 그 수정을 지킨다
    idx["tensions"][0]["status"] = "kept"
    (v / "index.json").write_text(__import__("json").dumps(idx, ensure_ascii=False), encoding="utf-8")
    premise_engine.rebuild_index(v)
    assert premise_engine.read_index(v)["tensions"][0]["status"] == "kept" and "kept" in (v / "tensions.md").read_text(encoding="utf-8")
    shutil.rmtree(v.parent)


def test_works_registry(monkeypatch=None):
    tmp = Path(tempfile.mkdtemp())
    old_dir, old_settings = works.DIR, base.SETTINGS
    works.DIR, base.SETTINGS = tmp / "works", tmp / "settings.json"
    try:
        base.save_settings({**base.DEFAULT_SETTINGS, "vault": str(tmp / "old-vault")})
        premise_engine.init_vault(tmp / "old-vault")
        L = works.listing()  # 빈 등록부 → 지금 볼트를 "main" 으로 등록
        assert L["current"] == "main" and L["works"][0]["vault"] == str((tmp / "old-vault").resolve())
        w = works.create("saga", "사가")
        assert (Path(w["vault"]) / "index.json").exists()
        works.select("saga")
        assert base.load_settings()["vault"] == w["vault"] and base.load_settings()["work"] == "saga"
        works.update("saga", scenario_dir="output/saga", bogus="x")
        assert works.get("saga")["scenario_dir"] == "output/saga" and "bogus" not in works.get("saga")
        for bad in ("../x", "A B", ""):
            try:
                works.create(bad, "x"); raise AssertionError(bad)
            except ValueError:
                pass
    finally:
        works.DIR, base.SETTINGS = old_dir, old_settings
        shutil.rmtree(tmp, ignore_errors=True)


def test_scenario_engine_parity():
    """시나리오 영역은 엔진 CLI 와 같은 결과를 내야 한다 (run·validate·qsheet). 엔진 레포가 없으면 건너뛴다."""
    import os, subprocess, sys
    import pytest
    from scenario import scenario_engine
    src = Path.home() / "claude" / "topdown_scenario_creator" / "output" / "scythia"
    if not src.exists():
        pytest.skip("topdown_scenario_creator 샘플 없음")
    tmp = Path(tempfile.mkdtemp())
    try:
        for cmd in ("run", "validate", "qsheet"):
            a, b = tmp / f"a-{cmd}", tmp / f"b-{cmd}"
            shutil.copytree(src, a); shutil.copytree(src, b)
            script, args, _ = scenario_engine.CMDS[cmd]
            sub = {"{P}": str(a), "{SEED}": str(a / "graph" / "seed.json"), "{GRAPH}": str(a / "graph"), "{QS}": str(a / "qsheets")}
            r = subprocess.run([sys.executable, script] + [sub.get(x, x) for x in args], cwd=scenario_engine.engine_dir(),
                               capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            log = []
            rc = scenario_engine.run_cmd(b, cmd, "api", log.append)
            assert rc == r.returncode, (cmd, rc, r.returncode)
            for f in a.rglob("*"):
                if f.is_file() and "state" not in f.parts:  # state 의 질문 파일은 프로젝트 경로를 주석에 적는다
                    assert f.read_bytes() == (b / f.relative_to(a)).read_bytes(), (cmd, f.relative_to(a))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()


def test_drafting_reads_inkos_project():
    """InkOS 프로젝트 판독: 책·장·검토 결과, harness.sqlite 비용, 책 밖 경로 차단. LLM·node 없이."""
    import sqlite3
    from draft import draft_engine
    root = Path(tempfile.mkdtemp())
    assert draft_engine.status(root)["exists"] is False
    (root / "inkos.json").write_text("{}", encoding="utf-8")
    src = root / "works" / "b1" / "source"
    (src / "chapters").mkdir(parents=True)
    (src / "book.json").write_text(json.dumps({"id": "b1", "title": "책", "targetChapters": 3, "createdAt": "2026"}), encoding="utf-8")
    (src / "chapters" / "index.json").write_text(json.dumps([{"number": 1, "title": "첫", "wordCount": 1500,
        "observations": [{"code": "x", "summary": "s", "assessment": "issue"}]}]), encoding="utf-8")
    (src / "chapters" / "0001_첫.md").write_text("# 第1章 첫\n본문", encoding="utf-8")
    (root / ".inkos").mkdir()
    c = sqlite3.connect(root / ".inkos" / "harness.sqlite")
    c.execute("create table creative_episode_events (episode_id, seq, timestamp, type, work_id, capability_id, action_id, payload_json)")
    u = {"input": 1_000_000, "output": 100_000, "cacheRead": 0, "cacheWrite": 1_000_000}
    c.execute("insert into creative_episode_events values ('e',1,'2026-12-02T00:00:00.000Z','model-call-completed','b1','','',?)",
              (json.dumps({"response": {"model": "claude-sonnet-5-5", "usage": u}}),))
    c.commit(); c.close()
    st = draft_engine.status(root)
    b = st["books"][0]
    assert b["chapters"][0]["file"] == "0001_첫.md" and b["chapters"][0]["observations"][0]["assessment"] == "issue"
    assert st["usage"]["usd"] == 2 + 1 + 2.5  # 입력 $2 + 출력 $1 + 캐시 쓰기 1.25배 $2.5
    assert draft_engine.usage(root, "2026-12-03")["calls"] == 0
    assert "본문" in draft_engine.chapter(root, "b1", 1)["text"]
    for bad in ("../..", "b2"):
        try:
            draft_engine.chapter(root, bad, 1); raise AssertionError(bad)
        except ValueError:
            pass
    shutil.rmtree(root, ignore_errors=True)

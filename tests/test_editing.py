"""편집 영역 — StoryDeck(writing_with_ai) 결정적 테스트를 통합판으로 옮긴 것 (LLM 없음).
원본: tests/test_nwreader·test_pipeline_support·test_consistency·test_vcs·test_imports. 바뀐 이름만 바꿨다."""
import re
import shutil
from pathlib import Path

import pytest

from common import base, bridges
from editing import editing_engine, editing_nwreader
from premise import premise_engine
from scenario import scenario_engine

FIXTURE_NW = Path(__file__).parent / "fixtures" / "sample_novel"


# ── nwreader (원본 그대로 가져온 파서) ──

def test_parse_project_meta():
    proj = editing_nwreader.parse_project(FIXTURE_NW)
    assert (proj.title, proj.author, proj.file_version, proj.warnings, len(proj.items)) == ("감정평가사", "테스트 저자", "1.5", [], 6)


def test_tree_hierarchy():
    roots = editing_nwreader.project_tree(FIXTURE_NW)["roots"]
    assert [r["class"] for r in roots] == ["NOVEL", "CHARACTER"] and roots[0]["name"] == "소설"
    ch = roots[0]["children"][0]
    assert ch["name"] == "1장 · 몰락" and [s["name"] for s in ch["children"]] == ["첫 감정", "재회"]


def test_tags_extracted():
    tree = editing_nwreader.project_tree(FIXTURE_NW)
    sc = tree["roots"][0]["children"][0]["children"][0]
    assert sc["tags"]["pov"] == ["하진"] and sc["tags"]["char"] == ["하진", "도윤"] and sc["tags"]["location"] == ["서울"]
    assert "유품" in sc["tags"]["synopsis"]
    ch = tree["roots"][1]["children"][0]
    assert ch["tags"]["tag"] == "하진" and ch["layout"] == "NOTE"


def test_mention_tag():
    assert editing_nwreader.project_tree(FIXTURE_NW)["roots"][0]["children"][0]["children"][1]["tags"]["mention"] == ["도윤"]


def test_tree_without_tags():
    assert "tags" not in editing_nwreader.project_tree(FIXTURE_NW, with_tags=False)["roots"][0]["children"][0]["children"][0]


def test_stats():
    s = editing_nwreader.project_stats(FIXTURE_NW)
    assert s["counts"]["roots"] == 2 and s["counts"]["files"] == 4 and s["counts"]["novelFiles"] == 3 and s["counts"]["noteFiles"] == 1
    assert s["totals"]["novelWords"] == 120 and s["headings"] == {"H1": 2, "H3": 2}


def test_missing_project_raises():
    with pytest.raises(editing_nwreader.NwReaderError):
        editing_nwreader.parse_project("does/not/exist")


# ── 산출물 md ──

def test_workspace_write_and_read_frontmatter(tmp_path):
    p = editing_engine.write_output(tmp_path, "review-report", "3장 합평", {"type": "review-report", "work": "작품A", "models": ["a", "b"]}, "# 리포트\n본문")
    assert "30_reviews" in p
    fm = editing_engine.read_frontmatter(p)
    assert fm["type"] == "review-report" and fm["models"] == ["a", "b"] and "created_at" in fm


def test_workspace_slug_and_subdir(tmp_path):
    p = editing_engine.write_output(tmp_path, "meeting", "안건: 결말?/방향", {"type": "meeting"}, "x")
    assert "00_meetings" in p and "?" not in p and "/" not in p.split("00_meetings")[1]
    assert editing_engine.outputs(tmp_path)[0]["kind"] == "meeting"


# ── nwreader 헬퍼 ──

def test_read_doc_body_strips_header():
    body = editing_nwreader.read_doc_body(editing_nwreader.parse_project(FIXTURE_NW), "1a00000000003")
    assert "%%~name" not in body and "@pov: 하진" in body and "낡은 반지" in body


def test_tag_index():
    assert editing_nwreader.tag_index(editing_nwreader.parse_project(FIXTURE_NW)).get("하진") == "2b00000000002"


def test_subtree_files():
    assert [f.name for f in editing_nwreader.subtree_files(editing_nwreader.parse_project(FIXTURE_NW), "1a00000000002")] == ["1장 · 몰락", "첫 감정", "재회"]


# ── 합평·일관성 점검 입력 ──

def test_review_extract_target():
    label, text, notes = editing_engine.extract_target(editing_nwreader.parse_project(FIXTURE_NW), "1a00000000002")
    assert label == "1장 · 몰락" and "첫 감정" in text and "재회" in text and "몰락한 감정평가사" in notes


def test_review_extract_unknown_target():
    with pytest.raises(editing_engine.EditError):
        editing_engine.extract_target(editing_nwreader.parse_project(FIXTURE_NW), "nope")


def test_gather_whole_work():
    label, text, notes = editing_engine.gather(editing_nwreader.parse_project(FIXTURE_NW), None)
    assert "전체" in label and "첫 감정" in text and "재회" in text
    assert "몰락한 감정평가사" in notes and "몰락한 감정평가사" not in text


def test_gather_scoped():
    label, text, notes = editing_engine.gather(editing_nwreader.parse_project(FIXTURE_NW), "1a00000000002")
    assert label == "1장 · 몰락" and "첫 감정" in text and "몰락한 감정평가사" in notes


def test_gather_bad_scope():
    with pytest.raises(editing_engine.EditError):
        editing_engine.gather(editing_nwreader.parse_project(FIXTURE_NW), "nope")


# ── 스냅샷·diff (git 명령) ──

def _copy(tmp_path):
    shutil.copytree(FIXTURE_NW, tmp_path / "proj")
    return tmp_path / "proj", tmp_path / "ws"


def test_snapshot_and_diff(tmp_path):
    proj, ws = _copy(tmp_path)
    s1 = editing_engine.snapshot(ws, proj, "초고")
    assert s1["git_hash"] and s1["stats"]["counts"]["files"] == 4 and editing_engine.is_clean(proj)
    assert editing_engine.snapshot(ws, proj, "변경없음")["git_hash"] == s1["git_hash"]
    sc = proj / "content" / "1a00000000003.nwd"
    sc.write_text(sc.read_text(encoding="utf-8") + "\n새 문단 추가.\n", encoding="utf-8")
    assert not editing_engine.is_clean(proj)
    s2 = editing_engine.snapshot(ws, proj, "수정")
    assert s2["git_hash"] != s1["git_hash"]
    d = editing_engine.diff(proj, s1["git_hash"], s2["git_hash"])
    ch = next(f for f in d["files"] if "1a00000000003.nwd" in f["path"])
    assert "새 문단 추가" in ch["patch"] and ch["change"] == "modified"
    assert len(editing_engine.list_snapshots(ws)) >= 3


def test_snapshot_report_link_and_resolution(tmp_path):
    proj, ws = _copy(tmp_path)
    rep = editing_engine.write_output(ws, "review-report", "합평", {"type": "review-report"}, "# 합평\n## 수정 과제 Top 5\n1. 페이싱 개선")
    rel = str(Path(rep).relative_to(ws).as_posix())
    s = editing_engine.snapshot(ws, proj, "합평 반영 퇴고", report=rel)
    assert s["report"] == rel and editing_engine.list_snapshots(ws)[0]["report"] == rel
    assert "페이싱 개선" in editing_engine.linked_report_text(ws, s["git_hash"])
    assert editing_engine.linked_report_text(ws, "0" * 40) is None


def test_diff_bad_hash(tmp_path):
    proj, ws = _copy(tmp_path)
    editing_engine.snapshot(ws, proj, "s1")
    with pytest.raises(editing_engine.EditError):
        editing_engine.diff(proj, "deadbeef", "cafebabe")


# ── 외부 자료(imports)와 맥락 경로 강제 ──

def test_list_imports(tmp_path):
    d = editing_engine.imports_dir(tmp_path)
    (d / "chaishu.md").write_text("# 분석", encoding="utf-8")
    (d / "plan.json").write_text('{"theme": "복수"}', encoding="utf-8")
    (d / "ignored.png").write_bytes(b"\x89PNG")
    fs = editing_engine.list_imports(tmp_path)
    assert sorted(f["name"] for f in fs) == ["chaishu.md", "plan.json"] and all("size" in f and "modified" in f for f in fs)


def test_context_path_traversal_blocked(tmp_path):
    ws = tmp_path / "ws"
    secret = tmp_path / "secret.txt"
    secret.write_text("이건 절대 LLM에 들어가면 안 됨", encoding="utf-8")
    refs = [str(secret), str(editing_engine.imports_dir(ws) / ".." / ".." / "secret.txt"), "../secret.txt"]
    assert editing_engine.safe_context_paths(ws, refs) == [] and editing_engine.read_context_files(ws, refs) == ""


def test_context_inside_workspace_allowed(tmp_path):
    f = editing_engine.imports_dir(tmp_path) / "ok.md"
    f.write_text("허용되는 외부 자료", encoding="utf-8")
    assert len(editing_engine.safe_context_paths(tmp_path, [str(f)])) == 1
    t = editing_engine.read_context_files(tmp_path, ["imports/ok.md"])
    assert "허용되는 외부 자료" in t and "ok.md" in t


def test_context_empty_and_missing(tmp_path):
    assert editing_engine.read_context_files(tmp_path, None) == "" and editing_engine.read_context_files(tmp_path, ["없는파일.md"]) == ""


# ── 파이프라인 흐름 (가짜 엔진) ──

def test_pipelines_with_fake_engine(tmp_path):
    proj, ws = _copy(tmp_path)

    class Fake:
        calls = []
        log = staticmethod(lambda m: None)
        workers = staticmethod(lambda: 4)

        def call(self, role, system, ctx, user, schema, max_tokens=0):
            self.calls.append((role, user))
            return {"text": f"응답{len(self.calls)}"}
    eng = Fake()
    r = editing_engine.run_cmd(eng, ws, "작품", str(proj), {"cmd": "review", "handle": "1a00000000002"})
    assert len(eng.calls) == 5 and all(c[0] == "editing" for c in eng.calls)  # 4인 + 사회자
    assert sum("[설정 노트(태그 데이터)]" in u for _, u in eng.calls[:4]) == 1  # 설정 노트는 설정 검증관에게만
    assert (ws / r["paths"][0]).exists()
    assert len(editing_engine.run_cmd(eng, ws, "작품", str(proj), {"cmd": "drafts", "card": "장면", "n": 3})["paths"]) == 3
    editing_engine.run_cmd(eng, ws, "작품", "", {"cmd": "meeting", "topic": "결말"})
    assert len(eng.calls) == 5 + 3 + 7  # 회의: 3 + 3 + 사회자
    with pytest.raises(editing_engine.EditError):
        editing_engine.run_cmd(eng, ws, "작품", "", {"cmd": "consistency"})
    assert base.DEFAULT_SETTINGS["roles"]["editing"]["model"] == "sonnet"


# ── 영역 연계 (P5) ──

def _vault(tmp_path):
    import json
    v = tmp_path / "vault"
    premise_engine.init_vault(v)
    idx = premise_engine.read_index(v)
    idx["entities"] = {
        "ha": {"id": "ha", "name": "하린", "type": "person", "status": "canon", "anchor": "실존인물X", "fields": {"나이": "17", "직업": "낙타몰이꾼"}},
        "fort": {"id": "fort", "name": "북쪽 요새", "type": "place", "status": "draft", "fields": {"규모": "8,400명"}},
    }
    idx["tensions"] = [{"id": "T-001", "status": "resolved", "device": "장부는 사람이 아니라 채무 명의를 센다. 그래서 숫자가 둘이다.", "claims": [], "entities": []}]
    (v / "index.json").write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
    return v


def test_bridge_canon_digest_hides_anchor_and_marks_draft(tmp_path):
    from common import bridges
    v = _vault(tmp_path)
    text, n = bridges.canon_digest(v)
    assert n == 1 and "하린" in text and "북쪽 요새" not in text and "실존인물X" not in text
    text, n = bridges.canon_digest(v, include_draft=True)
    assert n == 2 and "북쪽 요새 (미확정)" in text and "T-001" in text


def test_bridge_to_scenario_block_is_idempotent_and_read_by_engine(tmp_path):
    import sys
    from common import bridges
    from scenario import scenario_engine
    v = _vault(tmp_path)
    root = tmp_path / "sc"
    (root / "input").mkdir(parents=True)
    src = (Path(scenario_engine.DEFAULT_ENGINE) / "planning_template.md").read_text(encoding="utf-8").replace("\n", "\r\n")
    (root / "input" / "기획서.md").write_bytes(src.encode("utf-8"))
    for _ in range(2):  # 두 번 보내도 블록은 하나
        r = bridges.to_scenario(v, root, include_draft=True)
    out = (root / "input" / "기획서.md").read_bytes().decode("utf-8")
    assert r == {**r, "people": 1, "others": 1, "rules": 1}
    assert out.count(bridges.END) == 3 and "\n" not in out.replace("\r\n", "")  # 절 3곳, CRLF 유지
    stripped = re.sub(r"\r\n<!-- 설정증식 연계 시작.*?<!-- 설정증식 연계 끝 -->", "", out, flags=re.S)
    assert [l for l in stripped.split("\r\n") if l.strip()] == [l for l in src.split("\r\n") if l.strip()]  # 사용자 줄은 그대로(빈 줄 제외)
    sys.path.insert(0, str(Path(scenario_engine.DEFAULT_ENGINE) / "engine"))
    import intake
    found = {(f["field"], f["value"]) for f in intake.scan(root)[0]}
    assert any(fld == "characters" and "하린" in val for fld, val in found), found
    assert any(fld == "world_rules" and "채무 명의" in val for fld, val in found), found


def test_bridge_to_editing_and_file_target(tmp_path):
    import json
    from common import bridges
    ink = tmp_path / "ink"
    src = ink / "works" / "b1" / "source"
    (src / "chapters").mkdir(parents=True)
    (ink / "inkos.json").write_text("{}", encoding="utf-8")
    (src / "book.json").write_text(json.dumps({"id": "b1"}), encoding="utf-8")
    (src / "chapters" / "0002_우물.md").write_text("# 第2章 우물\n물이 없다.", encoding="utf-8")
    ws = tmp_path / "ws"
    r = bridges.to_editing(ink, "b1", 2, ws)
    assert r["file"] == "imports/inkos-b1-0002.md"
    label, text, notes = editing_engine.file_target(ws, r["file"], "정전 요약")
    assert label == "inkos-b1-0002" and text.startswith("# 第2章") and notes == "정전 요약"
    f = bridges.feedback(tmp_path / "vault", "30_reviews/x.md", "눈 색 모순")
    assert "눈 색 모순" in Path(f["file"]).read_text(encoding="utf-8")

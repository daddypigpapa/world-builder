"""tools/inkos_i18n.py 왕복: 추출 → 번역 → 반영. 템플릿 속 중첩 문자열·이스케이프·정규식·주석·CRLF."""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "tools"))
import inkos_i18n as T  # noqa: E402

TS = ('// 注释不翻译\r\n'
      'const a = `第${n}章 ${zh ? "中文" : "en"}完成`;\r\n'
      'const b = "第一行\\n第二行";\r\n'
      'if (x.includes("主要角色")) y = /第(\\d+)章/;\r\n'
      'const c = 10 / 2; const d = "主要角色";\r\n')
MD = "# 标题\n- 使用 `inkos write` 命令\n"


def test_roundtrip(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.ts").write_bytes(TS.encode("utf-8"))
    (tmp_path / "src" / "s.md").write_bytes(MD.encode("utf-8"))
    monkeypatch.setattr(T, "INKOS", tmp_path)
    monkeypatch.setattr(T, "TARGETS", [("src", ".ts"), ("src", ".md")])
    monkeypatch.setattr(T, "OUT", tmp_path / "out")
    monkeypatch.setattr(T, "PROTECT", set())
    (tmp_path / "out").mkdir()
    out = tmp_path / "out" / "inkos_zh.csv"  # apply 가 id 로 원문을 되살리는 원본
    T.extract(type("A", (), {"out": str(out)}))
    rows = {r["원문"]: r for r in csv.DictReader(open(out, encoding="utf-8-sig"))}
    assert set(rows) == {"第⟦1⟧章 ⟦2⟧完成", "中文", "第一行⟦1⟧第二行", "主要角色", "/第(\\d+)章/", "⟦1⟧标题", "⟦1⟧使用 ⟦2⟧ 命令"}
    assert rows["主要角色"]["횟수"] == "2" and "판정용" in rows["主要角色"]["주의"]
    assert rows["/第(\\d+)章/"]["종류"] == "정규식"
    ko = {"第⟦1⟧章 ⟦2⟧完成": "제⟦1⟧장 ⟦2⟧ 완료", "中文": "한국어", "第一行⟦1⟧第二行": '첫 줄⟦1⟧둘째 "줄"',
          "主要角色": "주요 인물", "⟦1⟧标题": "⟦1⟧제목", "⟦1⟧使用 ⟦2⟧ 命令": "⟦1⟧⟦2⟧ 명령을 쓴다",
          "/第(\\d+)章/": "/제(\\d+)장/"}
    for r in rows.values():
        r["한국어"] = ko.get(r["원문"], "")
    # 시트 흉내: 원문이 수식 오류로 깨진 행은 거부, 판정용·정규식 행의 번역은 무시
    rows["中文"]["원문"] = "#NAME?"
    tr = tmp_path / "ko.csv"
    with open(tr, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=T.CSV_HEAD)
        w.writeheader()
        w.writerows(rows.values())
    T.apply(type("A", (), {"csv": str(tr), "dry_run": False, "no_build": True}))
    got = (tmp_path / "src" / "a.ts").read_bytes().decode("utf-8")
    assert got == ('// 注释不翻译\r\n'
                   'const a = `제${n}장 ${zh ? "中文" : "en"} 완료`;\r\n'
                   'const b = "첫 줄\\n둘째 \\"줄\\"";\r\n'
                   'if (x.includes("主要角色")) y = /第(\\d+)章/;\r\n'
                   'const c = 10 / 2; const d = "主要角色";\r\n')
    assert (tmp_path / "src" / "s.md").read_text(encoding="utf-8") == "# 제목\n- `inkos write` 명령을 쓴다\n"
    T.restore(type("A", (), {"name": None, "no_build": True}))
    assert (tmp_path / "src" / "a.ts").read_bytes().decode("utf-8") == TS

"""novelWriter 프로젝트 리더 (자체 파서).

novelWriter 프로젝트는 다음으로 구성된다:
  - ``nwProject.nwx``  : 프로젝트 메타 + 문서 트리 (XML, fileVersion 1.5 기준)
  - ``content/<handle>.nwd`` : 문서별 플레인텍스트 (헤더 %%~ + 본문 + @태그)

설계서 3.3절 L1(읽기 전용) 규약: **파일을 절대 수정하지 않는다.** 공식 PyQt 패키지를
임포트하는 대신, 포맷이 단순 XML+텍스트이므로 자체 파싱한다(설계서가 명시한 폴백).

한계: fileVersion 1.5(novelWriter 2.x대) 기준으로 작성. 상위 버전에서 스키마가 바뀌면
경고를 남기고 가능한 범위까지 파싱한다.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

# 이 파서가 검증한 nwx fileVersion. 상위는 파싱은 하되 경고를 남긴다.
KNOWN_FILE_VERSIONS = {"1.5"}

# .nwd 헤더 라인 (`%%~key: value`)
_HEADER_RE = re.compile(r"^%%~(\w+):\s*(.*)$")
# 태그 라인 (`@keyword: value`) — 반드시 줄 맨 앞
_TAG_RE = re.compile(r"^@(\w+):\s*(.*)$")
# 코멘트 라인 (`%Key: value`) — `%%`(헤더)는 제외
_COMMENT_RE = re.compile(r"^%(?!%)(\S[^:]*):\s*(.*)$")


class NwReaderError(Exception):
    """프로젝트를 읽을 수 없을 때."""


@dataclass
class NWItem:
    """nwProject.nwx의 <item> 하나."""

    handle: str
    parent: str | None
    root: str
    order: int
    type: str  # ROOT | FOLDER | FILE
    klass: str  # NOVEL | CHARACTER | PLOT | WORLD | ...
    layout: str | None  # DOCUMENT | NOTE (FILE만)
    name: str
    status: str | None = None
    importance: str | None = None
    active: bool = True
    heading: str | None = None
    char_count: int = 0
    word_count: int = 0
    para_count: int = 0
    children: list["NWItem"] = field(default_factory=list)

    def to_dict(self, tags: dict | None = None) -> dict:
        node: dict = {
            "handle": self.handle,
            "name": self.name,
            "type": self.type,
            "class": self.klass,
            "layout": self.layout,
            "order": self.order,
            "active": self.active,
            "heading": self.heading,
            "wordCount": self.word_count,
            "charCount": self.char_count,
            "paraCount": self.para_count,
            "status": self.status,
            "importance": self.importance,
        }
        if tags is not None:
            node["tags"] = tags
        node["children"] = [c.to_dict() for c in self.children]
        return node


@dataclass
class NWProject:
    """파싱된 프로젝트 전체."""

    path: Path
    project_id: str | None
    title: str
    author: str
    file_version: str
    items: dict[str, NWItem]  # handle -> item
    roots: list[NWItem]  # 최상위(ROOT) 노드들, order순
    content_attrs: dict[str, int]  # <content>의 items/novelWords/... 집계
    warnings: list[str]
    status_labels: dict[str, str] = field(default_factory=dict)  # status key -> 라벨


# ---------------------------------------------------------------------------
# nwProject.nwx 파싱
# ---------------------------------------------------------------------------

def _project_file(nw_path: Path) -> Path:
    """프로젝트 폴더 또는 nwx 파일 경로를 받아 nwx 파일 경로를 돌려준다."""
    nw_path = Path(nw_path)
    if nw_path.is_dir():
        candidate = nw_path / "nwProject.nwx"
        if not candidate.exists():
            raise NwReaderError(f"nwProject.nwx 없음: {nw_path}")
        return candidate
    if nw_path.suffix == ".nwx":
        return nw_path
    raise NwReaderError(f"novelWriter 프로젝트 경로가 아님: {nw_path}")


def _int(value: str | None, default: int = 0) -> int:
    try:
        return int(value) if value is not None else default
    except (ValueError, TypeError):
        return default


def parse_project(nw_path: str | Path, with_tags: bool = False) -> NWProject:
    """nwProject.nwx를 파싱해 NWProject를 돌려준다. 파일은 수정하지 않는다."""
    nwx = _project_file(nw_path)
    proj_dir = nwx.parent
    warnings: list[str] = []

    try:
        tree = ET.parse(nwx)
    except ET.ParseError as exc:
        raise NwReaderError(f"nwProject.nwx XML 파싱 실패: {exc}") from exc
    root_el = tree.getroot()

    if root_el.tag != "novelWriterXML":
        raise NwReaderError(
            f"루트 엘리먼트가 novelWriterXML이 아님: <{root_el.tag}>"
        )

    file_version = root_el.get("fileVersion", "")
    if file_version not in KNOWN_FILE_VERSIONS:
        warnings.append(
            f"미검증 fileVersion={file_version!r} (검증됨: {sorted(KNOWN_FILE_VERSIONS)}). "
            "가능한 범위까지 파싱함."
        )

    proj_el = root_el.find("project")
    project_id = proj_el.get("id") if proj_el is not None else None
    title = _text(proj_el, "name") if proj_el is not None else ""
    author = _text(proj_el, "author") if proj_el is not None else ""

    status_labels: dict[str, str] = {}
    settings_el = root_el.find("settings")
    if settings_el is not None:
        status_el = settings_el.find("status")
        if status_el is not None:
            for entry in status_el.findall("entry"):
                key = entry.get("key")
                if key:
                    status_labels[key] = (entry.text or "").strip()

    content_el = root_el.find("content")
    if content_el is None:
        raise NwReaderError("nwProject.nwx에 <content> 없음")

    content_attrs = {
        "items": _int(content_el.get("items")),
        "novelWords": _int(content_el.get("novelWords")),
        "notesWords": _int(content_el.get("notesWords")),
        "novelChars": _int(content_el.get("novelChars")),
        "notesChars": _int(content_el.get("notesChars")),
    }

    items: dict[str, NWItem] = {}
    for item_el in content_el.findall("item"):
        handle = item_el.get("handle")
        if not handle:
            continue
        parent = item_el.get("parent")
        parent = None if parent in (None, "None", "") else parent
        meta_el = item_el.find("meta")
        name_el = item_el.find("name")

        items[handle] = NWItem(
            handle=handle,
            parent=parent,
            root=item_el.get("root", handle),
            order=_int(item_el.get("order")),
            type=item_el.get("type", "FILE"),
            klass=item_el.get("class", ""),
            layout=item_el.get("layout"),
            name=(name_el.text or "").strip() if name_el is not None else "",
            status=name_el.get("status") if name_el is not None else None,
            importance=name_el.get("import") if name_el is not None else None,
            active=(name_el.get("active", "yes") == "yes") if name_el is not None else True,
            heading=meta_el.get("heading") if meta_el is not None else None,
            char_count=_int(meta_el.get("charCount")) if meta_el is not None else 0,
            word_count=_int(meta_el.get("wordCount")) if meta_el is not None else 0,
            para_count=_int(meta_el.get("paraCount")) if meta_el is not None else 0,
        )

    roots = _build_hierarchy(items, warnings)

    proj = NWProject(
        path=proj_dir,
        project_id=project_id,
        title=title,
        author=author,
        file_version=file_version,
        items=items,
        roots=roots,
        content_attrs=content_attrs,
        warnings=warnings,
        status_labels=status_labels,
    )
    # with_tags는 tree() 빌드 시 지연 로드하므로 여기선 플래그만 의미 없음 — 인터페이스 통일용.
    return proj


def _text(el, tag: str) -> str:
    if el is None:
        return ""
    child = el.find(tag)
    return (child.text or "").strip() if child is not None and child.text else ""


def _build_hierarchy(items: dict[str, NWItem], warnings: list[str]) -> list[NWItem]:
    """parent 링크로 트리를 구성하고 각 레벨을 order로 정렬한다."""
    roots: list[NWItem] = []
    for item in items.values():
        if item.parent is None:
            roots.append(item)
        else:
            parent = items.get(item.parent)
            if parent is None:
                warnings.append(
                    f"고아 아이템 {item.handle} (parent={item.parent} 없음) → 루트로 승격"
                )
                roots.append(item)
            else:
                parent.children.append(item)

    def _sort(nodes: list[NWItem]) -> None:
        nodes.sort(key=lambda n: n.order)
        for n in nodes:
            _sort(n.children)

    _sort(roots)
    return roots


# ---------------------------------------------------------------------------
# .nwd 문서 파싱 (태그·시놉시스)
# ---------------------------------------------------------------------------

def read_doc_meta(proj: NWProject, handle: str) -> dict:
    """content/<handle>.nwd에서 @태그와 %코멘트를 추출한다. 본문은 반환하지 않는다.

    반환 형식:
      {"tag": "하진", "pov": ["하진"], "char": ["하진","도윤"],
       "location": [...], "mention": [...], "synopsis": "...", "comments": {...}}
    본문 없거나 태그 없으면 빈 dict의 해당 키들이 비어 있다.
    """
    nwd = proj.path / "content" / f"{handle}.nwd"
    result: dict = {"tag": None, "synopsis": None, "comments": {}}
    if not nwd.exists():
        return result

    text = nwd.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if not line or line[0] not in "@%":
            # 태그·코멘트는 문단 사이 아무 곳에나 올 수 있어 계속 스캔한다.
            continue
        if line.startswith("%%~"):
            continue  # 문서 헤더 — 무시
        m = _TAG_RE.match(line)
        if m:
            key, raw = m.group(1).lower(), m.group(2).strip()
            if key == "tag":
                result["tag"] = raw or None
            else:
                values = [v.strip() for v in raw.split(",") if v.strip()]
                result.setdefault(key, [])
                result[key].extend(values)
            continue
        c = _COMMENT_RE.match(line)
        if c:
            key, raw = c.group(1).strip(), c.group(2).strip()
            if key.lower() == "synopsis":
                result["synopsis"] = raw
            else:
                result["comments"][key] = raw
    return result


def read_doc_body(proj: NWProject, handle: str) -> str:
    """content/<handle>.nwd에서 %%~ 헤더를 제외한 본문(태그·주석·산문)을 돌려준다."""
    nwd = proj.path / "content" / f"{handle}.nwd"
    if not nwd.exists():
        return ""
    lines = nwd.read_text(encoding="utf-8", errors="replace").splitlines()
    body = [ln for ln in lines if not ln.startswith("%%~")]
    return "\n".join(body).strip()


def tag_index(proj: NWProject) -> dict[str, str]:
    """@tag 값 → 그 태그를 선언한 문서 handle (인물·장소 노트 역참조용)."""
    index: dict[str, str] = {}
    for item in proj.items.values():
        if item.type != "FILE":
            continue
        meta = read_doc_meta(proj, item.handle)
        if meta.get("tag"):
            index[meta["tag"]] = item.handle
    return index


def subtree_files(proj: NWProject, handle: str) -> list[NWItem]:
    """handle 자신 + 모든 하위 FILE 문서를 트리 순서로 돌려준다."""
    root = proj.items.get(handle)
    if root is None:
        return []
    out: list[NWItem] = []

    def walk(item: NWItem) -> None:
        if item.type == "FILE":
            out.append(item)
        for c in item.children:
            walk(c)

    walk(root)
    return out


# ---------------------------------------------------------------------------
# 트리 / 통계 JSON
# ---------------------------------------------------------------------------

def project_tree(nw_path: str | Path, with_tags: bool = True) -> dict:
    """설계서 6장 GET /novel/tree 응답용 JSON."""
    proj = parse_project(nw_path)

    def node_dict(item: NWItem) -> dict:
        tags = None
        if with_tags and item.type == "FILE":
            meta = read_doc_meta(proj, item.handle)
            tags = {k: v for k, v in meta.items() if v}
        d = {
            "handle": item.handle,
            "name": item.name,
            "type": item.type,
            "class": item.klass,
            "layout": item.layout,
            "order": item.order,
            "active": item.active,
            "heading": item.heading,
            "wordCount": item.word_count,
            "charCount": item.char_count,
            "status": item.status,
        }
        if tags is not None:
            d["tags"] = tags
        d["children"] = [node_dict(c) for c in item.children]
        return d

    return {
        "projectId": proj.project_id,
        "title": proj.title,
        "author": proj.author,
        "fileVersion": proj.file_version,
        "roots": [node_dict(r) for r in proj.roots],
        "warnings": proj.warnings,
    }


def project_stats(nw_path: str | Path) -> dict:
    """설계서 6장 GET /novel/stats 응답용 JSON (단어수·장수·문서수)."""
    proj = parse_project(nw_path)

    file_count = 0
    folder_count = 0
    root_count = 0
    novel_files = 0
    note_files = 0
    heading_counts: dict[str, int] = {}
    status_board: dict[str, int] = {}
    for item in proj.items.values():
        if item.type == "FILE":
            file_count += 1
            if item.layout == "NOTE":
                note_files += 1
            else:
                novel_files += 1
                # 상태 보드는 소설 문서(원고)만 집계
                label = proj.status_labels.get(item.status or "", item.status or "미지정")
                status_board[label] = status_board.get(label, 0) + 1
            if item.heading:
                heading_counts[item.heading] = heading_counts.get(item.heading, 0) + 1
        elif item.type == "FOLDER":
            folder_count += 1
        elif item.type == "ROOT":
            root_count += 1

    return {
        "projectId": proj.project_id,
        "title": proj.title,
        "totals": proj.content_attrs,
        "counts": {
            "items": len(proj.items),
            "roots": root_count,
            "folders": folder_count,
            "files": file_count,
            "novelFiles": novel_files,
            "noteFiles": note_files,
        },
        "headings": heading_counts,
        "statusBoard": status_board,
        "warnings": proj.warnings,
    }

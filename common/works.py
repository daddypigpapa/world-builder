"""작품 등록부 — 한 작품을 네 모듈(설정·시나리오·집필·편집)의 저장 위치로 잇는다.

works/<id>.json 한 파일이 작품 하나다. 지금 고른 작품은 settings.json 의 "work".
작품을 고르면 settings.vault 가 그 작품의 볼트로 바뀐다 (설정증식 모듈은 vault 만 본다).
"""
import json
import re
from pathlib import Path

from common import base
from premise import premise_engine

DIR = base.ROOT / "works"
LINKS = ("vault", "scenario_dir", "inkos_dir", "nw_path")  # 모듈별 저장 위치 (빈 값 = 아직 연결 안 함)


def _path(wid):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", wid or ""):
        raise ValueError("작품 id 는 영문 소문자·숫자·하이픈 (최대 41자)")
    return DIR / f"{wid}.json"


def get(wid):
    return json.loads(base.rd(_path(wid)))


def save(w):
    base.wr(_path(w["id"]), json.dumps(w, ensure_ascii=False, indent=2))
    return w


def all_works():
    return [json.loads(base.rd(p)) for p in sorted(DIR.glob("*.json"))]


def create(wid, title, vault=""):
    """작품을 등록한다. vault 를 비우면 works/<id>/vault 에 새 볼트를 만든다."""
    if _path(wid).exists():
        raise ValueError(f"이미 있는 작품: {wid}")
    v = Path(vault).expanduser() if vault else DIR / wid / "vault"
    premise_engine.init_vault(v)
    return save({"id": wid, "title": title or wid, "vault": str(v.resolve()), "scenario_dir": "",
                 "inkos_dir": "", "nw_path": "", "created": base.today()})


def update(wid, **fields):
    w = get(wid)
    for k, val in fields.items():
        if k in LINKS + ("title",):
            w[k] = val
    return save(w)


def select(wid):
    w = get(wid)
    s = base.load_settings()
    s["work"], s["vault"] = wid, w["vault"]
    base.save_settings(s)
    return w


def listing():
    """등록부가 비어 있으면 지금 설정된 볼트를 첫 작품("main")으로 등록한다 (기존 사용자 이전용)."""
    s = base.load_settings()
    if not any(DIR.glob("*.json")):
        save({"id": "main", "title": "기본 작품", "vault": str(Path(s["vault"]).resolve()), "scenario_dir": "",
              "inkos_dir": "", "nw_path": "", "created": base.today()})
        select("main")
        s = base.load_settings()
    return {"current": s.get("work"), "works": all_works()}

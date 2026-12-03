"""네 팀이 함께 쓰는 부품 — 경로·파일 읽기쓰기·설정·로그·쓰기 잠금."""
import json
import random
import re
import string
import threading
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "settings.json"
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

"""LLM 백엔드 2종. 둘 다 call()이 (dict, usage) 를 돌려준다.

- CliBackend : `claude -p` 하위 프로세스. 구독 사용량으로 처리 (선택지 A).
- ApiBackend : anthropic SDK. 프롬프트 캐시(1h) + Batch API 50% 할인 (선택지 B).
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

MODEL_IDS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
# 1M 토큰당 (입력, 출력, 캐시 읽기). 캐시 1시간 저장 = 입력가 2배. Haiku 는 프롬프트 10만 토큰 이하 가격.
PRICES = {"haiku": (0.10, 0.50, 0.01), "sonnet": (2.0, 10.0, 0.10), "opus": (4.0, 20.0, 0.20)}


class LLMError(Exception):
    pass


def alias(model):
    for a, mid in MODEL_IDS.items():
        if model in (a, mid):
            return a
    return model


def cost(model, u, batch=False):
    p = PRICES.get(alias(model))
    if not p:
        return 0.0
    c = (u.get("input", 0) * p[0] + u.get("output", 0) * p[1]
         + u.get("cache_read", 0) * p[2] + u.get("cache_write", 0) * p[0] * 2) / 1e6
    return c * (0.5 if batch else 1)


class Usage:
    """모델별 누적 사용량. 스레드 안전."""

    def __init__(self):
        self.by_model = {}
        self._lock = threading.Lock()

    def add(self, model, u, batch=False):
        m = alias(model)
        with self._lock:
            d = self.by_model.setdefault(m, {"calls": 0, "input": 0, "output": 0, "cache_read": 0,
                                             "cache_write": 0, "cost_usd": 0.0})
            d["calls"] += 1
            for k in ("input", "output", "cache_read", "cache_write"):
                d[k] += u.get(k, 0)
            d["cost_usd"] = round(d["cost_usd"] + cost(m, u, batch), 6)

    def total_cost(self):
        return round(sum(d["cost_usd"] for d in self.by_model.values()), 4)

    def to_dict(self):
        return {"by_model": self.by_model, "total_cost_usd": self.total_cost()}


def extract_json(text):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    if not text.startswith("{"):
        i, j = text.find("{"), text.rfind("}")
        if i < 0 or j < i:
            raise LLMError("응답에서 JSON 을 찾지 못함: " + text[:200])
        text = text[i:j + 1]
    return json.loads(text)


def find_claude(path=None):
    # Windows 에서 shutil.which 는 npm 의 claude.cmd 를 먼저 찾는다. cmd 를 거치면 JSON 인자 따옴표가 깨지므로 .exe 우선.
    if path and Path(path).exists():
        return path
    exe = Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
    return str(exe) if exe.exists() else shutil.which("claude")


def clean_env():
    """구독 과금을 지키기 위해 API 키를 지우고, 상위 Claude 세션 변수도 떼어 낸다."""
    env = {k: v for k, v in os.environ.items()
           if not (k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE")
                   or k.startswith("CLAUDE_CODE_") or k.startswith("CLAUDE_AGENT_SDK"))}
    return env


class CliBackend:
    name = "cli"
    supports_batch = False

    def __init__(self, claude_path=None, timeout=900):
        self.exe = find_claude(claude_path)
        if not self.exe:
            raise LLMError("claude 실행 파일을 찾지 못했다. Claude Code CLI 설치를 확인하라.")
        self.timeout = timeout

    def auth_status(self):
        try:
            r = subprocess.run([self.exe, "auth", "status"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=clean_env(), timeout=60)
            return json.loads(r.stdout)
        except Exception as e:  # noqa: BLE001 — 상태 표시용
            return {"loggedIn": False, "error": str(e)}

    def call(self, model, effort, system, context, user, schema, max_tokens=16000):
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "system.md"
            sp.write_text(system + ("\n\n" + context if context else ""), encoding="utf-8")
            cmd = [self.exe, "-p", "--model", alias(model), "--tools", "", "--setting-sources", "",
                   "--system-prompt-file", str(sp), "--output-format", "json", "--no-session-persistence"]
            if effort:
                cmd += ["--effort", effort]
            if self.exe.lower().endswith(".exe") or os.name != "nt":
                cmd += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
            prompt = user + "\n\n출력: 아래 JSON 스키마를 따르는 JSON 객체 하나만 출력한다. 설명·코드펜스 금지.\n" \
                + json.dumps(schema, ensure_ascii=False)
            try:
                r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", env=clean_env(), cwd=td, timeout=self.timeout)
            except subprocess.TimeoutExpired:
                raise LLMError(f"claude -p 시간 초과 ({self.timeout}s)")
        try:
            d = json.loads(r.stdout)
        except json.JSONDecodeError:
            raise LLMError(f"claude -p 출력 해석 실패 (rc={r.returncode}): {(r.stdout or r.stderr)[:300]}")
        if d.get("is_error"):
            raise LLMError("claude -p 오류: " + str(d.get("result"))[:300])
        data = d.get("structured_output")
        if not isinstance(data, dict):
            data = extract_json(d.get("result") or "")
        u = d.get("usage") or {}
        usage = {"input": u.get("input_tokens", 0), "output": u.get("output_tokens", 0),
                 "cache_read": u.get("cache_read_input_tokens", 0),
                 "cache_write": u.get("cache_creation_input_tokens", 0),
                 "models": list((d.get("modelUsage") or {}).keys())}
        return data, usage


def load_api_key(project_root):
    """우선순위(뒤가 이김): ~/claude/key.env → 프로젝트 key.env → 환경변수. os.environ 에는 넣지 않는다."""
    key = None
    for p in (Path.home() / "claude" / "key.env", Path(project_root) / "key.env"):
        if p.exists():
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"\s*ANTHROPIC_API_KEY\s*=\s*(.+?)\s*$", line)
                if m and m.group(1).strip("'\""):
                    key = m.group(1).strip("'\"")
    return os.environ.get("ANTHROPIC_API_KEY") or key


class ApiBackend:
    name = "api"
    supports_batch = True

    def __init__(self, api_key):
        import anthropic
        if not api_key:
            raise LLMError("ANTHROPIC_API_KEY 가 없다 (~/claude/key.env 확인).")
        self.client = anthropic.Anthropic(api_key=api_key, max_retries=3)

    @staticmethod
    def params(model, effort, system, context, user, schema, max_tokens):
        sys_blocks = [{"type": "text", "text": system}]
        if context:  # 변하지 않는 부분을 앞에, 부문·렌즈 지시는 messages 에.
            sys_blocks.append({"type": "text", "text": context, "cache_control": {"type": "ephemeral", "ttl": "1h"}})
        oc = {"format": {"type": "json_schema", "schema": schema}}
        if effort:
            oc["effort"] = effort
        return {"model": MODEL_IDS.get(alias(model), model), "max_tokens": max_tokens, "system": sys_blocks,
                "messages": [{"role": "user", "content": user}], "output_config": oc}

    @staticmethod
    def _usage(u):
        return {"input": u.input_tokens or 0, "output": u.output_tokens or 0,
                "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}

    @staticmethod
    def _parse(msg):
        if msg.stop_reason == "refusal":
            raise LLMError("모델이 거절함 (refusal)")
        if msg.stop_reason == "max_tokens":
            raise LLMError("max_tokens 에 걸려 출력이 잘림")
        text = next((b.text for b in msg.content if b.type == "text"), "")
        return extract_json(text)

    def call(self, model, effort, system, context, user, schema, max_tokens=16000):
        p = self.params(model, effort, system, context, user, schema, max_tokens)
        if alias(model) in ("opus", "sonnet"):  # 거절 시 서버 측 대체 모델로 자동 재시도
            p["extra_headers"] = {"anthropic-beta": "server-side-fallback-2026-07-01"}
            p["extra_body"] = {"fallbacks": "default"}
        with self.client.messages.stream(**p) as s:
            msg = s.get_final_message()
        return self._parse(msg), self._usage(msg.usage)

    def batch(self, items, log=print, poll=30):
        """items: [(custom_id, call_kwargs)]. 반환: {custom_id: (data, usage) | LLMError}."""
        from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
        from anthropic.types.messages.batch_create_params import Request
        reqs = [Request(custom_id=cid, params=MessageCreateParamsNonStreaming(**self.params(**kw)))
                for cid, kw in items]
        b = self.client.messages.batches.create(requests=reqs)
        log(f"Batch {b.id} 제출 ({len(reqs)}건). 대부분 1시간 안에 끝난다.")
        while True:
            b = self.client.messages.batches.retrieve(b.id)
            if b.processing_status == "ended":
                break
            rc = b.request_counts
            log(f"  Batch 진행: 처리중 {rc.processing} / 성공 {rc.succeeded} / 오류 {rc.errored}")
            time.sleep(poll)
        out = {}
        for r in self.client.messages.batches.results(b.id):
            if r.result.type == "succeeded":
                try:
                    out[r.custom_id] = (self._parse(r.result.message), self._usage(r.result.message.usage))
                except Exception as e:  # noqa: BLE001
                    out[r.custom_id] = LLMError(str(e))
            else:
                out[r.custom_id] = LLMError(f"batch {r.result.type}")
        return out


def make_backend(kind, project_root, claude_path=None):
    if kind == "api":
        return ApiBackend(load_api_key(project_root))
    return CliBackend(claude_path)

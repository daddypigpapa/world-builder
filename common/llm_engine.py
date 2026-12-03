"""LLM 호출 엔진 — 역할별 모델·재시도·비용 상한. 네 팀이 함께 쓴다."""
import json
from pathlib import Path

from common import llm
from common.base import ROOT, Log, load_settings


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

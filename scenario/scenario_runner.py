"""시나리오 엔진 스크립트를 실행하는 얇은 실행기.

    python scenario_runner.py --engine <scenario-graph> --backend cli|api [--max-usd N] -- <script.py> <args...>

엔진의 LLM 호출은 모두 l3.call 한 곳을 지난다. 여기서 그 함수만 통합 백엔드(llm.py)로 바꾼다.
그 밖의 엔진 동작·출력·종료 코드는 손대지 않는다.
"""
import argparse
import json
import runpy
import sys
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--engine", required=True)
ap.add_argument("--backend", default="cli")
ap.add_argument("--max-usd", type=float)
ap.add_argument("rest", nargs=argparse.REMAINDER)
a = ap.parse_args()
rest = a.rest[1:] if a.rest and a.rest[0] == "--" else a.rest
script = Path(a.engine) / rest[0]
sys.path[:0] = [str(script.parent), str(Path(a.engine) / "engine")]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ENG = None


def _engine():
    global ENG
    if ENG is None:
        from common import base, llm_engine
        s = base.load_settings()
        ENG = llm_engine.Engine(s["vault"], a.backend, s, log=base.Log(lambda m: print(m, flush=True)), max_usd=a.max_usd)
    return ENG


def strict(schema):
    """구조화 출력은 object 마다 additionalProperties: false 를 요구한다. 엔진 도구 스키마에 없으면 붙인다."""
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            schema.setdefault("additionalProperties", False)
        for v in schema.values():
            strict(v)
    elif isinstance(schema, list):
        for v in schema:
            strict(v)
    return schema


def call(system, user, model, key, tool, max_tokens=8000):
    """l3.call 대체: 도구 호출 강제 대신 구조화 출력으로 같은 입력 dict 를 받는다."""
    eng = _engine()
    before = {k: sum(d[k] for d in eng.usage.by_model.values()) for k in ("input", "output")}
    data = eng.call("scenario", system, "", user, strict(json.loads(json.dumps(tool["input_schema"]))), max_tokens=max(max_tokens, 16000))
    used = {k: sum(d[k] for d in eng.usage.by_model.values()) - before[k] for k in ("input", "output")}
    m, _ = eng.role("scenario")
    print(f"  (엔진 표기 모델 {model} 대신 통합 설정의 {m} 로 호출)", flush=True)
    return {"content": [{"type": "tool_use", "name": tool["name"], "input": data}], "stop_reason": "tool_use",
            "usage": {"input_tokens": used["input"], "output_tokens": used["output"]}}


import l3  # noqa: E402

l3.call = call
l3.api_key = lambda: "integrated-backend"  # 키는 llm.py 가 백엔드별로 읽는다
sys.argv = [str(script)] + rest[1:]
try:
    runpy.run_path(str(script), run_name="__main__")
finally:
    if ENG is not None:
        u = ENG.usage.to_dict()
        print(f"사용량: {u['by_model']} · API 환산 ${u['total_cost_usd']}", flush=True)

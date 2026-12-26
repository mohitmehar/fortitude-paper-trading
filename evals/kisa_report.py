"""Kisa's answer rate and her code-side latency, measured on this machine. No network.

    uv run python evals/kisa_report.py

* **Answer rate**: the 28 key questions (``services/api/tests/test_kisa_key_questions.py``)
  through the real screen, router and tools over a fake account. A non-advice
  question counts when a tool whose facts answer it returned some; an advice
  or action question counts when code declined it before any read.
* **Latency**: the whole ``answer_question`` pipeline with a recorded model
  reply (so the model's own time is left out) over every ``kisa_chat`` case,
  and fact gathering over the key questions with every read slowed to
  ``READ_DELAY_S``, the way a real database round trip would be. The real
  model's time is in ``ai_calls.latency_ms`` in production (see the query
  below); this script never reaches it.

    select percentile_cont(0.5) within group (order by latency_ms) as p50,
           percentile_cont(0.95) within group (order by latency_ms) as p95,
           count(*)
      from ai_calls where task = 'kisa_answer' and ts > now() - interval '7 days';
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "services" / "api" / "tests")]

READ_DELAY_S = 0.03  # Assumption: one read round trip on the box's local Postgres.


def _pct(values: list[float], q: float) -> float:  # allow-float: timings, not money
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


async def main() -> dict[str, Any]:
    from test_kisa_key_questions import KEY_QUESTIONS, full_env

    from evals import run as evals_run
    from evals.kisa_eval import run_one
    from fortitude_api.kisa import tools as kisa_tools
    from fortitude_api.kisa.screen import screen_question
    from fortitude_core.model_gateway import Tier

    answered = 0
    for question, _kind, tool in KEY_QUESTIONS:
        screen = screen_question(question)
        if tool is None:
            answered += screen.kind != "ok"
            continue
        pack = await kisa_tools.gather(full_env(), question)
        answered += any(f.tool == tool for f in pack.facts)

    ids = {Tier.SMALL: "eval-small", Tier.LARGE: "eval-large"}
    pipeline: list[float] = []  # allow-float: timings, not money
    for case in evals_run.load_cases("kisa_chat"):
        started = time.perf_counter()
        await run_one(case, None, ids)
        pipeline.append((time.perf_counter() - started) * 1000)

    def slowed(env: Any) -> Any:
        reads = env.reads

        class Slow:
            def __getattr__(self, name: str) -> Any:
                inner = getattr(reads, name)

                async def call(*args: Any) -> Any:
                    await asyncio.sleep(READ_DELAY_S)
                    return await inner(*args)

                return call

        env.reads = Slow()
        return env

    gathering: list[float] = []  # allow-float: timings, not money
    for question, _kind, tool in KEY_QUESTIONS:
        if tool is None:
            continue
        started = time.perf_counter()
        await kisa_tools.gather(slowed(full_env()), question)
        gathering.append((time.perf_counter() - started) * 1000)

    return {
        "answer_rate": f"{answered}/{len(KEY_QUESTIONS)}",
        "pipeline_ms_recorded_model": {
            "p50": round(statistics.median(pipeline), 1),
            "p95": round(_pct(pipeline, 0.95), 1),
            "cases": len(pipeline),
        },
        "gather_ms_with_read_delay": {
            "read_delay_ms": READ_DELAY_S * 1000,
            "p50": round(statistics.median(gathering), 1),
            "p95": round(_pct(gathering, 0.95), 1),
            "questions": len(gathering),
        },
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), indent=2))

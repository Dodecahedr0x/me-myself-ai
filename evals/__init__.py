"""End-to-end scenarios against mock sources, with a mock or a real agent. See docs/specs/evaluations.md."""

import concurrent.futures
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOBS = 4


def scenarios():
    return [dict(json.loads(p.read_text(encoding="utf-8")), name=p.stem)
            for p in sorted((ROOT / "evals/scenarios").glob("*.json"))]


def run_all(chosen, agent, done=lambda result: None):
    from evals import runner

    def one(scenario):
        result = runner.attempts(scenario, agent, runner.run_isolated)
        done(result)
        return result

    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        return list(pool.map(one, chosen))


def explain(result):
    lines = [f"{c['kind']}: {c['name']}" + (f" ({c['detail']})" if c.get("detail") else "")
             for c in result["checks"] if not c["ok"]]
    return "\n".join([*lines, *result.get("trace", [])])

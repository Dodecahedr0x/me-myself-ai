"""End-to-end scenarios against mock sources, with a mock or a real agent. See docs/specs/evaluations.md."""

import concurrent.futures
import json
import os
from pathlib import Path

import agents

ROOT = Path(__file__).resolve().parents[1]
JOBS = 4
SUBSCRIPTIONS = ("claude", "codex")
# With one of these, a CLI charges each request to an account and does not use the subscription.
API_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY")


def scenarios():
    return [dict(json.loads(p.read_text(encoding="utf-8")), name=p.stem)
            for p in sorted((ROOT / "evals/scenarios").glob("*.json"))]


def subscription_environment():
    return {name: value for name, value in os.environ.items() if name not in API_KEYS}


def sign_in_problem(agent):
    """An empty text if this computer has a subscription sign-in for the agent, or what to do."""
    binary = agents.executable(agent)
    if not binary:
        return f"The {agent} CLI is not installed."
    command = ["auth", "status", "--json"] if agent == "claude" else ["login", "status"]
    code, output, errors = agents._run([binary, *command], env=subscription_environment()) or (1, "", "")
    if agent == "claude":
        try:
            status = json.loads(output)
            ready = bool(status.get("loggedIn") and status.get("subscriptionType"))
        except (ValueError, AttributeError):
            ready = False
    else:
        ready = code == 0 and "ChatGPT" in output + errors
    login = "claude auth login" if agent == "claude" else "codex login"
    return "" if ready else f"The {agent} CLI has no subscription sign-in. Run: {login}"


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

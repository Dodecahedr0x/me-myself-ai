"""python3 -m evals [--agent claude|codex|mock] [--scenario NAME] [--report FILE]"""

import argparse
import concurrent.futures
import json
from pathlib import Path
import sys

import evals


def parse(arguments, known):
    parser = argparse.ArgumentParser(prog="python3 -m evals", description=evals.__doc__)
    parser.add_argument("--agent", action="append", choices=(*evals.SUBSCRIPTIONS, "mock"),
                        help="default: claude and codex, with the subscriptions signed in on this computer")
    parser.add_argument("--scenario", action="append", choices=[s["name"] for s in known], metavar="NAME")
    parser.add_argument("--report", type=Path)
    return parser.parse_args(arguments)


def sign_in_problems(agents):
    return [p for p in (evals.sign_in_problem(a) for a in agents if a != "mock") if p]


def show(agent, result):
    took = f"{result['seconds']:.0f} s, attempt {result['attempts']}" if result["attempts"] else result["reason"]
    text = f"{result['status'].upper():8}{agent:7}{result['name']} ({took})"
    if result["status"] == "failed":
        text += "\n    " + evals.explain(result).replace("\n", "\n    ")
    print(text, flush=True)


def count(rows):
    return {status: sum(r["status"] == status for r in rows) for status in ("passed", "failed", "skipped")}


def summarize(agent, counts, complete):
    """Print the totals of one agent. Returns True for success. A run in which nothing passed is not a success."""
    success = bool(counts["passed"] and not counts["failed"])
    if success and complete:
        print(f"Evaluated with {agent}: {counts['passed']} passed")  # scripts/release.sh reads this line
    else:
        print(f"{agent}: " + ", ".join(f"{n} {status}" for status, n in counts.items()))
    return success


def main(arguments=None):
    known = evals.scenarios()
    options = parse(arguments, known)
    chosen = [s for s in known if not options.scenario or s["name"] in options.scenario]
    selected = list(dict.fromkeys(options.agent or evals.SUBSCRIPTIONS))
    problems = sign_in_problems(selected)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1

    def one(agent):
        return evals.run_all(chosen, agent, lambda result: show(agent, result))

    with concurrent.futures.ThreadPoolExecutor(len(selected)) as pool:
        results = dict(zip(selected, pool.map(one, selected)))
    report, ok = {}, True
    print()
    for agent, rows in results.items():
        counts = count(rows)
        report[agent] = dict(counts, results=rows)
        ok = summarize(agent, counts, complete=not options.scenario) and ok
    if options.report:
        options.report.write_text(json.dumps(report, indent=2) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

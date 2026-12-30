"""python3 -m evals [--agent claude|codex|mock] [--scenario NAME] [--report FILE]"""

import argparse
import concurrent.futures
import json
from pathlib import Path
import sys

import evals


def main(arguments=None):
    known = evals.scenarios()
    parser = argparse.ArgumentParser(prog="python3 -m evals", description=evals.__doc__)
    parser.add_argument("--agent", action="append", choices=(*evals.SUBSCRIPTIONS, "mock"),
                        help="default: claude and codex, with the subscriptions signed in on this computer")
    parser.add_argument("--scenario", action="append", choices=[s["name"] for s in known], metavar="NAME")
    parser.add_argument("--report", type=Path)
    options = parser.parse_args(arguments)
    chosen = [s for s in known if not options.scenario or s["name"] in options.scenario]
    selected = list(dict.fromkeys(options.agent or evals.SUBSCRIPTIONS))
    problems = [p for p in (evals.sign_in_problem(a) for a in selected if a != "mock") if p]
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1

    def one(agent):
        def show(result):
            took = f"{result['seconds']:.0f} s, attempt {result['attempts']}" if result["attempts"] else result["reason"]
            text = f"{result['status'].upper():8}{agent:7}{result['name']} ({took})"
            if result["status"] == "failed":
                text += "\n    " + evals.explain(result).replace("\n", "\n    ")
            print(text, flush=True)

        return evals.run_all(chosen, agent, show)

    with concurrent.futures.ThreadPoolExecutor(len(selected)) as pool:
        results = dict(zip(selected, pool.map(one, selected)))
    report, ok = {}, True
    print()
    for agent, rows in results.items():
        counts = {status: sum(r["status"] == status for r in rows) for status in ("passed", "failed", "skipped")}
        report[agent] = dict(counts, results=rows)
        # A run in which nothing passed is not a success.
        success = bool(counts["passed"] and not counts["failed"])
        ok = ok and success
        if success and not options.scenario:
            print(f"Evaluated with {agent}: {counts['passed']} passed")  # scripts/release.sh reads this line
        else:
            print(f"{agent}: " + ", ".join(f"{n} {status}" for status, n in counts.items()))
    if options.report:
        options.report.write_text(json.dumps(report, indent=2) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

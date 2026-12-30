"""python3 -m evals [--agent mock|claude|codex] [--scenario NAME] [--report FILE]"""

import argparse
import json
from pathlib import Path
import sys

import evals


def main():
    known = evals.scenarios()
    parser = argparse.ArgumentParser(prog="python3 -m evals", description=evals.__doc__)
    parser.add_argument("--agent", choices=("mock", "claude", "codex"), default="mock")
    parser.add_argument("--scenario", action="append", choices=[s["name"] for s in known], metavar="NAME")
    parser.add_argument("--report", type=Path)
    options = parser.parse_args()
    chosen = [s for s in known if not options.scenario or s["name"] in options.scenario]

    def show(result):
        took = f"{result['seconds']:.0f} s, attempt {result['attempts']}" if result["attempts"] else result["reason"]
        print(f"{result['status'].upper():8}{result['name']} ({took})", flush=True)
        if result["status"] == "failed":
            print("    " + evals.explain(result).replace("\n", "\n    "), flush=True)

    results = evals.run_all(chosen, options.agent, show)
    counts = {status: sum(r["status"] == status for r in results) for status in ("passed", "failed", "skipped")}
    print(f"\nAgent: {options.agent}. " + ", ".join(f"{n} {status}" for status, n in counts.items()))
    if options.report:
        options.report.write_text(json.dumps(dict(agent=options.agent, **counts, results=results), indent=2) + "\n")
    # A run in which nothing passed is not a success.
    return 0 if counts["passed"] and not counts["failed"] else 1


if __name__ == "__main__":
    sys.exit(main())

"""The mock agent: a stand-in for the Claude Code program that gives the preset answers of a scenario.

The runner copies this file to a temporary folder with the name `claude`, beside `agent.json`.
"""

import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def take(role, prompt, replies):
    """The first unused answer for this role and prompt. The last matching answer can be used again."""
    matching = [n for n, r in enumerate(replies) if r["role"] == role and all(t in prompt for t in r.get("when", []))]
    for number in matching:
        try:
            os.close(os.open(HERE / f"used-{number}", os.O_CREAT | os.O_EXCL))
            return replies[number]
        except FileExistsError:
            continue
    if matching:
        return replies[matching[-1]]
    sys.exit(f"The scenario has no answer for the role {role}.")


def call_tools(calls, arguments):
    """Call the app MCP server through the bridge that the app configured for this run."""
    config = json.loads(Path(arguments[arguments.index("--mcp-config") + 1]).read_text())
    entry, = config["mcpServers"].values()
    bridge = subprocess.Popen([entry["command"], *entry["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env={**os.environ, **entry["env"]}, text=True)

    def request(number, method, params):
        bridge.stdin.write(json.dumps(dict(jsonrpc="2.0", id=number, method=method, params=params)) + "\n")
        bridge.stdin.flush()
        return json.loads(bridge.stdout.readline())

    request(0, "initialize", {})
    for number, call in enumerate(calls, 1):
        result = request(number, "tools/call", dict(name=call["name"], arguments=call["arguments"]))
        if result.get("error") or result["result"]["isError"]:
            sys.exit("The app refused " + call["name"] + ": " + json.dumps(result))
    bridge.stdin.close()
    bridge.wait()


def main():
    arguments = sys.argv[1:]
    settings = json.loads((HERE / "agent.json").read_text())
    instructions = arguments[arguments.index("--system-prompt") + 1]
    role = next(name for name, text in settings["roles"].items() if text == instructions)
    reply = take(role, sys.stdin.read(), settings["replies"])
    if reply.get("exit"):
        sys.exit(reply["exit"])
    if reply.get("tools"):
        call_tools(reply["tools"], arguments)
    print(json.dumps(dict(type="result", subtype="success", is_error=False, structured_output=reply["answer"])))


if __name__ == "__main__":
    main()

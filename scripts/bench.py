#!/usr/bin/env python3
"""Benchmark the local service on a large synthetic workspace. See docs/specs/performance.md.

    python3 scripts/bench.py                          full size, about a minute
    python3 scripts/bench.py --scale 0.1              quick look
    python3 scripts/bench.py --json after.json --compare before.json
    python3 scripts/bench.py --code /path/to/other/checkout   measure another version

It creates its own workspace in a temporary folder. It never opens the real one, starts no agents,
and reads no credentials.
"""

import argparse
import concurrent.futures
import json
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

# Row counts of a workspace after five weeks of use on two paired instances.
SIZE = dict(tasks=1100, events=1170, owners=1350, handoffs=1650, activity=400_000, changes=1_100_000)
STATUSES = ["skipped"] * 63 + ["done"] * 18 + ["question"] * 11 + ["closed"] * 8
PEER = "fedcba9876543210"
UNITS = {"bytes": "MB", "rows": "rows"}


def words(rng, length):
    return "".join(rng.choices("abcdefghij klmnop qrstu vwxyz ", k=length))


def fill(root, scale, now):
    """Bulk-insert the workspace, then leave it as a paired instance would find it at start."""
    from engine import Engine

    engine = Engine(root, lambda: now)
    engine.instances.identity = False
    me, project = engine.instances.id, engine.global_project
    db, rng = engine.db, random.Random(7)
    n = {k: max(20, int(v * scale)) for k, v in SIZE.items()}
    texts = [words(rng, 3500) for _ in range(40)]

    def records(bucket, rows):
        db.conn.executemany("INSERT OR REPLACE INTO records VALUES (?,?,?)",
                            ((bucket, r["id"], json.dumps(r)) for r in rows))

    with db.atomic():
        local = db.get("local", "instance")
        records("local", [{**local, "journal": True, "workspace_key": "00" * 32, "key_version": 1}])
        records("peers", [dict(id=PEER, name="Peer", platform="linux", cert="", fingerprint=PEER, trusted=True,
                               address="", last_seen=now, info=dict(platform="linux", capacity=dict(
                                   slots=2, free=0, state="active", task_ready=False)))])
        # No connection is due, so nothing polls.
        records("connections", [dict(id=f"c{i}", kind="slack", label=f"channel {i}", config={}, status="Connected",
                                     next=now + 1e6, cursor=now) for i in range(230)])
        records("events", (dict(id=f"t{i}", connection=f"c{i % 230}", project=project, state="done", generation=1,
                                raw=dict(key=str(i), title=f"Event {i}", body=texts[i % 40], timestamp=now - i * 600,
                                         destination=f"o/r#{i}", context={}, account="me"))
                           for i in range(n["events"])))
        base = engine.new_task("Template", project)
        db.conn.execute("DELETE FROM records WHERE bucket='tasks'")
        records("tasks", (dict(base, id=f"t{i}", title=f"Task {i}", status=STATUSES[i % 100], event=f"t{i}",
                               created=now - i * 2700, body=texts[i % 40][:2200], result=texts[i % 40][:750],
                               changes=[dict(path="a.py", body=texts[i % 40] * 8)] if i % 11 == 0 else [])
                          for i in range(n["tasks"])))
        records("owners", (dict(id=f"task:t{i}", owner=me, epoch=3, at=now) for i in range(n["owners"])))
        records("owners", (dict(id=f"connection:c{i}", owner=me, epoch=3, at=now) for i in range(230)))
        records("handoffs", ({"id": f"task:t{i % n['tasks']}@2:{i}", "item": f"task:t{i % n['tasks']}", "epoch": 2,
                              "from": PEER, "to": me, "at": now - 9e5, "cancelled": False, "answer": "confirmed",
                              "package": False} for i in range(n["handoffs"])))
        kinds = ["question"] * 5 + ["Sync complete"] * 3 + ["Context supplied", "Agent started"]
        span = 40 * 86400 / n["activity"]
        db.conn.executemany(
            "INSERT INTO activity(at,kind,project,task,detail,connection) VALUES (?,?,?,?,?,?)",
            ((now - (n["activity"] - i) * span, kinds[i % 10], project, f"t{i * 7 % n['tasks']}" if i % 10 < 7 else "",
              texts[i % 40][:110], f"c{i % 230}" if i % 10 > 6 else "") for i in range(n["activity"])))
        value = json.dumps(texts[0][:60])
        db.conn.execute("DELETE FROM changes")
        db.conn.executemany(
            "INSERT INTO changes(origin,origin_seq,hlc,bucket,id,field,value,epoch) VALUES (?,?,?,?,?,?,?,?)",
            ((o, i // 2 + 1, f"{int(now * 1000) - n['changes'] + i:015d}.000000.{o}", "tasks", f"t{i % n['tasks']}",
              "question", value, 1) for i in range(n["changes"]) for o in [me if i % 2 else PEER]))
        records("peers", [{**db.get("peers", PEER), "acked": n["changes"], "cursor": n["changes"]}])
    engine.close()


def timed(fn, repeat, budget=6):
    """Median milliseconds. Slow operations repeat fewer times, but at least three."""
    samples, started = [], time.perf_counter()
    while len(samples) < repeat and (len(samples) < 3 or time.perf_counter() - started < budget):
        t = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t) * 1000)
    return statistics.median(samples)


def quiet(engine):
    """No agents, scans or probes: the scheduler still does all its own bookkeeping."""
    engine.agent_states = lambda: {"claude": "ready"}
    engine.on_battery = lambda: False
    engine.suggestions.next_scan = float("inf")
    engine.next_repository_probe = float("inf")
    engine.repository_recheck.clear()
    engine.legacy_questions = []


def service(root, now, out):
    from engine import Engine
    from server import HTTP

    def start():
        engine = Engine(root, lambda: now)
        engine.instances.identity = False
        quiet(engine)
        return engine

    def restart():
        start().close()

    out["Start the service, ms"] = timed(restart, 3)
    engine = start()
    server = HTTP(engine)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    engine.instances.review()

    def get(path):
        request = urllib.request.Request(server.origin + path, headers={"Cookie": "memyself_session=" + server.session})
        with urllib.request.urlopen(request) as reply:
            return reply.read()

    first = get("/api/state")
    opened = json.loads(first)
    out["Open the dashboard, ms"] = timed(lambda: get("/api/state"), 5)
    out["Open the dashboard, bytes"] = len(first)
    # Older versions ignore the parameter and send everything, as their dashboard asked for.
    poll = f"/api/state?since={opened['activity'][0]['id']}&tasks={opened.get('tasks_revision', '')}"
    out["Dashboard refresh (every 5 s), ms"] = timed(lambda: get(poll), 9)
    out["Dashboard refresh (every 5 s), bytes"] = len(get(poll))

    orchestrator = engine.orchestrator
    orchestrator.save(enabled=True, last_sweep=now - 1200, signature=orchestrator.signature(),
                      last_digest=time.strftime("%Y-%m-%d", time.localtime(now)), retry_at=0,
                      last_cleanup=time.strftime("%Y-%m-%d", time.localtime(now)))

    def tick():
        engine.next_balance = float("inf")
        engine.tick()

    out["Idle scheduler pass (every 1 s), ms"] = timed(tick, 15)
    out["Balance between instances (every 5 s), ms"] = timed(engine.balance, 9)

    def save():
        for i in range(20):
            t = engine.db.get("tasks", f"t{i}")
            t["reason"] = str(time.perf_counter())
            engine.save(t, "Benchmark")

    out["Save 20 tasks, ms"] = timed(save, 9)
    seq = [0]

    def receive():
        entries = []
        for _ in range(500):
            seq[0] += 1
            entries.append(dict(seq=seq[0], origin="aaaaaaaaaaaaaaaa", origin_seq=seq[0], bucket="tasks", epoch=9,
                                hlc=f"{int(now * 1000) + seq[0]:015d}.000000.aaaaaaaaaaaaaaaa", field="reason",
                                id=f"t{seq[0] % 20}", value=json.dumps(f"r{seq[0]}")))
        engine.instances.apply(entries)

    out["Receive 500 synced changes, ms"] = timed(receive, 9)
    server.shutdown()
    server.server_close()
    engine.close()
    return first


def churn(root, now, out):
    """Two paired instances with 20 tasks that wait for a checkout choice, over ten one-minute probes."""
    from engine import Engine

    clock = [now]
    a, b = (Engine(Path(root) / name, lambda: clock[0]) for name in ("a", "b"))
    for x, y in ((a, b), (b, a)):
        quiet(x)
        x.instances.identity = False
        with x.db.atomic():
            x.db.put("local", {**x.db.get("local", "instance"), "journal": True, "workspace_key": "00" * 32,
                               "key_version": 1})
            x.db.put("peers", dict(id=y.instances.id, name="Peer", platform="linux", cert="", fingerprint="x",
                                   trusted=True, address="memory"))
    folders = [Path(root) / "checkout-one", Path(root) / "checkout-two"]
    for folder in folders:
        folder.mkdir()
    with a.db.atomic():
        a.db.put("projects", dict(id="p", name="Reporting", repos=[str(f) for f in folders], origins={
            str(f): dict(origin=f"example.com/o/{f.name}", remote="", instance=a.instances.id) for f in folders}))
        for i in range(20):
            a.new_task(f"Question {i}", "Reporting", kind="coding", status="question", repository_question=True)

    def link():
        for _ in range(2):
            a.instances.sync_with(b.instances.id, lambda r: b.instances.handle_exchange(a.instances.id, r))

    def count():
        return a.db.conn.execute("SELECT (SELECT count(*) FROM activity)+(SELECT count(*) FROM changes)").fetchone()[0]

    def probe():
        clock[0] += 60
        for x in (a, b):
            x.resume_repository_questions()
            link()

    link()
    probe()  # each question is worded once
    before = count()
    for _ in range(10):
        probe()
    out["Rows written by 20 idle questions in 10 min, rows"] = count() - before
    a.close()
    b.close()


# Runs the real dashboard script on a stub document and times one render of each view.
RENDER = r"""
const fs=require("fs"),vm=require("vm");
const [,,script,markdown,task,data]=process.argv;
const any=()=>new Proxy(function(){}, {get:(t,k)=>k===Symbol.toPrimitive?()=>"":k===Symbol.iterator?function*(){}:k==="then"?undefined:t[k]??any(),
  set:(t,k,v)=>(t[k]=v,true),apply:()=>any(),construct:()=>any()});
const nodes={}, node=k=>nodes[k]??=Object.assign(any(),{hidden:true,open:false,contains:()=>false,querySelectorAll:()=>[],dataset:{}});
const document={querySelector:node,querySelectorAll:()=>[],getElementById:node,createElement:any,addEventListener(){},body:node("body"),activeElement:null,hidden:true,documentElement:any()};
const noop=()=>{}, storage={getItem:()=>null,setItem:noop};
const ctx={document,location:{hash:""},localStorage:storage,sessionStorage:storage,console,Intl,URLSearchParams,URL,setTimeout:noop,clearTimeout:noop,setInterval:noop,
  requestAnimationFrame:noop,fetch:()=>new Promise(noop),addEventListener:noop,scrollTo:noop,matchMedia:()=>({matches:false,addEventListener:noop}),navigator:any(),CSS:{escape:String},performance};
// Plain globals: a vm sandbox slows every global lookup and would inflate the times.
ctx.window=ctx.self=globalThis;
for (const [name,value] of Object.entries(ctx)) Object.defineProperty(globalThis,name,{value,writable:true,configurable:true});
for (const f of [markdown,task,script]) vm.runInThisContext(fs.readFileSync(f,"utf8"));
globalThis.__json=fs.readFileSync(data,"utf8");
const run=code=>vm.runInThisContext(code);
run("Object.assign(state,JSON.parse(__json)); loaded=true; selectedTask=state.tasks[0].id;");
const median=code=>{const s=[],from=performance.now();while(!s.length||s.length<5&&performance.now()-from<4000){const t=performance.now();run(code);s.push(performance.now()-t);}return s.sort((a,b)=>a-b)[s.length>>1];};
let size=0; globalThis.__done=n=>size=n;
const log=median("__done(activityList().length)");
console.log(JSON.stringify({"Draw Overview, ms":median("dashboardStats()+activityReport()"),"Draw the Activity log, ms":log,"Draw the Activity log, bytes":size,"Draw an open task, ms":median("taskTimeline(state.tasks[0])")}));
"""


def dashboard(code, first, root, out):
    node = shutil.which("node")
    if not node:
        print("node not found: dashboard drawing was not measured.", file=sys.stderr)
        return
    data, script = Path(root) / "state.json", Path(root) / "render.cjs"
    data.write_bytes(first)
    script.write_text(RENDER)
    ui = Path(code) / "ui"
    run = subprocess.run([node, "--max-old-space-size=8192", str(script), str(ui / "app.js"), str(ui / "markdown-it.min.js"),
                          str(ui / "task-markdown.js"), str(data)], capture_output=True, text=True, timeout=120)
    if run.returncode:
        raise SystemExit("Dashboard drawing failed:\n" + run.stderr[-2000:])
    out.update(json.loads(run.stdout))


def show(out, before):
    for name, value in out.items():
        label, unit = name.rsplit(", ", 1)
        scaled = (lambda v: v / 1e6) if unit == "bytes" else (lambda v: v)
        line = f"{label:<52}{scaled(value):>12,.2f} {UNITS.get(unit, unit)}"
        if before and name in before:
            ratio = f"{before[name] / value:,.1f}x" if value else "gone" if before[name] else "same"
            line += f"   was {scaled(before[name]):>10,.2f}   {ratio}"
        print(line)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scale", type=float, default=1, help="Fraction of the full row counts.")
    parser.add_argument("--code", default=Path(__file__).resolve().parent.parent, help="Checkout to measure.")
    parser.add_argument("--json", type=Path, help="Write the results here.")
    parser.add_argument("--compare", type=Path, help="Show results next to an earlier --json file.")
    args = parser.parse_args()
    code = str(Path(args.code).resolve())
    sys.path.insert(0, code)
    sys.dont_write_bytecode = True
    import connectors
    connectors.configure_secrets = connectors._secret = None  # any credential access is a bug here: fail loudly
    out, now = {}, time.time()
    with tempfile.TemporaryDirectory(prefix="memyselfai-bench-") as root:
        started = time.perf_counter()
        fill(Path(root) / "large", args.scale, now)
        print(f"Workspace built in {time.perf_counter() - started:.0f} s", file=sys.stderr)
        first = service(Path(root) / "large", now, out)
        # Drawing runs in its own node process, and the question loop counts rows, so they can overlap.
        drawing = {}
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            job = pool.submit(dashboard, code, first, root, drawing)
            churn(root, now, out)
            job.result()
        out.update(drawing)
    show(out, json.loads(args.compare.read_text()) if args.compare else None)
    if args.json:
        args.json.write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()

"""Pairing, the synced log and the ownership protocol. See docs/specs/instances-and-sync.md, phase 2."""

import json
import os
import random
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import connectors
import engine
import sync
import worker
from engine import Engine
from store import Store


class FakeClock:
    def __init__(self, start=1_800_000_000.0):
        self.t = start

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class MemorySecrets:
    def __init__(self):
        self.values = {}

    def identities(self, db):
        return list(self.values)

    def read(self, identity):
        return self.values[identity]

    def store(self, identity, secret):
        self.values[identity] = secret

    def delete(self, identity):
        self.values.pop(identity, None)


class Node:
    """One instance on a plain Store, without the network."""

    def __init__(self, root, clock, name):
        self.root, self.clock, self.name = root, clock, name
        self.secrets = MemorySecrets()
        self.open()

    def open(self):
        self.db = Store(self.root)
        self.sync = sync.Sync(self.db, self.clock, name=self.name, secrets_api=self.secrets, identity=False)

    def crash(self):
        self.db.conn.close()
        self.open()

    @property
    def id(self):
        return self.sync.id


def trust(*nodes):
    for a in nodes:
        for b in nodes:
            if a is not b:
                with a.db.atomic():
                    a.db.put("peers", dict(id=b.id, name=b.name, platform="test", cert="", fingerprint=b.id,
                                           trusted=True, address="memory"))
        a.sync.start_journal()


def wire(message):
    return json.loads(json.dumps(message))


def exchange(a, b):
    a.sync.sync_with(b.id, lambda request: wire(b.sync.handle_exchange(a.id, wire(request))))


def settle(nodes, rounds=4):
    for _ in range(rounds):
        for a in nodes:
            for b in nodes:
                if a is not b:
                    exchange(a, b)
            a.sync.review()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = FakeClock()

    def node(self, name):
        n = Node(Path(self.tmp.name) / name, self.clock, name)
        self.addCleanup(lambda: n.db.conn.close())
        return n


class SealTests(unittest.TestCase):
    def test_round_trip_and_tamper(self):
        key = bytes(range(32))
        sealed = sync.seal(key, "conn-1", "xoxp-fixture-token")
        self.assertNotIn("xoxp", sealed)
        self.assertEqual(sync.unseal(key, "conn-1", sealed), "xoxp-fixture-token")
        with self.assertRaises(sync.SyncError):
            sync.unseal(key, "conn-2", sealed)
        with self.assertRaises(sync.SyncError):
            sync.unseal(bytes(32), "conn-1", sealed)


class LogTests(Base):
    def test_records_and_activity_reach_every_peer_through_any_path(self):
        a, b, c = self.node("a"), self.node("b"), self.node("c")
        with a.db.atomic():
            a.db.put("tasks", dict(id="t1", title="From the laptop", status="queued"))
            a.db.log("queued", "Task created", task="t1")
        trust(a, b)
        trust(b, c)
        exchange(a, b)
        exchange(c, b)
        self.assertEqual(c.db.get("tasks", "t1")["title"], "From the laptop")
        self.assertEqual(c.sync.owner("task:t1")["owner"], a.id)
        self.assertTrue(any(row["task"] == "t1" for row in c.db.history()))
        # Applying again changes nothing.
        before = c.sync.head()
        exchange(c, b)
        self.assertEqual(c.sync.head(), before)

    def test_edits_while_cut_off_converge_to_the_later_one(self):
        a, b = self.node("a"), self.node("b")
        trust(a, b)
        with a.db.atomic():
            a.db.put("projects", dict(id="p", name="Home", note="x"))
        exchange(a, b)
        with a.db.atomic():
            a.db.put("projects", dict(id="p", name="Home on laptop", note="x"))
        self.clock.advance(1)
        with b.db.atomic():
            b.db.put("projects", dict(id="p", name="Home on VPS", note="y"))
        exchange(a, b)
        exchange(b, a)
        self.assertEqual(a.db.get("projects", "p"), b.db.get("projects", "p"))
        self.assertEqual(a.db.get("projects", "p")["name"], "Home on VPS")

    def test_local_settings_stay_local(self):
        a, b = self.node("a"), self.node("b")
        with a.db.atomic():
            a.db.put("config", dict(id="settings", dry=True, provider="codex"))
        with b.db.atomic():
            b.db.put("config", dict(id="settings", dry=True, provider="claude"))
        trust(a, b)
        with a.db.atomic():
            a.db.put("config", dict(id="settings", dry=False, provider="codex"))
        exchange(a, b)
        self.assertEqual(b.db.get("config", "settings"), dict(id="settings", dry=False, provider="claude"))

    def test_logins_travel_sealed_and_follow_key_rotation(self):
        a, b, c = self.node("a"), self.node("b"), self.node("c")
        a.secrets.values["conn-1"] = "xoxp-fixture-token"
        trust(a, b)
        captured = []

        def send(request):
            captured.append(json.dumps(request))
            response = wire(b.sync.handle_exchange(a.id, wire(request)))
            captured.append(json.dumps(response))
            return response

        a.sync.sync_with(b.id, send)
        self.assertEqual(b.secrets.values.get("conn-1"), "xoxp-fixture-token")
        self.assertFalse(any("xoxp-fixture-token" in body for body in captured))
        # Both had generated a key; they agree on one.
        self.assertEqual(a.sync.workspace_key(), b.sync.workspace_key())
        # Removing a peer rotates the key; the remaining peer still receives new logins.
        trust(a, c)
        trust(b, c)
        exchange(a, c)
        exchange(a, b)
        old = a.sync.workspace_key()
        a.sync.remove(c.id)
        self.assertNotEqual(a.sync.workspace_key(), old)
        a.secrets.values["conn-2"] = "second-token"
        a.sync.record_secret("conn-2", "second-token")
        exchange(a, b)
        self.assertEqual(b.sync.workspace_key(), a.sync.workspace_key())
        self.assertEqual(b.secrets.values.get("conn-2"), "second-token")
        self.assertTrue(b.db.get("peers", c.id).get("removed"))
        with self.assertRaises(PermissionError):
            a.sync.handle_exchange(c.id, wire(c.sync.exchange_request(a.id)))


class OwnershipTests(Base):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.node("a"), self.node("b")
        with self.a.db.atomic():
            self.a.db.put("tasks", dict(id="t1", title="Reply", status="queued"))
        trust(self.a, self.b)
        exchange(self.a, self.b)

    def test_creator_owns_and_handoff_moves_ownership_once(self):
        a, b = self.a, self.b
        self.assertTrue(a.sync.owns("task:t1"))
        self.assertFalse(b.sync.owns("task:t1"))
        self.assertTrue(a.sync.offer("task:t1", b.id))
        self.assertFalse(a.sync.owns("task:t1"), "the owner stops acting once it offers")
        exchange(a, b)
        b.sync.review()
        self.assertTrue(b.sync.owns("task:t1"))
        self.assertFalse(a.sync.owns("task:t1"))
        exchange(a, b)
        self.assertFalse(a.sync.owns("task:t1"))
        self.assertEqual(a.sync.owner("task:t1"), b.sync.owner("task:t1"))
        self.assertEqual(a.sync.owner("task:t1")["epoch"], 2)

    def test_unanswered_offer_is_cancelled_only_with_the_receivers_ack(self):
        a, b = self.a, self.b
        a.sync.offer("task:t1", b.id)
        self.clock.advance(sync.HANDOFF_TIMEOUT + 1)
        a.sync.review()
        self.assertFalse(a.sync.owns("task:t1"), "cancelled but not acknowledged")
        exchange(a, b)
        b.sync.review()
        self.assertFalse(b.sync.owns("task:t1"))
        exchange(a, b)
        self.assertTrue(a.sync.owns("task:t1"))
        # A new offer at the same epoch is a separate record and works.
        self.assertTrue(a.sync.offer("task:t1", b.id))
        exchange(a, b)
        b.sync.review()
        self.assertTrue(b.sync.owns("task:t1"))

    def test_cancel_racing_a_confirmation_leaves_one_owner(self):
        a, b = self.a, self.b
        a.sync.offer("task:t1", b.id)
        exchange(a, b)
        b.sync.review()  # b confirms and owns
        self.clock.advance(sync.HANDOFF_TIMEOUT + 1)
        a.sync.review()  # a has not heard yet and cancels
        exchange(a, b)
        b.sync.review()
        exchange(a, b)
        self.assertTrue(b.sync.owns("task:t1"))
        self.assertFalse(a.sync.owns("task:t1"))

    def test_changes_from_an_older_owner_are_refused(self):
        a, b = self.a, self.b
        a.sync.offer("task:t1", b.id)
        exchange(a, b)
        b.sync.review()
        # a writes as if it still owned the task at epoch 1.
        with a.db.atomic():
            a.sync.applying.on = False
            stale = dict(a.db.get("tasks", "t1"), status="done")
            a.sync._append("tasks", "t1", "status", "done", 1)
            a.db.put("tasks", stale)
        exchange(a, b)
        self.assertEqual(b.db.get("tasks", "t1")["status"], "queued")
        self.assertTrue(any(r["kind"] == "Refused change from an older owner" for r in b.db.history()))

    def test_requests_reach_the_owner_and_requests_to_move_back(self):
        a, b = self.a, self.b
        self.assertEqual(b.sync.request_move("task:t1", b.id), "requested")
        exchange(b, a)
        a.sync.review()
        exchange(b, a)
        b.sync.review()
        self.assertTrue(b.sync.owns("task:t1"))


class CleanupTests(Base):
    """Dropping replaced log entries. See docs/specs/performance.md#storage-cleanup."""

    def contents(self, node):
        c = node.db.conn
        return ({(b, k): json.loads(d) for b, k, d in c.execute("SELECT bucket,id,data FROM records")
                 if b not in sync.LOCAL_BUCKETS and not (b == "owners" and k == sync.ORCHESTRATOR)},
                sorted(c.execute("SELECT at,kind,task,detail FROM activity"
                                 " WHERE kind!='Ownership conflict resolved'").fetchall()))  # a local note

    def entries(self, node, key):
        return node.db.conn.execute("SELECT field,value FROM changes WHERE id=? ORDER BY seq", (key,)).fetchall()

    def test_a_record_keeps_its_first_entry_and_the_last_value_of_each_field(self):
        a, b = self.node("a"), self.node("b")
        trust(a, b)
        for n in range(50):
            with a.db.atomic():
                a.db.put("tasks", dict(id="t", title="T", version=n))
        a.db.log("queued", "Task created", task="t")
        self.assertEqual(a.sync.compact(), 48)
        self.assertEqual([f for f, _ in self.entries(a, "t")], ["*", "version"])
        self.assertEqual(a.sync.compact(), 0)
        exchange(a, b)
        self.assertEqual(self.contents(a), self.contents(b))
        # The numbers continue after the last entry, so a peer that is up to date misses nothing.
        sent = a.sync.peer(b.id)["acked"]
        a.db.put("tasks", dict(id="t", title="Later", version=99))
        self.assertGreater(a.sync.head(), sent)
        exchange(a, b)
        self.assertEqual(b.db.get("tasks", "t")["title"], "Later")

    def test_the_last_entry_stays_even_when_it_was_replaced(self):
        a, b = self.node("a"), self.node("b")
        trust(a, b)
        with a.db.atomic():
            a.db.put("bundles", dict(id="x", data="y" * 1000))
        a.db.delete("bundles", "x")
        head = a.sync.head()
        a.sync.compact()
        self.assertEqual(a.sync.head(), head)
        self.assertEqual([f for f, _ in self.entries(a, "x")], [""])

    def test_a_deleted_record_does_not_return_from_a_peer_that_kept_the_history(self):
        a, b, c = self.node("a"), self.node("b"), self.node("c")
        trust(a, b)
        with a.db.atomic():
            a.db.put("context", dict(id="x", body="old"))
        exchange(a, b)
        a.db.delete("context", "x")
        exchange(a, b)
        a.sync.compact()
        trust(a, b, c)
        exchange(c, a)
        exchange(c, b)
        self.assertIsNone(c.db.get("context", "x"))

    def test_bundles_of_answered_handoffs_go_and_open_ones_stay(self):
        a, b = self.node("a"), self.node("b")
        trust(a, b)
        with a.db.atomic():
            for key, answer in (("open", ""), ("no", "declined"), ("late", "cancel_ack")):
                a.db.put("bundles", dict(id=key, bundle="z"))
                a.db.put("handoffs", {"id": key, "item": "task:" + key, "epoch": 2, "from": a.id, "to": b.id,
                                      "at": self.clock(), "answer": answer})
            a.db.put("bundles", dict(id="early", bundle="z"))  # its handoff has not arrived yet
        a.sync.compact()
        self.assertEqual({r["id"] for r in a.db.rows("bundles")}, {"open", "early"})

    def test_cleanup_at_any_time_changes_no_instance_and_no_later_peer(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                self.setUp()
                rng = random.Random(seed)
                nodes = [self.node(f"n{i}") for i in range(3)]
                trust(*nodes)
                for step in range(300):
                    self.clock.advance(rng.random())
                    i, op = rng.randrange(3), rng.random()
                    x, key = nodes[i], f"{i}-{rng.randrange(6)}"  # each record has one writer, as ownership gives
                    bucket = rng.choice(["tasks", "context"])
                    row = x.db.get(bucket, key)
                    if op < 0.55:
                        with x.db.atomic():
                            x.db.put(bucket, {**(row or {"id": key}), rng.choice("abc"): step})
                            x.db.log("edit", str(step), task=key)
                    elif op < 0.65 and row:
                        x.db.delete(bucket, key)
                    elif op < 0.7:
                        x.crash()
                    elif op < 0.8:
                        x.sync.compact(step=rng.choice([1, 7, 5000]), pause=0)
                    else:
                        exchange(x, nodes[(i + 1) % 3])
                settle(nodes)
                expected = self.contents(nodes[0])
                nodes[0].sync.compact(pause=0)
                late = [self.node("late0"), self.node("late1")]
                for new, old in zip(late, nodes):
                    trust(new, old)
                    exchange(new, old)
                for n in (*nodes[1:], *late):
                    self.assertEqual(self.contents(n), expected)

    def test_repeated_checkout_questions_go_and_do_not_return(self):
        a, b, c = self.node("a"), self.node("b"), self.node("c")
        trust(a, b)
        waiting = ("question", "Waiting for a checkout")
        for n in (a, b, a, b):
            n.db.log(*waiting, task="t1")
            n.db.log(*waiting, task="t2")
            exchange(a, b)
        a.db.log("queued", "Found the matching checkout", task="t1")
        a.db.log(*waiting, task="t1")  # asked again after something happened
        for _ in range(2):
            a.db.log("question", "Which release?", task="t2")  # another text is not this loop
            a.db.log("Sync complete", "Slack")
        exchange(a, b)

        def seen(node):
            return [(r["kind"], r["detail"]) for t in ("t1", "t2", "")
                    for r in reversed(node.db.history()) if r["task"] == t and r["kind"] != "Ownership conflict resolved"]

        kept = [waiting, ("queued", "Found the matching checkout"), waiting,
                waiting, *[("question", "Which release?")] * 2, *[("Sync complete", "Slack")] * 2]
        self.assertEqual(a.sync.drop_repeats(step=2), 6)
        self.assertEqual(seen(a), kept)
        self.assertEqual(a.sync.drop_repeats(), 0)
        # A new peer gets the clean log. A peer with the original entries does not bring the rows back.
        trust(a, b, c)
        exchange(c, a)
        self.assertEqual(seen(c), kept)
        settle([a, b, c])
        self.assertEqual((seen(a), seen(c)), (kept, kept))
        # The newest row stays even when it repeats, so later rows get new numbers.
        for _ in range(3):
            b.db.log(*waiting, task="t3")
        newest = b.db.history()[0]["id"]
        b.sync.drop_repeats()
        b.db.log("done", "Later", task="t3")
        self.assertGreater(b.db.history()[0]["id"], newest)

    def test_space_returns_to_the_disk_and_records_keep_their_order(self):
        a, b = self.node("a"), self.node("b")
        trust(a, b)
        for n in range(200):
            a.db.put("tasks", dict(id=f"t{n % 5}", body=str(n) * 2000))
        before, order = (a.root / "workspace.sqlite3").stat(), [r["id"] for r in a.db.rows("tasks")]
        self.assertEqual(a.db.shrink(least=0), 0)  # nothing to give back yet
        a.sync.compact(pause=0)
        self.assertGreater(a.db.shrink(least=0), 0)
        self.assertEqual([r["id"] for r in a.db.rows("tasks")], order)
        self.assertEqual(a.db.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_restart_resumes_from_the_highest_clock_of_any_origin(self):
        a, b, c = self.node("a"), self.node("b"), self.node("c")
        trust(a, b, c)
        for n in (a, b, c, a):
            self.clock.advance(5)
            n.db.put("tasks", dict(id=n.name, title=str(self.clock())))
        settle([a, b, c])
        for n in (a, b, c):
            highest = n.db.conn.execute("SELECT max(hlc) FROM changes").fetchone()[0]
            self.assertEqual(max(hlc for _, hlc in n.sync.last_entries()), highest)


class FaultTests(Base):
    """Random partitions, crashes and handoffs. No takeover, so ownership must stay exclusive."""

    def run_simulation(self, n, seed, steps=400):
        rng = random.Random(seed)
        nodes = [self.node(f"n{i}") for i in range(n)]
        trust(*nodes)
        links = {(i, j): True for i in range(n) for j in range(n) if i < j}
        down = {}
        delivered = []
        items = []

        def alive(i):
            return down.get(i, 0) <= 0

        def check():
            for item in items:
                holders = [x.name for x in nodes if x.sync.owns(item)]
                self.assertLessEqual(len(holders), 1, f"seed {seed}: {item} owned by {holders}")
            self.assertEqual(len(delivered), len(set(delivered)), f"seed {seed}: duplicate send")

        def act(x, item):
            key = item.split(":", 1)[1]
            t = x.db.get("tasks", key)
            if not t or not x.sync.owns(item):
                return
            version = t["version"]
            intent = t.get("intent")
            if intent == version and not t.get("receipt"):
                # Reconcile a crash between intent and receipt with a verification read.
                with x.db.atomic():
                    x.db.put("tasks", dict(t, receipt=(key, version) in delivered or "verified absent"))
                return
            if intent == version:
                if rng.random() < 0.5:
                    with x.db.atomic():
                        x.db.put("tasks", dict(t, version=version + 1, receipt=False))
                return
            with x.db.atomic():
                x.db.put("tasks", dict(t, intent=version, receipt=False))
            if rng.random() < 0.1:
                x.crash()  # after the intent, before the send
                return
            delivered.append((key, version))
            with x.db.atomic():
                x.db.put("tasks", dict(x.db.get("tasks", key), receipt=True))

        for step in range(steps):
            op = rng.random()
            i = rng.randrange(n)
            x = nodes[i]
            for k in list(down):
                down[k] -= 1
            if op < 0.08 and alive(i):
                key = f"t{step}"
                with x.db.atomic():
                    x.db.put("tasks", dict(id=key, version=1, title=key))
                items.append("task:" + key)
            elif op < 0.35:
                j = rng.randrange(n)
                if i != j and alive(i) and alive(j) and links[tuple(sorted((i, j)))]:
                    exchange(x, nodes[j])
            elif op < 0.45:
                pair = rng.choice(list(links))
                links[pair] = not links[pair]
            elif op < 0.5:
                x.crash()
                down[i] = rng.randrange(1, 20)
            elif op < 0.65 and alive(i) and items:
                j = rng.randrange(n)
                if j != i:
                    x.sync.offer(rng.choice(items), nodes[j].id)
            elif op < 0.75 and alive(i):
                x.sync.review()
            elif op < 0.8:
                self.clock.advance(rng.choice([1, 30, sync.HANDOFF_TIMEOUT / 2]))
            elif alive(i) and items:
                act(x, rng.choice(items))
            check()

        # Heal everything and let handoffs finish.
        for _ in range(4):
            self.clock.advance(sync.HANDOFF_TIMEOUT + 1)
            settle(nodes)
        check()
        for item in items:
            owners = {x.sync.owner(item)["owner"] for x in nodes}
            self.assertEqual(len(owners), 1, f"seed {seed}: {item} disagrees on owner")
            self.assertEqual(sum(x.sync.owns(item) for x in nodes), 1, f"seed {seed}: {item} has no owner")
        return delivered

    def test_two_instances(self):
        for seed in range(8):
            with self.subTest(seed=seed):
                self.setUp()
                self.run_simulation(2, seed)

    def test_three_instances(self):
        for seed in range(8):
            with self.subTest(seed=seed):
                self.setUp()
                self.run_simulation(3, 100 + seed)


class PairingTests(unittest.TestCase):
    """Real mutual TLS on loopback, with certificates made by openssl."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vps = sync.Sync(Store(Path(self.tmp.name) / "vps"), name="VPS", secrets_api=MemorySecrets())
        self.laptop = sync.Sync(Store(Path(self.tmp.name) / "laptop"), name="Laptop", secrets_api=MemorySecrets())
        self.port = self.vps.listen("127.0.0.1", 0)
        self.address = f"127.0.0.1:{self.port}"
        self.addCleanup(self.vps.close)

    def test_pair_and_sync_both_ways(self):
        code = self.vps.create_code()
        info = self.laptop.join(self.address, code)
        self.assertEqual(info["name"], "VPS")
        laptop_view = self.laptop.peer(self.vps.id)
        vps_view = self.vps.peer(self.laptop.id)
        self.assertEqual(laptop_view["fingerprint"], self.vps.fingerprint)
        self.assertEqual(vps_view["fingerprint"], self.laptop.fingerprint)
        # The code is the confirmation: both sides trust each other at once.
        self.assertTrue(vps_view["trusted"])
        self.assertTrue(laptop_view["trusted"])
        with self.laptop.db.atomic():
            self.laptop.db.put("tasks", dict(id="from-laptop", title="Laptop task"))
        with self.vps.db.atomic():
            self.vps.db.put("tasks", dict(id="from-vps", title="VPS task"))
        self.laptop.exchange_all()
        peer = self.laptop.peer(self.vps.id)
        self.assertEqual(peer["state"], "connected", peer.get("error"))
        self.assertEqual(self.vps.db.get("tasks", "from-laptop")["title"], "Laptop task")
        self.assertEqual(self.laptop.db.get("tasks", "from-vps")["title"], "VPS task")
        self.assertEqual(self.vps.workspace_key(), self.laptop.workspace_key())

    def test_wrong_reused_and_expired_codes_fail(self):
        code = self.vps.create_code()
        wrong = "AAAA-" + code[5:] if not code.startswith("AAAA") else "BBBB-" + code[5:]
        with self.assertRaises(PermissionError):
            self.laptop.join(self.address, wrong)
        self.laptop.join(self.address, code)
        other = sync.Sync(Store(Path(self.tmp.name) / "other"), name="Other")
        with self.assertRaises(PermissionError):
            other.join(self.address, code)
        code = self.vps.create_code()
        with patch.object(self.vps, "now", lambda: time.time() + sync.CODE_TTL + 1):
            with self.assertRaises(PermissionError):
                other.join(self.address, code)

    def test_unpaired_client_certificate_cannot_exchange(self):
        stranger = sync.Sync(Store(Path(self.tmp.name) / "stranger"), name="Stranger")
        with stranger.db.atomic():
            stranger.db.put("peers", dict(id=self.vps.id, name="VPS", platform="linux",
                                          cert=self.vps.cert(), fingerprint=self.vps.fingerprint,
                                          trusted=True, address=self.address))
        stranger.exchange_all()
        self.assertNotEqual(stranger.peer(self.vps.id)["state"], "connected")
        self.assertEqual(self.vps.db.rows("tasks"), [])


class EngineBase(unittest.TestCase):
    """Two full engines linked in memory: ownership gates the scheduler, sends and dispatch."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = FakeClock(time.time())
        self.laptop = Engine(Path(self.tmp.name) / "laptop", clock=self.clock)
        self.vps = Engine(Path(self.tmp.name) / "vps", clock=self.clock)
        self.addCleanup(self.laptop.close)
        self.addCleanup(self.vps.close)
        for a, b in ((self.laptop, self.vps), (self.vps, self.laptop)):
            with a.db.atomic():
                a.db.put("peers", dict(id=b.instances.id, name="VPS" if b is self.vps else "Laptop",
                                       platform="test", cert="", fingerprint="x", trusted=True, address="memory"))
            a.instances.identity = False
            # No real agents, Hermes or desktop scans from the scheduler in these tests.
            for target, name in ((a.orchestrator, "due"), (a.suggestions, "run")):
                patcher = patch.object(target, name, return_value=None)
                patcher.start()
                self.addCleanup(patcher.stop)

    def link(self):
        for _ in range(2):
            self.laptop.instances.sync_with(
                self.vps.instances.id,
                lambda r: wire(self.vps.instances.handle_exchange(self.laptop.instances.id, wire(r))))
            self.laptop.instances.review(self.laptop.idle)
            self.vps.instances.review(self.vps.idle)



class EngineTests(EngineBase):
    def test_a_checkout_question_is_worded_only_by_its_owner(self):
        folders = [str(Path(self.tmp.name) / name) for name in ("one", "two")]
        for folder in folders:
            os.mkdir(folder)
        with self.laptop.db.atomic():
            self.laptop.db.put("projects", dict(id="p", name="Reporting", repos=folders, origins={
                f: dict(origin="example.com/o/" + f[-3:], remote="", instance=self.laptop.instances.id) for f in folders}))
            t = self.laptop.new_task("Fix it", "Reporting", kind="coding", status="question", repository_question=True)
        self.link()

        def probe():
            for e in (self.laptop, self.vps):
                e.resume_repository_questions()
                self.link()
            return self.vps.db.get("tasks", t["id"])

        asked = probe()
        self.assertEqual(asked["repository_options"], folders)
        for _ in range(3):
            self.assertEqual(probe()["version"], asked["version"])

    def test_storage_is_cleaned_once_a_day(self):
        with patch.object(self.laptop, "clean_storage") as clean:
            for advance, runs in ((0, 0), (121, 1), (3600, 1), (86400, 2)):
                self.clock.advance(advance)
                self.laptop.tick()
                for job in list(self.laptop.jobs.values()):
                    job.result(timeout=10)
                self.assertEqual(clean.call_count, runs)

    def test_task_appears_on_the_peer_and_runs_only_on_its_owner(self):
        t = self.laptop.new_task("Draft the reply", self.laptop.global_project, "Body")
        self.link()
        self.assertEqual(self.vps.db.get("tasks", t["id"])["title"], "Draft the reply")
        with patch.object(self.vps, "process") as vps_process, patch.object(self.laptop, "process") as laptop_process:
            self.vps.tick()
            self.laptop.tick()
            for engine in (self.vps, self.laptop):
                for job in list(engine.jobs.values()):
                    job.result()
        self.assertFalse(vps_process.called)
        self.assertTrue(laptop_process.called)
        state = self.vps.state()
        self.assertEqual(next(x for x in state["tasks"] if x["id"] == t["id"])["owner"], "Laptop")
        listed = next(x for x in state["tasks"] if x["id"] == t["id"])
        self.assertFalse(listed["owner_here"])
        here = self.vps.new_task("Check the server", self.vps.global_project, "Body")
        listed = next(x for x in self.vps.state()["tasks"] if x["id"] == here["id"])
        self.assertEqual(listed["owner"], self.vps.instances.me()["name"])
        self.assertTrue(listed["owner_here"])

    def test_approval_on_a_non_owner_is_sent_by_the_owner(self):
        t = self.laptop.new_task("Reply", self.laptop.global_project, "Body", sample=True,
                                 status="review", draft="Thanks!", account="me", destination="you")
        self.link()
        version = self.vps.db.get("tasks", t["id"])["version"]
        result = self.vps.action(dict(op="approve", id=t["id"], version=version))
        self.assertEqual(result, {"relayed_to": "Laptop"})
        self.assertEqual(self.vps.db.get("tasks", t["id"])["status"], "review")
        self.link()
        self.laptop.tick()
        for job in list(self.laptop.jobs.values()):
            job.result()
        done = self.laptop.db.get("tasks", t["id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["send_intent"]["instance"], self.laptop.instances.id)
        self.link()
        self.assertEqual(self.vps.db.get("tasks", t["id"])["status"], "done")

    def test_connection_polls_from_the_vps_after_a_handoff(self):
        connection = dict(id="c1", kind="email", label="Mail", config={}, status="Connected", next=0,
                          revision="r1")
        with self.laptop.db.atomic():
            self.laptop.db.put("connections", connection)
        with patch.object(connectors, "_secret", return_value="app-password"):
            self.link()
        self.assertEqual(self.vps.instances.owner_name("connection:c1"), "Laptop")
        self.laptop.action(dict(op="move", items="connections", to=self.vps.instances.id))
        self.link()
        self.link()
        self.assertTrue(self.vps.owns("connection:c1"))
        self.assertFalse(self.laptop.owns("connection:c1"))
        with patch.object(self.vps, "sync") as vps_poll, patch.object(self.laptop, "sync") as laptop_poll:
            self.vps.tick()
            self.laptop.tick()
            for engine in (self.vps, self.laptop):
                for job in list(engine.jobs.values()):
                    job.result()
        self.assertTrue(vps_poll.called)
        self.assertFalse(laptop_poll.called)

    def test_orchestrator_dispatch_is_forwarded_to_the_connection_owner(self):
        import app_mcp
        with self.vps.db.atomic():
            self.vps.db.put("connections", dict(id="c1", kind="email", label="Mail", config={},
                                                status="Connected", next=10**12, revision="r1"))
            self.vps.db.put("events", dict(id="e1", connection="c1", project="", state="seen", generation=1,
                                           raw=dict(key="k", title="Hi", body="Can you reply?", account="me",
                                                    destination="you", timestamp=0)))
        self.link()
        # Both claimed the orchestrator before pairing; the lower instance ID kept it. Give it to the laptop.
        if not self.laptop.owns(sync.ORCHESTRATOR):
            self.vps.action(dict(op="move", items="orchestrator", to=self.laptop.instances.id))
            self.link()
            self.link()
        # The laptop owns the orchestrator here, the VPS owns the mail connection.
        self.assertTrue(self.laptop.owns(sync.ORCHESTRATOR))
        self.assertFalse(self.vps.owns(sync.ORCHESTRATOR))
        session = self.laptop.mcp_sessions.get(self.laptop.mcp_sessions.issue(app_mcp.ORCHESTRATOR))
        result = self.laptop.mcp_tools.dispatch_task(session, dict(type="email_reply", evidence="e1",
                                                                    title="Reply to Hi", body=""))
        self.assertEqual(result["status"], "forwarded")
        self.assertIsNone(self.laptop.db.get("tasks", "e1"))
        self.link()
        with patch.object(self.vps.orchestrator, "due", return_value=None), \
                patch.object(self.vps, "process"), patch.object(self.vps.suggestions, "run"):
            self.vps.tick()
            for job in list(self.vps.jobs.values()):
                job.result()
        for job in list(self.vps.jobs.values()):
            job.result()
        self.assertEqual(self.vps.db.get("tasks", "e1")["task_type"], "email_reply")
        self.assertTrue(self.vps.owns("task:e1"))



class CapacityBase(EngineBase):
    """Phase 3: splitting queued work by capacity, pulling when idle, and handing over before an absence."""

    def setUp(self):
        super().setUp()
        for engine in (self.laptop, self.vps):
            provider = engine.settings()["provider"]
            patcher = patch.object(engine, "agent_states", return_value={provider: "ready", "hermes": "ready"})
            patcher.start()
            self.addCleanup(patcher.stop)
            patcher = patch.object(engine, "on_battery", return_value=False)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.set(self.laptop, slots=1)
        self.set(self.vps, slots=2)

    def set(self, engine, **fields):
        with engine.db.atomic():
            engine.db.put("config", {**engine.settings(), **fields})

    def link(self):
        for _ in range(2):
            self.laptop.instances.sync_with(
                self.vps.instances.id,
                lambda r: wire(self.vps.instances.handle_exchange(self.laptop.instances.id, wire(r),
                                                                  self.vps.capacity())),
                self.laptop.capacity())
            self.laptop.instances.review(self.laptop.idle)
            self.vps.instances.review(self.vps.idle)

    def busy(self, engine):
        import concurrent.futures
        engine.jobs["task:running"] = concurrent.futures.Future()
        self.addCleanup(lambda: engine.jobs.pop("task:running", None))

    def queued(self, engine, title="Reply", **fields):
        return engine.new_task(title, engine.global_project, "Body", **fields)



class CapacityTests(CapacityBase):
    def test_full_laptop_hands_a_new_task_to_the_vps(self):
        self.busy(self.laptop)
        t = self.queued(self.laptop)
        self.link()
        self.laptop.balance()
        self.link()
        self.assertTrue(self.vps.owns("task:" + t["id"]))
        self.assertFalse(self.laptop.owns("task:" + t["id"]))

    def test_free_laptop_keeps_work_when_the_vps_is_overflow_only(self):
        self.set(self.vps, preference="overflow")
        t = self.queued(self.laptop)
        self.link()
        self.laptop.balance()
        self.link()
        self.assertTrue(self.laptop.owns("task:" + t["id"]))
        # A task created on the overflow-only VPS goes to the laptop while it has a free slot.
        v = self.queued(self.vps, "Made on the VPS")
        self.link()
        self.vps.balance()
        self.link()
        self.assertTrue(self.laptop.owns("task:" + v["id"]))

    def test_pinned_tasks_never_move(self):
        self.busy(self.laptop)
        local = self.queued(self.laptop, evidence=[{"source": "Git", "folder": "/tmp/repo"}])
        code = self.queued(self.laptop, kind="bugfix")
        self.link()
        self.laptop.balance()
        self.vps.balance()
        self.link()
        self.assertTrue(self.laptop.owns("task:" + local["id"]))
        self.assertTrue(self.laptop.owns("task:" + code["id"]))

    def test_idle_vps_pulls_work_from_a_full_laptop(self):
        t = self.queued(self.laptop)
        self.busy(self.laptop)
        self.laptop.recent_offers["task:" + t["id"]] = self.clock()  # the laptop has not offered it yet
        self.link()
        self.vps.balance()
        self.link()
        self.link()
        self.assertTrue(self.vps.owns("task:" + t["id"]))

    def test_slot_limit_bounds_running_tasks(self):
        import threading
        release = threading.Event()
        self.addCleanup(release.set)
        for i in range(3):
            self.queued(self.laptop, f"Task {i}")
        with patch.object(self.laptop, "process", side_effect=lambda key: release.wait(5)), \
                patch.object(self.laptop.orchestrator, "due", return_value=None):
            self.laptop.tick()
            self.assertEqual(self.laptop.running_tasks(), 1)
            release.set()

    def test_absence_hands_movable_items_to_the_vps(self):
        mail = dict(id="mail", kind="email", label="Mail", config={}, status="Connected", next=10**12, revision="r")
        gh = dict(id="gh", kind="github", label="Repo", config={"repository": "a/b"}, auth_method="gh_repository",
                  status="Connected", next=10**12, revision="r")
        with self.laptop.db.atomic():
            self.laptop.db.put("connections", mail)
            self.laptop.db.put("connections", gh)
        waiting = self.queued(self.laptop, status="review", draft="Hi", account="me", destination="you")
        queued = self.queued(self.laptop)
        local = self.queued(self.laptop, evidence=[{"source": "Git", "folder": "/tmp/repo"}])
        self.link()
        if not self.laptop.owns(sync.ORCHESTRATOR):
            self.vps.action(dict(op="move", items="orchestrator", to=self.laptop.instances.id))
            self.link()
            self.link()

        def exchange(capacity):
            self.link()

        handed, kept = self.laptop.prepare_absence("sleeping", timeout=5, exchange=exchange)
        for item in ("task:" + waiting["id"], "task:" + queued["id"], "connection:mail", sync.ORCHESTRATOR):
            self.assertTrue(self.vps.owns(item), item)
        self.assertTrue(self.laptop.owns("task:" + local["id"]))
        self.assertTrue(self.laptop.owns("connection:gh"))
        self.assertEqual(kept, 0)
        self.assertGreaterEqual(handed, 4)
        self.assertTrue(self.laptop.absent())
        self.assertEqual(self.laptop.capacity()["state"], "sleeping")
        with patch.object(self.laptop, "process") as process, \
                patch.object(self.laptop.orchestrator, "due", return_value=None):
            self.laptop.tick()
        self.assertFalse(process.called, "nothing new starts while preparing to sleep")
        self.clock.advance(120)
        self.assertFalse(self.laptop.absent(), "waking resumes work")

    def test_backlog_ticket_moves_only_with_its_connection(self):
        """The instance that reads an account also inspects its tickets. See ticket-board.md."""
        with self.laptop.db.atomic():
            for conn in (dict(id="mail", kind="email", label="Mail", config={}, status="Connected", next=10**12),
                         dict(id="gh", kind="github", label="Repo", config={"repository": "a/b"}, next=10**12,
                              auth_method="gh_repository", status="Connected")):
                self.laptop.db.put("connections", conn)
                self.laptop.ingest(conn, dict(key="1", timestamp=self.clock(), title="Hi", body="", account="me",
                                              destination=conn["id"], authored=False, owned=False, context={}))
        tickets = {t["destination"]: t["id"] for t in self.laptop.db.rows("tasks")}
        self.link()
        self.laptop.prepare_absence("sleeping", timeout=5, exchange=lambda capacity: self.link())
        self.assertTrue(self.vps.owns("connection:mail") and self.vps.owns("task:" + tickets["mail"]))
        self.assertTrue(self.laptop.owns("connection:gh") and self.laptop.owns("task:" + tickets["gh"]))

    def test_absence_without_a_reachable_peer_keeps_work(self):
        t = self.queued(self.laptop)
        calls = []
        self.assertEqual(self.laptop.prepare_absence("stopping", timeout=1, exchange=calls.append), (0, 0))
        self.assertTrue(self.laptop.owns("task:" + t["id"]))
        self.assertEqual(calls, [], "no peer was seen recently, so stopping does not wait on the network")

    def test_run_on_moves_a_task(self):
        t = self.queued(self.laptop)
        self.link()
        self.vps.action(dict(op="move", items=["task:" + t["id"]], to=self.vps.instances.id))
        self.link()
        self.link()
        self.assertTrue(self.vps.owns("task:" + t["id"]))


GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
               GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid", GIT_CONFIG_GLOBAL=os.devnull)


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout


class GitBase(CapacityBase):
    """A bare origin with one clone for each instance."""

    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        origin = root / "origin.git"
        seed = root / "seed"
        git(root, "init", "-q", "--bare", "-b", "main", str(origin))
        git(root, "init", "-q", "-b", "main", str(seed))
        (seed / "app.py").write_text("print('v1')\n")
        (seed / "old.txt").write_text("remove me\n")
        git(seed, "add", "-A")
        git(seed, "commit", "-q", "-m", "seed")
        git(seed, "remote", "add", "origin", str(origin))
        git(seed, "push", "-q", "origin", "main")
        self.origin = origin
        self.laptop_checkout = root / "laptop-checkout"
        self.vps_checkout = root / "vps-checkout"
        for checkout in (self.laptop_checkout, self.vps_checkout):
            git(root, "clone", "-q", str(origin), str(checkout))
        self.laptop.action(dict(op="instance_checkout", path=str(self.laptop_checkout)))

    def coding_task(self):
        t = self.queued(self.laptop, "Fix the bug", kind="coding", status="question", question="Which approach?",
                        repository=str(self.laptop_checkout))
        tree = worker.prepare_worktree(self.laptop_checkout, self.laptop.db.root / "worktrees", t["id"])
        with self.laptop.db.atomic():
            self.laptop.db.put("tasks", {**self.laptop.db.get("tasks", t["id"]), "worktree": str(tree)})
        (tree / "lib.py").write_text("def helper():\n    return 1\n")
        git(tree, "add", "lib.py")
        git(tree, "commit", "-q", "-m", "Add helper")
        (tree / "app.py").write_text("print('v2')\n")
        (tree / "new.txt").write_text("untracked\n")
        (tree / "old.txt").unlink()
        return t, tree



class WorktreeHandoffTests(GitBase):
    """A coding task moves with its worktree, uncommitted and untracked edits included."""

    def test_task_with_only_uncommitted_edits_moves(self):
        self.vps.action(dict(op="instance_checkout", path=str(self.vps_checkout)))
        t = self.queued(self.laptop, "Tweak", kind="coding", status="question", question="Which?",
                        repository=str(self.laptop_checkout))
        tree = worker.prepare_worktree(self.laptop_checkout, self.laptop.db.root / "worktrees", t["id"])
        with self.laptop.db.atomic():
            self.laptop.db.put("tasks", {**self.laptop.db.get("tasks", t["id"]), "worktree": str(tree)})
        (tree / "app.py").write_text("print('edited')\n")
        self.link()
        self.laptop.action(dict(op="move", items=["task:" + t["id"]], to=self.vps.instances.id))
        self.link()
        self.link()
        self.assertTrue(self.vps.owns("task:" + t["id"]))
        moved = Path(self.vps.db.get("tasks", t["id"])["worktree"])
        self.assertEqual((moved / "app.py").read_text(), "print('edited')\n")

    def test_task_moves_with_its_worktree(self):
        self.vps.action(dict(op="instance_checkout", path=str(self.vps_checkout)))
        t, tree = self.coding_task()
        self.link()
        self.assertIn(worker.normalize_origin(str(self.origin)) or str(self.origin), str(self.vps.capacity()))
        self.laptop.action(dict(op="move", items=["task:" + t["id"]], to=self.vps.instances.id))
        self.link()
        self.link()
        self.assertTrue(self.vps.owns("task:" + t["id"]))
        moved = self.vps.db.get("tasks", t["id"])
        new_tree = Path(moved["worktree"])
        self.assertEqual(moved["repository"], str(self.vps_checkout.resolve()))
        self.assertTrue(str(new_tree).startswith(str(Path(self.vps.db.root).resolve())))
        self.assertEqual((new_tree / "app.py").read_text(), "print('v2')\n")
        self.assertEqual((new_tree / "new.txt").read_text(), "untracked\n")
        self.assertEqual((new_tree / "lib.py").read_text(), "def helper():\n    return 1\n")
        self.assertFalse((new_tree / "old.txt").exists())
        status = git(new_tree, "status", "--porcelain")
        self.assertIn(" M app.py", status)
        self.assertIn("?? new.txt", status)
        self.assertIn(" D old.txt", status)
        self.assertIn("Add helper", git(new_tree, "log", "--oneline", "-1"))
        self.assertTrue((tree / "new.txt").exists(), "the sender keeps its worktree")
        self.assertEqual(self.vps.db.rows("bundles"), [])
        # The laptop's working index was not touched by the snapshot.
        self.assertIn("?? new.txt", git(tree, "status", "--porcelain"))

    def test_receiver_without_a_checkout_clones_it(self):
        t, _ = self.coding_task()
        self.link()
        self.laptop.action(dict(op="move", items=["task:" + t["id"]], to=self.vps.instances.id))
        self.link()
        self.link()
        self.assertTrue(self.vps.owns("task:" + t["id"]))
        moved = self.vps.db.get("tasks", t["id"])
        self.assertTrue(moved["repository"].startswith(str(Path(self.vps.db.root).resolve() / "checkouts")))
        self.assertEqual((Path(moved["worktree"]) / "new.txt").read_text(), "untracked\n")
        self.assertIn(moved["repository"], self.vps.instances.state()["checkouts"])

    def test_failed_clone_is_declined_and_not_retried_soon(self):
        git(self.laptop_checkout, "remote", "set-url", "origin", str(Path(self.tmp.name) / "missing.git"))
        self.laptop.origin_cache.clear()
        t, _ = self.coding_task()
        self.link()
        self.assertTrue(self.laptop.instances.offer("task:" + t["id"], self.vps.instances.id))
        self.assertFalse(self.laptop.owns("task:" + t["id"]))
        self.link()
        self.link()
        self.assertTrue(self.laptop.owns("task:" + t["id"]))
        self.assertFalse(self.vps.owns("task:" + t["id"]))
        self.assertTrue(any(r["kind"] == "Handoff declined" for r in self.vps.db.history()))
        self.assertTrue(self.laptop.instances.declined_recently("task:" + t["id"], self.vps.instances.id))

    def test_takeover_restarts_a_worktree_task_from_a_local_checkout(self):
        self.vps.action(dict(op="instance_checkout", path=str(self.vps_checkout)))
        t, _ = self.coding_task()
        self.laptop.record_origins()
        self.link()
        self.clock.advance(engine.TAKEOVER_SECONDS + 1)
        self.assertGreaterEqual(self.vps.auto_takeover(), 1)
        taken = self.vps.db.get("tasks", t["id"])
        self.assertTrue(self.vps.owns("task:" + t["id"]))
        self.assertEqual(taken["repository"], str(self.vps_checkout.resolve()))
        self.assertEqual(taken["worktree"], "")
        # Waiting for the user's answer: keeps its question instead of running and asking it again.
        self.assertEqual((taken["status"], taken["question"]), ("question", "Which approach?"))
        self.assertIn("could not be reached", taken["reason"])
        self.vps.action(dict(op="answer", id=t["id"], version=taken["version"], text="The simpler one"))
        self.assertEqual(self.vps.db.get("tasks", t["id"])["status"], "queued")
        seen = []
        with patch("engine.worker.run_agent", side_effect=lambda role, payload, *a: seen.append(payload) or dict(
                outcome="question", kind="coding", text="Which approach?")):
            self.vps.process(t["id"])
        resumed = self.vps.db.get("tasks", t["id"])
        self.assertTrue(resumed["worktree"].startswith(str(self.vps.db.root.resolve())), resumed)
        self.assertIn("The simpler one", json.dumps(seen[0]))

    def test_takeover_requeues_a_running_worktree_task(self):
        self.vps.action(dict(op="instance_checkout", path=str(self.vps_checkout)))
        t, _ = self.coding_task()
        with self.laptop.db.atomic():
            self.laptop.db.put("tasks", {**self.laptop.db.get("tasks", t["id"]), "status": "working", "question": ""})
        self.laptop.record_origins()
        self.link()
        self.clock.advance(engine.TAKEOVER_SECONDS + 1)
        self.assertGreaterEqual(self.vps.auto_takeover(), 1)
        taken = self.vps.db.get("tasks", t["id"])
        self.assertEqual((taken["status"], taken["worktree"]), ("queued", ""))

    def test_takeover_never_repeats_an_open_send_of_a_worktree_task(self):
        # The provider may already have the write. Queueing the task again could publish it twice.
        self.vps.action(dict(op="instance_checkout", path=str(self.vps_checkout)))
        for status in ("sending", "uncertain"):
            t, _ = self.coding_task()
            with self.laptop.db.atomic():
                self.laptop.db.put("tasks", {**self.laptop.db.get("tasks", t["id"]), "status": status, "question": "",
                                             "operation": "publish branch", "draft": "The branch"})
            with self.subTest(status):
                self.laptop.record_origins()
                self.link()
                self.clock.advance(engine.TAKEOVER_SECONDS + 1)
                self.assertGreaterEqual(self.vps.auto_takeover(), 1)
                taken = self.vps.db.get("tasks", t["id"])
                self.assertEqual((taken["status"], taken["draft"], taken["worktree"]), ("uncertain", "The branch", ""))
                self.vps.action(dict(op="reconcile", id=t["id"], version=taken["version"], delivered=False))
                self.assertEqual(self.vps.db.get("tasks", t["id"])["status"], "review", "only the user can send it again")
            self.link()

    def test_coding_task_without_repository_stays(self):
        self.busy(self.laptop)
        t = self.queued(self.laptop, kind="coding")
        self.vps.action(dict(op="instance_checkout", path=str(self.vps_checkout)))
        self.link()
        self.laptop.balance()
        self.link()
        self.assertTrue(self.laptop.owns("task:" + t["id"]))


class ProjectRepositoryMappingTests(GitBase):
    """Project repository paths belong to the instance that registered them. Another instance maps each one to
    its own checkout of the same origin, cloning it when missing. See "Checkouts by origin" in the spec."""

    def setUp(self):
        super().setUp()
        self.laptop.add_project("Web", [str(self.laptop_checkout)])
        self.laptop.record_origins()
        self.link()

    def test_registering_instance_records_each_origin(self):
        origins = self.laptop.db.get("projects", "Web")["origins"]
        info = origins[str(self.laptop_checkout.resolve())]
        self.assertEqual(info["instance"], self.laptop.instances.id)
        self.assertEqual(info["origin"], worker.normalize_origin(str(self.origin)))
        self.assertEqual(self.vps.db.get("projects", "Web")["origins"], origins, "origins sync with the project")

    def test_registering_instance_keeps_its_own_path(self):
        self.assertEqual(self.laptop.repositories("Web"), [str(self.laptop_checkout.resolve())])

    def test_peer_uses_its_own_checkout_of_the_origin(self):
        self.vps.action(dict(op="instance_checkout", path=str(self.vps_checkout)))
        self.assertEqual(self.vps.repositories("Web"), [str(self.vps_checkout.resolve())])

    def test_peer_without_a_checkout_clones_it_only_when_preparing(self):
        self.assertEqual(self.vps.repositories("Web"), [], "a lookup never probes the other machine's path")
        cloned = self.vps.repositories("Web", clone=True)
        self.assertEqual(len(cloned), 1)
        self.assertTrue(cloned[0].startswith(str(Path(self.vps.db.root).resolve() / "checkouts")))
        self.assertEqual(self.vps.repositories("Web"), cloned)

    def test_peer_candidates_never_report_the_other_machines_folder(self):
        self.vps.action(dict(op="instance_checkout", path=str(self.vps_checkout)))
        task = {**self.queued(self.vps, "Fix it", kind="coding"), "project": "Web"}
        self.assertEqual(self.vps.repository_candidates(task, None), [str(self.vps_checkout.resolve())])

    def test_ignored_project_stays_ignored_on_a_peer(self):
        import workscope
        with self.vps.db.atomic():
            web = self.vps.db.get("projects", "Web")
            self.vps.db.put("projects", {**web, "repos": ["/Users/someone/web"], "origins": {"/Users/someone/web": dict(
                origin="github.com/acme/web", remote="git@github.com:acme/web.git", instance=self.laptop.instances.id)}})
            self.vps.db.put("config", {"id": "ignorelist", "projects": ["Web"], "repositories": []})
        self.assertIn("acme/web", workscope.WorkScope(self.vps.db).slugs)

    def test_editing_the_project_on_a_peer_keeps_the_other_machines_path(self):
        self.vps.add_project("Web", [str(self.laptop_checkout.resolve())], parent=None)
        self.assertEqual(self.vps.db.get("projects", "Web")["repos"], [str(self.laptop_checkout.resolve())])


class TakeoverTests(CapacityBase):
    """Automatic takeover: no user step. See "Automatic takeover" in the spec."""

    def test_silent_instance_is_taken_over_automatically(self):
        sending = self.queued(self.laptop, "Sending", status="review", draft="Hi", account="me", destination="you")
        working = self.queued(self.laptop, "Working")
        review = self.queued(self.laptop, "Review", status="review", draft="Draft", account="me", destination="you")
        reviewing = self.queued(self.laptop, "Reviewing", status="reviewing", result="Finished work")
        local = self.queued(self.laptop, "Local", evidence=[{"source": "Git", "folder": "/tmp/repo"}])
        with self.laptop.db.atomic():
            self.laptop.db.put("tasks", {**self.laptop.db.get("tasks", sending["id"]), "status": "sending"})
            self.laptop.db.put("tasks", {**self.laptop.db.get("tasks", working["id"]), "status": "working"})
        self.link()
        self.clock.advance(300)
        self.assertEqual(self.vps.auto_takeover(), 0, "five minutes of silence is not enough")
        self.clock.advance(engine.TAKEOVER_SECONDS)
        self.assertGreaterEqual(self.vps.auto_takeover(), 3)
        for t in (sending, working, review):
            self.assertTrue(self.vps.owns("task:" + t["id"]))
            self.assertEqual(self.vps.instances.owner("task:" + t["id"])["epoch"], 3)
        self.assertFalse(self.vps.owns("task:" + local["id"]), "desktop-only work stays with its instance")
        self.assertEqual(self.vps.db.get("tasks", sending["id"])["status"], "uncertain")
        self.assertEqual(self.vps.db.get("tasks", working["id"])["status"], "queued")
        self.assertEqual(self.vps.db.get("tasks", reviewing["id"])["status"], "queued", "its reviewer is gone")
        taken_review = self.vps.db.get("tasks", review["id"])
        self.assertEqual(taken_review["status"], "review")
        with patch.object(self.vps, "settings", return_value={**self.vps.settings(), "dry": False}), \
                patch.object(self.vps, "rule", return_value="auto"):
            self.assertFalse(self.vps.auto(taken_review), "a taken-over draft needs approval before sending")
        # The laptop was only paused. It acts once more with its old epoch, then reconnects.
        with self.laptop.db.atomic():
            self.laptop.db.put("tasks", {**self.laptop.db.get("tasks", working["id"]), "result": "stale work"})
        self.link()
        self.assertFalse(self.laptop.owns("task:" + working["id"]))
        vps_task = self.vps.db.get("tasks", working["id"])
        self.assertNotEqual(vps_task.get("result"), "stale work")
        self.assertEqual(vps_task["discarded"][-1]["value"], "stale work")

    def test_removed_instance_is_taken_over_at_once(self):
        a = self.queued(self.laptop, "A")
        self.link()
        self.vps.instances.remove(self.laptop.instances.id)
        self.assertEqual(self.vps.state()["instances"]["departed"][0]["name"], "Laptop")
        self.assertGreaterEqual(self.vps.auto_takeover(), 1)
        self.assertTrue(self.vps.owns("task:" + a["id"]))

    def test_only_the_best_ranked_live_instance_takes_over(self):
        self.laptop.instances._set_me(platform="darwin")
        self.vps.instances._set_me(platform="linux")
        b = self.queued(self.vps, "B")
        self.link()
        self.clock.advance(engine.TAKEOVER_SECONDS + 1)  # the VPS has gone silent
        server = dict(id="0", name="Server", platform="linux", capacity=dict(state="active"))
        with patch.object(self.laptop, "fresh_peers", return_value=[server]):
            self.assertEqual(self.laptop.auto_takeover(), 0, "a live always-on peer ranks above this laptop")
        self.assertFalse(self.laptop.owns("task:" + b["id"]))
        self.assertGreaterEqual(self.laptop.auto_takeover(), 1)
        self.assertTrue(self.laptop.owns("task:" + b["id"]))

    def test_connections_and_orchestrator_move_to_an_always_on_peer(self):
        self.laptop.instances._set_me(platform="darwin")
        self.vps.instances._set_me(platform="linux")
        with self.laptop.db.atomic():
            self.laptop.db.put("connections", dict(id="mail", kind="email", label="Mail", config={},
                                                   status="Connected", next=10**12, revision="r"))
        self.link()
        if not self.laptop.owns(sync.ORCHESTRATOR):
            self.vps.action(dict(op="move", items="orchestrator", to=self.laptop.instances.id))
            self.link()
            self.link()
        self.laptop.balance()
        self.link()
        self.assertTrue(self.vps.owns("connection:mail"))
        self.assertTrue(self.vps.owns(sync.ORCHESTRATOR))

if __name__ == "__main__":
    unittest.main()


class PullRequestStartTests(EngineBase):
    """A task's copy starts at the pull request it works on. See "Task start point" in task-execution.md."""

    def task(self, title, body="Body", **fields):
        return self.laptop.new_task(title, self.laptop.global_project, body, **fields)

    def test_number_comes_from_the_title(self):
        self.assertEqual(self.laptop.pull_request_number(self.task("Tweak the flare in PR #316 (closes #315)")), 316)
        self.assertEqual(self.laptop.pull_request_number(self.task("Get PR aped-web-ui#317 reviewed")), 317)

    def test_issue_work_and_ambiguous_mentions_start_at_the_default_branch(self):
        self.assertIsNone(self.laptop.pull_request_number(self.task("Fix the zero-address mapping (repo#1032)")))
        self.assertIsNone(self.laptop.pull_request_number(self.task("Compare", "PR #1 and PR #2")))

    def test_number_comes_from_a_pull_request_event_of_an_ancestor(self):
        with self.laptop.db.atomic():
            self.laptop.db.put("events", dict(id="e1", raw=dict(context=dict(is_pull_request=True, number=42))))
        parent = self.task("Handle review", event="e1")
        step = self.task("Address the comments", parent=parent["id"], depth=1)
        self.assertEqual(self.laptop.pull_request_number(step), 42)


class GitHubLoginSharingTests(EngineBase):
    """The Mac's GitHub CLI login syncs as a sealed login so peers can clone and fetch private repositories.
    See "Logins" in instances-and-sync.md."""

    def setUp(self):
        super().setUp()
        with self.laptop.db.atomic():
            self.laptop.db.put("connections", dict(id="acct", kind="github", auth_method="gh_account",
                                                   identity="Octo", label="@Octo", config={}))
            self.laptop.db.put("connections", dict(id="repo", kind="github", github_parent="acct",
                                                   config={"repository": "Acme/Web"}))
        self.link()

    def test_laptop_shares_the_cli_token_once(self):
        import github_signin
        with patch.object(github_signin, "token_for", return_value="gho_secret") as token, \
                patch.object(connectors, "_secret", return_value=None), \
                patch.object(engine.SyncedSecrets, "store") as store, \
                patch.object(self.laptop.instances, "record_secret") as record:
            self.laptop.share_github_logins()
        token.assert_called_once_with("Octo")
        store.assert_called_once_with("github-cli:octo", "gho_secret")
        record.assert_called_once_with("github-cli:octo", "gho_secret")
        with patch.object(github_signin, "token_for", return_value="gho_secret"), \
                patch.object(connectors, "_secret", return_value="gho_secret"), \
                patch.object(engine.SyncedSecrets, "store") as store:
            self.laptop.next_github_share = 0
            self.laptop.share_github_logins()
        store.assert_not_called()

    def test_shared_login_is_listed_for_sync(self):
        self.assertIn("github-cli:octo", engine.SyncedSecrets.identities(self.vps.db))

    def test_peer_uses_the_login_of_the_repositorys_account(self):
        secrets = {"github-cli:octo": "gho_secret"}
        with patch.object(connectors, "_secret", side_effect=secrets.get):
            self.assertEqual(self.vps.github_token("github.com/acme/web"), "gho_secret")
            self.assertEqual(self.vps.github_token("github.com/other/repo"), "gho_secret", "the only account")
            self.assertIsNone(self.vps.github_token("gitlab.com/acme/web"))
        with patch.object(connectors, "_secret", return_value=None):
            self.assertIsNone(self.vps.github_token("github.com/acme/web"))

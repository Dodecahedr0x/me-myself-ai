"""Paged and counted reads of the activity log. See docs/specs/dashboard.md#responsiveness-with-a-large-activity-log."""

import tempfile
import time
import unittest
from collections import Counter
from unittest.mock import patch

from store import Store


class ActivityLogTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Store(self.directory.name)
        self.addCleanup(self.db.conn.close)
        self.db.put("events", {"id": "ev1", "connection": "repo"})
        self.db.put("tasks", {"id": "t1", "event": "ev1"})
        self.db.put("tasks", {"id": "t2", "source_connection": "mail"})
        self.start = 1_800_000_000
        rows = [
            ("Discovery", "first reason", "Alpha", "t1", ""),
            ("Agent result", "Écrit une réponse", "Alpha", "t1", ""),
            ("Sync complete", "nothing new", "", "", "desktop:mac"),
            ("Discovery", "second reason", "Beta", "t2", ""),
            ("Connection", "offline", "", "", "repo"),
        ]
        for i in range(250):
            kind, detail, project, task, connection = rows[i % len(rows)]
            with patch("store.time.time", return_value=self.start + i * 600):
                self.db.log(kind, f"{detail} {i}", project, task, connection)
        self.parents = {"repo": "account"}
        self.full = self.db.history()
        for row in self.full:
            row["connection"] = self.parents.get(row["connection"], row["connection"])

    def pages(self, **filters):
        ids, before = [], None
        while True:
            page = self.db.activity_page(before=before, limit=40, parents=self.parents, **filters)
            ids += [e["id"] for e in page["events"]]
            if not page["more"]:
                return ids
            before = page["events"][-1]["id"]

    def test_pages_match_filtering_the_full_log(self):
        cases = [
            ({}, lambda e: True),
            ({"connection": "account"}, lambda e: e["connection"] == "account"),
            ({"connection": "mail"}, lambda e: e["connection"] == "mail"),
            ({"projects": ["Alpha"]}, lambda e: e["project"] == "Alpha"),
            ({"query": "  ÉCRIT "}, lambda e: "écrit" in e["detail"].lower()),
            ({"task": "t2"}, lambda e: e["task"] == "t2"),
            ({"projects": []}, lambda e: False),
        ]
        for filters, keep in cases:
            with self.subTest(filters=filters):
                self.assertEqual(self.pages(**filters), [e["id"] for e in self.full if keep(e)])

    def test_first_page_is_bounded_and_task_page_names_its_first_discovery(self):
        page = self.db.activity_page(parents=self.parents)
        self.assertEqual(len(page["events"]), 200)
        self.assertTrue(page["more"])
        self.assertEqual(page["events"][0], self.full[0])
        task = self.db.activity_page(task="t1", limit=5)
        self.assertEqual(task["discovery"], "first reason 0")
        self.assertTrue(task["more"])

    def test_report_matches_a_count_over_the_full_log(self):
        since = self.start + 100 * 600 + 1
        report = self.db.activity_report(since, self.parents)
        shown = [e for e in self.full if e["at"] >= since]
        self.assertEqual(report["total"], len(shown))
        self.assertEqual(Counter(report["by_connection"]), Counter(e["connection"] for e in shown))
        self.assertEqual(Counter(report["by_kind"]), Counter(e["kind"] for e in shown))
        self.assertEqual(Counter(report["by_project"]), Counter(e["project"] for e in shown if e["project"]))
        slots = Counter(int((e["at"] - since) // 900) for e in shown)
        self.assertEqual(report["counts"], dict(slots))

    def test_meta_follows_new_rows(self):
        meta = self.db.activity_meta(self.parents)
        self.assertEqual(meta["projects"], ["Alpha", "Beta"])
        self.assertEqual(meta["connections"], ["account", "desktop:mac"])
        self.assertEqual(meta["task_last"]["t2"], max(e["at"] for e in self.full if e["task"] == "t2"))
        with patch("store.time.time", return_value=time.time()):
            self.db.log("Agent started", "", "Gamma", "t3", "slack")
        meta = self.db.activity_meta(self.parents)
        self.assertIn("Gamma", meta["projects"])
        self.assertIn("t3", meta["task_last"])
        self.assertIn("slack", meta["connections"])


if __name__ == "__main__":
    unittest.main()

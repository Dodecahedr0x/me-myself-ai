# Performance and the benchmark

**Status** — Implemented. Covers [US-40](../user-stories.md). Builds on the [dashboard](dashboard.md) and [instances and sync](instances-and-sync.md).

## Intent

The app runs all day beside the user's other work and keeps its whole history. Being idle must stay cheap as that history grows, and the dashboard must stay responsive.

## Behavior

- **Refreshes send what changed.** The dashboard asks for `/api/state?since=<newest activity id>&tasks=<tasks_revision>`. The reply holds only newer activity, and leaves `tasks` out while no task, source event, connection, owner or instance name changed. Without parameters the reply is complete. A malformed `since` returns 400. Activity rows are only ever added, which is what makes this safe.
- **Idle scheduler passes reuse rows.** The store counts writes per bucket. `rows_unless_changed` parses a bucket again only after a write or a rolled-back transaction. Its rows are shared: change one only to save it.
- **Ownership checks use an index** on the item of each handoff.
- **Only a task's owner words its checkout question.** Before this, two paired instances overwrote each other's wording every minute, and each overwrite was logged and synced.
- **The Activity log draws 200 events at a time**, with **Show older**.

## Benchmark

`python3 scripts/bench.py` builds a synthetic workspace with the row counts of five weeks on two paired instances: 400,000 activity rows, 1.1 million log entries, 1,100 tasks. It takes about a minute. It never opens the real workspace, starts agents or reads credentials. Dashboard drawing needs `node` and covers building the page's HTML, not layout.

To judge a change, measure the old version with `--code <checkout> --json before.json`, then the new one with `--compare before.json`. Run them one after the other on the same machine.

Results on a 16-core Mac, 2026-12-30:

| Measure | Before | After |
| --- | --- | --- |
| Dashboard refresh, every 5 s | 2,743 ms, 104.6 MB | 5 ms, 0.04 MB |
| Idle scheduler pass, every 1 s | 1,099 ms | 4 ms |
| Balance between instances, every 5 s | 232 ms | 41 ms |
| Open the dashboard | 2,829 ms, 104.6 MB | 941 ms, 104.7 MB |
| Start the service | 165 ms | 95 ms |
| Draw the Activity log | 19,290 ms | 29 ms |
| Draw Overview | 146 ms | 21 ms |
| Rows written by 20 idle questions in 10 min | 2,400 | 0 |
| Save 20 tasks | 3.3 ms | 3.9 ms |
| Receive 500 synced changes | 26 ms | 29 ms |

The refresh figure is for a workspace where no task changed. When one did, the reply also carries every task.

## Acceptance criteria

- A refresh with nothing new carries no activity and no tasks. A new event, an edited or deleted task, or a renamed connection appears on the next refresh.
- Two linked instances with an unanswered checkout question stop writing after it is worded once.
- After a rolled-back write, readers see the stored row.
- A restart resumes from the highest clock in the log.

Covered by `tests/test_engine.py`, `tests/test_sync.py` and `tests/test_http.py`.

## Known limits

- The database never shrinks. The sync log keeps every superseded change, and rows written by the old question loop remain. Compacting the log needs a rule for peers that are behind and for instances paired later.
- Opening the dashboard still loads the whole activity log once.

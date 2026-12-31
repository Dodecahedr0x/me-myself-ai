# Performance and storage cleanup

**Status** — Implemented. Covers [US-54](../user-stories.md). Extends [instances and sync](instances-and-sync.md) and the [dashboard](dashboard.md#responsiveness-with-a-large-activity-log).

## Purpose

The app runs all day beside the other work of the user and keeps its history. An idle app must use almost no processor time, and its database must not grow without a reason.

```mermaid
flowchart TD
    Tick["Scheduler pass, each second"] --> Changed{"Did a write change the tasks or the events?"}
    Changed -->|No| Reuse["Use the rows from the last pass"]
    Changed -->|Yes| Read["Read and parse the rows"]
    Tick --> Daily{"Did a day pass since the last cleanup?"}
    Daily -->|Yes| Drop["Delete replaced log entries in short steps"]
    Drop --> Free{"Is one quarter of the file free?"}
    Free -->|Yes| Shrink["Write the file again without the free space"]
    Free -->|No| Done["Keep the file"]
```

## Idle work

- The store counts the writes to each bucket. `Engine.rows_unless_changed` parses a bucket again only after a write or a cancelled transaction.
- The rows from `rows_unless_changed` are shared. Code can change such a row only to save it.
- An index on the item of each handoff makes the check of an owner fast.
- At start, the sync log gives its highest clock from the last entry of each origin. The app does not read the full log.

## Checkout questions

Only the owner of a task looks for its checkout and writes the question. The folders are different on each instance. Before this rule, two paired instances replaced the question of each other each minute. Each replacement went into the activity log and the sync log.

Two instances stop this loop only when both have this version.

## Storage cleanup

The sync log keeps each change. A new peer reads the log from its start. Thus, the log must always give the same final data, but it does not need the values between.

The cleanup starts two minutes after the app starts, and then one time each day. It does these steps:

1. It removes the [repeated questions](#repeated-questions) from the activity log.
2. It deletes each worktree bundle whose handoff has an answer. A bundle with an open handoff, or with no handoff record, stays.
3. It deletes the replaced entries of the sync log, 5,000 entries at a time. Other work continues between the steps.
4. If a minimum of one quarter of the file and 20 MB are free, it writes the database file again. All other work waits for this step.

The app logs **Storage cleaned** with the size when it gives space back.

### Repeated questions

The earlier loop put the same event, "Waiting for a checkout", into the activity log many thousand times. The cleanup removes such an event if the event before it for the same task is equal. The first question of each task stays. A question that comes after a different event also stays. No other event is removed.

The app changes the related entries of the sync log to empty entries. Their numbers stay. Thus, a peer that has the original entries cannot send them again. A peer with an earlier version ignores the empty entries.

The app logs **Activity cleaned** with the number of events.

### Entries that the cleanup deletes

- An entry for one field, when a later entry changed the same field.
- An entry for a deleted record, when the entry is older than the deletion.

### Entries that stay

- The first entry of each record that exists. Thus, a new peer never sees an incomplete record.
- The deletion of a record.
- Each entry for activity, logins and owners, but not the repeated questions. A second application of these entries is not safe.
- The last entry of the log and the last entry of each origin. New entries get their numbers from these.

A deletion wins over each older change. Thus, a peer that still has the full history cannot bring a deleted record back.

### Failures

- If the app stops during the cleanup, the completed steps stay correct. The next cleanup continues the work.
- If the disk does not have three times the size of the remaining data free, the app does not write the file again. SQLite uses the free space for new data.

## Benchmark

`python3 scripts/bench.py` makes a workspace with synthetic data. The number of rows is that of five weeks of use on two paired instances. It never opens the real workspace, starts agents or reads credentials.

To examine a change, measure the two versions one after the other on the same computer:

```sh
python3 scripts/bench.py --code <old checkout> --json before.json
python3 scripts/bench.py --compare before.json
```

These are the results on a Mac with 16 cores on 2026-12-30:

| Measurement | Before | After |
| --- | --- | --- |
| Idle scheduler pass, each second | 1,096 ms | 4 ms |
| Dashboard refresh, each 5 seconds | 279 ms | 53 ms |
| Balance between instances, each 5 seconds | 237 ms | 36 ms |
| Start of the service | 150 ms | 88 ms |
| Rows that 20 idle questions write in 10 minutes | 2,400 | 0 |
| Database after cleanup | 286 MB | 77 MB |
| Longest wait while the app deletes entries | None | 11 ms |
| Longest wait while the app writes the file again | None | 242 ms |

On a copy of one real workspace, the cleanup decreased the database from 861 MB to 356 MB. All other work waited 1.5 seconds one time.

## Acceptance criteria

1. After a cancelled transaction, a reader sees the stored row. `tests/test_engine.py`
2. Two linked instances write nothing more after the owner asks a checkout question one time. `tests/test_sync.py`
3. Cleanup at random times leaves the same records and activity on each instance. A peer that pairs later gets them too. `tests/test_sync.py`
4. A deleted record does not return from a peer that kept the full history. `tests/test_sync.py`
5. After a cleanup, an up-to-date peer gets each later change. `tests/test_sync.py`
6. When the file becomes smaller, the records keep their order. `tests/test_sync.py`
7. The cleanup runs one time each day. `tests/test_sync.py`
8. The repeated checkout questions go away, and no peer brings them back. Other events stay. `tests/test_sync.py`

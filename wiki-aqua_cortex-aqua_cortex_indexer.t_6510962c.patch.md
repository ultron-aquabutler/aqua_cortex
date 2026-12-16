# Wiki patch — Aqua Cortex async Meilisearch task wait (kanban t_6510962c)

**Canonical vault page:** `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md`

This payload is committed beside the indexer fix (doc-in-commit rule). Apply
through `mcp__obsidian__patch_doc`, then read the same path back via MCP and
verify both the new troubleshooting section and the existing
Overview/Architecture/Operation/Configuration/Dependencies/See Also content
remain.

Four edits: the exit-code map gains exit codes 12 and 13, the Configuration
table gains the two task-wait settings, the marker's two-count-fields
paragraph is corrected (it currently documents the race as expected
behaviour), and Troubleshooting → Issue 6 gains the fixed-in-code note.

**APPLIED 2026-12-16 via `mcp__obsidian__patch_doc`; verified by reading the
path back through MCP.** Edit 3's `old_string` below is the pre-edit text as
of the t_4a8e1403 handoff; Edit 4's `old_string` is the "Code follow-up"
paragraph that t_4a8e1403 added to Issue 6. Both were replaced in place —
no section was duplicated.

---

## Edit 1 — exit-code map: add exits 12 and 13

**old_string:**

```
| **`11`** | **A chunk was refused by the embedder** — the content budget was wrong, so the run is **abandoned before any upsert**. Logs `INDEXER_ABORT: N chunk(s) were refused by the embedder: <path>[<index>] (<chars> chars)`. **No success marker is written and the index is left untouched** — a partial index that reports success is what hid the three missing chunks (kanban t_aa051eae). The next scheduled run retries from scratch; the daily schedule itself is unaffected by a failed task (the daemon computes `next_run` from the cron expression, not from the task outcome) | `if refused: log.error("INDEXER_ABORT: %d chunk(s) ..."); return 11` |
```

**new_string:**

```
| **`11`** | **A chunk was refused by the embedder** — the content budget was wrong, so the run is **abandoned before any upsert**. Logs `INDEXER_ABORT: N chunk(s) were refused by the embedder: <path>[<index>] (<chars> chars)`. **No success marker is written and the index is left untouched** — a partial index that reports success is what hid the three missing chunks (kanban t_aa051eae). The next scheduled run retries from scratch; the daily schedule itself is unaffected by a failed task (the daemon computes `next_run` from the cron expression, not from the task outcome) | `if refused: log.error("INDEXER_ABORT: %d chunk(s) ..."); return 11` |
| **`12`** | **A Meilisearch async task failed, was canceled, or could not be read** — the document upsert was accepted but the task that applies it ended in a non-success state (`failed` / `canceled`), or the task could not be fetched at all. Logs `INDEXER_ABORT: meili: task <uid> ended as failed: <server message>`. **No success marker is written.** This is the guard against a *rejected* upsert being reported as a successful run (kanban t_6510962c). The documents may or may not be in the index — check `GET /tasks/<uid>` and the live index stats before re-running | `except MeiliTaskError as exc: log.error("INDEXER_ABORT: %s", exc); return 12` |
| **`13`** | **A Meilisearch async task did not finish within the wait budget** — the task was still `enqueued`/`processing` when the deadline passed. Logs `INDEXER_ABORT: meili: task <uid> still processing after <N>s`. **No success marker is written.** A timeout is *not* a failure: the upsert may still be running and may yet land, so the index stats must be re-read before concluding the run was lost. Distinct from exit 12 precisely so the two are not confused (kanban t_6510962c) | `except TimeoutError as exc: log.error("INDEXER_ABORT: %s", exc); return 13` |
```

---

## Edit 2 — Configuration: task-wait settings

**old_string:**

```
| `AQUA_CORTEX_MARKER_DIR` | `/var/lib/aqua_cortex` | |
```

**new_string:**

```
| `AQUA_CORTEX_MARKER_DIR` | `/var/lib/aqua_cortex` | |

### Meilisearch task wait

Meilisearch ingests documents **asynchronously**: `POST /indexes/{uid}/documents`
returns `202 Accepted` with a task uid, and the index only reflects the new
documents once that task reaches `succeeded`. The indexer therefore waits for
the task before it reads the index count (see Troubleshooting — "the marker
records the pre-upsert count").

| Setting | Value | Meaning |
|---------|-------|---------|
| `meili_task_timeout` | `300` | Seconds to wait for an async task to reach a terminal state. Applies as a **shared budget** across the tasks of one run, so a multi-batch upsert cannot take N times the timeout. Override with `AQUA_CORTEX_MEILI_TASK_TIMEOUT` (seconds) |
| `meili_task_poll_interval` | `0.5` | Seconds between task-status polls. Override with `AQUA_CORTEX_MEILI_TASK_POLL_INTERVAL` (seconds) |

On timeout the run aborts with **exit 13** and writes **no success marker**.
The wait covers the index-creation and settings-update tasks as well as the
document upsert, so the documents land in a fully configured index and the
count is read only after the upsert has committed.
```

---

## Edit 3 — Operation: the marker's two count fields

**old_string:**

```
**Reading the marker's two count fields.** `docs=` is the number of documents
*this run* upserted. `index_count=` is `meili.count()` read immediately after
the upsert request — and Meilisearch ingests documents **asynchronously**, so
that read usually still reflects the *pre-upsert* total. The 2026-12-15 marker
first read `docs=374` with `index_count=0`: the index had just been recreated
empty, and the count was taken before the `202 Accepted` upsert had been
applied. Legacy markers show the mirror image (`docs=275`,
`index_count=3400`) because the index had accumulated earlier runs. A low
`index_count` is therefore **not** by itself evidence of a failed run — check
`docs=` and the live index stats. The 2026-12-16 marker carries the same race
in its strongest form: the application wrote `index_count=374` while the live
index ended at **514** (see Troubleshooting → Issue 6).
```

**new_string:**

```
**Reading the marker's two count fields.** `docs=` is the number of documents
*this run* upserted. `index_count=` is the **total number of documents in the
Meilisearch index**, read *after* the upsert task committed.

**`index_count=` is now the committed count.** Before the fix (kanban
t_6510962c) the count was read immediately after the upsert request, and
because Meilisearch ingests asynchronously that read usually still reflected
the *pre-upsert* total. The 2026-12-15 marker first read `docs=374` with
`index_count=0`: the index had just been recreated empty, and the count was
taken before the `202 Accepted` upsert had been applied. The 2026-12-16 marker
carried the same race in its strongest form: the application wrote
`index_count=374` while the live index ended at **514** (see Troubleshooting →
Issue 6). The indexer now waits for the upsert task to reach `succeeded`
before it counts, so `index_count=` reflects what is actually committed.

`docs=` and `index_count=` are still different quantities and are expected to
differ: `docs=` is this run's chunk count, `index_count=` is the whole
index's population, which accumulates across runs (and includes the 21
links-index documents the linker adds). Legacy markers show the mirror image
(`docs=275`, `index_count=3400`) because the index had accumulated earlier
runs. Markers written **before** this fix may carry a stale `index_count=` —
treat those as unreliable and re-derive the count from
`GET /indexes/aqua_cortex/stats`.
```

---

## Edit 4 — Troubleshooting → Issue 6: the fixed-in-code note

**old_string:**

```
**Code follow-up:** kanban `t_6510962c` (board:aquabutler, assignee friday) —
wait for the Meilisearch upsert task to succeed before calling `count()` and
writing the marker, and never write a success marker for an unfinished or
failed upsert.
```

**new_string:**

```
**Fixed in code (kanban `t_6510962c`).** The indexer now captures the task uid
from the upsert response and waits for that task to reach a terminal state
before it counts the index or writes the marker. A task that **fails or is
canceled** aborts the run with **exit 12**; a task that does not reach a
terminal state within `meili_task_timeout` aborts with **exit 13**. **Neither
writes a success marker** — a marker is a claim that the run landed, and an
unfinished or rejected upsert cannot support that claim. The wait covers the
index-creation and settings-update tasks too, so the documents land in a
configured index and the count is read only after the upsert has committed.

Until that change is deployed, the guidance above stands: confirm the outcome
from Meilisearch, not from `index_count`. **After** it is deployed, a marker
written by a run that exited 0 carries the committed count, and a marker that
is *absent* for a day now also means "the upsert task failed or timed out" —
check the exit code (12 vs 13) to tell those apart.
```

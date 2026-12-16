# Wiki patch for AquaButler/aqua_cortex/aqua_cortex_indexer.md

**Context:** This is the wiki-update payload for kanban `t_72f2d20c`
(librarian, 2026-12-16) — *aqua_cortex: doc the observer's persisted run-state
and the PR #6 sidecar gate (ironman provisioning + vault wiki page)*. It
records the page edits made for the observer hardening that landed with
kanban `t_8c793d53` (PR #6 head `3a263cc`).

The Obsidian vault is **not** mounted into the indexer container (it is
read-only, and the indexer only reads `/vault/Homelab/30-AquaButler`), so a
wiki edit cannot be applied from inside the indexer task. Per the
doc-in-commit protocol, the wiki edit content is shipped as a sibling file in
the same commit so a writer with vault-write access can apply it.

**Target page:** `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md`

**How to apply:** The edits below are exact `old_string` -> `new_string`
pairs (one per section), one edit per section — apply each pair
individually with `mcp__obsidian__patch_doc` (preferred) or with any vault
writer. Each block is self-contained.

> **Parse this file with the shipped helper — do not regex it.** The
> `new_string` blocks contain **nested code fences** (a fenced `bash` block
> inside a fenced block), so the naive non-greedy regex terminates at the
> first inner fence and silently yields the WRONG `old_string` /
> `new_string` pair. Use `wiki_payload_parse.py`, committed alongside this
> payload — it splits on the `**old_string:**` / `**new_string:**` markers
> instead of on fences:
>
> ```
> python3 wiki_payload_parse.py wiki-aqua_cortex-aqua_cortex.t_72f2d20c.patch.md --page /path/to/aqua_cortex_indexer.md
> ```
>
> The command is deliberately on ONE line: a backslash continuation inside
> this blockquote would be read as a shell redirect.
>
> `--page` takes a **local file path**. The canonical page is
> `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md`; fetch it
> with the Obsidian MCP `read_doc` tool (or the LXC 116 REST `GET`) and save
> it locally first. Omitting `--page` just lists every edit's
> `old_string` / `new_string` without checking them against a page.
>
> The three older payloads
> (`wiki-aqua_cortex-aqua_cortex.patch.md`,
> `wiki-aqua_cortex-aqua_cortex.t_155197d1.patch.md`,
> `wiki-aqua_cortex-aqua_cortex.t_396ab456.patch.md`) carry the same
> nested-fence shape and need the same helper.

**These edits are ALREADY APPLIED** to the live page (2026-12-16, verified by
a REST `GET` read-back of the canonical path with a matching sha256). This
payload is the in-repo record of the change, not a script to re-run.

> **Re-applying this payload would corrupt the page.** All 12 `new_string`
> blocks are already present in the published page, and 8 of the 12
> `old_string` blocks still match it exactly once. A mechanical re-apply
> would therefore land on those 8 and **duplicate** the observer sections.
> Treat this file as a record only.

**Observer-hardening corrections (2026-12-16; kanban `t_8c793d53`, doc
`t_72f2d20c`), also already applied to the live page and reflected in the
blocks below:**

| Defect | Correction |
|---|---|
| The page attributed the missing enrichment to the observer "restarting mid-run and losing its in-memory run record" — correct as to cause, but the page stopped there, implying the defect was live | The observer now **PERSISTS** its in-flight run records to `$AQUA_CORTEX_RUN_STATE_DIR` (`/var/lib/aqua_cortex/state/runs`, `0750 ultron:ultron`), writes a record on the task's `start` event, deletes it after the terminal event, and reloads + prunes on process start (`recovered N in-flight run(s) from <dir>`). The Docker event stream does **not** replay, so an in-memory-only run record meant a mid-run restart orphaned the run. `markers_before` is restored from the record, not re-snapshotted, so `new_during_run` stays truthful across a restart |
| The page said the plan-mode harness ran against the superseded round-1 tree with 25 checks and did not exercise the shipped per-task sidecar gate | The harness runs against **PR #6 head `3a263cc`** (`/home/ultron/aqua-cortex-pr6-3a263cc`, read-only) and builds every trigger over a real `FileMarkerAttributionProvider` on `$AQUA_CORTEX_ATTRIBUTION_DIR` (`/var/lib/aqua_cortex/attribution`). A trigger **without** the provider is refused with `marker_not_attributable`, and the harness asserts that as a **negative control**, so the happy path proves the gate is load-bearing rather than vacuous. The refusal matrix walks each sidecar-gate refusal individually. **33 checks passed, 0 failed** (was 25/25 on `ba0621c`); the index stayed **514 -> 514** |

**No production cycle is claimed.** The observer mechanism is deployed and
proven by an A/B rig, but the first live cycle is still pending the next
natural fire; the signal, attribution and run-state directories were all
still empty when this payload was written.

**Reconciliation with the sibling payloads.** This file is a **new**
per-card payload, following the repo's existing convention of one payload per
card (`wiki-aqua_cortex-aqua_cortex.t_396ab456.patch.md`,
`wiki-aqua_cortex-aqua_cortex.t_155197d1.patch.md`). It does **not**
supersede or modify them. Their state against the live page as of
2026-12-16:

| Payload | State against the live page |
|---|---|
| `wiki-aqua_cortex-aqua_cortex.t_155197d1.patch.md` (PR #6's payload) | All 9 of its edits **have** been applied to the live page. Its `new_string` blocks no longer match byte-for-byte only because later cards (`t_4a8e1403`, `t_cb7d3b6f`) revised the same page regions afterwards — its added headings are all still present. It is **not** re-appliable, and re-applying it would duplicate the Phase 2 section |
| `wiki-aqua_cortex-aqua_cortex.patch.md` (kanban `t_29c21e9e`) | All 5 anchors are **stale**: it targets the pre-PR #6 **3584-dim** wording that the page no longer carries. Not applicable; retained as the historical record of that card |

Neither sibling payload is safe to re-apply, and neither needs to be: this
file records the page edits made by kanban `t_72f2d20c`.

---

## Edit 1 — banner: insert new Updated entry + demote t_4a8e1403 to Prior update

**old_string:**
```
> **Updated**: 2026-12-16 (kanban `t_4a8e1403` — **PR #7 rebuilt, redeployed and verified at 514 documents**: PR #7 merged to the live branch `feature/embed-loc-1536` at `ca03391e68ee45ed02a7080de123f358bf103ee7`; the image was rebuilt and the digest pin committed as `deccc56b1c6003ae080bbf1885800846e807f892`; deployed through the sanctioned `deploy/deploy-stack.sh` wrapper with **only the image digest changed** (2 GiB / 128 MiB preserved). The controlled fire 23:27:23Z → 00:30:25Z produced **514 chunks → 514 documents** at 1536-dim — see Verification Record → 2026-12-16)
```

**new_string:**
```
> **Updated**: 2026-12-16 (kanban `t_8c793d53` / doc `t_72f2d20c` — **observer run state now PERSISTED to disk; PR #6's shipped sidecar gate exercised against PR #6 head at 33/33**: the observer no longer holds a run only in memory — it writes an in-flight run record to `$AQUA_CORTEX_RUN_STATE_DIR` (deployed `/var/lib/aqua_cortex/state/runs`, `0750 ultron:ultron`) the moment it sees the task's `start` event, deletes it once the terminal event has been handled, and on process start reloads every persisted record and logs `recovered N in-flight run(s) from <dir>`. **Why:** the Docker event stream does **not** replay, so a `start` event delivered to a previous observer process is gone for good — a restart in the middle of a run used to orphan it. `markers_before` is **restored from the record** rather than re-snapshotted, so `new_during_run` stays truthful across a restart; records older than `$AQUA_CORTEX_RUN_STATE_MAX_AGE_HOURS` (default **24**) are pruned on load. Proven by an A/B rig (same rig, same container, same proxy, only the observer build differs): the **OLD** in-memory observer refused with *"terminal event for unobserved container …; refusing to write an unattributable signal"* and wrote **no signal and no sidecar**, while the **NEW** persisted observer logged `recovered 1 in-flight run(s) from …/runs` and wrote **both** signal and sidecar. The observer's write path was verified under its own systemd hardening (write into the run-state dir **permitted**, exit 0; write outside `ReadWritePaths` **denied**, `Errno 30: Read-only file system`). The plan harness is re-pointed at PR #6 head `3a263cc` and now builds every trigger over a real `FileMarkerAttributionProvider`, with a **negative control** proving the sidecar gate is load-bearing: **33/33 checks passed**, index untouched **514 → 514**. **The observer still holds no Docker credential and still consumes only the filtered private UNIX-socket event stream — unchanged. No production cycle is claimed yet: the first live cycle is still pending the next natural fire at 07:00 UTC** — see Operation → Observer run state (persisted) and Troubleshooting → Issue 7)
> **Prior update**: 2026-12-16 (kanban `t_4a8e1403` — **PR #7 rebuilt, redeployed and verified at 514 documents**: PR #7 merged to the live branch `feature/embed-loc-1536` at `ca03391e68ee45ed02a7080de123f358bf103ee7`; the image was rebuilt and the digest pin committed as `deccc56b1c6003ae080bbf1885800846e807f892`; deployed through the sanctioned `deploy/deploy-stack.sh` wrapper with **only the image digest changed** (2 GiB / 128 MiB preserved). The controlled fire 23:27:23Z → 00:30:25Z produced **514 chunks → 514 documents** at 1536-dim — see Verification Record → 2026-12-16)
```

## Edit 2 — Phase 2 overview: add the 2026-12-16 observer change note

**old_string:**
```
Operation → Post-index enrichment runner and Troubleshooting → Issue 5.
```

**new_string:**
```
Operation → Post-index enrichment runner and Troubleshooting → Issue 5.

**What changed on 2026-12-16 (kanban `t_8c793d53`, doc `t_72f2d20c`).** The *trigger code* is still not in the deployed image and the production CLI writer is still disabled — that part of the sentence above is unchanged. What changed is the **observer**: it no longer holds a run only in memory, so a mid-run restart can no longer orphan a run and leave its terminal event unattributable. The mechanism is **deployed on ironman and proven by an A/B rig**; the plan harness now exercises PR #6's shipped per-task sidecar gate against PR #6 head `3a263cc` at **33/33 checks** with a negative control. **No live enrichment has happened and no production cycle is claimed** — the first live cycle is still pending the next natural fire. See Operation → Observer run state (persisted) and Troubleshooting → Issue 7.
```

## Edit 3 — architecture: add persisted run-state branch

**old_string:**
```
  ├─ success marker     <- `/var/lib/aqua_cortex/success_*`
```

**new_string:**
```
  ├─ persisted run state<- observer writes $AQUA_CORTEX_RUN_STATE_DIR records on
  │                        task start and reloads them on restart (2026-12-16)
  ├─ success marker     <- `/var/lib/aqua_cortex/success_*`
```

## Edit 4 — Operation: new 'Observer run state (persisted)' subsection

**old_string:**
```
can be retried on its own **without re-running the indexer**.
```

**new_string:**
```
can be retried on its own **without re-running the indexer**.

### Observer run state (persisted)

The observer writes the completion signal and the per-task attribution sidecar. Before 2026-12-16 it kept each in-flight run **only in memory**. That was fine until the observer restarted in the middle of a run — and the Docker event stream does **not** replay, so the `start` event delivered to the previous process was gone for good. The new process saw the terminal event for a container it had never observed and correctly refused to write an unattributable signal. The refusal was right; the in-memory design was the defect.

**The mechanism now (deployed on ironman, verified 2026-12-16):**

| Item | Behaviour |
|---|---|
| Run-state directory | `$AQUA_CORTEX_RUN_STATE_DIR` — deployed `/var/lib/aqua_cortex/state/runs`, `0750 ultron:ultron` |
| Write point | an in-flight run record is written **the moment the task's `start` event is seen**, and deleted once the terminal event has been handled |
| Recovery on start | every persisted record is reloaded and the observer logs `recovered N in-flight run(s) from <dir>` |
| `markers_before` | **restored from the record**, not re-snapshotted — so the `new_during_run` flag stays truthful across a restart |
| Pruning | records older than `$AQUA_CORTEX_RUN_STATE_MAX_AGE_HOURS` (default **24**) are pruned on load; their terminal event has long since passed |
| Security boundary | **unchanged** — the observer holds **no Docker credential** and consumes only the filtered private UNIX-socket event stream |

**Proof: the OLD-versus-NEW A/B rig.** The same rig, the same container and the same proxy were run twice with the observer **restarted mid-run**; only the observer build differed.

| Observer build | Result |
|---|---|
| OLD (in-memory only) | `terminal event for unobserved container …; refusing to write an unattributable signal` — **no signal and no sidecar**. This reproduces the 2026-12-15/16 production failure exactly |
| NEW (persisted) | `recovered 1 in-flight run(s) from …/runs` — **signal (285 B) and sidecar (844 B) written** |

**Proof: the sandbox write path.** The observer runs under systemd hardening (`User=ultron`, `ProtectSystem=strict`, `ProtectHome=read-only`, `PrivateTmp=yes`, `ReadWritePaths=/var/lib/aqua_cortex`). A transient unit with the *same* hardening was used as a write probe: writing **into** the run-state directory was **permitted** (exit 0, the file landed), while the same unit writing **outside** `ReadWritePaths` was **denied** with `Errno 30: Read-only file system`. The plain-process rig could not show this.

**Checking it:**
```bash
ssh ultron@ironman 'ls -la /var/lib/aqua_cortex/state/runs; \
  journalctl -u aqua-cortex-observer.service --since "-1 hour" --no-pager | grep -i recovered'
```

**Status.** The mechanism is deployed and proven, but **no live cycle has been observed since the fix**: the run-state directory, the signal file and the attribution directory are all still empty as of 2026-12-16 03:43 UTC. The first live cycle is pending the next natural fire at **07:00 UTC** (midnight `America/Phoenix` — the daemon's own computed `next_run` is the authoritative answer, not the inert `swarm.cronjob.*` labels). Do not describe the plan-only harness as a production cycle.
```

## Edit 5 — Configuration: new observer environment table

**old_string:**
```
### Post-index enrichment trigger policy (`cortex/post_index.py`)
```

**new_string:**
```
### Observer environment (ironman)

| Variable | Value | Source |
|---|---|---|
| `AQUA_CORTEX_SIGNAL_FILE` | `/var/lib/aqua_cortex/signal/completion_signal.json` | Written by the observer; `0700 ultron:ultron` so the indexer cannot forge it |
| `AQUA_CORTEX_ATTRIBUTION_DIR` | `/var/lib/aqua_cortex/attribution` | Per-task sidecars `<task_id>.json`; `0750 ultron:ultron` |
| `AQUA_CORTEX_RUN_STATE_DIR` | `/var/lib/aqua_cortex/state/runs` | **Persisted in-flight run records** (deployed 2026-12-16); `0750 ultron:ultron`. The observer writes a record on the task's `start` event, deletes it after the terminal event, reloads and prunes it on process start |
| `AQUA_CORTEX_RUN_STATE_MAX_AGE_HOURS` | `24` (default) | Records older than this are pruned on load — their terminal event has long since passed |

The observer holds **no Docker credential**. It reads only the filtered private UNIX-socket event stream from `aqua-cortex-docker-proxy.service`, which forwards only the one service it is watching.

### Post-index enrichment trigger policy (`cortex/post_index.py`)
```

## Edit 6 — Troubleshooting: new Issue 7 (observer refused to write a signal)

**old_string:**
```
### Issue 6 — the success marker records a stale `index_count`
```

**new_string:**
```
### Issue 7 — the observer refused to write a signal for a run it had seen start

**Symptom:** the observer logs `terminal event for unobserved container …; refusing to write an unattributable signal`, and `/var/lib/aqua_cortex/signal/completion_signal.json` and `/var/lib/aqua_cortex/attribution/` stay **empty** even though the indexer run completed and wrote its `success_*` marker.

**Cause — the observer restarted mid-run.** The `start` event reached the *previous* observer process and the Docker event stream does **not** replay it, so the replacement process had no record of the run. The refusal was **correct behaviour**; the missing signal was the consequence. This is exactly what happened on 2026-12-15/16, when a config edit restarted the observer one second after the `start` event was forwarded.

**Fixed since 2026-12-16.** The observer now persists its in-flight run records to `$AQUA_CORTEX_RUN_STATE_DIR` (`/var/lib/aqua_cortex/state/runs`), so a restart reloads them and logs `recovered N in-flight run(s) from <dir>` instead of losing the run. See Operation → Observer run state (persisted).

**Check it in this order:**
```bash
# 1. Any recovered runs? (a restart mid-run shows up here)
ssh ultron@ironman 'journalctl -u aqua-cortex-observer.service --no-pager | grep -i recovered | tail -5'

# 2. Is a run still in flight (record present, no terminal event yet)?
ssh ultron@ironman 'ls -la /var/lib/aqua_cortex/state/runs'

# 3. Did the observer refuse for a genuinely unknown container?
ssh ultron@ironman 'journalctl -u aqua-cortex-observer.service --no-pager | grep -i "unobserved container" | tail -5'

# 4. Is the signal/sidecar actually there now?
ssh ultron@ironman 'ls -la /var/lib/aqua_cortex/signal /var/lib/aqua_cortex/attribution'
```

If step 3 shows a refusal **and** step 1 shows no `recovered` line, the observer build predates the persistence change — check that the deployed `observer.py` is the current one and that `AQUA_CORTEX_RUN_STATE_DIR` is set in `observer.env`.

**Do not** work around this by loosening the gate to a timestamp window. A missing sidecar, a mismatched marker, or a marker outside the exact run window is refused on purpose.

### Issue 6 — the success marker records a stale `index_count`
```

## Edit 7 — dependencies: observer row + new run-state directory row

**old_string:**
```
| Constrained observer + filtered Docker-event proxy | Host processes | ironman; signal `/var/lib/aqua_cortex/signal/completion_signal.json`; per-task sidecars `/var/lib/aqua_cortex/attribution/<task_id>.json` | Captures one service task's start/terminal state and exit code; the runner verifies sidecar task identity and exact marker path/time. No Docker socket in the runner | provisioned; no production indexer fire used for acceptance |
```

**new_string:**
```
| Constrained observer + filtered Docker-event proxy | Host processes | ironman; signal `/var/lib/aqua_cortex/signal/completion_signal.json`; per-task sidecars `/var/lib/aqua_cortex/attribution/<task_id>.json`; persisted run records `/var/lib/aqua_cortex/state/runs/<task_id>.json` | Captures one service task's start/terminal state and exit code; the runner verifies sidecar task identity and exact marker path/time. **Run state is persisted to disk since 2026-12-16**, so a mid-run restart no longer orphans a run. No Docker socket in the runner | provisioned; **A/B rig + sandbox write probe passed**; no production indexer fire used for acceptance |
| Observer run-state directory | Directory | `/var/lib/aqua_cortex/state/runs` on ironman, `0750 ultron:ultron` | Persisted in-flight run records — written on the task's `start` event, deleted after the terminal event, reloaded and pruned (max age 24 h) on process start | provisioned; write permitted inside `ReadWritePaths`, denied outside it |
```

## Edit 8 — dependencies: plan-only runner timer row -> 33/33 + negative control

**old_string:**
```
| Plan-only runner timer | systemd timer/service | ironman, every 15 minutes | Exercises the real providers with a recording writer; never enables the production CLI writer | active; 25/25 checks passed; index remained **514** docs before and after (the hypothetical plan covered 490 documents) |
```

**new_string:**
```
| Plan-only runner timer | systemd timer/service | ironman, every 15 minutes | Exercises the real providers with a recording writer against **PR #6 head `3a263cc`** (`/home/ultron/aqua-cortex-pr6-3a263cc`, read-only); every trigger is built over a real `FileMarkerAttributionProvider` on `$AQUA_CORTEX_ATTRIBUTION_DIR`, so the shipped per-task sidecar gate is exercised — never enables the production CLI writer | active; **33/33 checks passed** (was 25/25 on the superseded `ba0621c` tree) including a **negative control** that refuses with `marker_not_attributable` when the provider is removed; index remained **514** docs before and after (the hypothetical plan covered 490 documents) |
```

## Edit 9 — dependencies: production status paragraph

**old_string:**
```
**Production status:** PR #6 is still open; the production CLI writer is disabled. No production indexer run was triggered, so a fresh run-correlated marker has not been demonstrated. Do not equate the plan-only harness or successful embedding logs with live enrichment.
```

**new_string:**
```
**Production status (2026-12-16):** PR #6 is still open and the production CLI writer is still disabled — **plan-only is honoured, so no production *enrichment* fire has been triggered**. (The indexer itself did run: the 2026-12-16 *controlled* fire wrote the 514-document index — see Verification Record. It is the natural fire that has not yet happened.) What *has* 
changed is the observer: its run state is now **persisted to disk**, proven by an A/B rig in which the OLD in-memory build refused to write a signal after a mid-run restart while the NEW persisted build wrote both signal and sidecar, and by a sandbox write probe under the observer's own systemd hardening. The plan harness now runs against PR #6 head `3a263cc` and exercises the shipped per-task sidecar gate at **33/33 checks** with a negative control; the index remains untouched (**514 → 514**). **The first live cycle is still pending** the next natural fire at **07:00 UTC** — the signal and attribution directories are still empty. Do not equate the plan-only harness or successful embedding logs with live enrichment.
```

## Edit 10 — Verification Record: new 2026-12-16 entry

**old_string:**
```
## Verification Record
```

**new_string:**
```
## Verification Record

### 2026-12-16 — Observer run state persisted; PR #6 sidecar gate exercised at 33/33 (kanban `t_8c793d53`, doc `t_72f2d20c`)

| Check | Evidence | Verdict |
|---|---|---|
| Observer persists run state | deployed `/home/ultron/aqua-cortex/observer.py` writes an in-flight run record to `$AQUA_CORTEX_RUN_STATE_DIR` on the task's `start` event, deletes it after the terminal event, and reloads + prunes on process start (`recovered N in-flight run(s) from <dir>`) | PASS |
| Run-state directory | `/var/lib/aqua_cortex/state/runs`, `0750 ultron:ultron`, `AQUA_CORTEX_RUN_STATE_DIR` present in `observer.env` | PASS |
| A/B — OLD observer, restarted mid-run | `terminal event for unobserved container …; refusing to write an unattributable signal`; **no signal, no sidecar** — reproduces the 2026-12-15/16 production failure | PASS (expected failure) |
| A/B — NEW observer, restarted mid-run | `recovered 1 in-flight run(s) from …/runs`; **signal (285 B) and sidecar (844 B) written** | PASS |
| Sandbox write path | transient unit with the observer's exact hardening (`User=ultron`, `ProtectSystem=strict`, `ProtectHome=read-only`, `PrivateTmp=yes`, `ReadWritePaths=/var/lib/aqua_cortex`): write **into** the run-state dir **permitted** (exit 0, file landed); write **outside** `ReadWritePaths` **denied** (`Errno 30: Read-only file system`) | PASS |
| Security boundary unchanged | the observer holds **no Docker credential** and consumes only the filtered private UNIX-socket event stream | PASS |
| Harness tree | PR #6 head **`3a263cc`** at `/home/ultron/aqua-cortex-pr6-3a263cc` (read-only, `chmod -R a-w`); the round-1 tree `ba0621c` is still on disk and unchanged | PASS |
| Harness sidecar gate | every trigger built over a real `FileMarkerAttributionProvider` on `$AQUA_CORTEX_ATTRIBUTION_DIR` (`/var/lib/aqua_cortex/attribution`); **negative control** — the same happy-path inputs with the provider removed are refused with `marker_not_attributable` | PASS |
| Refusal matrix | each sidecar-gate refusal walked individually — no sidecar / sidecar for a different task / sidecar whose marker path is not the current marker / sidecar whose marker timestamp does not match / sidecar whose run window disagrees with the signal — plus stale marker, marker outside the run window, failed run, no marker | PASS |
| Harness check count | **33 passed, 0 failed** (was 25/25 on `ba0621c`) | PASS |
| Index untouched | `aqua_cortex` **514 → 514** documents, `isIndexing=false`, same field distribution | PASS |
| Plan unit wiring | `WorkingDirectory` and `ReadOnlyPaths` re-pointed to the PR #6 head tree; `/var/lib/aqua_cortex/attribution` added to `ReadOnlyPaths` | PASS |
| **Live cycle** | **NOT CLAIMED** — signal, attribution and run-state directories are all still empty as of 2026-12-16 03:43 UTC; the first live cycle is pending the next natural fire at **07:00 UTC** (midnight `America/Phoenix`) | **PENDING** |
```

## Edit 11 — See Also: add the two new card links

**old_string:**
```
- Kanban card `t_0f922865` (board:aquabutler) — *confirm the NATURAL daily fire at 2026-12-16 07:00 UTC* — the scheduled observer for the first natural fire on the rebuilt image
```

**new_string:**
```
- Kanban card `t_8c793d53` (board:aquabutler) — *aqua_cortex: close the observer-restart and harness-gate gaps* — persisted the observer's run state to disk, re-pointed the plan harness at PR #6 head `3a263cc` with a real `FileMarkerAttributionProvider`, and proved both with an A/B rig and a sandbox write probe
- Kanban card `t_72f2d20c` (board:aquabutler) — *doc the observer's persisted run-state and the PR #6 sidecar gate* — this documentation update (provisioning contract on ironman + this page)
- Kanban card `t_0f922865` (board:aquabutler) — *confirm the NATURAL daily fire at 2026-12-16 07:00 UTC* — the scheduled observer for the first natural fire on the rebuilt image
```

## Edit 12 — Change History: new 2026-12-16 row

**old_string:**
```
| 2026-12-16 | kanban `t_4a8e1403` / `t_ae7e05fe` | **PR #7 rebuilt, redeployed and verified at 514 documents.** PR #7 (`ca03391e68ee45ed02a7080de123f358bf103ee7`) merged to the live branch `feature/embed-loc-1536`; the image was rebuilt and the digest pin committed as `deccc56b1c6003ae080bbf1885800846e807f892`; deployed via the sanctioned `deploy/deploy-stack.sh` wrapper with **only the image digest changed** (2 GiB / 128 MiB preserved — the branch's stale `512M` did not reach production). The controlled fire 23:27:23Z → 00:30:25Z on ironman produced **514 chunks → 514 documents** at 1536-dim (Meilisearch task 1078 `succeeded`, `indexedDocuments=514`; `isIndexing=false`; `links` unchanged at 21; service back to 0/0). The three previously-refused chunks' source material is present, and the new document set is provably orphan-free (per-file `chunk_index` ranges contiguous and summing to 514). Marker `success_2026-12-16` written — with its `index_count` reconciled by hand after the application wrote a stale `374` ahead of the asynchronous Meilisearch task (code follow-up `t_6510962c`). Doc updated: steady state `374` → `514`; the "no image rebuild was needed" claim scoped to configuration-only changes; the date-named-marker overwrite behaviour documented (Troubleshooting → Issue 6); the PR #7 "not yet deployed" entry superseded; the 2026-11-10 / 2026-11-16 / 2026-12-15 verification blocks marked HISTORICAL |
```

**new_string:**
```
| 2026-12-16 | kanban `t_8c793d53` / `t_72f2d20c` | **Observer run state now PERSISTED; PR #6's shipped sidecar gate exercised at 33/33.** The observer writes an in-flight run record to `$AQUA_CORTEX_RUN_STATE_DIR` (`/var/lib/aqua_cortex/state/runs`, `0750 ultron:ultron`) on the task's `start` event, deletes it after the terminal event, and reloads + prunes on process start (`recovered N in-flight run(s) from <dir>`) — because the Docker event stream does not replay, an in-memory-only run record meant a mid-run restart orphaned the run and its terminal event could never be attributed. `markers_before` is restored from the record, not re-snapshotted, so `new_during_run` stays truthful across a restart. Proven by an A/B rig (same rig/container/proxy, only the observer build differs): the OLD in-memory build refused with *"terminal event for unobserved container …"* and wrote **no signal and no sidecar**; the NEW persisted build recovered the run and wrote **both**. The observer's write path was verified under its own systemd hardening (write into the run-state dir permitted, exit 0; write outside `ReadWritePaths` denied, `Errno 30: Read-only file system`). The plan harness is re-pointed at PR #6 head `3a263cc` and builds every trigger over a real `FileMarkerAttributionProvider`, with a **negative control** refusing with `marker_not_attributable` — **33/33 checks passed** (was 25/25 on `ba0621c`), index untouched **514 → 514**, plan unit `WorkingDirectory`/`ReadOnlyPaths` re-pointed and `/var/lib/aqua_cortex/attribution` added to `ReadOnlyPaths`. The observer still holds no Docker credential and still reads only the filtered private UNIX-socket event stream. **No production cycle is claimed** — the first live cycle is pending the next natural fire at 07:00 UTC. Docs: provisioning contract §1/§3 on ironman and this page (Operation → Observer run state (persisted), Configuration → Observer environment, Troubleshooting → Issue 7) |
| 2026-12-16 | kanban `t_4a8e1403` / `t_ae7e05fe` | **PR #7 rebuilt, redeployed and verified at 514 documents.** PR #7 (`ca03391e68ee45ed02a7080de123f358bf103ee7`) merged to the live branch `feature/embed-loc-1536`; the image was rebuilt and the digest pin committed as `deccc56b1c6003ae080bbf1885800846e807f892`; deployed via the sanctioned `deploy/deploy-stack.sh` wrapper with **only the image digest changed** (2 GiB / 128 MiB preserved — the branch's stale `512M` did not reach production). The controlled fire 23:27:23Z → 00:30:25Z on ironman produced **514 chunks → 514 documents** at 1536-dim (Meilisearch task 1078 `succeeded`, `indexedDocuments=514`; `isIndexing=false`; `links` unchanged at 21; service back to 0/0). The three previously-refused chunks' source material is present, and the new document set is provably orphan-free (per-file `chunk_index` ranges contiguous and summing to 514). Marker `success_2026-12-16` written — with its `index_count` reconciled by hand after the application wrote a stale `374` ahead of the asynchronous Meilisearch task (code follow-up `t_6510962c`). Doc updated: steady state `374` → `514`; the "no image rebuild was needed" claim scoped to configuration-only changes; the date-named-marker overwrite behaviour documented (Troubleshooting → Issue 6); the PR #7 "not yet deployed" entry superseded; the 2026-11-10 / 2026-11-16 / 2026-12-15 verification blocks marked HISTORICAL |
```

---

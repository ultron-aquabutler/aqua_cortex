# Wiki patch for AquaButler/aqua_cortex/aqua_cortex_indexer.md

**Context:** This is the wiki-update payload for kanban `t_155197d1` (Friday,
2026-12-15) — *aqua_cortex: restore Phase 2 live-state enrichment after
successful indexing*.

The Obsidian vault is **not** mounted into the indexer container (it is
read-only, and the indexer only reads `/vault/Homelab/30-AquaButler`), so
this wiki edit cannot be applied from inside the indexer task. Per the
doc-in-commit protocol, the wiki edit content is shipped as a sibling file
in the same commit so a writer with vault-write access can apply it.

**Target page:** `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md`

**How to apply:** The edits below are exact `old_string` -> `new_string`
pairs (one per section). Apply with `mcp__obsidian__patch_doc` (preferred)
or with any vault writer. Each block is self-contained.

**These edits are ALREADY APPLIED** to the live page (2026-12-15, verified by
`mcp__obsidian__read_doc`). This payload is the in-repo record of the change,
not a script to re-run — re-applying it would duplicate the Phase 2 section.

**Round-1 review corrections (2026-12-15), also already applied to the live
page and reflected in the blocks below:**

| Defect | Correction |
|---|---|
| The gate table and the trigger policy listed a `marker_inconsistent` gate and a `require_marker_count_match` knob | Both removed. The marker's `docs=` (that run's upserts) and the index count (cumulative population) are different quantities; comparing them refused every enrichment once the index accumulated. Attribution is the protection |
| `AQUA_CORTEX_KANBAN_DB` documented the path `~/.hermes/kanban/boards/aqua*butlers/kanban.db` | That glob matches no board on disk. Corrected to the literal `~/.hermes/kanban/boards/aquabutler/kanban.db` — the singular `aquabutler` board; the plural one was retired 2026-09-23 (`t_566bda3e`) |
| `AQUA_CORTEX_LINKER_KEY_FILE` was documented as "unset → falls back to `MEILI_KEY_FILE`" | The runner now **requires** an index-scoped key and refuses to fall back to the indexer's master key (which is scoped to all indexes and all actions) |
| The kanban DB was documented without noting its mixed timestamp units | The live board stores some timestamps in **milliseconds**; the reader normalises seconds/milliseconds before comparing or converting them |
| A malformed config escaped as a raw traceback with exit 1 | A malformed or unreadable config is `configuration_failed` / exit 3, and the CLI always prints a JSON result |
| The page claimed "22 new tests" / "42 total green" | Corrected to 42 new tests / 61 total green after exact run-attribution coverage |
| The page claimed "seven gating checks" | Corrected to six — the count gate is gone |

**Round-2 review corrections (2026-12-15), also already applied to the live
page and reflected in the blocks below:**

| Defect | Correction |
|---|---|
| The marker was attributed by **timestamp window** (a 30-minute skew allowance), so a marker left over from an earlier run could be accepted | Replaced with an explicit **per-task attribution sidecar**. The observer writes `$AQUA_CORTEX_ATTRIBUTION_DIR/<task_id>.json` recording the task id, start/finish times, success, exit code, and the exact marker path and `indexed_at`. The runner refuses unless the sidecar matches the completion signal *and* the marker path/time agree. A timestamp-only skew is no longer a path to enrichment |
| The `no_completion_signal` row said the observer "is not provisioned" and told the operator to provision it (Ultron) | The observer, snapshot paths and index-scoped Meili key are **provisioned on ironman, plan-only**. The row now points at the observer and the signal file path instead of an open provisioning task |
| The page claimed "35 new tests" / "54 total green" | Corrected to 42 new tests / 61 total green, and the banner/changelog now record the sidecar attribution |
| The `marker_not_attributable` rows described the old time-window check | Both now describe the sidecar mismatch and warn against relaxing to a timestamp-only skew |

---

## Edit 1 — Overview: Phase 2 enrichment is implemented but not yet deployed

**old_string:**
```
A companion **warmup gate** service (`aqua_cortex_aqua_cortex_indexer_warmup_gate`) redeclares on the Aqua Swarm to give the same retry-with-warmup guarantee there; it is not deployed on the Home Swarm, which instead relies on the cluster-wide `docker-tools_cronjob` daemon.
```

**new_string:**
```
A companion **warmup gate** service (`aqua_cortex_aqua_cortex_indexer_warmup_gate`) redeclares on the Aqua Swarm to give the same retry-with-warmup guarantee there; it is not deployed on the Home Swarm, which instead relies on the cluster-wide `docker-tools_cronjob` daemon.

### Phase 2 — post-index live-state enrichment (implemented, NOT yet deployed)

Phase 2 enrichment joins each indexed chunk with live aqua-swarm service
state (`live_state`, `linked_services`), kanban cards (`linked_cards`), and
git commits (`linked_commits`). **The enrichment code now exists and is
gated, but it is not in the deployed runtime and has not enriched the live
index.** The current 374-document index still carries **zero** `live_state`
properties and zero non-empty `linked_*` fields (verified 2026-12-15).

The gap was never the join logic — `link_live_state.py` has been tracked in
the repo since PR #1 — it was **the absence of a safe trigger**: nothing
decided *when* it was correct to run, and the deployed image does not
contain the linker at all (the Dockerfile entrypoint is `index_obsidian.py`
only). Running the linker unconditionally against a half-written index
produces garbage joins; running it twice for one index run re-does the work
for no benefit.

`cortex/post_index.py` + `post_index.py` (kanban `t_155197d1`, PR #6) supply
that trigger. It is **code only — nothing was deployed** and no live
Swarm, Meilisearch, or kanban state was mutated. See
Operation → Post-index enrichment runner and Troubleshooting → Issue 5.
```

---

## Edit 2 — Architecture: the post-index trigger and its inputs

**old_string:**
```
AQUA SWARM (Aqua1..Aqua6) — DEPLOYED BUT INERT
```

**new_string:**
```
POST-INDEX ENRICHMENT (NOT DEPLOYED — code only, kanban t_155197d1)
  │
  │  Runs only AFTER a successful index run. Trigger = post_index.py
  │  (not in the deployed image yet).
  │
  ├─ completion signal  <- approved constrained observer writes
  │                        completion_signal.json (task_id, started_at,
  │                        success, exit_code). The runner itself has
  │                        NO Docker socket and NO Swarm credential.
  ├─ success marker     <- `/var/lib/aqua_cortex/success_*`
  │                        + per-task observer sidecar (`attribution/<task_id>.json`)
  │                        must name that exact marker path/time and confirm
  │                        it appeared during the same successful task run
  ├─ aqua-swarm snapshot <- read-only JSON (AQUA_CORTEX_SWARM_FILE)
  ├─ kanban DB snapshot <- read-only SQLite (AQUA_CORTEX_KANBAN_DB)
  ├─ git checkout        <- read-only (AQUA_CORTEX_REPO)
  └─ Meilisearch write   <- INDEX-SCOPED key (AQUA_CORTEX_LINKER_KEY_FILE),
                           separate from the indexer's master key.
                           Upserts partial documents only — never deletes
                           or recreates the index.

AQUA SWARM (Aqua1..Aqua6) — DEPLOYED BUT INERT
```

---

## Edit 3 — Operation: how the post-index runner is driven

**old_string:**
```
## Operation

### Private-registry pull credentials for Swarm agents
```

**new_string:**
```
## Operation

### Post-index enrichment runner

**Status: implemented, not deployed.** The runner ships in the repo but is
**not** in the deployed image and **has never been run against the live
index**. The provisioning contract below is owned by **Ultron**; it is
referenced from kanban `t_155197d1` and is explicitly **not** a reason to
widen privilege in the code task.

The runner refuses to do anything unless every gate passes:

| Gate | Refused outcome | Meaning |
|------|-----------------|---------|
| A completion signal exists | `no_completion_signal` | nothing has run yet — a skip, not an error |
| The signal reports success | `index_not_successful` | the index run itself failed — **distinct** from a linker failure |
| The signal is fresh | `stale_completion_signal` | we would be enriching against a stale index |
| A success marker exists | `no_marker` | no marker for this run |
| The marker is attributable to this run | `marker_not_attributable` | the observer's per-task sidecar is missing/mismatched, or the exact marker path/time does not match the successful task window |
| (all gates passed) | `enriched` / `already_enriched` | the linker ran once, or this run was already enriched |

**Attribution rule.** The observer writes one sidecar at
`$AQUA_CORTEX_ATTRIBUTION_DIR/<task_id>.json`, including the exact marker
path and parsed `indexed_at`. The runner requires the sidecar's task id,
start/finish times, success, and exit code to match the completion signal;
the marker path and timestamp must match the current marker, and
`indexed_at` must fall **inside** that task's start/finish window. This is
not a 30-minute timestamp-only correlation. The observer's
`new_during_run` flag is retained for audit but is not a gate because the
indexer overwrites its date-named marker in place. A missing sidecar, a
mismatched marker, or a marker outside the exact run window is refused.

**Embedding HTTP 200 lines are never completion evidence.** They prove
activity, not completion. The runner trusts only the completion signal's
`success` flag, which the observer derives from the task's terminal state
and exit code.

**Idempotency.** The run key is `sha256(task_id | started_at)`, truncated
to 32 hex chars, and a completion record is written per run under the
state directory. Re-triggering the same run reports `already_enriched` and
does no work; a genuinely new run proceeds. A **failed** enrichment is
recorded as failed, not as enriched, so it stays retryable — the enrichment
can be retried on its own **without re-running the indexer**.

**Running it (once provisioned):**
```bash
python3 post_index.py
```

Exit codes:

| exit | meaning |
|------|---------|
| `0` | enriched, or already enriched for this run |
| `2` | a gate declined to enrich — **not** an error |
| `1` | the linker itself failed; the index is fine, retry the enrichment alone |
| `3` | the linker's inputs were missing or unreadable; the index was never touched |

**Least privilege.** The runner reads a Swarm **snapshot file**, a kanban
**SQLite snapshot**, a git checkout, and an **index-scoped** Meilisearch
key. It has **no Docker socket mount**, no broad Swarm-manager credential,
and no raw-socket path. It loads those inputs **lazily** — a gate skip
touches none of them.

### Private-registry pull credentials for Swarm agents
```

---

## Edit 4 — Configuration: the runner's environment

**old_string:**
```
**Placement constraints**:
```

**new_string:**
### Post-index enrichment runner (`post_index.py`)

| Variable | Value | Source |
|----------|-------|--------|
| `AQUA_CORTEX_SIGNAL_FILE` | `/var/lib/aqua_cortex/signal/completion_signal.json` | Written by the **approved constrained observer**. Enrichment requires `task_id`, `started_at`, `finished_at`, `success=true`, and `exit_code=0` |
| `AQUA_CORTEX_ATTRIBUTION_DIR` | `/var/lib/aqua_cortex/attribution` | Per-task observer sidecars (`<task_id>.json`) bind signal identity to the exact marker path/time |
| `AQUA_CORTEX_MARKER_DIR` | `/var/lib/aqua_cortex` | Shared with the indexer's `AQUA_CORTEX_MARKER_DIR` |
| `AQUA_CORTEX_STATE_DIR` | `/var/lib/aqua_cortex/state` | Idempotency ledger — one JSON record per run key |
| `AQUA_CORTEX_SWARM_FILE` | *(required)* | Read-only aqua-swarm service snapshot (JSON). **There is no Docker-socket fallback** — the runner refuses without it |
| `AQUA_CORTEX_KANBAN_DB` | `~/.hermes/kanban/boards/aquabutler/kanban.db` | Read-only kanban SQLite snapshot. The default board is `aquabutler` (singular) — the plural `aquabutlers` board was migrated and retired on 2026-09-23 (`t_566bda3e`) and no longer exists on disk |
| `AQUA_CORTEX_REPO` | `~/AquaButler-Server` | Read-only git checkout for `linked_commits` |
| `AQUA_CORTEX_LINKER_KEY_FILE` | *(required — no fallback)* | **Index-scoped** Meilisearch write key, issued with actions limited to the `aqua_cortex` index. Must be a **separate** credential from the indexer's master key. The runner **refuses to start** without it rather than widening to the master key, which is scoped to all indexes and all actions |

The runner shares `cortex/config.py` with the indexer, so `MEILI_URL`,
`MEILI_INDEX`, `MEILI_KEY_FILE`, and `EMBED_DIM` behave the same way.

### Post-index enrichment trigger policy (`cortex/post_index.py`)

| Knob | Default | Meaning |
|------|---------|---------|
| `max_signal_age` | 12 h | A completion signal older than this is refused — the indexer runs daily, so an older signal describes an index we would be enriching against stale |
| `max_marker_age` | 12 h | A marker older than this is refused as a stale input; exact attribution still requires the timestamp to fall inside the signal's task window |

The marker's `docs=` count is deliberately **not** compared against the live
index count. `docs=` is what *that run* upserted; the index count is its
cumulative population (the index only ever grows, and chunk-id churn leaves
orphans behind). Those are different quantities — a live marker reads
`docs=275 / index_count=3400` — so the comparison would refuse every
enrichment once the index accumulates, while proving nothing about
attribution. Attribution is the protection.

**Placement constraints**:
```

---

## Edit 5 — Troubleshooting: Issue 5 — Phase 2 enrichment did not run

**old_string:**
```
### Issue 4 — Aqua-side docker_socket-proxy absent
```

**new_string:**
```
### Issue 5 — Phase 2 enrichment did not run

**Symptom**: the index has documents but **no** `live_state` property and
empty `linked_services` / `linked_cards` / `linked_commits`; or the runner
exits non-zero.

**Check the outcome first.** `post_index.py` prints a JSON result whose
`outcome` field names the gate that refused:

| outcome | exit | What it means | What to do |
|---------|------|----------------|------------|
| `no_completion_signal` | 2 | No observer signal file. The observer has not seen a run finish, or the signal file is stale | Check the observer on ironman and the `AQUA_CORTEX_SIGNAL_FILE` path. **Not** a code bug |
| `index_not_successful` | 2 | The index run itself failed | Fix the index run; see the exit-code map above |
| `stale_completion_signal` | 2 | The signal is older than 12 h | Usually a stale signal file left over from a previous day |
| `no_marker` | 2 | No `success_*` marker for the run | The index run did not complete, or its marker went missing |
| `marker_not_attributable` | 2 | The task sidecar is missing/mismatched, or the exact marker path/time does not match the successful task window | **Do not** relax to a timestamp-only skew. Check the observer sidecar for this task and compare its task id, start/finish, marker path, and `indexed_at` with the marker file |
| `configuration_failed` | 3 | A required input is missing or unreadable — including a malformed config | Check `AQUA_CORTEX_SWARM_FILE`, `AQUA_CORTEX_KANBAN_DB`, `AQUA_CORTEX_REPO`, `AQUA_CORTEX_LINKER_KEY_FILE`. The CLI always prints a JSON result, so a configuration failure is machine-readable, not a traceback |
| `linker_failed` | 1 | The enrichment ran and failed | The index is fine — **retry the enrichment alone**, without re-running the indexer |
| `already_enriched` | 0 | This run was already enriched | Nothing to do; this is the idempotency path |

**The two failure kinds are different.** `index_not_successful` means the
index run failed. `linker_failed` means the index is fine and only the
enrichment failed — it is safe and correct to retry the enrichment without
re-indexing. Do not re-run the indexer to fix a linker failure.

**Absence of the linker in the deployed image is expected for now.** The
Dockerfile entrypoint is `index_obsidian.py` only, and it does not copy
`link_live_state.py`. Until the runner is deployed, enrichment cannot
happen at runtime — that is the pending state, not a regression.

### Issue 4 — Aqua-side docker_socket-proxy absent
```

---

## Edit 6 — Dependencies: the post-index enrichment inputs

**old_string:**
```
| Aqua1..Aqua6 | Proxmox LXC nodes | Aqua VLAN (10.0.25.0/24) | Host nodes for indexer |
| Aqua managers | Proxmox LXC nodes | Aqua VLAN | Host nodes for warmup_gate |
```

**new_string:**
```
| Aqua1..Aqua6 | Proxmox LXC nodes | Aqua VLAN (10.0.25.0/24) | Host nodes for indexer |
| Aqua managers | Proxmox LXC nodes | Aqua VLAN | Host nodes for warmup_gate |

### Phase 2 post-index enrichment (provisioned, plan-only)

| Dependency | Type | Location | Purpose | Status |
|------------|------|----------|---------|--------|
| Constrained observer + filtered Docker-event proxy | Host processes | ironman; signal `/var/lib/aqua_cortex/signal/completion_signal.json`; sidecars `/var/lib/aqua_cortex/attribution/<task_id>.json` | Captures one service task's terminal state and exit code; sidecar binds task identity to exact marker path/time. No Docker socket in the runner | provisioned; production marker not exercised |
| Aqua-swarm service snapshot | JSON file | `/var/lib/aqua_cortex/inputs/swarm_state.json` | `live_state` + `linked_services` source. Read-only snapshot | provisioned |
| Kanban DB snapshot | SQLite file | `/var/lib/aqua_cortex/inputs/kanban.db` | `linked_cards` source. Read-only `aquabutler` copy; mixed-unit timestamps normalized in the copy | provisioned; 83 recent cards load |
| `AquaButler-Server` checkout | git repo | `/var/lib/aqua_cortex/repo/AquaButler-Server` | `linked_commits` source. Read-only | provisioned |
| Index-scoped Meilisearch key | API key file | `/var/lib/aqua_cortex/keys/linker_key` | Write access limited to the `aqua_cortex` index; separate from the indexer's master key | provisioned; scope probe passed |
| Plan-only runner timer | systemd timer/service | ironman, every 15 minutes | Exercises the real providers with a recording writer; never enables the production CLI writer | active; 25/25 checks passed; index remained 374 docs before/after |
| `links` index | Meilisearch index | `meili.loc.wallacearizona.us` | A **separate** system — the enrichment must never touch it | untouched by design |
| ChromaDB collection `17a20333-…` | ChromaDB | `chromadb.loc.wallacearizona.us` | A **separate** 1536-dim system — the enrichment must never point at it | untouched by design |

**Production status:** PR #6 is still open; the production CLI writer is disabled. No production indexer run was triggered, so a fresh run-correlated marker has not been demonstrated. Do not equate the plan-only harness or successful embedding logs with live enrichment.
```

---

## Edit 7 — See Also: link the follow-up card and the technical overview

**old_string:**
```
- [[Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex|Aqua Cortex Technical Overview]] — embedding architecture and Phase 2 disposition
```

**new_string:**
```
- [[Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex|Aqua Cortex Technical Overview]] — embedding architecture and Phase 2 disposition
- Kanban card `t_155197d1` (board:aquabutler) — *aqua_cortex: restore Phase 2 live-state enrichment after successful indexing* — implemented the gated post-index trigger/runner; **code only, not deployed**. Its runtime provisioning (constrained observer, snapshot paths, index-scoped Meili key) is **provisioned on ironman, plan-only** — the production CLI writer is still disabled
```

---

## Edit 8 — Prior-update banner: exact attribution and the real provisioning status

**old_string:**
```
> **Prior update**: 2026-12-15 (kanban `t_155197d1` — **Phase 2 post-index enrichment trigger implemented, code only, NOT deployed**: `cortex/post_index.py` + `post_index.py` gate the linker on a fresh, run-attributable completion signal; 35 new tests; no live state mutated. Runtime provisioning — approved observer, swarm snapshot path, index-scoped Meili key — is **TBD — Ultron**. The live index still carries **zero** `live_state` and zero non-empty `linked_*` fields)
```

**new_string:**
```
> **Prior update**: 2026-12-15 (kanban `t_155197d1` — **Phase 2 post-index enrichment trigger implemented, code only, NOT deployed**: `cortex/post_index.py` + `post_index.py` gate the linker on a fresh, run-attributable completion signal; the marker must be tied to the signalled task by an observer-written per-task sidecar (`attribution/<task_id>.json`), not by a timestamp window; 42 new tests (61 total green); no live state mutated. Runtime provisioning — constrained observer, swarm snapshot path, index-scoped Meili key — is **provisioned on ironman, plan-only** (production writer still disabled). The live index still carries **zero** `live_state` and zero non-empty `linked_*` fields)
```

---

## Edit 9 — Changelog: record the sidecar attribution and the corrected counts

**old_string:**
```
| 2026-12-15 | kanban `t_155197d1` | **Phase 2 post-index enrichment trigger implemented (code only — NOT deployed).** New `cortex/post_index.py` (injectable completion-signal / marker / swarm / kanban / git / index-scoped-Meili providers, six gating checks, per-run idempotency ledger) and `post_index.py` (CLI: exit 0 enriched, 2 gate skip, 1 linker failed, 3 unconfigured). 35 new automated tests (54 total green). No live Swarm, Meilisearch, or kanban state mutated. Runtime provisioning (approved observer, swarm snapshot path, index-scoped Meili key) is **TBD — Ultron** |
```

**new_string:**
```
| 2026-12-15 | kanban `t_155197d1` | **Phase 2 post-index enrichment trigger implemented (code only — NOT deployed).** New `cortex/post_index.py` (injectable completion-signal / marker / marker-attribution / swarm / kanban / git / index-scoped-Meili providers, six gating checks, per-run idempotency ledger) and `post_index.py` (CLI: exit 0 enriched, 2 gate skip, 1 linker failed, 3 unconfigured). The marker must be attributed by an observer-written per-task sidecar, not by a timestamp window. 42 new automated tests (61 total green). No live Swarm, Meilisearch, or kanban state mutated. Runtime provisioning (constrained observer, swarm snapshot path, index-scoped Meili key) is **provisioned on ironman, plan-only** |
```

---

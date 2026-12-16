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

**Reconciliation (2026-12-16; kanban `t_8c793d53`, doc `t_72f2d20c`).** This
payload was written on 2026-12-15 and its `new_string` blocks were revised
then, but later cards (`t_4a8e1403`, `t_cb7d3b6f`, `t_72f2d20c`) revised the
same page regions afterwards, so several blocks no longer matched the live
page while their `old_string` blocks still did — a mechanical re-apply would
have landed on them and duplicated or regressed the page. The stale
`new_string` blocks below have been **regenerated against the live page**;
the `old_string` blocks are unchanged, because they are the historical
"before" and are the record of what was replaced.

| Edit | Was | Now |
|---|---|---|
| 1 | Overview — Phase 2 section as written 2026-12-15 | Regenerated: the section now carries the 2026-12-16 observer run-state note and the 514-document index |
| 2 | Architecture — the post-index diagram as written 2026-12-15 | Regenerated: the diagram now carries the `persisted run state` branch |
| 3 | Operation — the runner subsection as written 2026-12-15 | Regenerated: the whole `## Operation` section as it stands, now including the observer run-state subsection and the persisted-run-state recovery step |
| 4 | Configuration — the runner's environment table | Regenerated: adds the observer environment table (`AQUA_CORTEX_RUN_STATE_DIR`, `AQUA_CORTEX_ATTRIBUTION_DIR`) |
| 5 | Troubleshooting — Issue 5 | Regenerated: adds Issue 7 (the observer refusing to write a signal) |
| 6 | Dependencies — the Phase 2 enrichment inputs | Regenerated: the observer and run-state-directory rows and the 33/33 plan-only timer row |
| 7 | See Also — the follow-up card link | Regenerated: the current See Also list, including the `t_4a8e1403`, `t_6510962c`, `t_8c793d53` and `t_72f2d20c` links |
| 8, 9 | Already matched the live page | Unchanged |

**Every `new_string` block below is now present in the live page**, so
`wiki_payload_parse.py --apply` refuses this payload outright. It is a
record of what was changed, not a script to re-run.

**Parse this file with the shipped helper — do not regex it.** The
`new_string` blocks contain nested code fences (a fenced `bash` block inside
a fenced block), so the naive non-greedy regex terminates at the first inner
fence and silently yields the WRONG `old_string` / `new_string` pair. Use
`wiki_payload_parse.py`, committed alongside this payload:

```
python3 wiki_payload_parse.py wiki-aqua_cortex-aqua_cortex.t_155197d1.patch.md --page /path/to/aqua_cortex_indexer.md
```

The command is deliberately on ONE line: a backslash continuation would be
read as a shell redirect. `--page` takes a **local file path** — fetch the
canonical page `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md`
with the Obsidian MCP `read_doc` tool (or the LXC 116 REST `GET`) and save it
locally first. Omitting `--page` just lists every edit's `old_string` /
`new_string` without checking them against a page.

The same helper is required for `wiki-aqua_cortex-aqua_cortex.patch.md` and
`wiki-aqua_cortex-aqua_cortex.t_396ab456.patch.md`, which carry the same
nested-fence shape.

---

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
index.** The current 514-document index still carries **zero** `live_state`
properties and zero non-empty `linked_*` fields (verified 2026-12-16 against a
full 514-document read).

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

**What changed on 2026-12-16 (kanban `t_8c793d53`, doc `t_72f2d20c`).** The *trigger code* is still not in the deployed image and the production CLI writer is still disabled — that part of the sentence above is unchanged. What changed is the **observer**: it no longer holds a run only in memory, so a mid-run restart can no longer orphan a run and leave its terminal event unattributable. The mechanism is **deployed on ironman and proven by an A/B rig**; the plan harness now exercises PR #6's shipped per-task sidecar gate against PR #6 head `3a263cc` at **33/33 checks** with a negative control. **No live enrichment has happened and no production cycle is claimed** — the first live cycle is still pending the next natural fire. See Operation → Observer run state (persisted) and Troubleshooting → Issue 7.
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
  ├─ persisted run state<- observer writes $AQUA_CORTEX_RUN_STATE_DIR records on
  │                        task start and reloads them on restart (2026-12-16)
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

Any deploy or task update for an image under `registry.loc.wallacearizona.us/` must pass `--with-registry-auth` on the Docker CLI invocation (for example, `docker stack deploy --with-registry-auth ...` or `docker service update --with-registry-auth ...`). This is a CLI flag, **not** a Compose YAML key. The 2026-12-01 remediation applied `docker service update --detach --with-registry-auth` to all 25 services using private-registry images on Docker Engine 29.9.3. That resolves the agent credential handoff; it does **not** establish application health. The verified safe cold-pull test on `groot` began with the image absent; a one-off service constrained by `node.labels.hostname==groot` and created with the flag reached `Running`. Agent registry logs showed a `HEAD` 401 challenge followed by 200 for the same manifest, plus 200 manifest/blob requests. The temporary service and image were removed after the test.

On Engine 29.9.3, `docker service update --with-registry-auth` works and persists. The Docker API does not expose credential read-back through `ContainerSpec.PullOptions` / `RegistryAuth`; a blank or absent value from service inspection is not proof that auth is missing. Do not copy a password or auth blob into notes, comments, or shell history. See [[Homelab/40-Operations/runbooks/Registry_Swarm_Agent_Cold_Pull_Auth_Fault|Swarm Agent Cold-Pull Auth Fault]].


### Daily run profile (operational baseline; rechecked 2026-12-16)

| Property | Value |
|----------|-------|
| **Schedule** | `@daily` — fires at **midnight America/Phoenix = 07:00 UTC**, set by the `docker-tools_cronjob` daemon container's `TZ` env (NOT by a per-service label; see Configuration → Swarm-cronjob schedule) |
| **Run duration** | **~63 minutes** on the PR #7 build (2026-12-16 controlled fire, 23:27:23Z → 00:30:25Z, 514 chunks at `embed_batch_size=1`); ~30 minutes on the pre-PR #7 build (1604 s and 1871 s observed on consecutive 275-chunk runs) |
| **Chunks per run** | **514** from the 17 configured Markdown files (`Homelab/30-AquaButler`) — was 377 before PR #7; the conservative estimator makes more, smaller chunks, and since PR #7 none is refused |
| **Success marker** | `/var/lib/aqua_cortex/success_<YYYY-MM-DD>` — written on ironman, where the bind mount lives |
| **Embedding endpoint** | `https://embed.loc.wallacearizona.us/v1/embeddings` — **1536-dim** (repointed 2026-12-15, kanban `t_aa2a0184`; was `llama.loc` @ 3584-dim) |
| **Write target** | `POST https://meili.loc.wallacearizona.us/indexes/aqua_cortex/documents` → `202 Accepted` |
| **Health** | `curl -s https://meili.loc.wallacearizona.us/health` → `{"status":"available"}` |
| **Skip-running** | `swarm.cronjob.skip-running=false` — a run still in flight is **not** skipped |

**What a healthy run looks like** (from the 2026-11-10 container log on ironman):

```
INFO  aqua_cortex generated 275 chunks across 15 files
INFO  httpx HTTP Request: POST https://meili.loc.wallacearizona.us/indexes/aqua_cortex/documents "HTTP/1.1 202 Accepted"
INFO  aqua_cortex.meili meili: upserted batch 1 (275 documents, 275/275 total)
INFO  aqua_cortex upserted 275 documents to aqua_cortex in 1871.1s
INFO  httpx HTTP Request: GET https://meili.loc.wallacearizona.us/indexes/aqua_cortex/stats "HTTP/1.1 200 OK"
INFO  aqua_cortex index now reports 3400 documents
INFO  aqua_cortex wrote success marker to /var/lib/aqua_cortex/success_2026-11-10
```

**The same run on the PR #7 build (2026-12-16 controlled fire).** The start of
the run, as reported by the deploy card `t_4a8e1403` — the container log is no
longer retrievable (the container is gone and `docker service logs` returns
empty), but the two Meilisearch tasks it produced are independently re-verifiable:

```
23:27:23 INFO  aqua_cortex 0.1.0 starting
23:27:23 INFO  application=pool vault_roots=1
23:27:23 INFO    - /vault/Homelab/30-AquaButler
23:27:23 INFO  found 17 markdown files
23:27:23 INFO  GET  https://meili.loc.wallacearizona.us/health            "HTTP/1.1 200 OK"
23:27:23 INFO  POST https://meili.loc.wallacearizona.us/indexes            "HTTP/1.1 202 Accepted"
23:27:23 INFO  PATCH .../indexes/aqua_cortex/settings                     "HTTP/1.1 202 Accepted"
23:27:23+ INFO  POST https://embed.loc.wallacearizona.us/tokenize           "HTTP/1.1 200 OK"   (× many)
...
00:30:25 INFO  aqua_cortex generated 514 chunks across 17 files
00:30:25 INFO  aqua_cortex upserted 514 documents to aqua_cortex
```

The `/tokenize` calls are the second budget layer from PR #7, running in
production. Meilisearch task **1077** (`settingsUpdate`) was enqueued at
`23:27:23.502Z` and task **1078** (`documentAdditionOrUpdate`) at
`00:30:25.576Z`, which brackets the run independently of the log.

**Confirm the marker landed** (on ironman — the bind mount is node-local):

```bash
ssh ironman
ls -la /var/lib/aqua_cortex/success_*        # one per successful day
cat /var/lib/aqua_cortex/success_$(date -u +%F)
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

**The marker is named by UTC date, so a later run on the same day overwrites
it.** The on-disk `success_2026-12-15` therefore describes only the **last**
run of that UTC day. It read `indexed_at=2026-12-15T17:46:43+00:00` after the
first run and `indexed_at=2026-12-15T18:51:58+00:00` after the second — same
file, same date, overwritten in place. Never quote a date-named marker as
evidence about a specific earlier run; quote the Meilisearch task history
instead.

A **gap** in the marker series is the cheapest signal that a run failed. The 2026-11-10 series was continuous for the preceding week (`success_2026-11-05` … `success_2026-11-10`), confirming the exit-3 event was an isolated OOM episode rather than a standing failure.

> **A failed run does NOT write a marker** — so "no marker for today" is ambiguous between "still running", "exit 2", "exit 3", and "crashed". A marker from earlier the same day does **not** prove a later pass succeeded. To verify a specific one-shot, require both a **fresh marker written after that task started** and that task's **exit status 0**; use the exit-code map below to disambiguate.

### Start / Stop / Restart

### Home Swarm (LIVE)

```bash
# ── SANCTIONED DEPLOY PATH ───────────────────────────────────────────────
# On the Home Swarm MANAGER (wolverine), as `ultron`, NEVER under sudo.
# `sudo` resets $HOME to /root, so `sudo docker stack deploy` and
# `docker stack deploy` can use DIFFERENT registry credentials — and
# ultron's credential for registry.loc.wallacearizona.us lives in
# ~/.docker/config.json.
#
# A BARE `docker stack deploy` IS FORBIDDEN here. The image is digest-pinned
# (…@sha256:cd2746d9…) and the Swarm agent's registry credential is carried
# by the deploy invocation ALONE (--with-registry-auth), which has NO
# compose-file equivalent. deploy-stack.sh supplies the flag and fails closed
# if the deployer holds no credential for the internal registry.

git clone https://github.com/ultron-aquabutler/aqua_cortex.git
cd aqua_cortex
git checkout feature/embed-loc-1536
bash deploy/deploy-stack.sh \
  --compose deploy/docker-stack.yml \
  --stack aqua_cortex \
  --detach

# Verify the live spec matches the compose source (guards against
# compose/live drift — see Troubleshooting #1b):
docker service inspect aqua_cortex_aqua_cortex_indexer \
  --format '{{range .Spec.TaskTemplate.ContainerSpec.Env}}{{println .}}{{end}}' \
  | grep AQUA_CORTEX_VAULT_PATHS
# Expected: AQUA_CORTEX_VAULT_PATHS=/vault/Homelab/30-AquaButler

# ── MANUAL FIRE (the cron daemon does this daily at 07:00 UTC) ───────────
# Steady state is 0 replicas. Scale up to 1, let the one-shot task exit,
# then scale back down to 0.
docker service scale aqua_cortex_aqua_cortex_indexer=1
#   ... wait for the task to exit ...
docker service scale aqua_cortex_aqua_cortex_indexer=0

# Verify the run:
docker service logs --tail 40 aqua_cortex_aqua_cortex_indexer
ssh ultron@ironman.loc.wallacearizona.us \
  'cat /var/lib/aqua_cortex/success_$(date -u +%F)'
```

### Aqua Swarm (deployed, inert)

```bash
# The same sanctioned wrapper, via the Aqua Swarm docker context.
# A bare `docker stack deploy` is still forbidden — the registry credential
# for the Swarm agent is carried by the invocation alone.
cd /home/serveradmin/aqua_cortex
bash deploy/deploy-stack.sh \
  --compose deploy/docker-stack.yml \
  --stack aqua_cortex \
  --context aqua-swarm \
  --detach

# Verify:
docker --context aqua-swarm service ls | grep aqua_cortex
```
```

---

## Edit 4 — Configuration: the runner's environment

**old_string:**
```
**Placement constraints**:
```

**new_string:**
```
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

### Observer environment (ironman)

| Variable | Value | Source |
|---|---|---|
| `AQUA_CORTEX_SIGNAL_FILE` | `/var/lib/aqua_cortex/signal/completion_signal.json` | Written by the observer; `0700 ultron:ultron` so the indexer cannot forge it |
| `AQUA_CORTEX_ATTRIBUTION_DIR` | `/var/lib/aqua_cortex/attribution` | Per-task sidecars `<task_id>.json`; `0750 ultron:ultron` |
| `AQUA_CORTEX_RUN_STATE_DIR` | `/var/lib/aqua_cortex/state/runs` | **Persisted in-flight run records** (deployed 2026-12-16); `0750 ultron:ultron`. The observer writes a record on the task's `start` event, deletes it after the terminal event, reloads and prunes it on process start |
| `AQUA_CORTEX_RUN_STATE_MAX_AGE_HOURS` | `24` (default) | Records older than this are pruned on load — their terminal event has long since passed |

The observer holds **no Docker credential**. It reads only the filtered private UNIX-socket event stream from `aqua-cortex-docker-proxy.service`, which forwards only the one service it is watching.

### Post-index enrichment trigger policy (`cortex/post_index.py`)

| Knob | Default | Meaning |
|------|---------|---------|
| `max_signal_age` | 12 h | A completion signal older than this is refused — the indexer runs daily, so an older signal describes an index we would be enriching against stale |
| `max_marker_age` | 12 h | A marker older than this is refused as stale; exact attribution still requires its timestamp to fall inside the signal's task window |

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

**Symptom:** the index holds the expected number of documents, but the marker
for that date reads a lower `index_count` than the live count — e.g.
`docs=514` with `index_count=374` on `success_2026-12-16`.

**Cause — a read-before-commit race in the application, not a failed run.**
`index_obsidian.py` does `meili.upsert_documents(docs)` → `final_count =
meili.count()` → writes the marker. Meilisearch ingests **asynchronously**: the
`202 Accepted` only *queues* the task, so `count()` immediately afterwards
still returns the pre-upsert total. On 2026-12-16 the marker was written at
`00:30:25Z` with `index_count=374`; Meilisearch task **1078** committed the 514
documents at `00:30:28.411Z`, three seconds later.

**What to do — confirm the outcome from Meilisearch, not from `index_count`:**

```bash
# the index is the ground truth
curl -s -H "Authorization: Bearer $MEILI_KEY" \
  https://meili.loc.wallacearizona.us/indexes/aqua_cortex/stats
# and the task that committed the upsert
curl -s -H "Authorization: Bearer $MEILI_KEY" \
  "https://meili.loc.wallacearizona.us/tasks?indexUids=aqua_cortex&limit=5"
```

A task with `status: "succeeded"` and `indexedDocuments` equal to the live
count is the completion evidence.

**The 2026-12-16 marker was reconciled by hand.** Ultron corrected only the
`index_count` field from `374` to `514` after verifying the succeeded task and
the final stats, preserving the file's owner, group and mode (`0644`,
`serveradmin:systemd-journal`). The marker's other fields are exactly as the
application wrote them. **Do not read that file as evidence that the
application counts correctly.**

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

**Related trap — the date-named marker is overwritten in place.** The marker
file is named for the **UTC date**, so a second run on the same day replaces
the first run's marker. The on-disk `success_2026-12-15` therefore describes
only the **last** run of that day (it read `indexed_at=17:46:43Z` after the
first run, `18:51:58Z` after the second). Quote the Meilisearch task history
when you need to reason about a specific run.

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
| Constrained observer + filtered Docker-event proxy | Host processes | ironman; signal `/var/lib/aqua_cortex/signal/completion_signal.json`; per-task sidecars `/var/lib/aqua_cortex/attribution/<task_id>.json`; persisted run records `/var/lib/aqua_cortex/state/runs/<task_id>.json` | Captures one service task's start/terminal state and exit code; the runner verifies sidecar task identity and exact marker path/time. **Run state is persisted to disk since 2026-12-16**, so a mid-run restart no longer orphans a run. No Docker socket in the runner | provisioned; **A/B rig + sandbox write probe passed**; no production indexer fire used for acceptance |
| Observer run-state directory | Directory | `/var/lib/aqua_cortex/state/runs` on ironman, `0750 ultron:ultron` | Persisted in-flight run records — written on the task's `start` event, deleted after the terminal event, reloaded and pruned (max age 24 h) on process start | provisioned; write permitted inside `ReadWritePaths`, denied outside it |
| Marker directory | Bind-mounted filesystem | `/var/lib/aqua_cortex` on ironman | Indexer success markers; node-local with sticky-bit permissions preserving indexer write access | provisioned; marker forge controls and real-image write probe passed |
| Aqua-swarm service snapshot | JSON file | `/var/lib/aqua_cortex/inputs/swarm_state.json` | `live_state` + `linked_services` source. Read-only snapshot | provisioned |
| Kanban DB snapshot | SQLite file | `/var/lib/aqua_cortex/inputs/kanban.db` | `linked_cards` source. Read-only copy of canonical `aquabutler`; mixed-unit timestamps normalized in the copy, not the live DB | provisioned; 83 recent cards load |
| `AquaButler-Server` checkout | git repo | `/var/lib/aqua_cortex/repo/AquaButler-Server` | `linked_commits` source. Read-only | provisioned |
| Index-scoped Meilisearch key | API key file | `/var/lib/aqua_cortex/keys/linker_key` | Write access limited to the `aqua_cortex` index; separate from the indexer's master key | provisioned; scope probe passed (target 200, links/keys/indexes 403) |
| Idempotency state | Directory | `/var/lib/aqua_cortex/state` | Per-run completion ledger, on marker storage | provisioned |
| Plan-only runner timer | systemd timer/service | ironman, every 15 minutes | Exercises the real providers with a recording writer against **PR #6 head `3a263cc`** (`/home/ultron/aqua-cortex-pr6-3a263cc`, read-only); every trigger is built over a real `FileMarkerAttributionProvider` on `$AQUA_CORTEX_ATTRIBUTION_DIR`, so the shipped per-task sidecar gate is exercised — never enables the production CLI writer | active; **33/33 checks passed** (was 25/25 on the superseded `ba0621c` tree) including a **negative control** that refuses with `marker_not_attributable` when the provider is removed; index remained **514** docs before and after (the hypothetical plan covered 490 documents) |
| `links` index | Meilisearch index | `meili.loc.wallacearizona.us` | A **separate** system — the enrichment must never touch it | untouched by design |
| ChromaDB collection `17a20333-…` | ChromaDB | `chromadb.loc.wallacearizona.us` | A **separate** 1536-dim system — the enrichment must never point at it | untouched by design |

**Production status (2026-12-16):** PR #6 is still open and the production CLI writer is still disabled — **plan-only is honoured, so no production *enrichment* fire has been triggered**. (The indexer itself did run: the 2026-12-16 *controlled* fire wrote the 514-document index — see Verification Record. It is the natural fire that has not yet happened.) What *has* 
changed is the observer: its run state is now **persisted to disk**, proven by an A/B rig in which the OLD in-memory build refused to write a signal after a mid-run restart while the NEW persisted build wrote both signal and sidecar, and by a sandbox write probe under the observer's own systemd hardening. The plan harness now runs against PR #6 head `3a263cc` and exercises the shipped per-task sidecar gate at **33/33 checks** with a negative control; the index remains untouched (**514 → 514**). **The first live cycle is still pending** the next natural fire at **07:00 UTC** — the signal and attribution directories are still empty. Do not equate the plan-only harness or successful embedding logs with live enrichment.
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
- Kanban card `t_4a8e1403` (board:aquabutler) — *aqua_cortex: rebuild + redeploy the indexer with the real-token budget fix (PR #7) and prove the 514-doc reindex* — the deploy and controlled fire that produced the 514-document index
- Kanban card `t_6510962c` (board:aquabutler) — *wait for Meili upsert task before writing count marker* — the code follow-up for the marker `index_count` race (Troubleshooting → Issue 6)
- Kanban card `t_8c793d53` (board:aquabutler) — *aqua_cortex: close the observer-restart and harness-gate gaps* — persisted the observer's run state to disk, re-pointed the plan harness at PR #6 head `3a263cc` with a real `FileMarkerAttributionProvider`, and proved both with an A/B rig and a sandbox write probe
- Kanban card `t_72f2d20c` (board:aquabutler) — *doc the observer's persisted run-state and the PR #6 sidecar gate* — this documentation update (provisioning contract on ironman + this page)
- Kanban card `t_0f922865` (board:aquabutler) — *confirm the NATURAL daily fire at 2026-12-16 07:00 UTC* — the scheduled observer for the first natural fire on the rebuilt image
- Kanban card `t_aa051eae` (board:aquabutler) — the code side of PR #7 (real-token chunk budget + fatal refusal handling)
- Kanban card `t_155197d1` (board:aquabutler) — *aqua_cortex: restore Phase 2 live-state enrichment after successful indexing* — implemented the gated post-index trigger/runner; **code only, not deployed**. Its runtime provisioning (constrained observer, snapshot paths, index-scoped Meili key) is **provisioned on ironman, plan-only** — the production CLI writer is still disabled
- [[Homelab/20-Infrastructure/Docker_Swarm/Docker-Tools/Meilisearch|Meilisearch — Full-Text & Vector Search Engine]] — **the write target of this indexer**; carries the 4 GiB memory limit and the OOM crash-loop that caused the 2026-11-10 exit-3 event
- [[Homelab/10-Services/AquaButler/Aqua_Swarm/Aqua_Swarm]] — the Aqua Docker Swarm cluster
- [[Homelab/20-Infrastructure/Docker-Secrets]] — cross-cluster Docker secret replication procedure
- [[Homelab/10-Services/AquaButler/Mosquitto/Mosquitto]] — Aqua MQTT (sibling service)
- [[Homelab/40-Operations/runbooks/Docker_Daemon_Restart_Task_Orphaning|Docker Daemon Restart — Swarm Task Orphaning]] — the fleet-wide "No such container" failure mode that stranded this service's sibling (`dockmgr_arcane`) on 2026-11-09
- [[Homelab/20-Infrastructure/Bind-Source-Pattern|Bind-Source Pattern]] — why the vault bind is the per-node `/mnt/nfs-appdata-ironman/` path and must not be "fixed" to the shared tree
- [[Homelab/20-Infrastructure/Proxmox/ironman|ironman — Docker Swarm Worker Node]] — the node this indexer is pinned to
- Compose file (Home, LIVE): `~/aqua_cortex/deploy/docker-stack.yml`
- Compose file (Aqua, inert): `AquaButler-Server/aqua_cortex/deploy/docker-stack.yml`
- Diff vs home-side: `/home/serveradmin/.hermes/profiles/ultron/cache/scratch/aqua-stack-author/docker-stack.diff`
- Parent deployment card: kanban [t_e89c0e1f](board:homelab:e89c0e1f) — vault-path decision + Aqua deploy (BLOCKING on the Aqua NFS path)
- Home Swarm vault-path fix card: kanban [t_8f5fab6b](board:homelab:t_8f5fab6b) — option (b) applied, compose+wiki reconciled
- **Meilisearch OOM / exit-3 diagnosis card:** kanban [t_be57f1bf](board:homelab:t_be57f1bf) — root cause + fix (1 GiB → 4 GiB); wiki card kanban [t_84af873d](board:homelab:t_84af873d)
- Vault reorg context: Obsidian vault reorganised ~2026-10-23; `Homelab/30-AquaButler` is the canonical AquaButler area
- Archive of the pre-reorg page: `90-Archive/AquaButler/Services/aqua_cortex_indexer.md`
- Compose placement fix card: kanban [t_79307176](board:homelab:79307176) — **FIXED**: placement block removed from indexer
- Compose placement root-cause card: kanban [t_0c96f1c8](board:homelab:0c96f1c8) — AND-clause root cause analysis
- Aqua monitoring pipeline card: kanban [t_29496479](board:homelab:29496479)
- Secret replication card: kanban [t_53c00b4d](board:homelab:53c00b4d) — `meili_master_key` replicated home → Aqua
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

# aqua_cortex

AquaButler operational awareness layer. Reads the Obsidian vault (and,
eventually, live state + kanban), chunks it, embeds it via the home-swarm
llama.cpp server, and indexes it into the existing Meilisearch instance.

Phase 1 (this repo) ships the Obsidian indexer MVP. Phase 2 adds live-state
linking (services → kanban cards → git commits). Phase 3 adds a Grafana panel
and a CLI.

## Architecture

```
┌──────────────────────────────┐
│ Obsidian vault (NFS share)   │
│ /mnt/nfs-appdata-<node>/…    │
└──────────────┬───────────────┘
               │ read-only bind mount
               ▼
┌──────────────────────────────────────────────┐
│ aqua_cortex_indexer  (Swarm service / cron)   │
│  index_obsidian.py                           │
│   ├─ cortex.chunker    (heading-aware, 350t) │
│   ├─ cortex.embedder   (httpx → llama.cpp)   │
│   ├─ cortex.wiki_links (parse [[refs]])      │
│   └─ cortex.meili      (upsert documents)    │
└──────────────┬───────────────────────────────┘
               │ Bearer (Docker secret)
               ▼
┌──────────────────────────────────────────────┐
│ Meilisearch (docker-tools stack)             │
│ index "aqua_cortex"  +  1536-dim embedder    │
└──────────────┬───────────────────────────────┘
               │ GET /documents (paginated)
               ▼
┌──────────────────────────────────────────────┐
│ link_live_state.py  (Phase 2)                │
│   ├─ cortex.swarm_state  (docker context     │
│   │   "aqua-swarm" service ls + service ps)  │
│   ├─ cortex.kanban_state (sqlite3 title +    │
│   │   t_<hex> index, last 30 days)           │
│   └─ cortex.git_state    (git log -since     │
│       30d, SHA + token index)                │
└──────────────────────────────────────────────┘
```

- **Where it runs:** HOME swarm only. The cortex never deploys to Aqua —
  Aqua is app-layer. (See `AquaButler-Server/AGENTS.md`.)
- **What it talks to:** the existing `docker-tools_meilisearch` service
  (already 4GB after the Phase-1 OOM bump), the existing
  `llamacpp_llama-server` (Qwen2.5-1.5B-Instruct-Q4_K_M), the local
  kanban SQLite (`~/.hermes/kanban/boards/<board>/kanban.db`), the
  AquaButler-Server git repo at `~/AquaButler-Server`, and the aqua-swarm
  Docker context. No new deploys.
- **Credentials:** the existing `meili_master_key` Docker secret is the only
  auth. Read at `/run/secrets/meili_master_key`. No new credentials.
- **Schedule:** `swarm.cronjob.schedule=@daily` — the cluster-wide
  `docker-tools_cronjob` daemon runs the indexer once a day at **midnight
  America/Phoenix (07:00 UTC)**; the linker runs immediately after in the
  same task slot. (`deploy/cron-aqua_cortex.yml` is the standalone escape
  hatch and is NOT deployed — see the deploy section for the IPAM collision.)

## Phase 2 — Live-state linker

After `index_obsidian.py` has populated the `aqua_cortex` index, run:

```bash
python3 link_live_state.py
```

The linker reads every chunk back out of Meilisearch via the
`/indexes/aqua_cortex/documents` endpoint (NOT `/search` — the latter is
capped at Meili's `pagination.maxTotalHits=1000` default, and our corpus
is already past that), joins each one with three live-state sources, and
ships partial updates back via `POST /indexes/aqua_cortex/documents?merge=true`.

### Linked fields written to every chunk

- `linked_services: string[]` — every aqua-swarm service whose name OR
  stack prefix appears as a substring in the chunk text or `doc_path`.
  e.g. a chunk that mentions `mosquitto_broker-aqua1` AND talks about the
  `supabase` stack will carry `["mosquitto_broker-aqua1", "supabase_*"]`.
- `linked_cards: string[]` — kanban cards in the last 30 days whose title
  shares ≥ 2 tokens with the chunk text, OR whose `t_<hex>` id is
  explicitly mentioned in the chunk. Pulled from
  `~/.hermes/kanban/boards/<board>/kanban.db`.
- `linked_commits: string[]` — AquaButler-Server commits in the last 30
  days whose message shares tokens with the chunk text, OR whose 7-char
  SHA is mentioned in the chunk. Pulled via `git log --since='30 days ago'`.
- `live_state: {service, swarm_state, stack, node, checked_at} | null` —
  the single most-specific running service from `linked_services`. Used
  for the Grafana / CLI "what's deployed right now?" view in Phase 3.

### Env overrides (linker-specific)

```bash
AQUA_CORTEX_BOARD=aquabutler             # kanban board slug
AQUA_CORTEX_REPO=~/AquaButler-Server     # git repo path
AQUA_CORTEX_SWARM=aqua-swarm             # docker context name
AQUA_CORTEX_SWARM_FILE=/path/to.json    # skip docker, load fixture
AQUA_CORTEX_KANBAN_DB=/path/to/kanban.db # override kanban DB path
```

### Acceptance (verified 2026-08-26)

Running `python3 link_live_state.py` against the live home-swarm Meili
instance (2040 docs) reports `link_pct: 79.7%` (≥ 50% threshold). The
acceptance query
`POST /indexes/aqua_cortex/search {"q":"supabase_storage","limit":3}`
returns documents where `live_state.swarm_state="1/1"` (matching
`docker --context aqua-swarm service ls`) AND `linked_cards` carries a
non-empty list of `t_<hex>` references.

## Adding a new application

Adding an application is a one-file change. The indexer treats `application`
as a pure string tag, never as a code path:

1. Copy `aqua_cortex.toml` to a new file (e.g. `aqua_cortex.greenhouse.toml`).
2. Edit:
   ```toml
   application = "greenhouse"            # <-- only this needs to differ
   vault_paths = [
     "/mnt/shared-appdata/obsidian/Obsidian Vault/Homelab/Greenhouse",
   ]
   ```
3. Run `python3 index_obsidian.py --config aqua_cortex.greenhouse.toml`.

The same code paths and Meilisearch index are reused — `application` becomes
a filter on the search index. No Python edits, no compose edits.

## Phase 2 — Live-state linker

`link_live_state.py` reads the existing `aqua_cortex` index, joins every
chunk with live operational state, and writes the enriched document
back. Phase 2 adds four fields to every chunk:

| Field            | Type                | Source                                                       |
|------------------|---------------------|--------------------------------------------------------------|
| `linked_services`| `string[]`          | longest match of swarm service name in chunk text / doc_path |
| `linked_cards`   | `string[]`          | `t_<hex>` regex + title-fragment similarity (>=2 tokens)     |
| `linked_commits` | `string[]`          | explicit 7-char SHA mention + commit-subject similarity      |
| `live_state`     | `object \| null`    | aqua-swarm `service ls` + `service ps` for the matched svc   |

Live-state sources:

- **aqua-swarm**: `docker --context aqua-swarm service ls` + `service ps`
  over SSH. Service stack = prefix before first `_`; node = first
  running task. Tolerates a failed `service ls` (returns empty index
  rather than crashing the linker).
- **Kanban DB**: `~/.hermes/kanban/boards/<board>/kanban.db` (default
  `aquabutler`). Cards touched in the last 30 days are indexed by
  title tokens (`[a-z0-9]{3,}`, deduped, >=2-of-tokens threshold).
  `t_<hex>` references are extracted verbatim from chunk text and
  must match an existing card id. Timestamps in the DB are stored in
  **mixed units** (the live board holds both UNIX seconds and UNIX
  milliseconds), so the reader normalises them to seconds before
  comparing or converting them.
- **AquaButler-Server git log**: `git -C ~/AquaButler-Server log
  --since='30 days ago' --pretty=format:'%H %s'`. SHA matching is
  anchored on the **known** short/full SHA — arbitrary hex tokens
  in prose won't spuriously link.

### Run it

```bash
# Local / dev
MEILI_KEY_FILE=/run/secrets/meili_master_key python3 link_live_state.py

# With explicit fixtures (skips docker / git / sqlite3)
AQUA_CORTEX_SWARM_FILE=/tmp/swarm.json \
AQUA_CORTEX_KANBAN_DB=/tmp/kanban.db \
AQUA_CORTEX_REPO=/tmp/repo \
python3 link_live_state.py
```

The linker is idempotent: chunks with no field changes are skipped on
subsequent runs. A Meilisearch update task is enqueued only when at
least one of `linked_services` / `linked_cards` / `linked_commits` /
`live_state` actually changed.

### How it avoids the v1.12 partial-update gotcha

Meilisearch v1.12 does NOT expose PATCH /documents or `merge=true` on
POST /documents (those shipped in v1.13). The linker therefore reads
back every chunk, builds the **full document** with the four
Phase-2 fields overwritten, and POSTs it. The dense embedding is
preserved server-side because `_vectors` is stripped from the body
and the server treats the absent field as "don't touch".

### Acceptance (verified live 2026-08-26)

- `pytest tests/test_link_smoke.py tests/test_smoke_index.py` — both pass.
- `link_live_state.py` against the live `aqua_cortex` index (2040 docs)
  → **1785 chunks enriched (87.5%)**, far above the 50% threshold.
- `curl ... /indexes/aqua_cortex/search?q=supabase_storage` returns
  hits where `live_state.swarm_state == "1/1"` (matches the live
  `docker --context aqua-swarm service ls | grep supabase_storage`)
  AND `linked_cards` populated with `t_<hex>` ids.

## Phase 2 — Post-index enrichment trigger

`link_live_state.py` does the join. It does **not** decide *when* to run.
Running it against a half-written index produces garbage joins; running it
twice for one index run re-does the work for no benefit.

`post_index.py` (policy in `cortex/post_index.py`) makes that decision.
It is **code only — not deployed**; the deployed image's entrypoint is
still `index_obsidian.py`, and the linker is not shipped in it.

### The gates

Every one must pass before the linker runs. Each refusal is a distinct,
named outcome — the trigger never guesses:

| Gate | Refused outcome |
|------|-----------------|
| A completion signal exists | `no_completion_signal` |
| The signal reports success | `index_not_successful` |
| The signal is fresh (12 h) | `stale_completion_signal` |
| A success marker exists | `no_marker` |
| The marker is attributable to this run | `marker_not_attributable` |
| *(all passed)* | `enriched` / `already_enriched` |

The trigger then calls the linker **once** and records the result under a
per-run idempotency key (`sha256(task_id | started_at)`), so re-triggering
the same run is a no-op.

**Attribution.** The observer writes one sidecar at
`$AQUA_CORTEX_ATTRIBUTION_DIR/<task_id>.json`. The runner requires the
sidecar's task id, start/finish times, success and exit code to match the
completion signal; it also requires the sidecar's marker path and
`indexed_at` to match the current marker, with `indexed_at` inside that
exact task window. The sidecar's `new_during_run` flag is retained for audit,
but is not a gate because the indexer overwrites its date-named marker in
place. Missing, stale, mismatched, or out-of-window markers are refused.
Embedding HTTP 200 lines are **not** completion evidence — they prove
activity, not completion.

The marker's `docs=` count is deliberately **not** compared against the
live index count. `docs=` is what *that run* upserted; the index count is
its cumulative population (the index only ever grows, and chunk-id churn
leaves orphans behind). Those are different quantities — on the live
cluster a marker reads `docs=275 / index_count=3400` — so the comparison
would refuse every enrichment once the index accumulates, while proving
nothing about attribution.

**Failure kinds are distinct.** `index_not_successful` means the index run
failed. `linker_failed` means the index is fine and only the enrichment
failed — retry the enrichment alone, without re-running the indexer.

### Run it

```bash
python3 post_index.py
```

Exit codes: `0` enriched (or already enriched) · `2` gate skip (not an
error) · `1` linker failed · `3` the runner's inputs were missing or
unreadable (including a malformed config — the CLI always prints a JSON
result, so a configuration failure is machine-readable, not a traceback).

### Env overrides (trigger-specific)

| Variable | Purpose |
|----------|---------|
| `AQUA_CORTEX_SIGNAL_FILE` | Completion-signal JSON written by the approved constrained observer; requires `task_id`, `started_at`, `finished_at`, `success=true`, and `exit_code=0` for enrichment |
| `AQUA_CORTEX_MARKER_DIR` | Where the indexer's `success_*` markers live |
| `AQUA_CORTEX_ATTRIBUTION_DIR` | Observer sidecars named `<task_id>.json`, including the exact marker path/time and whether it appeared during that task; defaults to `<marker_dir>/attribution` |
| `AQUA_CORTEX_STATE_DIR` | Idempotency ledger directory |
| `AQUA_CORTEX_SWARM_FILE` | **Required** read-only aqua-swarm snapshot (JSON) |
| `AQUA_CORTEX_KANBAN_DB` | Read-only kanban SQLite snapshot (default board `aquabutler`) |
| `AQUA_CORTEX_REPO` | Read-only git checkout |
| `AQUA_CORTEX_LINKER_KEY_FILE` | **Required, no fallback** — index-scoped Meilisearch write key. The runner refuses to run without it rather than widening to the indexer's master key |

### Least privilege

The runner holds **no Docker socket**, no broad Swarm-manager credential,
and no raw-socket path. It reads a Swarm **snapshot file**, a kanban
**SQLite snapshot**, a git checkout, and an **index-scoped** Meilisearch
key, and it loads them **lazily** — a gate skip touches none of them. It
upserts partial documents only; it never deletes or recreates the index,
and it never touches the separate `links` index or the ChromaDB
collection.

The runtime provisioning (the approved observer, the snapshot paths, the
index-scoped key) is an infrastructure task owned by Ultron. It is
referenced from the wiki page and is deliberately **not** something this
code widens privilege to obtain.

## Embedding model — honest note

The home-swarm llama.cpp server runs
`Qwen2.5-1.5B-Instruct-Q4_K_M.gguf` with `APP_EMBEDDING=true`. It returns
**1536-dim embeddings** (verified 2026-08-26 — the card's initial 896-dim
assumption was wrong; the actual model produces a 1536-dim vector).

Tradeoffs vs a purpose-built embedding model (e.g. `nomic-embed-text-v1.5`,
`bge-large-en-v1.5`):

| Aspect             | Qwen2.5-1.5B (current)         | nomic-embed-text / bge-large       |
|--------------------|--------------------------------|------------------------------------|
| Quality on prose   | Decent for short queries, but  | Strong — trained for retrieval     |
|                    | Qwen is a chat model, not      | specifically.                      |
|                    | trained for retrieval.         |                                    |
| Dimension          | 1536 (larger index footprint)  | 768                                |
| Latency on CPU     | Acceptable for cron jobs       | Lower; smaller model.              |
| Already deployed   | Yes                            | No — would need a new model pull,  |
|                    |                                | an image rebuild, and an embedder  |
|                    |                                | swap in `aqua_cortex.toml`.        |

**Recommended path:** Phase 1 ships with Qwen2.5-1.5B to keep this phase
zero-touch on infra. If Phase-2 evaluation shows weak top-K relevance for
the operational queries we actually care about (e.g. "where is the supabase
kong JWT verified?"), plan a Phase-2.5 swap to `nomic-embed-text-v1.5`. The
embedder is config-only — change `llama_model` and `embed_dim` in
`aqua_cortex.toml`, re-run, and re-index. The Meilisearch embedder config
will re-shape on the next `ensure_index()` call.

## Deployment

### Quick start (local)

```bash
pip install httpx
python3 index_obsidian.py --config aqua_cortex.toml
```

The indexer reads the master key from `MEILI_KEY_FILE` (default
`/run/secrets/meili_master_key`) or, failing that, from
`AQUA_CORTEX_MEILI_KEY`. For local dev, point it at a key file:

```bash
echo "$MEILI_KEY" > /tmp/meili.key
MEILI_KEY_FILE=/tmp/meili.key python3 index_obsidian.py
```

### Swarm (home)

```bash
docker build -t registry.loc.wallacearizona.us/aqua_cortex_indexer:latest .
docker push registry.loc.wallacearizona.us/aqua_cortex_indexer:latest

./deploy/deploy-stack.sh \
  --compose deploy/docker-stack.yml \
  --stack aqua_cortex \
  --context home-swarm-manager \
  --detach
```

> **Use `deploy/deploy-stack.sh`, not a bare `docker stack deploy`.**
> The indexer image is pinned by digest in `deploy/docker-stack.yml`, so the
> Swarm agent must pull it. The agent's registry credential comes only from
> the deploy invocation — `--with-registry-auth` has no compose-file
> equivalent and defaults to FALSE — so a bare `docker stack deploy`
> re-creates the service with no agent credential and every task that needs
> the blob pulls anonymously and gets HTTP 401. The script passes the flag,
> refuses to deploy if you disable it, and refuses to deploy if the
> deploying user holds no credential for the registry.
>
> Run it as the user whose `~/.docker/config.json` holds the registry
> credential (on the manager that is `ultron`) — never under `sudo`, which
> resets `HOME` to `/root`.

The indexer service is declared in `deploy/docker-stack.yml` with
`replicas: 0` and the `swarm.cronjob.*` schedule labels attached to the
service. The cluster-wide `docker-tools_cronjob` daemon (crazymax/swarm-cronjob
in the `docker-tools` stack, running on ironman) discovers those labels and
scales the service 0 -> 1 at the scheduled time, then back to 0 when the
task exits.

`deploy/cron-aqua_cortex.yml` exists as documentation + escape hatch — it
declares the same scheduler container as a standalone service, but deploying
it creates an IPAM collision with the existing `docker-tools_cronjob`
daemon (verified live 2026-08-26: `invalid pool request: Pool overlaps with
other one on this address space`). The intended production path is to
**not** deploy that file; rely on `docker-tools_cronjob`.

**Schedule:** `swarm.cronjob.schedule=@daily` + `swarm.cronjob.tz=America/Phoenix`.

The `docker-tools_cronjob` daemon (crazymax/swarm-cronjob v1.16.1) recognises
**exactly seven** `swarm.cronjob.*` labels: `enable`, `schedule`,
`skip-running`, `replicas`, `registry-auth`, `query-registry` and `scaledown`.
Its label parser is a `switch` with **no default case**, so any other label is
**silently ignored**. Verified two ways: the running daemon's own binary
contains no `schedule-timezone` or `.tz` label string, and upstream
`internal/app/app.go` has no such `case`.

So **both** `swarm.cronjob.schedule-timezone=UTC` (the old value) and
`swarm.cronjob.tz=America/Phoenix` are inert decoration. The fire time is
decided by the **daemon container's** timezone: the daemon calls
`cron.New(cron.WithParser(...))` with no `cron.WithLocation(...)`, so
robfig/cron falls back to `time.Local` — which inside the daemon container is
`TZ=America/Phoenix`. Measured live: the daemon's `date` prints
`10:29:35-0700 MST` while UTC is `17:29:35Z`.

The actual fire is therefore **midnight America/Phoenix (UTC-7) = 07:00 UTC**
on the schedule date — which is exactly what `@daily` + the daemon's TZ env
produces. Measured independently: every historical success marker on ironman is
stamped 00:0x -0700 (e.g. `success_2026-12-06` at 00:05 -0700,
`indexed_at=2026-12-06T07:05:06+00:00`).

The `swarm.cronjob.tz` label is kept for parity with the two proven siblings on
this cluster (`docker-tools_cleanup`, `docker-tools_shepherd` — whose own `tz`
labels are equally inert) and for forward-compatibility if a future daemon
release adds it. **It does not affect the fire time today.** If you need a
strict 03:00 UTC trigger, change the daemon's `TZ` env in the docker-tools
stack, or override the schedule in `deploy/docker-stack.yml` to an explicit
cron expression in the daemon's local zone (e.g. `0 0 20 * * *` = 20:00 MST
= 03:00 UTC).

**Verified live 2026-12-15** — the daemon states the fire time it computed,
which is the authoritative answer to "when will this actually run":

```
INF Add cronjob with schedule @daily service=aqua_cortex_aqua_cortex_indexer
DBG Cronjob scheduled next_run=2026-12-16T07:00:00Z schedule=@daily service=aqua_cortex_aqua_cortex_indexer
DBG 3 scheduled services found through labels
```

`next_run=2026-12-16T07:00:00Z` is 07:00 UTC = midnight America/Phoenix,
matching the daemon container's `TZ` and every historical success marker.

Both stacks mount the existing `meili_master_key` Docker secret at
`/run/secrets/meili_master_key` (the indexer reads it on startup) and
join the `traefik_proxy` overlay network. Meilisearch is on that same
overlay (DNS alias `docker-tools_meilisearch` works directly), while
llama.cpp lives on a separate `arr-servers` overlay — for that reason
the indexer is pointed at the Traefik-fronted public hostname
`https://llama.loc.wallacearizona.us` rather than the in-overlay VIP.

The vault is bind-mounted read-only at `/vault` from the homelab NFS
share (`/mnt/nfs-appdata-ironman/obsidian/Obsidian Vault` on ironman,
`/mnt/shared-appdata/obsidian/Obsidian Vault` on thor/deadpool). The
indexed subtree is selected by `AQUA_CORTEX_VAULT_PATHS` inside the
container — as of 2026-10-26 that is `/vault/Homelab/30-AquaButler`
(the vault was reorganised on ~2026-10-23; the old top-level
`AquaButler/` directory no longer exists).

> **Historical note:** on 2026-08-26 cluster-wide image pulls from
> `registry.loc.wallacearizona.us` were briefly returning
> `401 invalid authorization credential` from non-hulk nodes; the auth
> config was fixed before this README was updated. If you hit a fresh
> auth error, run `docker login registry.loc.wallacearizona.us` on the
> affected node.

## Repository

`github.com/ultron-aquabutler/aqua_cortex` — kept on the fork per
`AquaButler-Server/AGENTS.md`. PRs target `master`.

## License

MIT. See `LICENSE`.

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
│ /mnt/Stor1/appdata/obsidian  │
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
- **Schedule:** `deploy/cron-aqua_cortex.yml` runs the indexer once a day
  at 03:00 UTC via swarm-cronjob; the linker runs immediately after in the
  same task slot.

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
AQUA_CORTEX_BOARD=aquabutlers            # kanban board slug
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
     "/mnt/Stor1/appdata/obsidian/Obsidian Vault/Greenhouse",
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
  `aquabutlers`). Cards touched in the last 30 days are indexed by
  title tokens (`[a-z0-9]{3,}`, deduped, >=2-of-tokens threshold).
  `t_<hex>` references are extracted verbatim from chunk text and
  must match an existing card id.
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

## Phase 3 — User-facing surface

Phase 3 ships two complementary surfaces on top of the Phase 2 joined index.
Both ship as part of this repo; neither deploys a new service.

### Lane A — Grafana panel (`patroni-monitoring_grafana`)

Extends the existing home-swarm Grafana service. The panel JSON lives at
`grafana/aqua_cortex_panel.json` and ships three table sub-panels:

Each sub-panel reads one section of the snapshot, and the row keys below are
the **snapshot** keys the panel's JSONPath expressions actually read
(`grafana/aqua_cortex_panel.json`) — not the Phase-2 index-chunk fields.

| Sub-panel | Snapshot section | Row keys read by the panel | What it shows |
|-----------|------------------|-----------------------------|---------------|
| **Doc vs Running** | `doc_vs_running` | `service`, `documented`, `running`, `swarm_state`, `stack` | Each service's documented / running flags + swarm state + stack |
| **Doc Freshness** | `doc_freshness` | `service`, `doc_path`, `doc_title`, `oldest_doc_indexed_at`, `last_compose_change` (+ computed `age_days`) | Days since a doc was re-indexed; cells > 30 days go red |
| **Recent Activity** | `recent_activity` | `when`, `source`, `service`, `summary`, `doc_path` | Last 50 indexed chunks, newest first |

The panel reads from the cortex snapshot — a flat JSON blob that lives at
`grafana/aqua_cortex_snapshot.example.json` (committed reference) or is
regenerated live via `hermes aqua-cortex snapshot`. See
[`deploy/grafana-import-notes.md`](deploy/grafana-import-notes.md) for
the import recipe.

> **The live Grafana does not have the JSON API datasource installed.** Until
> `marcusolsson-json-datasource` (pin **v1.3.24**) is installed and the
> snapshot is imported, the panels render **"No data"** even though the
> snapshot JSON is perfectly valid. Install the plugin *before* importing the
> dashboard, and create the datasource *before* the import — a panel bound to
> a UID that resolves to nothing renders empty.

### Lane B — `hermes aqua-cortex` CLI

Terminal surface for fast lookup, shipped as a **native Hermes user
plugin** (manifest: [`hermes-plugin/plugin.yaml`](hermes-plugin/plugin.yaml),
registration via `ctx.register_cli_command`). Install it and the `hermes`
CLI exposes a real `hermes aqua-cortex` command:

```bash
# Pin to the commit that carries the plugin. The subdirectory `hermes-plugin/`
# does not exist on `master`, so an unpinned install fails with
# "Plugin subdirectory 'hermes-plugin' does not exist in the repository."
hermes plugins install https://github.com/ultron-aquabutler/aqua_cortex.git/hermes-plugin \
  --ref 6468fc7edce02eb83baf429b71b15be9d2487f37 --yes-deps
hermes plugins enable aqua-cortex
hermes aqua-cortex --help
```

> `--ref` takes an immutable 40-character commit SHA (not a branch name).
> `6468fc7` is a published commit on `feature/phase3-grafana-cli-v2` — the
> exact revision that is installed and live-verified in the `friday` profile
> (`hermes plugins list` → `git pinned@6468fc7e`). The plugin **code** is
> byte-identical from `932a41d` onward; only this README changed since. Any
> commit on that branch carrying `hermes-plugin/` is installable.

> `hermes --help` does **not** list `aqua-cortex`. Hermes defers plugin CLI
> discovery until it sees an unknown first argument (`_plugin_cli_discovery_needed`
> in `hermes_cli/main.py`), so a bare `hermes --help` skips plugin loading
> entirely. `hermes aqua-cortex --help` is the check that proves registration.

> If your agent runs with `GIT_NO_LAZY_FETCH=1` set, add `GIT_NO_LAZY_FETCH=0`
> to the install command. Hermes installs plugins with a `--filter=blob:none`
> partial clone, and checking out the pinned revision needs a lazy blob fetch
> that the variable forbids.

> **Config-fallback trap.** The plugin finds its config in this order:
> `$AQUA_CORTEX_CONFIG`, then `aqua_cortex.toml` next to the plugin
> directory, then `~/aqua_cortex/aqua_cortex.toml`. An **installed** plugin
> has no TOML beside it, so it falls through to that last path — and on a
> host where `~/aqua_cortex/` is a checkout on an older branch, that file can
> carry the swarm-internal `meili_url` (`http://docker-tools_meilisearch:7700`),
> which does not resolve off the swarm. The symptom is
> `meili : FAIL ([Errno -3] Temporary failure in name resolution)` while
> `embed` and `chat` succeed — it looks like a network fault but is a config
> fault. Pin the endpoint explicitly:
>
> ```bash
> export HERMES_AQUA_CORTEX_MEILI_URL="https://meili.loc.wallacearizona.us"
> ```

Three subcommands:

| Subcommand | Purpose |
|------------|---------|
| `hermes aqua-cortex query "<question>"` | Hybrid-search the joined index, prompt the llama.cpp chat router, print a citation-bearing answer |
| `hermes aqua-cortex snapshot` | Emit the same JSON blob the Grafana panel reads (useful for the cron-driven import path) |
| `hermes aqua-cortex ping` | Sanity-check Meilisearch + the embedding router + the chat router |

**Exit codes:**

| Code | Meaning |
|---|---|
| `0` | Healthy run: hybrid search, model-generated answer |
| `1` | `ping` only — one or more of Meilisearch / embedding / chat failed. The failing check prints `FAIL (<reason>)` on stdout. |
| `2` | No matching context in the index |
| `3` | **Degraded run** — lexical-only search or extractive answer (see below) |

The `1` is returned by `ping` alone; `query` and `snapshot` never return it.

The `query` subcommand uses **two endpoint roles**, which the old
single `llama_url`/`llama_model` pair could not express:

1. Embeds the question via the **embedding role** —
   `https://embed.loc.wallacearizona.us/v1/embeddings`
   (`Qwen2.5-1.5B-Instruct-Q4_K_M.gguf`, 1536-dim).
2. Hybrid-searches `https://meili.loc.wallacearizona.us/indexes/aqua_cortex/search`
   with lexical `q` **and** the dense `vector` **and** the `hybrid`
   parameter block.
3. Sends the top 5 chunks (configurable via `HERMES_AQUA_CORTEX_TOP_K`) to
   the **chat role** — `https://llama.loc.wallacearizona.us/v1/chat/completions`
   using the router alias `fast` — with an "answer using ONLY the cited
   chunks" system prompt. The raw GGUF filename is **not** a servable model
   id on that host (HTTP 400 `model '...' not found`).
4. Parses citations out of chunk metadata deterministically — the LLM
   cannot inject fake sources.

**Degraded runs are loud, never silent.** If the embedding call fails the
search drops to lexical-only and the request body carries no
`vector`/`hybrid`; if the chat call fails (or the model output is
degenerate) the answer is the deterministic extractive fallback. Either
way stderr carries a `WARNING`, stdout carries a `[lexical-only]` /
`[extractive]` marker, and the exit code is `3` — a degraded run cannot be
mistaken for a healthy one (`0`) or for "no hits" (`2`).

Sample output:

```
$ hermes aqua-cortex query "what is the mosquitto cluster topology"
The Mosquitto cluster runs two independent broker instances behind a
Traefik TCP load balancer on Aqua Swarm. (1)

Sources:
  - Homelab/30-AquaButler/Mosquitto/index.md#cluster-topology
  - kanban:t_6823b7e9
  - swarm:mosquitto_broker-aqua1=1/1
```

Configuration is read from the same `aqua_cortex.toml` the indexer and
linker use, so a single edit covers all three surfaces. Per-call env
overrides are documented in
[`hermes-plugin/README.md`](hermes-plugin/README.md).

### Phase 3 acceptance (Lane A offline-verified 2026-11-30; Lane B live install verified 2026-12-21)

- `tests/test_panel_json.py` — 42 tests pass. Validates the Grafana
  export shape (`schemaVersion`, `__inputs`, `__requires`, ≥3 table
  panels, correct datasource UID on every panel) **and** the JSON API
  datasource's actual query contract: no unknown target keys, section-
  scoped field JSONPath, equal field lengths within a target, boolean
  value mappings keyed `"true"`/`"false"`, and the 30-day threshold on
  the computed `age_days` column. The path assertions are evaluated
  against the committed example snapshot, so a regression that would
  render an empty table fails the suite.
- `tests/test_cli_smoke.py` — 14 tests pass against a fake Meilisearch, a
  fake **embedding** router and a fake **chat** router on separate free
  localhost ports (offline / no live state). The fakes record the real
  request bodies, so the suite asserts that the search body actually
  carries `vector` + `hybrid`, that the embedding and chat roles land on
  different hosts, and that an embedding failure yields a lexical-only
  body with a `[lexical-only]` marker and exit code 3 (never a silent
  "hybrid" claim).
- `tests/test_plugin_registration.py` — 9 tests pass. They assert the
  native manifest, that `register(ctx)` registers a top-level
  `aqua-cortex` command via `ctx.register_cli_command`, and that the
  registered parser behaves like a real `hermes aqua-cortex query "..."`
  invocation (mirroring `hermes_cli.main._attach_plugin_cli_command`).
  Where the Hermes source tree is present they also run Hermes' own
  `validate_plugin_dir` against the plugin directory.
- `hermes aqua-cortex ping` — **verified live 2026-12-21** against the
  real home-swarm Meilisearch, embedding router and chat router:
  `meili : OK (514 docs in 'aqua_cortex')`, `embed : OK (dim=1536)`,
  `chat : OK (model 'fast')`, exit `0`.
- `hermes aqua-cortex query "how does Inter-VLAN routing work"` —
  **verified live 2026-12-21**, exit `0`, prints answer text and 5 source
  citations (`doc_path#anchor` form, e.g.
  `Networking/Inter-VLAN-Routing.md#-regression-flag`).
- `hermes aqua-cortex snapshot` — **verified live 2026-12-21**, exit `0`,
  emits the Grafana-datasource JSON (18925 bytes).

  **Two operator prerequisites are not optional.** (1) The Meilisearch
  master key must be supplied (`HERMES_AQUA_CORTEX_MEILI_API_KEY`, or a
  key file via `HERMES_AQUA_CORTEX_MEILI_KEY_FILE`); unauthenticated search
  returns HTTP 401. The CLI never prints a key. (2) The `meili_url` must
  be the public endpoint — see the config-fallback trap below, which
  otherwise fails with a DNS error that looks like a network fault.

The panel's rows were verified offline by replaying the plugin's own
evaluation path (`jsonpath-plus` 10.3.0 with `eval: false`, `jsonata`
1.8.x, the plugin's `parseValues` and its field-length parity check)
against `grafana/aqua_cortex_snapshot.example.json`: 58 / 74 / 50 rows,
equal field lengths within every target. A live import still has to be
re-run for the current revision — see
[`deploy/grafana-import-notes.md`](deploy/grafana-import-notes.md) for
the recipe and the plugin-version pin (v1.3.24) it requires.

---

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

**Schedule:** `swarm.cronjob.schedule=@daily` + `schedule-timezone=UTC`.
Note that the `docker-tools_cronjob` daemon runs with its own `TZ=America/Phoenix`
env and does NOT honour the per-service `schedule-timezone` label, so
the actual fire time is **midnight America/Phoenix (UTC-7) = 07:00 UTC**
on the schedule date — not the labelled 03:00 UTC. If you need a strict
03:00 UTC trigger, change the daemon's TZ env in the docker-tools stack,
or override the schedule in `deploy/docker-stack.yml` to a specific
UTC cron expression that maps to your desired hour in MST
(e.g. `0 0 20 * * *` = 20:00 UTC = 13:00 MST).

Both stacks mount the existing `meili_master_key` Docker secret at
`/run/secrets/meili_master_key` (the indexer reads it on startup) and
join the `traefik_proxy` overlay network. Meilisearch is on that same
overlay (DNS alias `docker-tools_meilisearch` works directly), while
llama.cpp lives on a separate `arr-servers` overlay — for that reason
the indexer is pointed at the Traefik-fronted public hostname
`https://llama.loc.wallacearizona.us` rather than the in-overlay VIP.

The vault is bind-mounted read-only at `/vault` from the homelab NFS
share (`/mnt/Stor1/appdata/obsidian/Obsidian Vault`).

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

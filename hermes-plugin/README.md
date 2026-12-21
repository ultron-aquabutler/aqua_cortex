# hermes aqua-cortex plugin

Terminal surface for the [aqua_cortex](../README.md) RAG index, shipped as a
**native Hermes user plugin**. Installing it gives you a real
`hermes aqua-cortex ...` command — not a wrapper script on `$PATH`.

## What it does

```
$ hermes aqua-cortex query "what is the mosquitto cluster topology"
The Mosquitto cluster runs N nodes on Aqua Swarm. Auth uses Mosquitto's
native password file mounted from a ConfigMap. Topic tree is
<application>/<customer_id>/{config,telemetry,chem,dosing,status,health,
cmd,restore}/#. The pool deployment uses application="pool" today.

Sources:
  - Homelab/30-AquaButler/Mosquitto/index.md#cluster-topology
  - kanban:t_6823b7e9
  - swarm:mosquitto_broker=3/3
```

Under the hood — **two endpoint roles, never crossed**:

1. **Embedding role** — the query is embedded via
   `https://embed.loc.wallacearizona.us/v1/embeddings`
   (model `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf`, 1536-dim).
2. **Hybrid search** on
   `https://meili.loc.wallacearizona.us/indexes/aqua_cortex/search`
   with the lexical `q` **and** the dense `vector` plus the `hybrid`
   parameter block.
3. **Chat role** — the top-N chunks are sent to
   `https://llama.loc.wallacearizona.us/v1/chat/completions` using the
   router alias `fast`, with a strict "answer using ONLY the cited chunks"
   system prompt.
4. Citations are parsed out of chunk metadata deterministically — the LLM
   cannot invent sources.

## Install

The plugin lives in `hermes-plugin/` in this repo and carries a native
`plugin.yaml` manifest.

```bash
# 1. install the plugin from git (subdir = the plugin directory)
hermes plugins install https://github.com/ultron-aquabutler/aqua_cortex.git/hermes-plugin

# 2. enable it
hermes plugins enable aqua-cortex

# 3. verify it is really registered
hermes aqua-cortex --help
hermes aqua-cortex ping
```

`hermes plugins install` copies the directory to
`~/.hermes/plugins/hermes-plugin/` and `hermes plugins enable aqua-cortex`
adds it to the enabled allow-list. After that, `hermes --help` lists
`aqua-cortex` and `hermes aqua-cortex query "..."` runs.

> The plugin directory name must not start with `_` — Hermes skips
> underscore-prefixed plugin directories during discovery.

### Standalone (no Hermes plugin install)

The same implementation is reachable as a plain script, for cron jobs or
hosts without the plugin installed:

```bash
python3 hermes-plugin/hermes_aqua_cortex.py query "what is the mosquitto cluster topology"
```

Both surfaces share one implementation (`hermes-plugin/aqua_cortex_cli.py`),
so they cannot drift. The plugin is self-contained: it does **not** import
the `cortex` package, so it keeps working from `~/.hermes/plugins/`.

## Subcommands

| Command | Purpose |
|---|---|
| `hermes aqua-cortex query "<question>"` | Answer + citations |
| `hermes aqua-cortex snapshot` | Emit Grafana-datasource JSON to stdout |
| `hermes aqua-cortex ping` | Health-check Meilisearch + embedding + chat |

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Healthy run: hybrid search, model-generated answer |
| `2` | No matching context in the index |
| `3` | **Degraded run** — see below |

### Degraded runs are loud

The CLI never claims a capability it did not get.

| Failure | Behaviour |
|---|---|
| Embedding request fails | Search falls back to **lexical-only**. The Meilisearch body carries **no** `vector`/`hybrid` parameters. stderr gets a `WARNING`; stdout gets the marker `[lexical-only]`; exit code `3`. |
| Chat request fails, or the model output is degenerate | The answer is the deterministic **extractive** fallback. stderr gets a `WARNING`; stdout gets the marker `[extractive]`; exit code `3`. |

Both markers appear on the first line of stdout, e.g.

```
[lexical-only] [extractive] - degraded mode; see stderr for the reason
```

## Configuration

Defaults come from `aqua_cortex.toml` (the `[indexer]` section) — the same
file the indexer and linker read — so a single edit covers
indexer + linker + CLI. The plugin looks for it in this order:

1. `$AQUA_CORTEX_CONFIG`
2. `<repo root>/aqua_cortex.toml` (repo checkout layout)
3. `~/aqua_cortex/aqua_cortex.toml` (the canonical clone on this fleet)

Shipped defaults:

| Setting | Default |
|---|---|
| embedding endpoint | `https://embed.loc.wallacearizona.us` |
| embedding model | `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf` (1536-dim) |
| chat endpoint | `https://llama.loc.wallacearizona.us` |
| chat model | `fast` (the router alias) |
| Meilisearch | `https://meili.loc.wallacearizona.us` |
| index | `aqua_cortex` |
| master-key file | `/run/secrets/meili_master_key` |

> **Do not** point the chat role at a raw GGUF filename.
> `llama.loc` serves the aliases `fast` and `general`; asking for
> `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf` answers HTTP 400
> `model '...' not found`. The embedding role is a different host and
> still takes the GGUF filename.

### Env overrides

Env beats file beats built-in default.

| Var | Effect |
|---|---|
| `HERMES_AQUA_CORTEX_MEILI_URL` | Override the Meilisearch URL |
| `HERMES_AQUA_CORTEX_MEILI_INDEX` | Override the index name |
| `HERMES_AQUA_CORTEX_MEILI_KEY_FILE` | Override the master-key file path |
| `HERMES_AQUA_CORTEX_MEILI_API_KEY` | Master key inline (never printed) |
| `HERMES_AQUA_CORTEX_EMBED_URL` | Override the embedding endpoint |
| `HERMES_AQUA_CORTEX_EMBED_MODEL` | Override the embedding model id |
| `HERMES_AQUA_CORTEX_CHAT_URL` | Override the chat endpoint |
| `HERMES_AQUA_CORTEX_CHAT_MODEL` | Override the chat model alias |
| `HERMES_AQUA_CORTEX_EMBED_API_KEY` | Optional bearer token for embeddings |
| `HERMES_AQUA_CORTEX_CHAT_API_KEY` | Optional bearer token for chat |
| `HERMES_AQUA_CORTEX_TOP_K` | Number of chunks to retrieve (default 5) |
| `HERMES_AQUA_CORTEX_TIMEOUT_S` | HTTP timeout (default 30) |
| `HERMES_AQUA_CORTEX_SEMANTIC_RATIO` | Meilisearch hybrid ratio (default 0.5) |
| `HERMES_AQUA_CORTEX_VERIFY_TLS=0` | Disable TLS verification |
| `AQUA_CORTEX_CONFIG` | Explicit path to `aqua_cortex.toml` |

Deprecated aliases, still honoured for the **embedding** role:
`HERMES_AQUA_CORTEX_LLAMA_URL`, `HERMES_AQUA_CORTEX_LLAMA_MODEL`,
`LLAMA_URL`, `LLAMA_MODEL`.

### The Meilisearch master key

The key is a Docker secret on the swarm, mounted at
`/run/secrets/meili_master_key` inside the indexer container. On a host
that does not have that mount, point the CLI at a readable copy:

```bash
export HERMES_AQUA_CORTEX_MEILI_KEY_FILE=/path/to/meili_master_key
```

Without a key the CLI exits with a clear message naming the env vars it
tried. It never prints a key value.

## Smoke check

```bash
$ hermes aqua-cortex ping
meili  : OK (524 docs in 'aqua_cortex')
embed  : OK (dim=1536, https://embed.loc.wallacearizona.us)
chat   : OK (model 'fast', https://llama.loc.wallacearizona.us)
```

## Tests

Offline, no live calls:

```bash
python3 -m unittest tests.test_cli_smoke tests.test_plugin_registration -v
```

`tests/test_cli_smoke.py` stands up a fake Meilisearch, a fake embedding
router and a fake chat router on separate ports (which is what proves the
role split), asserts the real search body carries `vector` + `hybrid`,
and asserts the CLI degrades loudly instead of pretending.

## Cluster isolation

* **Read-only.** No writes to Meilisearch, no writes to Obsidian, no
  writes to the kanban DB, no writes to the Aqua swarm.
* Runs anywhere with HTTPS to `meili.loc.wallacearizona.us`,
  `embed.loc.wallacearizona.us` and `llama.loc.wallacearizona.us`. The
  operator's terminal, a CI runner, or a swarm container on any overlay.
* Does NOT deploy as a Swarm service in v1. The `snapshot` subcommand
  is suitable for piping to a cron-driven JSON file if you want a
  point-in-time view for the Grafana panel.

## See also

- `../README.md` — architecture, Phase 1 + Phase 2 details
- `../grafana/aqua_cortex_panel.json` — Grafana panel import
- `../deploy/grafana-import-notes.md` — how to import the panel into
  `patroni-monitoring_grafana`

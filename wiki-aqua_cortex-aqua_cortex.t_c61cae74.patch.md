# Wiki patch for AquaButler/aqua_cortex/aqua_cortex.md

**Context:** This is the wiki-update payload for kanban `t_c61cae74`
(Phase 3 round-1 review fixes on parent `t_d1803314`). Per the
doc-in-commit protocol, the wiki edit ships in the same commit as the code
change it documents.

**Target page:** `Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex.md`
(vault-relative path — the vault is NOT a git repo, so there is no commit
SHA to cite).

**Status:** **already applied to the live vault on 2026-12-21** by Friday via
`mcp__obsidian__patch_doc` (three surgical patches, verified: 39690 ->
42590 -> 44719 -> 47961 bytes). This file is the durable record of what was
applied, in case the vault is ever rolled back or the page is reconciled
from the repo.

**What it documents:** Phase 3's `hermes aqua-cortex` CLI surface — the
role split between the embedding router and the chat router, the native
Hermes plugin install flow, the Meilisearch public-endpoint default, and
the loud-degradation contract.

---

## Patch 1 — `## Operation` (inserted before the `## Configuration` heading)

**old_string**

```
**Evidence boundary:** observer events and signal files describe observed task state, but exact task-ID-to-marker correlation is not implemented yet; PR #6 relies on the observed time window. Require a successful task and a fresh attributable marker before any production enrichment. A real indexer run was not fired for this provisioning check.

## Configuration
```

**new_string**

```
**Evidence boundary:** observer events and signal files describe observed task state, but exact task-ID-to-marker correlation is not implemented yet; PR #6 relies on the observed time window. Require a successful task and a fresh attributable marker before any production enrichment. A real indexer run was not fired for this provisioning check.

### Phase 3 — `hermes aqua-cortex` CLI plugin (read-only)

Phase 3 adds a **native Hermes user plugin** that turns the index into a queryable surface from the operator terminal. It is strictly read-only: no writes to Meilisearch, Obsidian, the kanban DB, or any swarm.

**Install** (the plugin lives in `hermes-plugin/` of `ultron-aquabutler/aqua_cortex`):

```bash
hermes plugins install https://github.com/ultron-aquabutler/aqua_cortex.git/hermes-plugin
hermes plugins enable aqua-cortex
hermes aqua-cortex --help
```

`hermes plugins install` copies the directory to `~/.hermes/plugins/hermes-plugin/`; `hermes plugins enable aqua-cortex` adds it to the enabled allow-list. The plugin directory name must not start with `_` — Hermes skips underscore-prefixed plugin directories during discovery. The plugin is self-contained (it does not import the `cortex` package), so it keeps working from `~/.hermes/plugins/`.

**Use:**

```bash
hermes aqua-cortex query "what is the mosquitto cluster topology"
hermes aqua-cortex snapshot     # Grafana-datasource JSON on stdout
hermes aqua-cortex ping         # Meilisearch + embedding + chat health
```

The standalone equivalent (same implementation module) is `python3 hermes-plugin/hermes_aqua_cortex.py <subcommand>`.

**Two endpoint roles — they are not interchangeable:**

| Role | Endpoint | Model | Notes |
|---|---|---|---|
| embedding | `https://embed.loc.wallacearizona.us/v1/embeddings` | `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf` | 1536-dim — the index contract |
| chat | `https://llama.loc.wallacearizona.us/v1/chat/completions` | `fast` | llama.loc's router alias |

`llama.loc` serves the aliases `fast` (Qwen2.5-1.5B-Instruct-Q4_K_M, 1536-dim) and `general` (Qwen3-30B-A3B, **2048-dim**). The raw GGUF filename is **not** a servable model id there — it answers HTTP 400 `model '...' not found` (verified 2026-12-21). `general` is 2048-dim and must never be used for the embedding role: it would break the 1536-dim index contract.

**Degraded runs are loud — the CLI never claims a capability it did not get:**

| Failure | Behaviour | Exit |
|---|---|---|
| embedding request fails | lexical-only search; the Meilisearch body carries **no** `vector`/`hybrid`; stderr `WARNING`; stdout marker `[lexical-only]` | 3 |
| chat request fails, or model output is degenerate | deterministic extractive answer; stderr `WARNING`; stdout marker `[extractive]` | 3 |
| healthy | hybrid search + model-generated answer | 0 |
| no hits | `No matching context.` | 2 |

**Credential:** the CLI needs the Meilisearch master key — `HERMES_AQUA_CORTEX_MEILI_API_KEY`, or `HERMES_AQUA_CORTEX_MEILI_KEY_FILE` / `MEILI_KEY_FILE` pointing at a readable copy of the secret. The swarm mount `/run/secrets/meili_master_key` does not exist on ordinary operator hosts, so a local run needs the env var or a local key file. The CLI never prints a key value.

## Configuration
```

---

## Patch 2 — `## Configuration` (inserted before `### Phase 2 host runtime (ironman, plan-only)`)

**old_string**

```
PR #4 merged to `master` and set `embed.loc` / `EMBED_DIM=1536`; the 3584-dim / 7B-model configuration is historical for the Home indexer.

### Phase 2 host runtime (ironman, plan-only)
```

**new_string**

```
PR #4 merged to `master` and set `embed.loc` / `EMBED_DIM=1536`; the 3584-dim / 7B-model configuration is historical for the Home indexer.

### Phase 3 — `hermes aqua-cortex` CLI configuration (verified 2026-12-21)

The CLI reads the same `aqua_cortex.toml` (`[indexer]` section) the indexer reads, so one edit covers indexer + linker + CLI. It looks for the file at `$AQUA_CORTEX_CONFIG`, then `<repo root>/aqua_cortex.toml`, then `~/aqua_cortex/aqua_cortex.toml`.

```toml
[indexer]
embed_url  = "https://embed.loc.wallacearizona.us"
embed_model = "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"
chat_url   = "https://llama.loc.wallacearizona.us"
chat_model = "fast"
meili_url   = "https://meili.loc.wallacearizona.us"
meili_index = "aqua_cortex"
meili_key_file = "/run/secrets/meili_master_key"
```

`llama_url` / `llama_model` are deprecated aliases of `embed_url` / `embed_model` (the embedding role) and still load, as do the `LLAMA_URL` / `LLAMA_MODEL` env names. `general` is 2048-dim and must never be used for the embedding role: it would break the 1536-dim index contract.

The swarm-internal overlay hostname (`http://docker-tools_meilisearch:7700`) was the old default; it does not resolve outside the overlay, so the public `https://meili.loc.wallacearizona.us` is the default now. The deployed indexer is unaffected — `deploy/docker-stack.yml` exports `MEILI_URL` explicitly.

CLI-specific env overrides (env beats file beats built-in default):

| Var | Effect |
|---|---|
| `HERMES_AQUA_CORTEX_MEILI_URL` | Meilisearch URL |
| `HERMES_AQUA_CORTEX_MEILI_INDEX` | index name |
| `HERMES_AQUA_CORTEX_MEILI_KEY_FILE` | master-key file path |
| `HERMES_AQUA_CORTEX_MEILI_API_KEY` | master key inline (never printed) |
| `HERMES_AQUA_CORTEX_EMBED_URL` / `_EMBED_MODEL` | embedding role |
| `HERMES_AQUA_CORTEX_CHAT_URL` / `_CHAT_MODEL` | chat role |
| `HERMES_AQUA_CORTEX_EMBED_API_KEY` / `_CHAT_API_KEY` | optional bearer tokens |
| `HERMES_AQUA_CORTEX_TOP_K` | chunks retrieved (default 5) |
| `HERMES_AQUA_CORTEX_TIMEOUT_S` | HTTP timeout (default 30) |
| `HERMES_AQUA_CORTEX_SEMANTIC_RATIO` | Meilisearch hybrid ratio (default 0.5) |
| `HERMES_AQUA_CORTEX_VERIFY_TLS=0` | disable TLS verification |
| `AQUA_CORTEX_CONFIG` | explicit path to `aqua_cortex.toml` |

### Phase 2 host runtime (ironman, plan-only)
```

---

## Patch 3 — `## Verification Record` (inserted before the 2026-12-16 entry)

**old_string**

```
## Verification Record

### 2026-12-16 — PR #7 rebuild deployed
```

**new_string**

```
## Verification Record

### 2026-12-21 — Phase 3 `hermes aqua-cortex` CLI plugin: role split, real Hermes registration, loud degradation (kanban `t_c61cae74`)

- **Live endpoint evidence (read-only probes, 2026-12-21).** `GET https://embed.loc.wallacearizona.us/v1/models` lists `/app/models/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf` (`n_embd=1536`); `POST` to that host's `/v1/embeddings` returned **HTTP 200** with a **1536-dim** vector for both the bare filename and the full path. `GET https://llama.loc.wallacearizona.us/v1/models` lists exactly two router aliases — `fast` (Qwen2.5-1.5B-Instruct-Q4_K_M, `n_embd=1536`) and `general` (Qwen3-30B-A3B, `n_embd=2048`). `POST /v1/chat/completions` with `model: "fast"` returned **HTTP 200**; with `model: "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"` it returned **HTTP 400 `model '...' not found`**. `GET https://meili.loc.wallacearizona.us/health` returned **HTTP 200**; an unauthenticated search returns **401** as expected, and `/run/secrets/meili_master_key` does not exist on an operator host.
- **Role split fixed.** The CLI no longer shares one `llama_url`/`llama_model` pair between embeddings and chat. `aqua_cortex.toml` and `cortex/config.py` now carry `embed_url`/`embed_model` (embed.loc, 1536-dim) and `chat_url`/`chat_model` (llama.loc, alias `fast`) as separate settings. `llama_url`/`llama_model` remain as deprecated aliases of the embedding role. The 1536-dim contract is unchanged and `embed.loc` was **not** reverted.
- **Meilisearch default realigned** to `https://meili.loc.wallacearizona.us` in the TOML, the code default, and the README. The swarm-internal overlay hostname no longer appears as a configured value.
- **Real Hermes registration.** `hermes-plugin/` is now a native plugin (`plugin.yaml` + `__init__.register(ctx)` calling `ctx.register_cli_command("aqua-cortex", ...)`), not a script on `$PATH`. The documented install flow is `hermes plugins install <repo>/hermes-plugin` followed by `hermes plugins enable aqua-cortex`. Hermes skips underscore-prefixed plugin directories, so the directory name matters.
- **Degradation is loud.** An embedding failure drops the search to lexical-only and the Meilisearch body carries no `vector`/`hybrid`; a chat failure (or degenerate model output) yields the extractive answer. Both emit a stderr `WARNING` plus a stdout `[lexical-only]` / `[extractive]` marker and exit **3**, so a degraded run cannot be mistaken for a healthy one (0) or for "no hits" (2).
- **Tests (offline).** `tests/test_cli_smoke.py` — 14 tests; `tests/test_plugin_registration.py` — 9 tests; the whole repo suite is **67 tests, all passing**. The smoke suite stands up a fake Meilisearch, a fake embedding router and a fake chat router on **separate** ports (which is what proves the role split), records the real request bodies, and asserts the search body carries `vector` + `hybrid`, that an embedding failure yields a vector-free body with a `[lexical-only]` marker and exit 3, and that the two roles never cross hosts.
- **No live state changed.** This card touched no credential, no swarm service, no index write, and no deployed image. The 514-document index and its marker are untouched. The Meilisearch master key value is never printed or recorded anywhere.

### 2026-12-16 — PR #7 rebuild deployed
```

---

## Applying this payload again

The three patches above are **already applied**. Re-applying them verbatim
will fail (the `old_string` anchors no longer match) — that is the
expected result and confirms the page is current. To re-apply from scratch
after a vault rollback, use the `old_string` / `new_string` pairs above
with `mcp__obsidian__patch_doc` against
`Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex.md`.

## Credential hygiene

No API key, token, password, secret value, or connection string appears in
this payload or in the vault page it patches. The Meilisearch master key is
referenced only by *path* (`/run/secrets/meili_master_key`) and by the
*name* of the env var that carries it.

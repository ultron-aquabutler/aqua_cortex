# Wiki patch — Aqua Cortex real-token budget (kanban t_aa051eae)

**Canonical vault page:** `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md`

This payload is committed beside the chunker fix (doc-in-commit rule). Apply
through `mcp__obsidian__patch_doc`, then read the same path back via MCP and
verify both the new troubleshooting section and the existing
Overview/Architecture/Operation/Configuration/Dependencies/See Also content
remain.

Three edits: the exit-code map gains the new abort code, the Configuration
table gains the chunk-budget settings, and Troubleshooting gains the
real-token diagnosis.

---

## Edit 1 — exit-code map: add exit 11

**old_string:**

```
| `10` | **`EmbeddingDimMismatch`** — the embedding dimension returned by llama does not match `EMBED_DIM`. Logs a **loud single-line** `INDEXER_ABORT: ...` with no traceback noise, so it shows up first in journald | `except EmbeddingDimMismatch as exc: log.error("INDEXER_ABORT: %s", exc); return 10` |
```

**new_string:**

```
| `10` | **`EmbeddingDimMismatch`** — the embedding dimension returned by llama does not match `EMBED_DIM`. Logs a **loud single-line** `INDEXER_ABORT: ...` with no traceback noise, so it shows up first in journald | `except EmbeddingDimMismatch as exc: log.error("INDEXER_ABORT: %s", exc); return 10` |
| **`11`** | **A chunk was refused by the embedder** — the content budget was wrong, so the run is **abandoned before any upsert**. Logs `INDEXER_ABORT: N chunk(s) were refused by the embedder: <path>[<index>] (<chars> chars)`. **No success marker is written and the index is left untouched** — a partial index that reports success is what hid the three missing chunks (kanban t_aa051eae). The next scheduled run retries from scratch; the daily schedule itself is unaffected by a failed task (the daemon computes `next_run` from the cron expression, not from the task outcome) | `if refused: log.error("INDEXER_ABORT: %d chunk(s) ..."); return 11` |
```

---

## Edit 2 — Configuration: chunk budget settings

**old_string:**

```
| `AQUA_CORTEX_MARKER_DIR` | `/var/lib/aqua_cortex` | |

### Post-index enrichment runner (`post_index.py`)
```

**new_string:**

```
| `AQUA_CORTEX_MARKER_DIR` | `/var/lib/aqua_cortex` | |

### Chunk budget (two layers)

| Setting | Value | Meaning |
|---------|-------|---------|
| `chunk_tokens` | `350` | Target chunk size in **estimated** tokens. `cortex/chunker.py` budgets at 0.5 tokens/char (2 chars per estimated token) and hard-cuts a piece at `2 × chunk_tokens` = 700 chars |
| `chunk_overlap` | `75` | Tail overlap between adjacent chunks, in estimated tokens (150 chars) |
| `exact_token_budget` | `true` | Verify every chunk against the embedder's own tokenizer (`POST /tokenize`) before embedding, and split anything that still exceeds the server's real limit. Override with `AQUA_CORTEX_EXACT_TOKEN_BUDGET=0` — only if `/tokenize` is unavailable on the embedder AND the character-estimate fallback is acceptable |
| `embed_batch_size` | `1` | Deliberately conservative. Unchanged — batching does not fix a single oversized input |

**Why two layers.** Layer 1 (the character ratio) is a *heuristic*: the live
model ranges from 0.009 to 1.82 tokens per character depending on script
(English Markdown ≈ 0.39, Hangul ≈ 1.82). Layer 2 is *authoritative*: the
llama.cpp server that does the embedding also serves the exact tokenizer at
`POST /tokenize`, on the same origin as `/v1/embeddings` (not under `/v1`).
Measured live on 2026-12-15, `/tokenize` returns 535 / 515 / 516 for the three
chunks the server refused as "input (535 tokens) …", "input (515 tokens) …"
and "input (516 tokens) …" — it is the same counter that produces the refusal.

**No new dependency.** The image still ships only `httpx`; `/tokenize` is
CPU-only tokenizer work on the embedder (2–6 ms per call) and consumes no
embedding capacity.

### Post-index enrichment runner (`post_index.py`)
```

---

## Edit 3 — Troubleshooting: the real-token diagnosis

**old_string:**

```
> **The scheduler does not manufacture the exit code.** It is the container's own `SystemExit(main())`. The `crazymax/swarm-cronjob` daemon only observes the state transition — `newstate=updating` then `newstate=completed` on success, `newstate=paused` on failure. Confirmed in the daemon log on 2026-11-10:
```

**new_string:**

```
### HTTP 500 — Qwen input exceeds the 512-token physical batch

**Symptom:** the embedder answers `HTTP 500: input (N tokens) is too large to process; increase the physical batch size (current batch size: 512)`.

**The limit is exact.** Measured live on 2026-12-15 against
`https://embed.loc.wallacearizona.us`: an input of exactly **512** tokens is
accepted (HTTP 200, 1536-dim); **513** tokens is refused with HTTP 500. The
limit is a property of the embedding server, not of the client.

**Root cause (the 2026-12-15 incident).** `cortex/chunker.py` estimated
`max(1, len(text) // 4)` tokens per chunk — roughly 1 token per 4
characters, derived from English prose. Against dense Markdown and code the
live model produces up to **0.39 tokens/char**, so the estimate undercounted
by up to 3×. Three chunks of the 17 in-scope files exceeded the server limit:

| Chunk ID | Characters | Old estimate | Real Qwen tokens |
|---|---:|---:|---:|
| `Supabase/Analytics.md[5]` | 1361 | 340 | 535 |
| `Supabase/Analytics.md[41]` | 1400 | 350 | 515 |
| `Supabase/imgproxy.md[38]` | 1470 | 367 | 516 |

**Why it was invisible.** The indexer logged `skipping chunk … — embedder
refused` at WARNING level, `continue`d, and the run still exited 0 and wrote
a success marker. The marker recorded `docs=374` while three chunks were
missing from the index, so the run looked healthy. This is the same
"failed silently for days" pattern as the dim-mismatch bug (kanban
t_29c21e9e). **A refused chunk is now fatal (exit 11): the run aborts before
any upsert, and no success marker is written.**

**Fix.** Two layers, described under Configuration → Chunk budget. The
estimator now budgets at `ceil(chars / 2)` (0.5 tokens/char, ~1.3× the
densest measured Markdown) and hard-cuts at 700 chars; on top of that every
chunk is measured with the embedder's own tokenizer and split if it still
does not fit. Measured over the whole in-scope corpus with the shipped
chunker: **514 chunks, 0 over the limit, worst chunk 320 real tokens —
192 below the 512 limit.** The three previously-refused chunks now derive
into 3 / 3 / 4 chunks whose worst real counts are 335 / 292 / 259 tokens,
and all of them embed at 1536 dimensions.

**The chunk count changes, and that is expected.** The conservative
estimator produces more, smaller chunks than the old one: 514 instead of
377 for the same 17 files. That is a representation change, not deduplication
— every file yields *at least* as many chunks as before, so the set of
stable document ids (`sha256(doc_path, chunk_index)`) is a **superset** of the
previous one and the Meilisearch upsert leaves **no stale documents**
behind. The count was re-verified as a superset before deploying.

**Operation / verification.** Do **not** raise the embedder's
`--ubatch-size`/physical batch, and do **not** disable the embedding-dimension
guard; `embed_batch_size=1` does not prevent one oversized input. After a
repair run, confirm the index count, confirm the previously-refused content
is retrievable, and check the logs for `INDEXER_ABORT`. Do not start a
manual run or roll a new image while another indexer pass is active — wait
for its Swarm task to complete first.

> **The scheduler does not manufacture the exit code.** It is the container's own `SystemExit(main())`. The `crazymax/swarm-cronjob` daemon only observes the state transition — `newstate=updating` then `newstate=completed` on success, `newstate=paused` on failure. Confirmed in the daemon log on 2026-11-10:
```

---

## Edit 4 — Configuration: the 512M memory-limit drift was not closed on the live line

**old_string:**

```
> **Live / source match (Home, verified 2026-12-15):** the running indexer has a 2 GiB memory limit (`MemoryBytes: 2147483648`) and 128 MiB reservation (`MemoryBytes: 134217728`). PR #5 merged to `ultron-aquabutler/aqua_cortex:master` at `3f2751577e4cae1566219af2ca27df53a3e68e58`; its `deploy/docker-stack.yml` now declares `limits.memory: 2G` and `reservations.memory: 128M`, matching the independently inspected live service spec. The former 512M compose drift warning is superseded. The separate Aqua Swarm source/deployment remains inert and is not changed by this Home-source update (see Troubleshooting #1).
```

**new_string:**

```
> **Live / source match (Home, verified 2026-12-15):** the running indexer has a 2 GiB memory limit (`MemoryBytes: 2147483648`) and 128 MiB reservation (`MemoryBytes: 134217728`). PR #5 merged to `ultron-aquabutler/aqua_cortex:master` at `3f2751577e4cae1566219af2ca27df53a3e68e58`; its `deploy/docker-stack.yml` now declares `limits.memory: 2G` and `reservations.memory: 128M`, matching the independently inspected live service spec. The former 512M compose drift warning is superseded. The separate Aqua Swarm source/deployment remains inert and is not changed by this Home-source update (see Troubleshooting #1).
>
> **The 512M drift was NOT fully closed on the live line (kanban `t_aa051eae`, 2026-12-15).** PR #5 fixed `master`, but the line that actually deploys — `feature/embed-loc-1536` — still carried `limits.memory: 512M`, so a redeploy from that line would have silently regressed the live limit by 4x and risked an OOM-kill mid-index. PR #7 sets `2G` on that branch too. **When redeploying, check the memory limit on the branch you are deploying from, not just on `master`** — a branch can be the live line while still carrying an older resource spec. The separate Aqua Swarm source/deployment remains inert and is not changed by this Home-source update (see Troubleshooting #1).
```

---

## Edit 5 — header: record the change and its not-yet-deployed state

**old_string:**

```
> **Updated**: 2026-12-15 (kanban `t_155197d1` — **Phase 2 post-index enrichment trigger implemented, code only, NOT deployed**: `cortex/post_index.py` + `post_index.py` gate the linker on a fresh, run-attributable completion signal; 22 new tests; no live state mutated. Runtime provisioning — approved observer, swarm snapshot path, index-scoped Meili key — is **TBD — Ultron**. The live index still carries **zero** `live_state` and zero non-empty `linked_*` fields)
```

**new_string:**

```
> **Updated**: 2026-12-15 (kanban `t_aa051eae` — **real-token chunk budget + fatal refusal handling, code only, NOT yet deployed**: the chunker now measures every chunk with the embedder's own tokenizer (`POST /tokenize`) and splits anything over the server's 512-token physical limit; a refused chunk aborts the run with exit 11 before any upsert, so a partial index can no longer report success. PR #7, `smoke` check SUCCESS. The live image `sha256:d2187d4a…` still carries the old estimator, so **the fix is not live until a rebuild ships**. The live branch `feature/embed-loc-1536` also still carried a `512M` memory limit, fixed to `2G` by PR #7 — see Configuration → Memory limit)
> **Prior update**: 2026-12-15 (kanban `t_155197d1` — **Phase 2 post-index enrichment trigger implemented, code only, NOT deployed**: `cortex/post_index.py` + `post_index.py` gate the linker on a fresh, run-attributable completion signal; 22 new tests; no live state mutated. Runtime provisioning — approved observer, swarm snapshot path, index-scoped Meili key — is **TBD — Ultron**. The live index still carries **zero** `live_state` and zero non-empty `linked_*` fields)
```

---

## Verification notes (not part of the page)

- Exit 11 does **not** disable the daily schedule. The daemon computes
  `next_run` from the cron expression (`Cronjob scheduled next_run=…`),
  independently of the task outcome. Confirmed empirically on the live
  cluster: the marker series has a gap at 2026-10-29 yet 10-30 through
  2026-12-06 all ran.
- The deployed image (`sha256:d2187d4a…`) still contains the **old**
  `len(text) // 4` estimator — verified by reading `/app/cortex/chunker.py`
  out of the image. A rebuild is required; the fix is not live until the
  new image is deployed.

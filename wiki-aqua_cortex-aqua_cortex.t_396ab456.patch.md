# Wiki patch for AquaButler/aqua_cortex/aqua_cortex.md

**Context:** This is the wiki-update payload for kanban `t_396ab456` (Friday,
2026-09-10). The Obsidian vault at `/mnt/Stor1/appdata/obsidian/Obsidian Vault`
is bind-mounted READ-ONLY into this indexer container (`read_only: true` on the
vault volume in `deploy/docker-stack.yml`), so the wiki edit cannot be applied
from inside the indexer task. Per the doc-in-commit protocol, the wiki
edit content is shipped as a sibling file in the same commit so a writer
with vault-write access can apply it (librarian, or Ultron during the roll
that includes re-mounting the vault RW for one maintenance pass).

**How to apply:** The edits below are exact `old_string` -> `new_string`
pairs (one per section), one edit per section. See the banner below before
using them.

> **SUPERSEDED — historical record, NOT applicable.** Every edit in this
> file is **ORPHANED** against the current live page: the wording it targets
> (the pre-PR #6 **3584-dim** era, before the 1536-dim repoint and the
> 514-document rebuild) is no longer on the page, so neither the
> `old_string` nor the `new_string` of any edit matches. Do **not** try to
> apply this file — it is retained only as the record of what card
> `t_396ab456` changed.
>
> The live page is maintained by the newer payloads:
> `wiki-aqua_cortex-aqua_cortex.t_155197d1.patch.md` and
> `wiki-aqua_cortex-aqua_cortex.t_72f2d20c.patch.md`.
>
> **Parse this file with the shipped helper — do not regex it.** The
> `new_string` blocks contain nested code fences, so the naive non-greedy
> regex terminates at the first inner fence and silently yields the WRONG
> `old_string` / `new_string` pair:
>
> ```
> python3 wiki_payload_parse.py wiki-aqua_cortex-aqua_cortex.t_396ab456.patch.md --page /path/to/aqua_cortex_indexer.md
> ```
>
> The command is deliberately on ONE line: a backslash continuation would be
> read as a shell redirect. `--page` takes a **local file path** — fetch the
> canonical page `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md`
> with the Obsidian MCP `read_doc` tool (or the LXC 116 REST `GET`) and save
> it locally first.

**What this patches:** The code-side fix for kanban `t_396ab456` lands byte-
bounded batched upserts in `cortex/meili.py` (default 50 MB per batch with
per-batch retry on transient 5xx). The vault-side edits reflect that the
cap-raise is no longer load-bearing and add a new Operation subsection
documenting the batching.

## Edit 1 — Overview: drop the "cap was raised" warning now that code-side batching handles it

**old_string:**
```
**Embedding contract (changed 2026-09-10):** the indexer currently produces
**3584-dim** embeddings via the llama.cpp server's loaded
`qwen2.5-7b-instruct-q4_k_m.gguf` (`EMBED_DIM=3584`). The image is
**SHA-pinned** (no `:latest`). A success marker (`success_<UTC-date>`) is
written after every clean run — the canonical health signal (see
Operation > Smoke watch). The Meilisearch payload cap was raised to 300 MiB
to fit the large 3584-dim upsert bodies (see Troubleshooting → Meilisearch 413).
```

**new_string:**
```
**Embedding contract (changed 2026-09-10):** the indexer currently produces
**3584-dim** embeddings via the llama.cpp server's loaded
`qwen2.5-7b-instruct-q4_k_m.gguf` (`EMBED_DIM=3584`). The image is
**SHA-pinned** (no `:latest`). A success marker (`success_<UTC-date>`) is
written after every clean run — the canonical health signal (see
Operation > Smoke watch). The indexer batches uploads by **50 MB
serialized-byte size** (see Operation → Batched upsert), so the body
size scales with corpus shape rather than growing with embedding dim.
```

## Edit 2 — Operation: add a new "Batched upsert" subsection (before "Live-state linker (Phase 2)")

**old_string:**
```
### Live-state linker (Phase 2)
```

**new_string:**
```
### Batched upsert

Both `upsert_documents()` (Phase 1, full index) and `upsert_partial_documents()`
(Phase 2, linker enrichment) batch their POST bodies by **serialized JSON
byte size** (default 50 MB per batch, `MeiliClient.batch_byte_budget`). This
replaces an earlier unbounded-body shape that crashed Meilisearch's default
95 MiB payload cap on the 3584-dim reindex (~160 MB in one POST, see
kanban `t_396ab456` and Troubleshooting → Meilisearch 413).

Why byte size, not doc count: `chunk_text` length varies by 2-3 orders
of magnitude across the vault, so a fixed N would either under-shoot
(large-chunk run still hits the cap) or over-shoot (small-chunk run wastes
roundtrips). Byte budget keeps each request body well under the
MEILI_HTTP_PAYLOAD_SIZE_LIMIT server cap regardless of corpus shape.

Each batch is POSTed independently with **per-batch retry on transient
5xx and transport errors** (default `max_retries=3` with exponential
backoff, matching `cortex/embedder.py`). 4xx is NOT retried — request-
shape bugs don't fix themselves. Persistent failure raises so the indexer
exits non-zero and the smoke marker is not written (keeps the marker's
"this run succeeded end-to-end" meaning intact).

If a single document is itself larger than the budget it ships alone
(one-element batch) — better to attempt the upload than to silently
drop a chunk.

Operational signal during a run:
```
meili: upserted batch 1 (~342 documents, 342/2354 total)
meili: upserted batch 2 (~341 documents, 683/2354 total)
...
meili: upserted batch 7 (~336 documents, 2354/2354 total)
```
The "Documents" column in Meilisearch's task queue will also show
multiple `documentAdditionOrUpdate` tasks instead of one giant task
during a full reindex — that's expected post-`t_396ab456`.

### Live-state linker (Phase 2)
```

## Edit 3 — Troubleshooting → Meilisearch 413: rewrite to reflect the code-side fix

**old_string:**
```
### Meilisearch `413 Request Entity Too Large` on upsert

**Symptom:** The daily cron fails on the upsert with a Meilisearch
`413 payload_too_large` error once the `aqua_cortex` index grows past the
payload cap.

**Cause:** The indexer POSTs all ~2354 documents with their dense vectors in
**one** unbounded request body. At 3584-dim that body is ~160 MB, which
crosses Meilisearch's default 100 MB cap (95.37 MiB effective) — the 
`docker-tools_meilisearch` service previously ran with the default
`MEILI_HTTP_PAYLOAD_SIZE_LIMIT`. This silently killed the daily indexer
cron until the 2026-09-10 roll.

**Fix:** The cap was raised to `MEILI_HTTP_PAYLOAD_SIZE_LIMIT=314572800`
(300 MiB) on the `docker-tools_meilisearch` service, persisted in
`/home/serveradmin/WallaceArizona-Server/Docker-Tools/docker-compose-tools.yml`
(commit `e849856`). Verify it is still set:

```bash
docker --context home-swarm-manager service inspect docker-tools_meilisearch \
  --format '{{range .Spec.TaskTemplate.ContainerSpec.Env}}{{println .}}{{end}}'
# Should list MEILI_HTTP_PAYLOAD_SIZE_LIMIT=314572800
```

> **Do NOT raise this cap further without also raising the meilisearch
> memory limit (currently 4 GiB).** Meilisearch buffers the entire request
> body in memory, so a single oversized body can OOM the search backend for
> **every** consumer, not just the indexer. The durable code-side fix is to
> batch the upserts (filed as kanban `t_396ab456`, Friday lane) — once that
> lands, the cap can likely come back down.
```

**new_string:**
```
### Meilisearch `413 Request Entity Too Large` on upsert

**Status: resolved in code (kanban `t_396ab456`, shipped 2026-09-10).**
The indexer's `upsert_documents()` and `upsert_partial_documents()` now
batch by 50 MB serialized-byte chunks (see Operation → Batched upsert),
so the upsert body never approaches the server cap regardless of corpus
size or embedding dimension. A new failure mode of this shape means a
regression — file a card.

**Historical context (for diagnosis, do NOT re-apply):** the original
indexer POSTed all docs in one unbounded body. At 1536-dim the corpus
was ~69 MB and stayed under Meilisearch's default 95 MiB cap. The
2026-09-10 dim change to 3584 doubled the body to ~160 MB and started
413-ing; the daily cron silently failed until Ultron raised the cap to
300 MiB as a stopgap (commit `e849856`). The code-side batching landed
in the same week and supersedes the cap raise.

If a future operator needs to lower the cap (e.g. for memory reasons):

```bash
docker --context home-swarm-manager service update docker-tools_meilisearch \
  --env-rm MEILI_HTTP_PAYLOAD_SIZE_LIMIT
# (Compose file already pins the 300 MiB value; remove it there too
# if the goal is the Meilisearch default.)
```

The indexer's 50 MB budget has substantial headroom under any cap ≥50 MiB,
so this should be safe to revert without code changes. Verify with a
full reindex afterwards (see Operation → Running the Indexer).
```
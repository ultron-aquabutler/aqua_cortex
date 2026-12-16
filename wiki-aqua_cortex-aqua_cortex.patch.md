# Wiki patch for AquaButler/aqua_cortex/aqua_cortex.md

**Context:** This is the wiki-update payload for kanban `t_29c21e9e` (Friday,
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
> `t_29c21e9e` changed.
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
> python3 wiki_payload_parse.py wiki-aqua_cortex-aqua_cortex.patch.md --page /path/to/aqua_cortex_indexer.md
> ```
>
> The command is deliberately on ONE line: a backslash continuation would be
> read as a shell redirect. `--page` takes a **local file path** — fetch the
> canonical page `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md`
> with the Obsidian MCP `read_doc` tool (or the LXC 116 REST `GET`) and save
> it locally first.

## Edit 1 — Phase 1 data flow (update step 4 + 5; add step 8)

**old_string:**
```
**Phase 1 data flow:**
1. Walk vault directory for `.md` files
2. Parse YAML frontmatter and markdown content
3. Extract `[[wiki-links]]` for cross-referencing
4. Chunk content with tiktoken cl100k_base (350 tokens/chunk, 100 overlap)
5. Send chunks to llama.cpp `/v1/embeddings` → 1536-dim vectors
6. Build CortexDocument with `_vectors: {default: [...]}` for Meilisearch
7. Bulk upsert to Meilisearch index `aqua_cortex`
```

**new_string:**
```
**Phase 1 data flow:**
1. Walk vault directory for `.md` files
2. Parse YAML frontmatter and markdown content
3. Extract `[[wiki-links]]` for cross-referencing
4. Chunk content with heading-aware splitter (350 tokens/chunk, 75 overlap; tiktoken-free length estimator in `cortex/chunker.py`)
5. Send chunks to llama.cpp `/v1/embeddings` → 3584-dim vectors (currently returned by the loaded `qwen2.5-7b-instruct-q4_k_m.gguf`; the embedder raises `EmbeddingDimMismatch` and exits 10 if the server returns any other dim — see Troubleshooting)
6. Build CortexDocument with `_vectors: {default: [...]}` for Meilisearch
7. Bulk upsert to Meilisearch index `aqua_cortex`
8. Write `success_YYYY-MM-DD` marker file under `AQUA_CORTEX_MARKER_DIR` (default `/var/lib/aqua_cortex`) — see Operation > Smoke watch
```

## Edit 2 — Rebuild/Deploy section (pin SHA)

**old_string:**
```
```bash
# Build and push image
docker build -t registry.loc.wallacearizona.us/aqua_cortex_indexer:latest .
docker push registry.loc.wallacearizona.us/aqua_cortex_indexer:latest

# Deploy stack
docker --context home-swarm-manager stack deploy \
  -c deploy/docker-stack.yml aqua_cortex
```
```

**new_string:**
```
```bash
# Build and push image. Tag with the kanban card id (e.g. t_29c21e9e) for
# traceability; capture the resulting digest from `docker images --digests`.
docker build -t registry.loc.wallacearizona.us/aqua_cortex_indexer:t_<id> .
SHA=$(docker images --digests registry.loc.wallacearizona.us/aqua_cortex_indexer:t_<id> -q | head -1)
docker push registry.loc.wallacearizona.us/aqua_cortex_indexer:t_<id>

# Update deploy/docker-stack.yml: replace the SHA on `image:` AND on `image_digest:`
# so the roll re-checks the digest. Never deploy :latest — there is no audit trail.

# Deploy stack
docker --context home-swarm-manager stack deploy \
  -c deploy/docker-stack.yml aqua_cortex
```
```

## Edit 3 — Add new "Smoke watch" subsection in Operation (before "Live-state linker (Phase 2)")

**old_string:**
```
### Live-state linker (Phase 2)
```

**new_string:**
```
### Smoke watch (success marker)

After every successful run the indexer writes a `success_<UTC-date>` marker
to `AQUA_CORTEX_MARKER_DIR` (default `/var/lib/aqua_cortex`, bind-mounted
RW into the container). A future watcher can alert if today's marker is
missing — this catches the 'silent failure for 5+ days' class of bug
(kanban t_29c21e9e) where the daily cron exit-1'd but the failure stayed
hidden from the daily report because `swarm.cronjob.*` services are
filtered from the daily digest.

Marker file contents (six lines):
```
indexed_at=<ISO-8601 UTC>
docs=<N>
index_count=<M>
model=<LLAMA_MODEL>
embed_dim=<dim>
application=<application>
```

The marker is best-effort: a failed write is logged at ERROR but the run
still returns 0 (the index itself succeeded). The watcher should treat a
missing marker as a strong but not-certain signal — cross-reference with
`docker service logs aqua_cortex_aqua_cortex_indexer` for the day's task.

To rotate the marker dir (e.g. move to NFS), just add a new bind-mount in
`deploy/docker-stack.yml` and update `AQUA_CORTEX_MARKER_DIR` env var. No
rebuild needed.

### Live-state linker (Phase 2)
```

## Edit 4 — New Troubleshooting section: "llama.cpp returned unexpected embedding dim"

**old_string:**
```
### llama.cpp "Remote RPC server crashed"
```

**new_string:**
```
### llama.cpp returned unexpected embedding dim (exit code 10, "INDEXER_ABORT: expected dim=N, got M")

**Symptom:** Daily cron task exits 10 with a single ERROR log line at the
top: `INDEXER_ABORT: embedder: expected dim=N, got M for model='...'. ...`

**Cause:** The llama.cpp server changed its loaded model, or the server
now runs a different one than the indexer was configured for. The
indexer has a hard runtime assertion (`EmbeddingDimMismatch` in
`cortex/embedder.py`) that fails fast at the first batch instead of
silently producing wrong-dim vectors that Meilisearch would then 400 on
during the upsert — the previous silent behavior hid a 5-day failure
(kanban t_29c21e9e).

**Fix — diagnose then repair, in order:**
```bash
# 1. Check what the server actually has loaded.
curl -sk https://llama.loc.wallacearizona.us/v1/models | jq '.data[].id'

# 2. Confirm what dim that model returns.
curl -sk -X POST https://llama.loc.wallacearizona.us/v1/embeddings \
  -H 'Content-Type: application/json' \
  -d '{"input":["ping"],"model":"<the-model-from-step-1>"}' \
  | jq '.data[0].embedding | length'

# 3. If step 2 returns a different dim than the indexer expects, decide:
#    a) Update LLAMA_MODEL + EMBED_DIM env on the indexer service to match
#       the server's reality (no rebuild needed). Run:
#          docker --context home-swarm-manager service update \
#            aqua_cortex_aqua_cortex_indexer \
#            --env-add LLAMA_MODEL=<new>.gguf --env-add EMBED_DIM=<new-dim>
#    b) Or roll back the llama.cpp server to load the old model (Ultron's call).

# 4. Force a fresh run to confirm the fix.
docker --context home-swarm-manager service scale aqua_cortex_aqua_cortex_indexer=1
sleep 30
docker service logs --tail 50 aqua_cortex_aqua_cortex_indexer
docker --context home-swarm-manager service scale aqua_cortex_aqua_cortex_indexer=0
```

This class of failure was the root cause of the 2026-09-10 daily-triage
flag (kanban `t_f459ce2c` → `t_29c21e9e`): the indexer had been silently
failing daily since 2026-09-05 because the llama.cpp server was loaded
with `qwen2.5-7b-instruct-q4_k_m.gguf` (3584-dim embeddings) instead of
the configured `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf` (which had returned
1536-dim a month earlier). Now the indexer exits with a clear
non-zero code instead of a buried WARNING.

### llama.cpp "Remote RPC server crashed"
```

## Edit 5 — Update Dependencies > llama.cpp (model name)

**old_string:**
```
- **llama.cpp** — `llamacpp` stack, `Qwen2.5-1.5B-Instruct-Q4_K_M`, `APP_EMBEDDING=true`. Lives on a separate `arr-servers` overlay; indexer reaches it via the Traefik-fronted hostname `https://llama.loc.wallacearizona.us`.
```

**new_string:**
```
- **llama.cpp** — `llamacpp` stack. As of 2026-09-10 only `qwen2.5-7b-instruct-q4_k_m.gguf` is loaded (verified via GET /v1/models; 3584-dim embeddings). Note: llama-server does NOT switch models per-request — the `LLAMA_MODEL` field in the indexer's POST body is ignored; the dim returned is always whatever the loaded model exposes. If a proper embedding model is loaded (e.g. `nomic-embed-text-v1.5.Q4_K_M.gguf` → 768-dim), update BOTH `LLAMA_MODEL` and `EMBED_DIM` env on the indexer service in lockstep. Lives on a separate `arr-servers` overlay; indexer reaches it via the Traefik-fronted hostname `https://llama.loc.wallacearizona.us`.
```
# Hermes Memory Cortex

## Overview

Hermes Memory Cortex is the semantic retrieval indexer for the AquaButler documentation subtree. It chunks Markdown, creates 1536-dimensional embeddings through the `embed.loc` service, and writes them to Meilisearch. On 2026-12-29 the deployed stack, service, config, package, and Meili index were renamed from `aqua_cortex` to `hermes_memory_cortex` / Hermes-Memory-Cortex.

## Architecture

- Swarm stack: `hermes_memory_cortex`
- Swarm service: `hermes_memory_cortex_indexer` (compose key `indexer`)
- Schedule: `@daily`, driven by `docker-tools_cronjob`, timezone `America/Phoenix`
- Placement: Home Swarm node `ironman`
- Source: read-only bind mount of the Obsidian vault at `/vault`; indexes `/vault/Homelab/30-AquaButler`
- Embeddings: `https://embed.loc.wallacearizona.us`, model `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf`, dimension 1536
- Search index: `hermes_memory_cortex` at `https://meili.loc.wallacearizona.us`
- Meili key: external Swarm secret `docker-tools-meili-master-key_06dc4e6d`, mounted as `/run/secrets/meili_master_key`
- Memory limit: 2 GiB

## Operation

Deploy the stack from the repository root with the sanctioned wrapper, which checks that the deployer has registry credentials and passes `--with-registry-auth`:

```bash
./deploy/deploy-stack.sh \
  --compose deploy/docker-stack.yml \
  --stack hermes_memory_cortex \
  --context home-swarm-manager
```

The indexer is a scheduled one-shot job, not a continuously running service. `0/1` is the normal post-run Swarm state. To inspect it:

```bash
docker --context home-swarm-manager service ps hermes_memory_cortex_indexer --no-trunc
docker --context home-swarm-manager service inspect hermes_memory_cortex_indexer
```

A successful run writes `/var/lib/aqua_cortex/success_YYYY-MM-DD` on ironman. The marker's `index_count` field is currently read before Meili commits the asynchronous upsert and can be stale; verify the live count from Meili stats instead.

## Configuration

- `hermes_memory_cortex.toml` is the host-side configuration.
- `deploy/docker-stack.yml` supplies the Swarm runtime configuration; `MEILI_INDEX=hermes_memory_cortex` and `MEILI_KEY_FILE=/run/secrets/meili_master_key`.
- The service image is digest-pinned. Update the digest in the compose file when intentionally changing the image; do not copy a stale digest from an earlier deployment.
- The service secret must be the populated versioned secret `docker-tools-meili-master-key_06dc4e6d`, not the legacy `meili_master_key` shell.

## Troubleshooting

### Meili returns 403 on `POST /indexes`

Check the mounted secret length without printing its value. The legacy `meili_master_key` secret mounted as a 0-byte file and caused the December 2026 failures. Compare the service's secret reference with the Meili service's versioned secret; do not dump secret contents. Confirm `GET /health` separately from an authenticated operation, since the health endpoint does not prove the key works.

### Service is `0/1`

That is expected after a successful cron run. Inspect `service ps` for the latest task state and its error. A non-zero exit means the run failed; review task logs on ironman.

### New index has zero documents immediately after starting

The indexer embeds all chunks before its batch upsert. For the 14-file AquaButler subtree, a clean rebuild can take tens of minutes. Wait for the task to finish; then verify `numberOfDocuments`, `isIndexing`, and a live query against the new index. Do not copy documents through Meili's `GET /documents` API to migrate vectors: it omits `_vectors`.

## Dependencies

- Home Docker Swarm and `docker-tools_cronjob`
- Ironman vault NFS mount
- `embed.loc` embedding API
- Meilisearch at `meili.loc`
- External Swarm secret `docker-tools-meili-master-key_06dc4e6d`
- Docker registry credentials at deploy time (`deploy-stack.sh` enforces `--with-registry-auth`)

## See Also

- Canonical service runbook: `Homelab/10-Services/AquaButler/Services/aqua_cortex_indexer.md` (legacy page path; its header records the new identity and rename)
- `deploy/docker-stack.yml`
- `hermes_memory_cortex.toml`

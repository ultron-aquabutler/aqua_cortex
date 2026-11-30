# Wiki patch for AquaButler/aqua_cortex/aqua_cortex.md

**Context:** This is the wiki-update payload for kanban `t_c06914a5`
(Phase 3, Lane A — Grafana panel + schema validation tests), part of
Phase 3 card `t_726dcf79`. The Obsidian vault is bind-mounted READ-ONLY
into the indexer container (`read_only: true` on the vault volume in
`deploy/docker-stack.yml`), so the wiki edit cannot be applied from
inside the indexer task. Per the doc-in-commit protocol, the wiki edit
content is shipped as a sibling file in the same commit so a writer with
vault-write access can apply it (librarian, or Ultron during a roll that
re-mounts the vault RW for one maintenance pass).

**Target page:** `Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex.md`
(vault-relative path — the only host-independent way to reference it;
the vault is NOT a git repo, so there is no commit SHA — cite the
on-disk sha256 instead).

**How to apply:** The edits below are exact `old_string` -> `new_string`
pairs (one per section). Apply with `mcp__obsidian__patch_doc` (preferred)
or with any vault writer. Each block is self-contained.

**What this patches:** Phase 3 of `aqua_cortex` ships two user-facing
surfaces on top of the Phase 2 joined index, both in
`ultron-aquabutler/aqua_cortex` PR #2:

- **Lane A — Grafana panel** (`grafana/aqua_cortex_panel.json`): a
  Grafana export (schemaVersion 39) with one row and three table
  sub-panels (Doc vs Running, Doc Freshness, Recent Activity), read via
  a `marcusolsson-json-datasource` input named `DS_AQUA_CORTEX_JSON`.
- **Lane B — `hermes aqua-cortex` CLI** (`hermes-plugin/hermes_aqua_cortex.py`):
  `query`, `snapshot`, and `ping` subcommands against the existing
  Meilisearch index and the existing llama.cpp server.

This card covers Lane A only. Lane B is card `t_d1803314`; its
acceptance evidence is added by that card's own wiki payload.

**Verification note (2026-11-30):** the panel JSON is validated against
the JSON API datasource's real query contract — the plugin's own upstream
source (`grafana/grafana-json-datasource` v1.3.24) plus an offline
simulation that replays the plugin's exact evaluation path
(`jsonpath-plus` 10.3.0 with `eval: false`, `jsonata` 1.8.x, and the
plugin's own `parseValues` / field-length parity check) against the
committed example snapshot. All three tables resolve real rows
(58 / 74 / 50, field lengths equal within each target). The live
`patroni-monitoring_grafana` service is Grafana **11.4.0** and does
**not** have the JSON API plugin installed, and the snapshot endpoint is
not yet served — so the live dashboard will show "No data" until both are
done, and the import must be re-run for the current revision of the
panel. See Troubleshooting below.

---

## Edit 1 — Overview: record the Phase 3 user-facing surface

**old_string:**
```
**Phase 2 (live-state linker, 2026-08-26)** enriches every indexed chunk with three live-state joins — aqua-swarm service state, local kanban cards (last 30d), and AquaButler-Server commits (last 30d) — and a most-specific `live_state` object. Acceptance verified live: 1785 / 2040 chunks enriched (87.5%).
```

**new_string:**
```
**Phase 2 (live-state linker, 2026-08-26)** enriches every indexed chunk with three live-state joins — aqua-swarm service state, local kanban cards (last 30d), and AquaButler-Server commits (last 30d) — and a most-specific `live_state` object. Acceptance verified live: 1785 / 2040 chunks enriched (87.5%).

**Phase 3 (user-facing surface, 2026-11-29)** puts the joined index in front of operators in two places, without deploying a new service: a Grafana dashboard (`aqua_cortex`, uid `aqua-cortex`) imported into the EXISTING `patroni-monitoring_grafana` on the home swarm, and a `hermes aqua-cortex` terminal subcommand. The Grafana panel is a static read — three table sub-panels (Doc vs Running, Doc Freshness, Recent Activity) fed by a JSON API datasource that points at a snapshot blob. Live streaming is out of scope for v1; the snapshot is regenerated on a schedule.
```

---

## Edit 2 — Operation: add the Grafana panel + CLI section

Insert this section immediately before the `## Configuration` heading, so it sits with the other Operation subsections.

**old_string:**
```
## Configuration

Edit `aqua_cortex.toml` to configure the indexer:
```

**new_string:**
```
### Grafana panel (Phase 3)

The panel ships as `grafana/aqua_cortex_panel.json` in
`ultron-aquabutler/aqua_cortex` (PR #2). It is a Grafana export
(`schemaVersion` 39, uid `aqua-cortex`, title `aqua_cortex`) with one
row and three table sub-panels:

| Sub-panel | Snapshot section | What it shows |
|-----------|------------------|---------------|
| **Doc vs Running** | `doc_vs_running` | Each service's documented / running flags + swarm state |
| **Doc Freshness** | `doc_freshness` | Days since a doc was re-indexed; cells > 30 days go red |
| **Recent Activity** | `recent_activity` | Last 50 indexed chunks, newest first |

Every table target references the single JSON API datasource input
`DS_AQUA_CORTEX_JSON` (`marcusolsson-json-datasource`, `__requires`
`>=1.3.24`). The datasource URL is the base directory that serves the
snapshot; each target appends `/aqua_cortex_snapshot.json` via
`urlPath` and selects its own top-level section through the JSONPath of
its fields (`$.doc_vs_running[*]…`, `$.doc_freshness[*]…`,
`$.recent_activity[*]…`). The plugin has no per-target section key —
field JSONPath is evaluated against the document root, so a root-level
path such as `$.service` resolves to nothing and the table renders
empty.

The full operator recipe — plugin install, datasource creation, the
import envelope, and the read-back acceptance check — is in
`deploy/grafana-import-notes.md` in the repo. Three things about it are
worth knowing before running it:

- `/api/dashboards/import` does **not** accept the bare dashboard JSON.
  It needs an envelope: `{"dashboard": <json>, "inputs": [{"name":
  "DS_AQUA_CORTEX_JSON", "value": "<datasource uid>", "type":
  "datasource"}], "overwrite": true, "folderUid": ""}`. Posting the raw
  panel file returns `{"message":"Dashboard must be set"}` (HTTP 422).
- The JSON API plugin is installable through the Grafana API alone —
  `POST /api/plugins/marcusolsson-json-datasource/install` (HTTP 200).
  This needs no docker-socket access on the node running the container.
  The plugin ships with a valid signature, so no
  `GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS` allowlist is required
  (the live service spec does not set one).
- The upstream plugin repo moved to `grafana/grafana-json-datasource`.
  The **plugin id did not change** — it is still
  `marcusolsson-json-datasource`, which is what the panel references.
- **Pin the plugin to v1.3.24.** The target Grafana is 11.4.0, and every
  later release declares a `grafanaDependency` it cannot satisfy —
  1.3.25–1.3.27 need `>= 11.6.0`, 1.3.28 needs `>= 12.0.0`, and 1.4.x
  needs `>= 12.0.0-0`. Grafana refuses to load a plugin whose
  dependency is unmet, so installing "latest" downloads a plugin that
  never loads. 1.3.25–1.3.27 additionally ship a JSONata regression
  (`jsonata` 2.x returns a Promise the plugin does not await, so the
  `age_days` column renders as `[object Promise]` — upstream issue
  #540); 1.3.24 pins `jsonata ^1.8.x`, whose `evaluate()` is
  synchronous.
- The `Doc Freshness` table computes an `age_days` column (JSONata) so
  the "older than 30 days" rule can be expressed as a threshold on a
  number. A threshold on the raw timestamp cannot express a rolling
  30-day window.

The Grafana API is reachable from inside the home-swarm overlay as
`http://patroni-monitoring_grafana:3000`. The public hostname
`https://grafana.loc.wallacearizona.us` is fronted by authentik and
redirects unauthenticated callers, so a plain `curl` against it will
not reach the API. A one-off swarm service on the `traefik_proxy`
overlay is the reliable way in from an operator terminal:

```bash
docker --context home-swarm-manager service create --name gf-probe \
  --network traefik_proxy --restart-condition=none --replicas 1 \
  curlimages/curl:8.11.1 -s http://patroni-monitoring_grafana:3000/api/health
docker --context home-swarm-manager service logs gf-probe
docker --context home-swarm-manager service rm gf-probe
```

`traefik_proxy` is a swarm-scoped overlay and is **not** manually
attachable — `docker run --network traefik_proxy` fails with
`network traefik_proxy not manually attachable`. Use `service create`.
Note also that `docker service exec` does not exist in Docker 29.9.3 on
the home swarm, and the manager context cannot `docker exec` into a
container running on another node.

### `hermes aqua-cortex` CLI (Phase 3)

The CLI is the terminal counterpart to the panel — same index, same
snapshot shape, no new service and no new model. It uses the EXISTING
Meilisearch index (`aqua_cortex`) and the EXISTING llama.cpp chat
endpoint on the home swarm.

```bash
install -m 0755 hermes-plugin/hermes_aqua_cortex.py ~/.local/bin/hermes-aqua-cortex

hermes aqua-cortex ping      # verify Meilisearch + llama.cpp reachability
hermes aqua-cortex query "what is the mosquitto cluster topology"
hermes aqua-cortex snapshot > /tmp/aqua_cortex_snapshot.json
```

`query` prints an answer followed by a `Sources:` block citing the
documents it used:

```
<answer text>

Sources:
  - <doc_path>#<section_anchor>
  - kanban:t_<hex>
  - swarm:<service>=<state>
```

`hermes aqua-cortex snapshot` emits the same blob the Grafana panel
consumes, so the panel datasource and the CLI share one artifact.

Env overrides (defaults come from the same `aqua_cortex.toml` the
indexer and linker use):
`HERMES_AQUA_CORTEX_MEILI_URL`, `_MEILI_INDEX`, `_MEILI_KEY_FILE`,
`_LLAMA_URL`, `_LLAMA_MODEL`, `_LLAMA_API_KEY`, `_TOP_K`, `_TIMEOUT_S`,
`_VERIFY_TLS=0`.

## Configuration

Edit `aqua_cortex.toml` to configure the indexer:
```

---

## Edit 3 — Troubleshooting: add the Phase 3 failure modes

**old_string:**
```
## Dependencies

- **Meilisearch** — `docker-tools` stack, v1.12.8+, `vectorStore` experimental flag enabled
```

**new_string:**
```
### Grafana panel shows "No data" after import

The dashboard imported successfully but the tables are empty. Two
independent causes, both expected before the Phase 3 rollout finishes:

1. **The JSON API datasource does not exist.** The import succeeds even
   when the datasource is missing — the panels are left pointing at a
   uid that resolves to nothing. Create it first:
   `POST /api/datasources` with
   `{"name":"aqua_cortex_json","type":"marcusolsson-json-datasource","uid":"aqua-cortex-json","access":"proxy","url":"http://<snapshot-host>/aqua_cortex_snapshot.json"}`,
   then re-import with `overwrite: true`.
2. **The snapshot endpoint is unreachable from the Grafana container.**
   The datasource URL must resolve inside the home-swarm overlay. Until
   the snapshot blob is served, "No data" is the expected state for v1.

Check the plugin first — `GET /api/plugins/marcusolsson-json-datasource/settings`
returns HTTP 404 with `{"message":"Plugin not found, ..."}` when it is
absent. Install with `POST /api/plugins/marcusolsson-json-datasource/install`.

### Grafana import returns 422 "Dashboard must be set"

The bare dashboard JSON was POSTed to `/api/dashboards/import`. That
endpoint requires the envelope described in the import notes. Note that
`/api/dashboards/db` is not an alternative for this export shape — it
rejects it with HTTP 400 `{"message":"bad request data"}`.

### "Temporary failure in name resolution" on meili.loc from the CLI

`aqua_cortex.toml` points at the overlay VIP
`http://docker-tools_meilisearch:7700`. From outside the swarm overlay
(operator terminal, CI) set
`HERMES_AQUA_CORTEX_MEILI_URL=https://meili.loc.wallacearizona.us`.

### "embedding endpoint returned empty vector"

llama.cpp is down. `hermes aqua-cortex ping` confirms both endpoints
(Meilisearch doc count and the llama.cpp embedding dimension).

### CLI answer looks degenerate

Qwen2.5-1.5B occasionally loops. The CLI auto-falls back to an
extractive answer and still emits the `Sources:` block. No action
needed.

## Dependencies

- **Meilisearch** — `docker-tools` stack, v1.12.8+, `vectorStore` experimental flag enabled
```

---

## Edit 4 — See Also: link the Phase 3 sources

**old_string:**
```
- Repo: https://github.com/ultron-aquabutler/aqua_cortex
- PR adding Phase 2: https://github.com/ultron-aquabutler/aqua_cortex/pull/1
```

**new_string:**
```
- Repo: https://github.com/ultron-aquabutler/aqua_cortex
- PR adding Phase 2: https://github.com/ultron-aquabutler/aqua_cortex/pull/1
- PR adding Phase 3: https://github.com/ultron-aquabutler/aqua_cortex/pull/2
- Phase 3 Grafana panel + CLI: https://github.com/ultron-aquabutler/aqua_cortex/blob/feature/phase3-grafana-cli/README.md
- Grafana import recipe: https://github.com/ultron-aquabutler/aqua_cortex/blob/feature/phase3-grafana-cli/deploy/grafana-import-notes.md
- Grafana service: `patroni-monitoring_grafana` (home swarm, Grafana 11.4.0, task runs on hulk.loc)
- Plan doc: kanban t_746a105f — Phase 3 card t_726dcf79 — Lane A card t_c06914a5 — Lane B card t_d1803314
```

---

## Verification after applying

Per the doc-in-commit rule, the writer must confirm the round-trip:

```bash
mcp__obsidian__write_doc   <vault-relative path>  "<marker>"
mcp__obsidian__read_doc    <same path>            # byte-identical read-back
mcp__obsidian__search_vault <marker>              # content hit
```

`search_vault` greps **content**, not filenames — search for a
distinctive substring from the new text, not the filename.

For the on-disk sha256, use the path for the host you are running on:

```bash
# on hulk / wolverine / thor / ironman / groot / deadpool
sha256sum "/mnt/shared-appdata/obsidian/Obsidian Vault/Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex.md"
# on hermes (ro NFS4 read mount; /mnt/shared-appdata does not exist there)
sha256sum "/mnt/Stor1/nfs_appdata/obsidian/Obsidian Vault/Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex.md"
```

Never on hermes: `/mnt/Stor1/appdata/obsidian/Obsidian Vault` — that is
a 7-file local ext4 ghost, not the live 19,380-file export.

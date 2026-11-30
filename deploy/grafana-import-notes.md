# Importing the aqua_cortex Grafana panel

The panel is shipped as `grafana/aqua_cortex_panel.json`. It extends the
existing `patroni-monitoring_grafana` service on the home swarm
(`https://grafana.loc.wallacearizona.us`). No new Grafana service.

**Target Grafana:** 11.4.0 (the same version as the live
`patroni-monitoring_grafana` container). Verified 2026-11-30 against the
live container on `hulk.loc`.

> **Read this before you install the plugin.** The plugin version matters.
> Only **v1.3.24** works on Grafana 11.4.0 — see
> [Plugin version](#1-the-marcusolsson-json-datasource-plugin) below. The
> panel's `age_days` column additionally depends on a JSONata fix that
> only landed in the 1.3.x line.

## How the panel reads the snapshot

The plugin (`marcusolsson-json-datasource`) is **not** a generic
"point at a JSON file" reader — its query model is narrow, and a target
that Grafana accepts can still make the plugin render **zero rows**.
Three facts drive the whole configuration:

1. **The plugin has no per-target section key.** Its query model
   (`JsonApiQuery`) accepts only `fields`, `method`, `urlPath`,
   `queryParams`, `params`, `headers`, `body` and `cacheDurationSeconds`.
   There is no `path` key. Grafana stores the target JSON verbatim and
   hands it to the plugin, so an unknown key is **silently ignored**.
2. **A field's `jsonPath` is evaluated against the root of the fetched
   document** — not against a section. The snapshot root holds sections
   (`counts`, `doc_freshness`, `doc_vs_running`, `generated_at`, `index`,
   `recent_activity`), not rows. So the section has to be selected
   *inside* the path: `$.doc_freshness[*].service`, not `$.service`.
   `$.service` resolves to nothing and the table renders empty.
3. **`urlPath` is appended to the datasource's base URL**
   (`req.url = this.baseUrl + path`). So the **datasource URL is the
   base directory** that serves the snapshot, and the panel supplies the
   file name in each target's `urlPath`
   (`/aqua_cortex_snapshot.json`).

All three tables read the **same** snapshot document; they differ only
in which section their field paths select.

## Prerequisites

### 1. The `marcusolsson-json-datasource` plugin

The panel needs the **JSON API** datasource plugin
(`pluginId: marcusolsson-json-datasource`). Check whether it is present:

```bash
curl -sS -u "$GRAFANA_USER:$GRAFANA_PASS" \
  "$GRAFANA_URL/api/plugins/marcusolsson-json-datasource/settings"
```

If it is missing (`{"message":"Plugin not found, ..."}`, HTTP 404),
install it **through the Grafana API** — this needs no docker-socket
access on the node that runs the container:

```bash
curl -sS -u "$GRAFANA_USER:$GRAFANA_PASS" -X POST \
  "$GRAFANA_URL/api/plugins/marcusolsson-json-datasource/install" \
  -H 'Content-Type: application/json' -d '{}'
```

Expected response: `HTTP=200`. Grafana downloads the plugin into
`/var/lib/grafana/plugins/` (a bind mount, so it survives a restart)
and loads it.

#### Pin the version: use v1.3.24

**Install v1.3.24.** Check what you got:

```bash
curl -sS -u "$GRAFANA_USER:$GRAFANA_PASS" \
  "$GRAFANA_URL/api/plugins/marcusolsson-json-datasource/settings" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("info",{}).get("version"))'
```

There are two independent reasons 1.3.24 is the right pin on Grafana
11.4.0, and both are load-bearing:

* **Grafana compatibility.** Each release declares its own
  `grafanaDependency`. Verified from the upstream `plugin.json` at every
  relevant tag:

  | plugin | `grafanaDependency` | loads on 11.4.0? |
  |---|---|---|
  | 1.3.24 | `>=8.5.13` | **yes** |
  | 1.3.25, 1.3.26, 1.3.27 | `>=11.6.0` | no |
  | 1.3.28 | `>=12.0.0` | no |
  | 1.4.x | `>=12.0.0-0` | no |

  Grafana refuses to load a plugin whose `grafanaDependency` is not
  satisfied, so a plain `POST /api/plugins/.../install` that resolves to
  the newest release will download a plugin that never loads. Install
  **v1.3.24** explicitly.
* **The JSONata regression.** The `age_days` column is computed by a
  JSONata expression, and the plugin evaluates it with
  `expression.evaluate(...)`. Releases 1.3.25–1.3.27 depend on
  `jsonata` 2.x, whose `evaluate()` returns a **Promise**; the plugin
  does not `await` it, so the column renders as `[object Promise]`
  (upstream issue #540). 1.3.24 pins `jsonata ^1.8.x`, whose `evaluate()`
  is synchronous. 1.4.x fixed the `await`, but 1.4.x needs Grafana 12.

If the API route does not offer a specific version, the equivalent
in-container command is `grafana cli plugins install
marcusolsson-json-datasource` (use **`grafana cli`**, not the deprecated
standalone binary). That path needs access to the node running the
container, which the home-swarm manager context does not provide on
Docker 29.9.3 — `docker service exec` does not exist in that version.

Other notes on the plugin:

* The upstream repository moved. The release assets now live under
  `github.com/grafana/grafana-json-datasource` (the old
  `marcusolsson/grafana-json-datasource` URL redirects). The **plugin id
  did not change** — it is still `marcusolsson-json-datasource`, which is
  what the panel JSON and `__inputs` reference.
* No unsigned-plugin allowlist is needed. The plugin ships with a valid
  signature (`signature=valid` in `/api/plugins`), so Grafana loads it
  without `GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS`. This matters
  because the live service spec does **not** set that variable.
* The plugin is in maintenance mode upstream; the JSON API plugin is
  still the right tool for a static snapshot.

### 2. The aqua_cortex snapshot must be reachable

The datasource URL must point at a directory from which the Grafana
container can fetch the snapshot file. Two viable patterns:

**Pattern A — point at the cortex snapshot endpoint over HTTP**
The CLI ships a `snapshot` subcommand; for v1 the cleanest version is to
run it on a cron and write to a static file, then serve that file over
the `docker-tools` overlay (e.g. via an `nginx` sidecar or an
`aqua_cortex_api` Swarm service — see "Future work" below).

The Grafana JSON datasource URL becomes the **base directory**, e.g.
`http://<snapshot-host>/aqua_cortex`. The panel's targets append
`/aqua_cortex_snapshot.json` to it, so the container fetches
`http://<snapshot-host>/aqua_cortex/aqua_cortex_snapshot.json`.

**Pattern B — use the committed example snapshot for now**
The repo ships `grafana/aqua_cortex_snapshot.example.json` (a real
snapshot generated against the live AquaButler corpus on 2026-08-26).
Host it anywhere Grafana can reach, or import it directly as a
reference while you wire up Pattern A.

## Creating the datasource

The dashboard's `__inputs` declares one datasource input,
`DS_AQUA_CORTEX_JSON`. **Create the datasource before importing** —
Grafana will accept the import either way, but if the datasource does
not exist the panels are left pointing at a uid that resolves to
nothing, and the operator has to fix them by hand afterwards.

```bash
GRAFANA_URL="http://patroni-monitoring_grafana:3000"   # see "Talking to the live API" below
GRAFANA_USER="admin"
GRAFANA_PASS="<from docker secret grafana_admin_password>"

curl -sS -u "$GRAFANA_USER:$GRAFANA_PASS" -X POST "$GRAFANA_URL/api/datasources" \
  -H "Content-Type: application/json" \
  -d '{
        "name": "aqua_cortex_json",
        "type": "marcusolsson-json-datasource",
        "uid": "aqua-cortex-json",
        "access": "proxy",
        "url": "http://<snapshot-host>/aqua_cortex"
      }'
```

Expected response: `HTTP=200` with `"message":"Datasource added"` and
`"uid":"aqua-cortex-json"`.

Note the URL: it is the **base directory**, not the snapshot file. The
file name comes from each target's `urlPath`.

## Import

`/api/dashboards/import` does **not** accept the raw dashboard JSON. It
requires an envelope of the form `{"dashboard": <json>, "inputs": [...],
"overwrite": true, "folderUid": ""}`. Posting the bare panel file returns:

```
{"message":"Dashboard must be set"}
HTTP=422
```

Build the envelope and POST it:

```bash
# From the repo root
python3 - <<'PY' > /tmp/aqua_cortex_import_payload.json
import json, pathlib
panel = json.loads(pathlib.Path("grafana/aqua_cortex_panel.json").read_text())
print(json.dumps({
    "dashboard": panel,
    "inputs": [{
        "name": "DS_AQUA_CORTEX_JSON",
        "value": "aqua-cortex-json",     # the datasource uid created above
        "type": "datasource",
    }],
    "overwrite": True,
    "folderUid": "",
}))
PY

curl -sS -u "$GRAFANA_USER:$GRAFANA_PASS" -X POST "$GRAFANA_URL/api/dashboards/import" \
  -H "Content-Type: application/json" \
  --data-binary @/tmp/aqua_cortex_import_payload.json
```

Expected response: `HTTP=200` with `"imported":true`,
`"uid":"aqua-cortex"`, `"importedUrl":"/d/aqua-cortex/aqua_cortex"`.

(`/api/dashboards/db` is **not** an alternative for this file — it
rejects the export shape with `HTTP=400 {"message":"bad request data"}`.)

### Or, in the Grafana UI

1. Dashboards → New → Import
2. Upload `grafana/aqua_cortex_panel.json`
3. When prompted for the JSON API datasource, either pick an existing
   one or create a new one pointing at the snapshot URL.
4. Finish; the dashboard lands as **aqua_cortex** (uid `aqua-cortex`).

The UI path handles the `__inputs` substitution for you; the API path
above does it explicitly.

## Talking to the live API

`https://grafana.loc.wallacearizona.us` is fronted by authentik and
redirects unauthenticated callers to a login flow, so a plain `curl`
against that hostname will not reach the Grafana API.

Set the API base URL once, then use it for every call below:

```bash
GRAFANA_URL="http://patroni-monitoring_grafana:3000"   # overlay DNS, see below
GRAFANA_USER="admin"
GRAFANA_PASS="<from docker secret grafana_admin_password>"
```

The service name `patroni-monitoring_grafana` resolves **inside the
home-swarm overlay**, not from an operator terminal on the LAN. Two
ways to reach it:

**From a one-off swarm service on the `traefik_proxy` overlay** —
the Grafana container can resolve the service by name this way. Verified
against the live container (HTTP 200, Grafana 11.4.0):

```bash
docker --context home-swarm-manager service create --name gf-probe \
  --network traefik_proxy --restart-condition=none --replicas 1 \
  curlimages/curl:8.11.1 -s http://patroni-monitoring_grafana:3000/api/health

docker --context home-swarm-manager service logs gf-probe
docker --context home-swarm-manager service rm gf-probe
```

`traefik_proxy` is a swarm-scoped overlay and is **not** manually
attachable — `docker run --network traefik_proxy` fails with
`network traefik_proxy not manually attachable`. Use `service create`,
which attaches as a swarm service.

**From a host already on the overlay** (e.g. a container in the same
swarm, or `thor.loc.wallacearizona.us` with a shell on the overlay
network) — `curl http://patroni-monitoring_grafana:3000/api/health`.

**From an operator terminal on the LAN** — use the authenticated
Traefik hostname instead: `https://grafana.loc.wallacearizona.us`, with
a browser session for the UI, or an authentik-issued bearer token for
the API.

Note that `docker --context home-swarm-manager service exec` does **not**
exist in Docker 29.9.3, and the manager context cannot `docker exec`
into a container running on another node (`No such container`). The
Grafana API route avoids both problems.

The admin password is the `grafana_admin_password` docker secret on the
home swarm. Do not paste it into a shell history or a ticket — read it
from the secret and use an environment variable.

## Acceptance

After import, the panel renders three sub-panels:

* **Doc vs Running** — table of services with documented/running flags.
* **Doc Freshness** — table of doc paths with their indexed_at and a
  computed `age_days` column; cells highlight red once `age_days > 30`.
* **Recent Activity** — last 50 indexed events (when / source / summary).

Verify the import landed by reading the dashboard back:

```bash
curl -sS -u "$GRAFANA_USER:$GRAFANA_PASS" "$GRAFANA_URL/api/dashboards/uid/aqua-cortex"
```

The read-back must show `uid=aqua-cortex`, `schemaVersion=39`, exactly
one `row` panel, three `table` panels titled `Doc vs Running`,
`Doc Freshness`, `Recent Activity`, and each table target carrying
`datasource.uid` = the created datasource uid with
`datasource.type` = `marcusolsson-json-datasource`.

**Also check the targets read back the way the plugin expects.** A
dashboard can import cleanly and still render three empty tables if a
target's field paths address the document root instead of a section:

```bash
curl -sS -u "$GRAFANA_USER:$GRAFANA_PASS" \
  "$GRAFANA_URL/api/dashboards/uid/aqua-cortex" \
  | python3 -c '
import json, sys
d = json.load(sys.stdin)["dashboard"]
for p in d["panels"]:
    if p.get("type") != "table":
        continue
    for t in p.get("targets", []):
        print(p["title"], "|", t.get("urlPath"), "|",
              [f.get("jsonPath") for f in t.get("fields", [])])
'
```

Each field path must read `$.<section>[*].<field>` — e.g.
`$.doc_freshness[*].service`. A path like `$.service` resolves to
nothing and the table renders empty. `tests/test_panel_json.py` asserts
all of this against the committed example snapshot, so
`python3 -m unittest tests.test_panel_json -v` is the fast local check.

If the datasource is empty / unreachable, panels will show "No data"
until the snapshot endpoint is reachable. That is fine for v1.

## Troubleshooting

### The tables are empty but the import succeeded

Most likely a field path addressing the document root instead of a
section, or a plugin whose `grafanaDependency` is unsatisfied (it
downloads but never loads). Check both:

```bash
# 1. plugin present and loadable?
curl -sS -u "$GRAFANA_USER:$GRAFANA_PASS" \
  "$GRAFANA_URL/api/plugins/marcusolsson-json-datasource/settings"

# 2. field paths section-scoped? (see the read-back snippet above)
```

### The `age_days` column shows `[object Promise]`

The installed plugin is 1.3.25–1.3.27 (the JSONata regression, upstream
issue #540). Downgrade to **v1.3.24**.

### The datasource URL 404s

The datasource URL is the base **directory**; the panel appends
`/aqua_cortex_snapshot.json`. If you set the datasource URL to the file
itself, the plugin requests
`<file>/aqua_cortex_snapshot.json` and gets a 404.

## Cluster isolation

The panel reads only. No writes to Meilisearch, Obsidian, kanban DB,
or the Aqua swarm. The Grafana container already runs on the home
swarm and is wired to the same Traefik overlay as the cortex snapshot
host.

## Future work (out of v1 scope)

* **Live JSON API service** — replace the static snapshot file with a
  long-running `aqua_cortex_api` Swarm service that emits the snapshot
  over HTTP on demand (and supports parameterized filters). Until then,
  the cron-driven file approach is sufficient.
* **Streamed updates** — Grafana Live / WebSocket for sub-30m freshness.
* **Per-card drill-down** — clicking a `kanban:t_<hex>` row opens the
  kanban card in the homelab web UI.

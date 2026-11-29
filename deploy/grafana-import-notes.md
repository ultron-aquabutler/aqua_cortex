# Importing the aqua_cortex Grafana panel

The panel is shipped as `grafana/aqua_cortex_panel.json`. It extends the
existing `patroni-monitoring_grafana` service on the home swarm
(`https://grafana.loc.wallacearizona.us`). No new Grafana service.

Every command below was executed against a real Grafana **11.4.0** (the
same version as `patroni-monitoring_grafana`) and against the live
`patroni-monitoring_grafana` container on the home swarm. Verified
2026-11-29.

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

Notes on this:

* The upstream repository moved. The release assets now live under
  `github.com/grafana/grafana-json-datasource` (the old
  `marcusolsson/grafana-json-datasource` URL redirects). The **plugin id
  did not change** — it is still `marcusolsson-json-datasource`, which is
  what the panel JSON and `__inputs` reference.
* No unsigned-plugin allowlist is needed. The plugin ships with a valid
  signature (`signature=valid` in `/api/plugins`), so Grafana loads it
  without `GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS`. This matters
  because the live service spec does **not** set that variable.
* Installed version at time of writing: **v1.4.5**. The panel's
  `__requires` declares `>=1.3.0`.

If the API route is unavailable, the equivalent in-container command is
`grafana cli plugins install marcusolsson-json-datasource` (use
**`grafana cli`**, not the deprecated standalone `grafana-cli` binary).
That path needs docker access to the node running the container, which
the home-swarm manager context does not provide on Docker 29.9.3 —
`docker service exec` does not exist in that version.

### 2. The aqua_cortex snapshot must be reachable

The datasource URL must point at a snapshot JSON blob that the Grafana
container can fetch. Two viable patterns:

**Pattern A — point at the cortex snapshot endpoint over HTTP**
The CLI ships a `snapshot` subcommand; for v1 the cleanest version is to
run it on a cron and write to a static file, then serve that file over
the `docker-tools` overlay (e.g. via an `nginx` sidecar or an
`aqua_cortex_api` Swarm service — see "Future work" below).

The Grafana JSON datasource URL becomes something like
`http://<snapshot-host>/aqua_cortex_snapshot.json`. Each panel target
reads one top-level section of that document via the JSON API plugin's
`path` field: `doc_vs_running`, `doc_freshness`, `recent_activity`.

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
        "url": "http://<snapshot-host>/aqua_cortex_snapshot.json"
      }'
```

Expected response: `HTTP=200` with `"message":"Datasource added"` and
`"uid":"aqua-cortex-json"`.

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

**From a one-off swarm service on the `traefik_proxy` overlay** — the
Grafana container can resolve the service by name this way. Verified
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

Note: `docker --context home-swarm-manager service exec` does **not**
exist in Docker 29.9.3, and the manager context cannot `docker exec`
into a container running on another node (`No such container`). The
Grafana API route avoids both problems.

The admin password is the `grafana_admin_password` docker secret on the
home swarm. Do not paste it into a shell history or a ticket — read it
from the secret and use an environment variable.

## Acceptance

After import, the panel renders three sub-panels:

* **Doc vs Running** — table of services with documented/running flags.
* **Doc Freshness** — table of doc paths with their indexed_at; cells
  highlight red for docs older than 30 days.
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

If the datasource is empty / unreachable, panels will show "No data"
until the snapshot endpoint is reachable. That is fine for v1.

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

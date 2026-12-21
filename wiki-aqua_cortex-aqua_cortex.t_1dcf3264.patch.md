# Wiki patch for AquaButler/aqua_cortex/aqua_cortex.md

**Context:** This is the wiki-update payload for kanban `t_1dcf3264`
(Phase 3 publish + live install + README correction). Per the doc-in-commit
protocol, the wiki edit ships in the same commit as the code change it
documents.

**Target page:** `Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex.md`
(vault-relative path — the vault is NOT a git repo, so there is no commit
SHA to cite).

**Status:** **already applied to the live vault on 2026-12-21** by Friday via
`mcp__obsidian__patch_doc` (three surgical patches, verified: 47961 -> 48938
-> 49276 -> 51434 bytes). This file is the durable record of what was
applied, in case the vault is ever rolled back or the page is reconciled
from the repo.

**What it documents:** that the Phase 3 plugin is now published and installed
live, that the install requires a `--ref` pin, that `hermes --help` does not
list plugin commands, that `ping` has its own exit code `1`, and — stated
plainly — that a live authenticated query is still unproven because the
Meilisearch master key is not reachable from the operator host.

---

## Patch 1 — `## Operation` → Phase 3 install block (corrected install form)

**old_string**

```
```bash
hermes plugins install https://github.com/ultron-aquabutler/aqua_cortex.git/hermes-plugin
hermes plugins enable aqua-cortex
hermes aqua-cortex --help
```

`hermes plugins install` copies the directory to `~/.hermes/plugins/hermes-plugin/`; `hermes plugins enable aqua-cortex` adds it to the enabled allow-list. The plugin directory name must not start with `_` — Hermes skips underscore-prefixed plugin directories during discovery. The plugin is self-contained (it does not import the `cortex` package), so it keeps working from `~/.hermes/plugins/`.
```

**new_string**

```
```bash
hermes plugins install https://github.com/ultron-aquabutler/aqua_cortex.git/hermes-plugin \
  --ref 932a41dbf60417b8c38091f730b5e5a94ab9601d --yes-deps
hermes plugins enable aqua-cortex
hermes aqua-cortex --help
```

The `--ref` pin is required: the `hermes-plugin/` subdirectory does not exist on `master`, so an unpinned install fails with "Plugin subdirectory 'hermes-plugin' does not exist in the repository." If the installing agent has `GIT_NO_LAZY_FETCH=1` set, add `GIT_NO_LAZY_FETCH=0` — Hermes installs plugins with a `--filter=blob:none` partial clone and the pinned checkout needs a lazy blob fetch.

`hermes plugins install` copies the directory to `~/.hermes/profiles/<profile>/plugins/aqua-cortex/` (under the active profile's `HERMES_HOME`, not the global `~/.hermes/plugins/`); `hermes plugins enable aqua-cortex` adds it to the enabled allow-list. The plugin directory name must not start with `_` — Hermes skips underscore-prefixed plugin directories during discovery. The plugin is self-contained (it does not import the `cortex` package), so it keeps working from the profile plugins directory.

**`hermes --help` does not list `aqua-cortex`.** Hermes defers plugin CLI discovery until it sees an unknown first argument (`_plugin_cli_discovery_needed` in `hermes_cli/main.py`), so a bare `hermes --help` skips plugin loading entirely. `hermes aqua-cortex --help` is the check that proves registration — a bundled plugin with a registered CLI command (`photon`) is equally absent from the top-level help.
```

---

## Patch 2 — `## Operation` → Phase 3 "Use" block (exit codes)

**old_string**

```
hermes aqua-cortex ping         # Meilisearch + embedding + chat health
```
```

**new_string**

```
hermes aqua-cortex ping         # Meilisearch + embedding + chat health
```

**Exit codes:** `0` healthy, `1` (`ping` only — one or more of Meilisearch / embedding / chat failed; the failing check prints `FAIL (<reason>)`), `2` no matching context, `3` degraded (lexical-only search or extractive answer — see the stderr `WARNING`). The `1` is returned by `ping` alone; `query` and `snapshot` never return it.
```

---

## Patch 3 — `## Verification Record` → new `t_1dcf3264` section

**old_string**

```
### 2026-12-21 — Phase 3 `hermes aqua-cortex` CLI plugin: role split, real Hermes registration, loud degradation (kanban `t_c61cae74`)
```

**new_string**

```
### 2026-12-21 — Phase 3 publish + live install (kanban `t_1dcf3264`)

- **Published.** The verified Phase 3 commit `932a41dbf60417b8c38091f730b5e5a94ab9601d` is pushed to `origin/feature/phase3-grafana-cli-v2` in `ultron-aquabutler/aqua_cortex`. The original `feature/phase3-grafana-cli` remote branch remains at stale `fa36ead`; it was NOT force-pushed (the approvals guard refuses force-pushes, and the histories diverged). `origin/master` still has no `hermes-plugin/` directory, so **an unpinned install cannot work** — pin `--ref` to the commit that carries the plugin.
- **Plugin installed and enabled** in the `friday` Hermes profile: `~/.hermes/profiles/friday/plugins/aqua-cortex/`, manifest version `0.2.0`, `.install-metadata.json` records `"pinned": true` at revision `932a41db…`. The installed files are byte-identical to the repo source. `hermes plugins list` reports `aqua-cortex 0.2.0 enabled git pinned@932a41db`.
- **Registration proven by `hermes aqua-cortex --help`**, which prints the `{query,snapshot,ping}` subcommand tree. `hermes --help` does NOT list it — see the note in the install section above; this is Hermes' deferred plugin discovery, not a plugin defect.
- **Live query NOT yet proven.** `hermes aqua-cortex ping` exits `1` with `no Meilisearch master key available` on the operator host: the key is the home-swarm Docker secret rendered from Infisical into the Meilisearch container, and it is not mounted on the operator host. No sanctioned local source carries a MEILI key (no fleet agent-vault slot, the broker at `10.0.10.60:14321` returns 401, the global `.env` has no Infisical universal-auth credentials). The credential was not extracted, copied, or printed. Authenticated live query remains an open item pending the key.
- **Install requires `GIT_NO_LAZY_FETCH=0`** when the installing agent sets that variable (Hermes' own tool-spawn hardening sets it): the plugin installer uses a `--filter=blob:none` partial clone, and checking out the pinned revision needs a lazy blob fetch that the variable forbids. Without the override the install fails at `git checkout --detach` with "lazy fetching disabled".

### 2026-12-21 — Phase 3 `hermes aqua-cortex` CLI plugin: role split, real Hermes registration, loud degradation (kanban `t_c61cae74`)
```

---

## Re-apply hazard

All three edits are already applied to the live page. Re-applying this
payload to the current live page will **duplicate** content: each
`old_string` no longer occurs, so a naive applier either errors out or, if
it force-inserts, double-writes the blocks. Treat this file as a durable
record, not as a script to run.

Verify with markers, not by re-applying:

| Marker | Expected |
|---|---|
| `--ref 932a41dbf60417b8c38091f730b5e5a94ab9601d` | present |
| `~/.hermes/profiles/<profile>/plugins/aqua-cortex/` | present |
| ``hermes --help` does not list `aqua-cortex` `` | present |
| `GIT_NO_LAZY_FETCH=0` | present |
| `` `1` (`ping` only `` | present |
| `kanban `t_1dcf3264`` | present |
| `feature/phase3-grafana-cli-v2` | present |
| `Live query NOT yet proven` | present |
| `copies the directory to `~/.hermes/plugins/hermes-plugin/`` | **absent** (superseded) |

Live page byte count after these patches: **51434**.

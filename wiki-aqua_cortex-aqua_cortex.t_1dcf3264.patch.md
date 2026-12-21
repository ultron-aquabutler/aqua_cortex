# Wiki patch for AquaButler/aqua_cortex/aqua_cortex.md

**Context:** This is the wiki-update payload for kanban `t_1dcf3264`
(Phase 3 publish + live install + README correction). Per the doc-in-commit
protocol, the wiki edit ships in the same commit as the code change it
documents.

**Target page:** `Homelab/10-Services/AquaButler/aqua_cortex/aqua_cortex.md`
(vault-relative path — the vault is NOT a git repo, so there is no commit
SHA to cite).

**Status:** **fully applied to the live vault on 2026-12-21** by Friday via
`mcp__obsidian__patch_doc`. Eight patches in three rounds, each verified by
reading the page back through `mcp__obsidian__read_doc`:

| Round | Patches | MCP-reported size |
|---|---|---|
| 1 (publish + install) | 3 | 47961 → 48938 → 49276 → 51434 bytes |
| 2 (live proof + SHA correction) | 3 | 52926 → 53362 → 53731 → 53891 bytes |
| 3 (head-vs-pin wording) | 2 | 53891 → 53926 → 53926 bytes |

Round 3 is a wording fix, not a functional one: round 2 described
`6468fc7` as "the published head" of the branch, which became false the
moment the documentation commit `19eee1f` was pushed on top of it. The
install itself was never affected — the `--ref` pin is an immutable SHA and
stays valid whether or not it is the branch head. The wording now says "a
published commit on", which is stable as the branch advances. Both
occurrences were corrected: the `## Operation` install block and the
`## Verification Record` Published bullet.

The live page after round 3 is 635 lines (MCP-reported 53926 bytes).

**What it documents:** that the Phase 3 plugin is published (PR #9), installed
and enabled in the `friday` profile, that the install requires a `--ref` pin
to an immutable commit SHA, that `hermes --help` does not list plugin
commands, that `ping` has its own exit code `1`, that the live authenticated
query IS proven, and — as a real operator trap — that the config fallback
can point Meilisearch at a swarm-internal hostname that does not resolve off
the swarm.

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

## Patch 4 — `## Operation` → install block (`--ref` pin corrected to the published revision)

Round 2. The round-1 pin (`932a41d`) was the commit reviewed by
`t_d1803314`, but the revision that is actually **published, installed and
live-verified** is `6468fc7` — a published commit on
`feature/phase3-grafana-cli-v2`. The plugin code is byte-identical between
the two (only the plugin README changed), so the pin was documentation drift,
not a functional defect. Corrected here so a reader who follows the page
installs the exact revision this page verified.

> **Superseded in part by Patch 8.** The `new_string` below still says
> "the published head of", which was true when round 2 applied but became
> false once commit `19eee1f` was pushed on top of `6468fc7`. Patch 8
> corrects that one phrase. The `--ref` pin itself (`6468fc7`) is unchanged
> and remains valid.

**old_string**

```
hermes plugins install https://github.com/ultron-aquabutler/aqua_cortex.git/hermes-plugin \
  --ref 932a41dbf60417b8c38091f730b5e5a94ab9601d --yes-deps
hermes plugins enable aqua-cortex
hermes aqua-cortex --help
```

The `--ref` pin is required: the `hermes-plugin/` subdirectory does not exist on `master`, so an unpinned install fails with "Plugin subdirectory 'hermes-plugin' does not exist in the repository." If the installing agent has `GIT_NO_LAZY_FETCH=1` set, add `GIT_NO_LAZY_FETCH=0` — Hermes installs plugins with a `--filter=blob:none` partial clone and the pinned checkout needs a lazy blob fetch.
```

**new_string**

```
hermes plugins install https://github.com/ultron-aquabutler/aqua_cortex.git/hermes-plugin \
  --ref 6468fc7edce02eb83baf429b71b15be9d2487f37 --yes-deps
hermes plugins enable aqua-cortex
hermes aqua-cortex --help
```

The `--ref` pin is required: the `hermes-plugin/` subdirectory does not exist on `master`, so an unpinned install fails with "Plugin subdirectory 'hermes-plugin' does not exist in the repository." If the installing agent has `GIT_NO_LAZY_FETCH=1` set, add `GIT_NO_LAZY_FETCH=0` — Hermes installs plugins with a `--filter=blob:none` partial clone and the pinned checkout needs a lazy blob fetch.

`--ref` takes an immutable 40-character commit SHA, not a branch name. `6468fc7` is a published commit on `feature/phase3-grafana-cli-v2` — the exact revision installed and live-verified in the `friday` profile (`hermes plugins list` reports `git pinned@6468fc7e`). The plugin **code** is byte-identical from `932a41d` onward; only the plugin README changed since. Any commit on that branch carrying `hermes-plugin/` is installable.
```

---

## Patch 5 — `## Verification Record` → published revision, installed revision, PR #9

**old_string**

```
- **Published.** The verified Phase 3 commit `932a41dbf60417b8c38091f730b5e5a94ab9601d` is pushed to `origin/feature/phase3-grafana-cli-v2` in `ultron-aquabutler/aqua_cortex`. The original `feature/phase3-grafana-cli` remote branch remains at stale `fa36ead`; it was NOT force-pushed (the approvals guard refuses force-pushes, and the histories diverged). `origin/master` still has no `hermes-plugin/` directory, so **an unpinned install cannot work** — pin `--ref` to the commit that carries the plugin.
- **Plugin installed and enabled** in the `friday` Hermes profile: `~/.hermes/profiles/friday/plugins/aqua-cortex/`, manifest version `0.2.0`, `.install-metadata.json` records `"pinned": true` at revision `932a41db…`. The installed files are byte-identical to the repo source. `hermes plugins list` reports `aqua-cortex 0.2.0 enabled git pinned@932a41db`.
```

**new_string**

```
- **Published.** The verified Phase 3 commit `6468fc7edce02eb83baf429b71b15be9d2487f37` is pushed to `origin/feature/phase3-grafana-cli-v2` in `ultron-aquabutler/aqua_cortex` (the branch head has since advanced with documentation-only commits; the plugin code is byte-identical between them). The original `feature/phase3-grafana-cli` remote branch remains at stale `fa36ead`; it was NOT force-pushed (the approvals guard refuses force-pushes, and the histories diverged). PR **#9** (`https://github.com/ultron-aquabutler/aqua_cortex/pull/9`) tracks the v2 branch against `master`; the old PR **#2** on the stale branch is closed. `origin/master` still has no `hermes-plugin/` directory, so **an unpinned install cannot work** — pin `--ref` to the commit that carries the plugin.
- **Plugin installed and enabled** in the `friday` Hermes profile: `~/.hermes/profiles/friday/plugins/aqua-cortex/`, manifest version `0.2.0`, `.install-metadata.json` records `"pinned": true` at revision `6468fc7edce02eb83baf429b71b15be9d2487f37`. The installed plugin code (`__init__.py`, `aqua_cortex_cli.py`, `hermes_aqua_cortex.py`, `plugin.yaml`) is byte-identical to the repo source at that revision. `hermes plugins list` reports `aqua-cortex 0.2.0 enabled git pinned@6468fc7e`.
```

---

## Patch 6 — `## See Also` → add PR #9

**old_string**

```
- PR #7 (merged 2026-12-15 — real-token chunk budget + fatal refusal handling): https://github.com/ultron-aquabutler/aqua_cortex/pull/7
```

**new_string**

```
- PR #7 (merged 2026-12-15 — real-token chunk budget + fatal refusal handling): https://github.com/ultron-aquabutler/aqua_cortex/pull/7
- PR #9 (open — Phase 3 Grafana panel + `hermes aqua-cortex` CLI plugin, published + installed live): https://github.com/ultron-aquabutler/aqua_cortex/pull/9
```

---

## Live-proof correction (recorded in the live page, not a separate patch)

The round-1 payload text said **"Live query NOT yet proven."** That was
true when written and is now **false** — the live authenticated query was
subsequently proven. The live page's `## Verification Record` now carries the
corrected bullets, which were applied via `mcp__obsidian__patch_doc` and
verified by read-back:

- **Live query PROVEN 2026-12-21.** `ping` exits `0` (`meili : OK (514 docs
  in 'aqua_cortex')`, `embed : OK (dim=1536)`, `chat : OK (model 'fast')`);
  `query "how does Inter-VLAN routing work"` exits `0` and prints answer
  text plus 5 `doc_path#anchor` citations; `snapshot` exits `0` and emits
  the Grafana-datasource JSON (18925 bytes).
- **The scoped key cannot search.** The home-swarm scoped credential
  `/var/lib/aqua_cortex/keys/linker_key` reads `stats` (200) and `documents`
  (200) but `POST /indexes/aqua_cortex/search` returns **403
  invalid_api_key** — it holds no `search` action. The live query therefore
  needs the Meilisearch master key. Neither credential was printed, copied
  to disk, or written into any commit; both were streamed from their owning
  host straight into the CLI's process environment.
- **Config-fallback trap (a real operator trap).** The plugin resolves its
  config as `$AQUA_CORTEX_CONFIG` -> `aqua_cortex.toml` beside the plugin ->
  `~/aqua_cortex/aqua_cortex.toml`. An **installed** plugin ships no TOML
  beside it, so it falls through to that last path, where a checkout on an
  older branch still carries the swarm-internal
  `meili_url = "http://docker-tools_meilisearch:7700"`. The symptom is
  `meili : FAIL ([Errno -3] Temporary failure in name resolution)` while
  `embed` and `chat` both succeed — it reads as a network fault but is a
  config fault. Fix: export
  `HERMES_AQUA_CORTEX_MEILI_URL="https://meili.loc.wallacearizona.us"`.
  Documented in both READMEs.

---

## Patch 7 — `## Verification Record` → "published head" → "a published commit on"

Round 3. Round 2's wording called `6468fc7` "the published head" of
`feature/phase3-grafana-cli-v2`. That became false when the documentation
commit `19eee1f` was pushed on top of it. The install was never affected —
the `--ref` pin is an immutable SHA and stays valid whether or not it is the
branch head — but the sentence overstated, so it was corrected.

**old_string**

```
- **Published.** The verified Phase 3 commit `6468fc7edce02eb83baf429b71b15be9d2487f37` is pushed to `origin/feature/phase3-grafana-cli-v2` in `ultron-aquabutler/aqua_cortex`; `git ls-remote origin refs/heads/feature/phase3-grafana-cli-v2` returns that SHA. The original `feature/phase3-grafana-cli` remote branch remains at stale `fa36ead`; it was NOT force-pushed (the approvals guard refuses force-pushes, and the histories diverged). PR **#9** (`https://github.com/ultron-aquabutler/aqua_cortex/pull/9`) tracks the v2 branch against `master`; the old PR **#2** on the stale branch is closed. `origin/master` still has no `hermes-plugin/` directory, so **an unpinned install cannot work** — pin `--ref` to the commit that carries the plugin.
```

**new_string**

```
- **Published.** The verified Phase 3 commit `6468fc7edce02eb83baf429b71b15be9d2487f37` is pushed to `origin/feature/phase3-grafana-cli-v2` in `ultron-aquabutler/aqua_cortex` (the branch head has since advanced with documentation-only commits; the plugin code is byte-identical between them). The original `feature/phase3-grafana-cli` remote branch remains at stale `fa36ead`; it was NOT force-pushed (the approvals guard refuses force-pushes, and the histories diverged). PR **#9** (`https://github.com/ultron-aquabutler/aqua_cortex/pull/9`) tracks the v2 branch against `master`; the old PR **#2** on the stale branch is closed. `origin/master` still has no `hermes-plugin/` directory, so **an unpinned install cannot work** — pin `--ref` to the commit that carries the plugin.
```

---

## Patch 8 — `## Operation` → install block ("published head" → "a published commit on")

Round 3, second occurrence. Same wording fix as Patch 7, applied to the
`## Operation` install block rather than the Verification Record.

**old_string**

```
`--ref` takes an immutable 40-character commit SHA, not a branch name. `6468fc7` is the published head of `feature/phase3-grafana-cli-v2` — the exact revision installed and live-verified in the `friday` profile (`hermes plugins list` reports `git pinned@6468fc7e`). The plugin **code** is byte-identical from `932a41d` onward; only the plugin README changed since. Any commit on that branch carrying `hermes-plugin/` is installable.
```

**new_string**

```
`--ref` takes an immutable 40-character commit SHA, not a branch name. `6468fc7` is a published commit on `feature/phase3-grafana-cli-v2` — the exact revision installed and live-verified in the `friday` profile (`hermes plugins list` reports `git pinned@6468fc7e`). The plugin **code** is byte-identical from `932a41d` onward; only the plugin README changed since. Any commit on that branch carrying `hermes-plugin/` is installable.
```

---

## Re-apply hazard

All eight edits are already applied to the live page. Re-applying this
payload to the current live page will **duplicate** content: each
`old_string` no longer occurs, so a naive applier either errors out or, if
it force-inserts, double-writes the blocks. Treat this file as a durable
record, not as a script to run.

Verify with markers, not by re-applying:

| Marker | Expected |
|---|---|
| `--ref 6468fc7edce02eb83baf429b71b15be9d2487f37` | present (exactly 1) |
| `--ref 932a41dbf60417b8c38091f730b5e5a94ab9601d` | **absent** |
| `is a published commit on \`feature/phase3-grafana-cli-v2\`` | present (exactly 1) |
| `is the published head of \`feature/phase3-grafana-cli-v2\`` | **absent** |
| `~/.hermes/profiles/<profile>/plugins/aqua-cortex/` | present |
| ``hermes --help` does not list `aqua-cortex` `` | present |
| `GIT_NO_LAZY_FETCH=0` | present |
| `Live query PROVEN 2026-12-21` | present (exactly 1) |
| `Live query NOT yet proven` | **absent** |
| `git pinned@6468fc7e` | present |
| `git pinned@932a41db` | **absent** |
| `pull/9` | present (exactly 2 — Published bullet + See Also) |

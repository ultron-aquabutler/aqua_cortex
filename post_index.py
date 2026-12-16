#!/usr/bin/env python3
"""Post-index enrichment runner for aqua_cortex.

Runs the Phase 2 live-state linker **only** after a successful index
run has been observed, and only once per run.

    python3 post_index.py

The trigger itself lives in ``cortex/post_index.py`` and is exercised
without privileges in ``tests/test_post_index.py``.  This module is the
production wiring: it turns environment variables into concrete providers
and invokes the linker.

Configuration (all optional; see ``cortex/config.py`` for the shared
indexer knobs):

    AQUA_CORTEX_CONFIG            path to aqua_cortex.toml
    AQUA_CORTEX_SIGNAL_FILE        completion-signal JSON written by the
                                   approved constrained observer
                                   (default /var/lib/aqua_cortex/completion_signal.json)
    AQUA_CORTEX_MARKER_DIR         directory holding success_* markers
                                   (default /var/lib/aqua_cortex)
    AQUA_CORTEX_ATTRIBUTION_DIR    per-task observer attribution sidecars
                                   (default /var/lib/aqua_cortex/attribution)
    AQUA_CORTEX_STATE_DIR          directory for the idempotency ledger
                                   (default /var/lib/aqua_cortex/state)
    AQUA_CORTEX_SWARM_FILE         read-only aqua-swarm service snapshot (JSON)
    AQUA_CORTEX_KANBAN_DB          read-only kanban SQLite snapshot
    AQUA_CORTEX_REPO               path to the AquaButler-Server checkout
    AQUA_CORTEX_LINKER_KEY_FILE    index-scoped Meilisearch write key

Exit codes:

    0  enrichment completed, or was already done for this run
    2  a gate declined to enrich (no signal, index failed, stale or
       unattributable marker) — this is NOT an error
    1  the linker itself failed; the index is fine and the enrichment
       may be retried on its own
    3  the linker's inputs were missing or unreadable; the index was
       never touched
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cortex import __version__
from cortex.config import IndexerConfig
from cortex.kanban_state import DEFAULT_BOARD
from cortex.meili import load_api_key
from cortex.post_index import (
    CompletionLedger,
    DirectoryMarkerProvider,
    EnrichmentResult,
    FileCompletionSignalProvider,
    FileMarkerAttributionProvider,
    GitSnapshotProvider,
    KanbanSnapshotProvider,
    LinkerUnconfiguredError,
    Outcome,
    PostIndexTrigger,
    SwarmSnapshotProvider,
    TriggerConfig,
)

log = logging.getLogger("aqua_cortex.post_index_cli")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-5s %(name)s %(message)s",
        datefmt="%H:%M:%S",
    )


class IndexScopedMeiliWriter:
    """A Meilisearch write credential scoped to one index.

    The linker needs to write to exactly one index — ``aqua_cortex`` — and
    nothing else.  The key file is *separate* from the indexer's master
    key so a leaked linker key cannot be used to read or rewrite other
    indexes, the ``links`` index, or the ChromaDB collection.

    Meilisearch API keys are opaque strings, so their scope cannot be
    decoded client-side.  What this class enforces is the *client* half
    of the contract: it refuses to be constructed without an explicit
    index, refuses an empty one, and only ever addresses that index.
    The server-side half (a key issued with actions limited to this
    index) is a provisioning requirement — see the wiki page.
    """

    def __init__(self, *, base_url: str, index: str, api_key: str, dim: int):
        if not index:
            raise ValueError("an index-scoped Meilisearch key needs a target index")
        if not api_key:
            raise ValueError("an index-scoped Meilisearch key needs a key")
        from cortex.meili import MeiliClient

        self.index = index
        self._client = MeiliClient(
            base_url=base_url,
            index=index,
            api_key=api_key,
            dim=dim,
        )

    def upsert_partial_documents(self, docs: list[dict]) -> None:
        # Partial upserts preserve the dense embedding; the linker never
        # deletes or recreates the index.
        self._client.upsert_partial_documents(docs)


class LiveStateLinker:
    """Perform the Phase 2 enrichment for one index.

    Wraps the linker's join logic so the trigger can call it as a
    zero-argument callable and get back the number of documents it
    touched.
    """

    def __init__(
        self,
        *,
        writer: IndexScopedMeiliWriter,
        swarm: dict[str, Any],
        kanban: Any,
        git: Any,
    ):
        self.writer = writer
        self.swarm = swarm
        self.kanban = kanban
        self.git = git
        self._client = writer._client

    def __call__(self) -> int:
        from link_live_state import _build_updates, _fetch_all_chunks, _stats

        hits = _fetch_all_chunks(self._client, batch=1000)
        log.info("post-index: fetched %d chunks", len(hits))
        updates = _build_updates(hits, self.swarm, self.kanban, self.git)
        if updates:
            log.info("post-index: upserting %d chunk updates", len(updates))
            self.writer.upsert_partial_documents(updates)
        else:
            log.info("post-index: no updates required")
        stats = _stats(updates, hits)
        log.info("post-index: link stats %s", stats)
        return int(stats.get("updated", 0))


class LazyLiveStateLinker:
    """Load the linker's inputs only when the gates have already passed.

    Two reasons this is lazy rather than eager:

    * **Least privilege.**  A gate skip (no signal yet, index failed,
      stale marker) must not read the Swarm snapshot, the kanban DB, the
      git checkout, or the Meilisearch key at all.  The trigger decides
      *whether* to enrich before anything is read.
    * **Correct attribution.**  A missing or unreadable input is a
      *configuration* failure, not a linker runtime failure, and the
      operator needs to see them distinguished.

    The loader raises :class:`LinkerUnconfiguredError` when an input is
    missing; the trigger maps that to its own outcome.
    """

    def __init__(
        self,
        *,
        cfg: IndexerConfig,
        swarm_file: str | None,
        kanban_db: Path,
        repo: Path,
        key_file: str | None,
    ):
        self.cfg = cfg
        self.swarm_file = swarm_file
        self.kanban_db = kanban_db
        self.repo = repo
        self.key_file = key_file
        self._linker: LiveStateLinker | None = None

    def _build(self) -> LiveStateLinker:
        if not self.swarm_file:
            raise LinkerUnconfiguredError(
                "AQUA_CORTEX_SWARM_FILE is required: the runner reads a "
                "read-only aqua-swarm snapshot and never opens a Docker "
                "socket. See the provisioning contract in the wiki page."
            )
        swarm_path = Path(self.swarm_file)
        if not swarm_path.exists():
            raise LinkerUnconfiguredError(
                f"aqua-swarm snapshot {swarm_path} does not exist"
            )
        if not self.kanban_db.exists():
            raise LinkerUnconfiguredError(
                f"kanban DB snapshot {self.kanban_db} does not exist"
            )
        if not self.repo.exists():
            raise LinkerUnconfiguredError(
                f"git repository {self.repo} does not exist"
            )
        if not self.key_file:
            # Least privilege: the runner holds an *index-scoped* write
            # key and nothing else.  Falling back to the indexer's master
            # key would silently widen the blast radius to every index
            # and every action on the server, so we refuse instead.
            raise LinkerUnconfiguredError(
                "AQUA_CORTEX_LINKER_KEY_FILE is required: the runner uses an "
                "index-scoped Meilisearch write key and never falls back to "
                "the indexer's master key, which is scoped to all indexes "
                "and all actions. See the provisioning contract in the wiki "
                "page."
            )
        try:
            api_key = load_api_key(self.key_file)
        except Exception as exc:
            raise LinkerUnconfiguredError(
                f"could not read the index-scoped Meilisearch key from "
                f"{self.key_file}: {exc}"
            ) from exc
        try:
            writer = IndexScopedMeiliWriter(
                base_url=self.cfg.meili_url,
                index=self.cfg.meili_index,
                api_key=api_key,
                dim=self.cfg.embed_dim,
            )
            swarm = SwarmSnapshotProvider(swarm_path).load()
            kanban = KanbanSnapshotProvider(self.kanban_db).load()
            git = GitSnapshotProvider(self.repo).load()
        except LinkerUnconfiguredError:
            raise
        except Exception as exc:
            raise LinkerUnconfiguredError(
                f"could not load the linker's inputs: {exc}"
            ) from exc
        return LiveStateLinker(
            writer=writer,
            swarm=swarm,
            kanban=kanban,
            git=git,
        )

    def __call__(self) -> int:
        if self._linker is None:
            self._linker = self._build()
        return self._linker()


def _default_kanban_db_path() -> Path:
    """Resolve the local kanban SQLite DB.

    Default layout: `~/.hermes/kanban/boards/<board>/kanban.db`. Override
    via $AQUA_CORTEX_KANBAN_DB.

    The default board is `aquabutler` (singular).  The plural
    `aquabutlers` board was migrated and retired on 2026-09-23 (kanban
    `t_566bda3e`) and no longer exists on disk, so defaulting to it
    would point the runner at a path that can never resolve.
    """
    override = os.environ.get("AQUA_CORTEX_KANBAN_DB")
    if override:
        return Path(override).expanduser()
    board = os.environ.get("AQUA_CORTEX_BOARD", DEFAULT_BOARD)
    return Path(f"~/.hermes/kanban/boards/{board}/kanban.db").expanduser()


def _default_repo_path() -> Path:
    override = os.environ.get("AQUA_CORTEX_REPO")
    if override:
        return Path(override).expanduser()
    return Path("~/AquaButler-Server").expanduser()


def _build_trigger(cfg: IndexerConfig) -> PostIndexTrigger:
    """Wire the production providers around the trigger."""
    marker_dir = os.environ.get("AQUA_CORTEX_MARKER_DIR", "/var/lib/aqua_cortex")
    attribution_dir = os.environ.get(
        "AQUA_CORTEX_ATTRIBUTION_DIR", str(Path(marker_dir) / "attribution")
    )
    state_dir = os.environ.get(
        "AQUA_CORTEX_STATE_DIR", str(Path(marker_dir) / "state")
    )
    signal_file = os.environ.get(
        "AQUA_CORTEX_SIGNAL_FILE", str(Path(marker_dir) / "completion_signal.json")
    )

    swarm_file = os.environ.get("AQUA_CORTEX_SWARM_FILE")
    # The linker key is REQUIRED and never falls back to the indexer's
    # master key — see LazyLiveStateLinker._build.
    key_file = os.environ.get("AQUA_CORTEX_LINKER_KEY_FILE")

    linker = LazyLiveStateLinker(
        cfg=cfg,
        swarm_file=swarm_file,
        kanban_db=_default_kanban_db_path(),
        repo=_default_repo_path(),
        key_file=key_file,
    )

    return PostIndexTrigger(
        signal_provider=FileCompletionSignalProvider(signal_file),
        marker_provider=DirectoryMarkerProvider(marker_dir),
        attribution_provider=FileMarkerAttributionProvider(attribution_dir),
        ledger=CompletionLedger(state_dir),
        linker=linker,
        config=TriggerConfig(),
    )


def _emit(result: EnrichmentResult) -> int:
    """Print the JSON result and return the documented exit code.

    The CLI always prints a JSON result — including on configuration
    failures — so a caller never has to parse a traceback.
    """
    print(json.dumps(result.to_dict(), indent=2))
    if result.outcome == Outcome.LINKER_FAILED:
        # Distinct from a gate skip: the index is fine, the enrichment is
        # not, and the enrichment may be retried without re-indexing.
        return 1
    if result.outcome == Outcome.CONFIGURATION_FAILED:
        # The linker's inputs were missing.  The index was never touched.
        return 3
    if result.gated:
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aqua_cortex_post_index")
    parser.add_argument(
        "--config",
        default=os.environ.get("AQUA_CORTEX_CONFIG"),
        help="path to aqua_cortex.toml",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    _setup_logging(args.verbose)
    log.info("aqua_cortex post-index runner %s", __version__)

    # A malformed or unreadable config is a CONFIGURATION failure
    # (exit 3), not a crash (exit 1): the index was never touched and
    # the operator needs a JSON result they can read, not a traceback.
    #
    # An *explicitly named* config that does not exist is an error too.
    # IndexerConfig.load() falls back to defaults for a missing file
    # (the indexer's own behaviour), but for the runner that would
    # silently enrich against default settings instead of the ones the
    # operator asked for.
    if args.config and not Path(args.config).expanduser().exists():
        log.error("post-index runner config not found: %s", args.config)
        return _emit(
            EnrichmentResult(
                Outcome.CONFIGURATION_FAILED,
                f"config file not found: {args.config}",
            )
        )
    try:
        cfg = IndexerConfig.load(args.config)
    except Exception as exc:
        log.error("post-index runner could not load the config: %s", exc)
        return _emit(
            EnrichmentResult(
                Outcome.CONFIGURATION_FAILED,
                f"could not load the indexer config: {exc}",
            )
        )

    try:
        trigger = _build_trigger(cfg)
    except Exception as exc:
        log.error("post-index runner misconfigured: %s", exc)
        return _emit(
            EnrichmentResult(
                Outcome.CONFIGURATION_FAILED,
                f"post-index runner misconfigured: {exc}",
            )
        )

    try:
        result = trigger.run()
    except Exception as exc:
        log.exception("post-index runner crashed")
        return _emit(
            EnrichmentResult(
                Outcome.CONFIGURATION_FAILED,
                f"post-index runner crashed: {exc}",
            )
        )

    return _emit(result)


if __name__ == "__main__":
    raise SystemExit(main())

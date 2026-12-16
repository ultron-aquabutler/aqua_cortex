#!/usr/bin/env python3
"""Indexer entrypoint.

Reads markdown from configured vault paths, chunks, embeds via llama.cpp,
uploads to Meilisearch. Phase 1 covers the Obsidian source; Phase 2 wires
in kanban / git / swarm-event sources.

Usage:
    python3 index_obsidian.py
    AQUA_CORTEX_VAULT_PATHS=/path/to/vault/Homelab/30-AquaButler python3 index_obsidian.py

Env overrides (see cortex/config.py for the full list):
    AQUA_CORTEX_CONFIG    path to aqua_cortex.toml
    AQUA_CORTEX_VAULT_PATHS  colon-separated vault roots
    LLAMA_URL, LLAMA_MODEL
    MEILI_URL, MEILI_INDEX, MEILI_KEY_FILE
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Allow running as a script without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cortex import __version__
from cortex.chunker import PHYSICAL_BATCH_LIMIT, chunk_markdown, enforce_token_budget
from cortex.config import IndexerConfig
from cortex.embedder import Embedder, EmbeddingDimMismatch
from cortex.meili import MeiliClient, MeiliTaskError, load_api_key
from cortex.schema import CortexDocument, make_chunk_id
from cortex.tokenizer import ExactTokenizer, TokenizerUnavailable
from cortex.wiki_links import parse_wikilinks, resolve_services


log = logging.getLogger("aqua_cortex")


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-5s %(name)s %(message)s",
        datefmt="%H:%M:%S",
    )


def _resolve_vault_paths(cfg: IndexerConfig) -> list[Path]:
    roots: list[Path] = []
    for raw in cfg.vault_paths:
        p = Path(raw).expanduser()
        if not p.exists():
            log.warning("vault path does not exist, skipping: %s", p)
            continue
        roots.append(p)
    if not roots:
        # Default: look for the homelab NFS mount on a known layout.
        #
        # 2026-10-26 (Bryan, option b): the Obsidian vault was reorganised on
        # ~2026-10-23 — the old top-level `AquaButler/` directory no longer
        # exists in the LIVE vault; the AquaButler docs now live under
        # `Homelab/30-AquaButler/`. The pre-reorg guesses below are kept only
        # as a last-resort fallback for hosts still serving the OLD layout.
        # The canonical live mount is /mnt/nfs-appdata-<node>/obsidian/...
        # (ironman, thor, deadpool, ...); see aqua_cortex.toml for the
        # authoritative default. Do NOT point at /mnt/Stor1 — that is a stale
        # separate copy with the pre-reorg layout.
        for guess in [
            Path("/mnt/nfs-appdata-ironman/obsidian/Obsidian Vault/Homelab/30-AquaButler"),
            Path("/mnt/shared-appdata/obsidian/Obsidian Vault/Homelab/30-AquaButler"),
            Path("/mnt/Stor1/appdata/obsidian/Obsidian Vault/AquaButler"),
            Path("/mnt/Stor1/appdata/obsidian/Obsidian Vault"),
        ]:
            if guess.exists():
                roots.append(guess)
    return roots


def _gather_markdown(roots: list[Path]) -> list[tuple[Path, Path]]:
    """Return (vault_root, file_path) tuples for every .md under each root."""
    out: list[tuple[Path, Path]] = []
    for root in roots:
        for path in sorted(root.rglob("*.md")):
            if path.is_file():
                out.append((root, path))
    return out


def _doc_title_for(path: Path) -> str:
    """Best-effort H1 from the file, falling back to the filename stem."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("# "):
                    return line[2:].strip()
    except OSError:
        pass
    return path.stem


def _exact_token_counter(tokenizer: ExactTokenizer):
    """Return a token-count callable backed by the embedder's tokenizer.

    If the tokenizer cannot be reached, fall back to the conservative
    character estimator so the run still proceeds. The fallback is safe
    because it is the estimator that has been measured against the whole
    in-scope corpus, and because any chunk the embedder STILL refuses is
    now fatal rather than silently skipped.

    The degradation is logged loudly, once, so a run that quietly lost its
    exact-token safety net is visible in the logs.
    """
    state = {"degraded": False}

    def count(text: str) -> int:
        if state["degraded"]:
            from cortex.chunker import estimate_tokens

            return estimate_tokens(text)
        try:
            return tokenizer.count(text)
        except TokenizerUnavailable as exc:
            if not state["degraded"]:
                state["degraded"] = True
                log.error(
                    "exact tokenizer unavailable (%s); falling back to the "
                    "conservative character estimate for the remaining chunks. "
                    "The estimate is measured against the whole in-scope "
                    "corpus, and any chunk the embedder still refuses aborts "
                    "the run.",
                    exc,
                )
            from cortex.chunker import estimate_tokens

            return estimate_tokens(text)

    return count


def run(cfg: IndexerConfig) -> int:
    roots = _resolve_vault_paths(cfg)
    if not roots:
        log.error("no vault paths resolved; set vault_paths in aqua_cortex.toml")
        return 2

    log.info("aqua_cortex %s starting", __version__)
    log.info("application=%s vault_roots=%d", cfg.application, len(roots))
    for r in roots:
        log.info("  - %s", r)

    files = _gather_markdown(roots)
    log.info("found %d markdown files", len(files))

    meili_key = load_api_key(cfg.meili_key_file)
    meili = MeiliClient(
        base_url=cfg.meili_url,
        index=cfg.meili_index,
        api_key=meili_key,
        dim=cfg.embed_dim,
        task_timeout=cfg.meili_task_timeout,
        task_poll_interval=cfg.meili_task_poll_interval,
    )
    if not meili.health():
        log.error("meilisearch not healthy at %s", cfg.meili_url)
        return 3
    # The index creation and the settings update are themselves async
    # tasks. A document POST to an index whose creation task is still
    # pending is rejected with `index_not_found`, and a settings update
    # that changes the embedder config enqueues a rebuild. Wait for both
    # before upserting so the documents land in a configured index.
    setup_tasks = meili.ensure_index()
    if setup_tasks:
        try:
            meili.wait_for_tasks(setup_tasks)
        except MeiliTaskError as exc:
            log.error("INDEXER_ABORT: %s", exc)
            return 12
        except TimeoutError as exc:
            log.error("INDEXER_ABORT: %s", exc)
            return 13

    embedder = Embedder(
        base_url=cfg.llama_url,
        model=cfg.llama_model,
        dim=cfg.embed_dim,
        batch_size=cfg.embed_batch_size,
    )

    # The embedder's own tokenizer, used to make the server's 512-token
    # physical limit authoritative rather than estimated. See
    # cortex/tokenizer.py for why /tokenize is the right oracle.
    tokenizer = ExactTokenizer(base_url=cfg.llama_url)
    if cfg.exact_token_budget:
        exact_counts = _exact_token_counter(tokenizer)
    else:
        log.warning(
            "exact token verification is DISABLED (exact_token_budget=false); "
            "chunk sizing relies on the character estimate alone"
        )

        def exact_counts(text: str) -> int:
            from cortex.chunker import estimate_tokens

            return estimate_tokens(text)

    docs: list[dict] = []
    chunks_total = 0
    refused: list[tuple[str, int, int]] = []
    started = time.monotonic()

    for root, path in files:
        rel = path.relative_to(root)
        doc_title = _doc_title_for(path)
        try:
            md = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            log.warning("read failed: %s (%s)", path, exc)
            continue

        chunks = chunk_markdown(
            md,
            target_tokens=cfg.chunk_tokens,
            overlap_tokens=cfg.chunk_overlap,
        )
        if not chunks:
            continue

        # Second budget layer: measure each chunk with the embedder's own
        # tokenizer and split anything that does not fit the server's real
        # physical limit. The character-ratio estimate in chunk_markdown is
        # a heuristic; this is the authoritative check.
        chunks = enforce_token_budget(chunks, exact_counts)

        # Build vector batch.
        vectors = embedder.embed([c.text for c in chunks])
        if len(vectors) != len(chunks):
            log.error(
                "embedder returned %d vectors for %d chunks in %s",
                len(vectors),
                len(chunks),
                path,
            )
            return 4

        for chunk, vec in zip(chunks, vectors):
            if vec is None:
                # The upstream refused this chunk after retries.
                #
                # 2026-12-15 (kanban t_aa051eae): this used to log a
                # WARNING and `continue`, which is what made the bug
                # invisible - the run exited 0, wrote a success marker,
                # and the marker recorded 374 documents while 3 chunks
                # were silently missing from the index. A refused chunk
                # means the content budget was wrong, which is a defect
                # in the chunker, not a skippable document. Fail the run
                # so the run is visibly incomplete instead of quietly
                # short.
                log.error(
                    "embedder refused chunk %s[%d] (%d chars) - the content "
                    "budget exceeded the server's %d-token physical limit. "
                    "This is a chunker defect, not a skippable document; "
                    "aborting so the index is not silently incomplete.",
                    rel,
                    chunk.chunk_index,
                    len(chunk.text),
                    PHYSICAL_BATCH_LIMIT,
                )
                refused.append((str(rel), chunk.chunk_index, len(chunk.text)))
                continue
            wikilinks = parse_wikilinks(chunk.text)
            services = resolve_services(wikilinks, root)
            doc_id = make_chunk_id(str(rel), chunk.chunk_index)
            doc = CortexDocument(
                id=doc_id,
                source="obsidian",
                application=cfg.application,
                doc_path=str(rel),
                doc_title=doc_title,
                section=chunk.section,
                section_anchor=chunk.section_anchor,
                chunk_index=chunk.chunk_index,
                chunk_text=chunk.text,
                chunk_tokens=chunk.token_count,
                vec=vec,
                linked_services=services,
            )
            docs.append(doc.to_dict())

        chunks_total += len(chunks)
        log.debug("indexed %s -> %d chunks", rel, len(chunks))

    log.info("generated %d chunks across %d files", chunks_total, len(files))

    if refused:
        # Abort BEFORE writing anything. A partial index that reports
        # success is what hid this bug for days (kanban t_aa051eae): the
        # marker recorded "docs=374" and the operator had no reason to
        # believe three chunks were missing. Failing loudly here means the
        # run is visibly incomplete and the marker is never written.
        log.error(
            "INDEXER_ABORT: %d chunk(s) were refused by the embedder: %s",
            len(refused),
            ", ".join(f"{p}[{i}] ({c} chars)" for p, i, c in refused[:10]),
        )
        return 11

    if not docs:
        log.error("no documents produced")
        return 5

    # The upsert is ASYNCHRONOUS. A 202 Accepted from
    # POST /indexes/{uid}/documents means the batch was ACCEPTED, not
    # applied — Meilisearch applies it on a background task. Kanban
    # t_6510962c: the 2026-12-16 controlled reindex upserted 514 docs
    # and read count() == 374 immediately, writing a marker with
    # docs=514 / index_count=374; the task finished ~3s later with
    # indexedDocuments=514.
    #
    # So we wait for the task(s) to reach a terminal 'succeeded' state
    # BEFORE reading the count. A failed or timed-out task aborts the
    # run without writing a marker — a marker is a claim that this run
    # landed, and an unfinished upsert cannot support that claim.
    task_uids = meili.upsert_documents(docs)
    elapsed = time.monotonic() - started
    log.info(
        "upserted %d documents to %s in %.1fs (tasks: %s)",
        len(docs),
        cfg.meili_index,
        elapsed,
        task_uids or "<none reported>",
    )

    if not task_uids:
        # The server accepted the batch but reported no task uid, so
        # there is nothing to wait on and therefore no way to know the
        # documents were applied. Reading the count now would race the
        # same way the pre-fix code did. Abort instead.
        log.error(
            "INDEXER_ABORT: meilisearch accepted %d documents but reported no "
            "task uid; cannot confirm the upsert was applied",
            len(docs),
        )
        return 12

    try:
        meili.wait_for_tasks(task_uids)
    except MeiliTaskError as exc:
        log.error("INDEXER_ABORT: %s", exc)
        return 12
    except TimeoutError as exc:
        log.error("INDEXER_ABORT: %s", exc)
        return 13

    # Only now is the count meaningful: the upsert task has committed.
    final_count = meili.count()
    log.info("index now reports %d documents", final_count)

    # Smoke-success marker. A daily watcher can then alert if today's marker
    # is missing — this is the canary that catches the 'silent failure for
    # 5+ days' pattern that hid the dim-mismatch bug (kanban t_29c21e9e).
    # The path defaults to a container-local dir that survives the task if
    # the swarm service mounts a writable volume there; the env var lets
    # the service spec point at any persistent path without rebuilding.
    marker_dir = os.environ.get("AQUA_CORTEX_MARKER_DIR", "/var/lib/aqua_cortex")
    marker_name = f"success_{datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
    marker_path = Path(marker_dir) / marker_name
    try:
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(
            f"indexed_at={datetime.now(timezone.utc).isoformat(timespec='seconds')}\n"
            f"docs={len(docs)}\n"
            f"index_count={final_count}\n"
            f"model={cfg.llama_model}\n"
            f"embed_dim={cfg.embed_dim}\n"
            f"application={cfg.application}\n",
            encoding="utf-8",
        )
        log.info("wrote success marker to %s", marker_path)
    except OSError as exc:
        # Non-fatal: log loudly but still return 0 because the index
        # itself succeeded. The watcher can be tightened later to alert
        # on the missing marker too, but failing the run would mask the
        # actual success of the indexing.
        log.error(
            "failed to write success marker to %s (%s) — "
            "run succeeded but the smoke-watch will alert",
            marker_path,
            exc,
        )

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aqua_cortex_indexer")
    parser.add_argument(
        "--config",
        default=os.environ.get("AQUA_CORTEX_CONFIG"),
        help="path to aqua_cortex.toml",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    _setup_logging(args.verbose)
    cfg = IndexerConfig.load(args.config)
    try:
        return run(cfg)
    except EmbeddingDimMismatch as exc:
        # Headline log line — no traceback noise. The original WARNING
        # was missed for 5+ days (kanban t_29c21e9e); make this loud and
        # single-line so it shows up first in journald.
        log.error("INDEXER_ABORT: %s", exc)
        return 10
    except Exception:
        log.exception("indexer crashed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
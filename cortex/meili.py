"""Meilisearch index management + upload."""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

import httpx


log = logging.getLogger("aqua_cortex.meili")


# 50 MB per upsert batch, well under the raised 300 MiB server cap. The
# corpus grows over time; a fixed doc count would under- or over-shoot
# because chunk_text length varies by 2-3 orders of magnitude across the
# vault. Byte budget keeps Meilisearch's per-request memory bounded
# regardless of corpus shape. See kanban t_396ab456 — without this, the
# 1536 -> 3584 dim change (and any future dim/cap increase) breaks the
# indexer silently.
DEFAULT_BATCH_BYTE_BUDGET = 50 * 1024 * 1024

# Per-batch retry matches the embedder's shape (cortex/embedder.py). Only
# transient failures are retried: 5xx and transport errors. 4xx is a
# request-shape bug — retrying with the same body won't help and may mask
# the underlying problem.
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BASE_DELAY = 2.0


def _chunked_by_bytes(
    docs: Iterable[dict],
    byte_budget: int,
) -> Iterator[list[dict]]:
    """Yield sub-lists of ``docs`` whose serialized JSON size stays
    under ``byte_budget`` bytes.

    A single doc that is itself larger than the budget is flushed as a
    one-element batch (better to attempt the upload than to silently
    drop it). The accounting is based on `json.dumps(doc)` per document
    — cheap relative to the HTTP roundtrip the batch will be sent over.
    """
    batch: list[dict] = []
    size = 0
    for doc in docs:
        # json.dumps gives the canonical compact JSON the request body
        # will be — separators stay default, no extra whitespace.
        doc_size = len(json.dumps(doc, ensure_ascii=False).encode("utf-8"))
        if batch and (size + doc_size) > byte_budget:
            yield batch
            batch = []
            size = 0
        batch.append(doc)
        size += doc_size
    if batch:
        yield batch


@dataclass
class MeiliClient:
    base_url: str
    index: str
    api_key: str
    dim: int
    # Byte budget per upsert batch. Defaults to 50 MB; see kanban t_396ab456.
    batch_byte_budget: int = DEFAULT_BATCH_BYTE_BUDGET
    # Per-batch retry on transient 5xx / transport errors. Matches the
    # embedder's shape.
    max_retries: int = DEFAULT_MAX_RETRIES
    retry_base_delay: float = DEFAULT_RETRY_BASE_DELAY

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def health(self) -> bool:
        with httpx.Client(timeout=10.0) as client:
            r = client.get(f"{self.base_url.rstrip('/')}/health")
            return r.status_code == 200 and r.json().get("status") == "available"

    def ensure_index(self) -> None:
        """Create the index (if missing) and apply searchable / filterable
        settings + vector embedder config."""
        base = self.base_url.rstrip("/")
        with httpx.Client(timeout=30.0) as client:
            # Create or no-op.
            r = client.post(
                f"{base}/indexes",
                json={"uid": self.index, "primaryKey": "id"},
                headers=self._headers(),
            )
            if r.status_code not in (200, 201, 202, 400, 404):
                r.raise_for_status()
            # 400 with code 'index_already_exists' is fine.
            if r.status_code == 400:
                body = r.json()
                if body.get("code") != "index_already_exists":
                    log.warning("ensure_index: unexpected 400 body=%s", body)

            # Settings: searchable / filterable / sortable.
            # NOTE: For `source: "userProvided"` Meilisearch does NOT
            # accept a `distance` field — that only applies to ollama /
            # rest / huggingface sources. Cosine is the default for
            # userProvided vectors so we omit it.
            settings = {
                "searchableAttributes": [
                    "chunk_text",
                    "doc_title",
                    "section",
                    "linked_services",
                    "linked_cards",
                    "linked_commits",
                    "live_state.service",
                    "live_state.stack",
                ],
                "filterableAttributes": [
                    "application",
                    "source",
                    "linked_services",
                    "linked_cards",
                    "linked_commits",
                    "live_state.service",
                    "live_state.swarm_state",
                    "live_state.stack",
                    "live_state.node",
                    "indexed_at",
                ],
                "sortableAttributes": ["indexed_at", "chunk_index"],
                "embedders": {
                    "default": {
                        "source": "userProvided",
                        "dimensions": self.dim,
                    }
                },
            }
            r = client.patch(
                f"{base}/indexes/{self.index}/settings",
                json=settings,
                headers=self._headers(),
            )
            if r.status_code not in (200, 202):
                log.warning(
                    "ensure_index: settings PATCH returned %s body=%s",
                    r.status_code,
                    r.text[:200],
                )

    def _post_with_retry(self, client: httpx.Client, payload: list[dict]) -> None:
        """POST a single batch with retry on transient failures.

        Returns on success; raises on persistent failure (the caller —
        ``upsert_documents`` / ``upsert_partial_documents`` — propagates
        the raise so the indexer exits non-zero and the smoke marker is
        NOT written; that's what keeps the marker's "this run succeeded
        end-to-end" meaning intact).

        Only 5xx and transport errors are retried — 4xx is a request-shape
        bug where retrying with the same body won't help.
        """
        base = self.base_url.rstrip("/")
        url = f"{base}/indexes/{self.index}/documents"
        attempt = 0
        delay = self.retry_base_delay
        while True:
            try:
                resp = client.post(url, json=payload, headers=self._headers())
                resp.raise_for_status()
                return
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status < 500:
                    # 4xx — not transient. Surface immediately so the
                    # operator sees the real cause (oversized doc, bad
                    # auth, schema mismatch, etc.) instead of a misleading
                    # "retried 3 times" log line.
                    raise
                attempt += 1
                if attempt > self.max_retries:
                    log.error(
                        "meili: gave up on batch of %d docs after %d retries "
                        "(status=%s)",
                        len(payload),
                        self.max_retries,
                        status,
                    )
                    raise
                log.warning(
                    "meili: batch retry %d/%d after status=%s (batch size=%d)",
                    attempt,
                    self.max_retries,
                    status,
                    len(payload),
                )
                time.sleep(delay)
                delay *= 2
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.WriteTimeout) as exc:
                # Transport-class errors are transient (network blip, server
                # restart). Same retry shape.
                attempt += 1
                if attempt > self.max_retries:
                    log.error(
                        "meili: gave up on batch of %d docs after %d retries "
                        "(transport=%s: %s)",
                        len(payload),
                        self.max_retries,
                        type(exc).__name__,
                        exc,
                    )
                    raise
                log.warning(
                    "meili: batch retry %d/%d after %s: %s (batch size=%d)",
                    attempt,
                    self.max_retries,
                    type(exc).__name__,
                    exc,
                    len(payload),
                )
                time.sleep(delay)
                delay *= 2

    def upsert_documents(
        self,
        docs: list[dict],
        *,
        byte_budget: int | None = None,
    ) -> None:
        """Upsert documents in byte-bounded batches with per-batch retry.

        Each document carries a dense embedding under ``_vectors.default``.
        At 3584-dim a single full-corpus POST was ~160 MB and crashed
        Meilisearch's default 95 MiB payload cap — see kanban t_396ab456.
        We now chunk by serialized byte size (default 50 MB, well under
        the 300 MiB server cap) so the body stays small regardless of
        corpus shape, and retry transient 5xx per-batch. Persistent
        failure raises — the indexer's ``main()`` catches it, logs
        INDEXER_ABORT, and exits non-zero without writing the success
        marker.
        """
        if not docs:
            return
        budget = byte_budget if byte_budget is not None else self.batch_byte_budget
        total = len(docs)
        # Reuse one HTTP client across batches — connection pooling keeps
        # the per-batch overhead small.
        sent = 0
        with httpx.Client(timeout=60.0) as client:
            for i, batch in enumerate(_chunked_by_bytes(docs, budget), start=1):
                self._post_with_retry(client, batch)
                sent += len(batch)
                log.info(
                    "meili: upserted batch %d (%d documents, %d/%d total)",
                    i,
                    len(batch),
                    sent,
                    total,
                )

    def upsert_partial_documents(
        self,
        docs: list[dict],
        *,
        byte_budget: int | None = None,
    ) -> None:
        """Update a batch of documents, preserving the dense embedding.

        Meilisearch v1.12 does NOT support partial-update endpoints
        (PATCH and POST with `merge=true` both 405/400 respectively —
        the merge parameter shipped in v1.13). We work around this by:

          1. POSTing the full document with `_vectors` stripped.
          2. Meilisearch preserves the existing embedding server-side
             because the request body never claims to update it
             (verified live 2026-08-26 against `aqua_cortex` index).

        This means each input `doc` MUST be a complete document (every
        field Meilisearch has on the original). The caller (the linker)
        builds these by reading back the existing hit and overlaying
        its new `linked_*` / `live_state` fields.

        Setting a field to `null` in the body REMOVES that field on
        the server — used by the linker to clear stale `live_state`
        when a service disappears from the swarm.

        Same byte-bounded batching as ``upsert_documents`` — the
        linker fetches every chunk (~3k docs) and the partial body
        still grows with the corpus.
        """
        if not docs:
            return
        # Strip _vectors from the body — server-side preservation handles
        # the embedding; sending it would just waste bandwidth.
        payload = [
            {k: v for k, v in d.items() if k != "_vectors"} for d in docs
        ]
        budget = byte_budget if byte_budget is not None else self.batch_byte_budget
        total = len(payload)
        sent = 0
        with httpx.Client(timeout=60.0) as client:
            for i, batch in enumerate(_chunked_by_bytes(payload, budget), start=1):
                self._post_with_retry(client, batch)
                sent += len(batch)
                log.info(
                    "meili: partial-upserted batch %d (%d documents, %d/%d total)",
                    i,
                    len(batch),
                    sent,
                    total,
                )

    def count(self) -> int:
        with httpx.Client(timeout=10.0) as client:
            r = client.get(
                f"{self.base_url.rstrip('/')}/indexes/{self.index}/stats",
                headers=self._headers(),
            )
            r.raise_for_status()
            return int(r.json().get("numberOfDocuments", 0))

    def search(
        self,
        query: str,
        limit: int = 5,
        filter_application: str | None = None,
    ) -> list[dict]:
        body: dict = {"q": query, "limit": limit}
        if filter_application:
            body["filter"] = f'application = "{filter_application}"'
        with httpx.Client(timeout=15.0) as client:
            r = client.post(
                f"{self.base_url.rstrip('/')}/indexes/{self.index}/search",
                json=body,
                headers=self._headers(),
            )
            r.raise_for_status()
            return r.json().get("hits", [])


def load_api_key(path: str) -> str:
    """Read the master key.

    Lookup order:
      1. If `path` is non-empty and the file exists, read it (this is the
         Swarm secret path, mounted at /run/secrets/<name>).
      2. Else `AQUA_CORTEX_MEILI_KEY` env var.
      3. Else raise — explicit failure beats silent empty-string auth.
    """
    if path and os.path.exists(path):
        with open(path) as fh:
            return fh.read().strip()
    env = os.environ.get("AQUA_CORTEX_MEILI_KEY")
    if env:
        return env.strip()
    raise RuntimeError(
        f"meili: no key found at {path!r} and AQUA_CORTEX_MEILI_KEY env var unset"
    )
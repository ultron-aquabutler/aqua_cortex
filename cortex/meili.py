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

# Meilisearch ingests documents ASYNCHRONOUSLY. `POST /indexes/{uid}/documents`
# returns 202 Accepted with a task uid; the index only reflects the new
# documents once that task reaches the `succeeded` state. Kanban t_6510962c:
# the 2026-12-16 controlled reindex upserted 514 docs and immediately read
# `meili.count()` == 374 (the PRE-upsert total), then wrote the marker with
# `docs=514` / `index_count=374` — the task finished ~3s later with
# `indexedDocuments=514`.
#
# So the count MUST be read after the task succeeds, not after the POST
# returns. Timeout is generous: a 514-doc ingest took ~3s, but a large
# corpus reindexes far slower, and a timeout must never be mistaken for
# "the upsert failed" — it is reported separately.
DEFAULT_TASK_TIMEOUT = 300.0
DEFAULT_TASK_POLL_INTERVAL = 0.5

# Terminal task states per the Meilisearch task API.
TASK_SUCCEEDED = "succeeded"
TASK_FAILED = "failed"
TASK_CANCELED = "canceled"


class MeiliTaskError(RuntimeError):
    """A Meilisearch task reached a terminal non-success state, or the
    task could not be read at all. Raised instead of letting the caller
    proceed to read a count that does not reflect the upsert."""


def _task_uid_from_response(resp: httpx.Response) -> int | None:
    """Extract the Meilisearch task uid from an async-accepted response.

    A successful document POST returns 202 with a body like
    ``{"taskUid": 1078, "indexUid": "aqua_cortex", "status": "enqueued"}``.
    Returns ``None`` when the body carries no usable uid — the caller
    then has no task to wait on, and must treat that as "cannot confirm
    the upsert landed" rather than silently reading a stale count.
    """
    try:
        body = resp.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    uid = body.get("taskUid")
    if uid is None:
        return None
    try:
        return int(uid)
    except (TypeError, ValueError):
        return None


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
    # How long to wait for an asynchronous Meilisearch task to reach a
    # terminal state, and how often to poll it. See kanban t_6510962c.
    task_timeout: float = DEFAULT_TASK_TIMEOUT
    task_poll_interval: float = DEFAULT_TASK_POLL_INTERVAL

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def health(self) -> bool:
        with httpx.Client(timeout=10.0) as client:
            r = client.get(f"{self.base_url.rstrip('/')}/health")
            return r.status_code == 200 and r.json().get("status") == "available"

    def get_task(self, task_uid: int) -> dict:
        """Fetch one task by uid.

        Raises ``MeiliTaskError`` when the task cannot be read at all —
        an unreadable task is indistinguishable from an unfinished one,
        and either way the caller must not read the index count as if the
        upsert had landed.
        """
        base = self.base_url.rstrip("/")
        try:
            with httpx.Client(timeout=15.0) as client:
                r = client.get(
                    f"{base}/tasks/{task_uid}",
                    headers=self._headers(),
                )
            r.raise_for_status()
            body = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MeiliTaskError(
                f"meili: could not read task {task_uid} ({type(exc).__name__}: {exc})"
            ) from exc
        if not isinstance(body, dict):
            raise MeiliTaskError(
                f"meili: task {task_uid} returned a non-object body: {body!r}"
            )
        return body

    def wait_for_task(
        self,
        task_uid: int,
        *,
        timeout: float | None = None,
        poll_interval: float | None = None,
    ) -> dict:
        """Block until a Meilisearch task reaches a terminal state.

        Returns the final task object on success. Raises
        ``MeiliTaskError`` if the task failed, was canceled, or could not
        be read; raises ``TimeoutError`` if the task is still
        ``enqueued``/``processing`` when the deadline passes.

        Both failure modes are distinct on purpose: a failed task means
        the upsert was rejected, a timeout means it is still running (or
        the server is wedged). Neither may be reported as success.
        """
        budget = self.task_timeout if timeout is None else timeout
        interval = (
            self.task_poll_interval if poll_interval is None else poll_interval
        )
        deadline = time.monotonic() + budget
        seen_status = "unknown"
        while True:
            task = self.get_task(task_uid)
            status = str(task.get("status") or "")
            if status != seen_status:
                log.info(
                    "meili: task %d status=%s", task_uid, status or "<missing>"
                )
                seen_status = status
            if status == TASK_SUCCEEDED:
                return task
            if status in (TASK_FAILED, TASK_CANCELED):
                detail = task.get("error") or {}
                message = detail.get("message") if isinstance(detail, dict) else None
                raise MeiliTaskError(
                    f"meili: task {task_uid} ended as {status}"
                    + (f": {message}" if message else "")
                )
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"meili: task {task_uid} still {status or '<missing>'} "
                    f"after {budget:.0f}s"
                )
            time.sleep(min(interval, max(0.0, deadline - time.monotonic())))

    def wait_for_tasks(
        self,
        task_uids: Iterable[int],
        *,
        timeout: float | None = None,
        poll_interval: float | None = None,
    ) -> list[dict]:
        """Wait for every task in ``task_uids``, in order.

        Meilisearch processes tasks for one index in submission order, so
        waiting on the LAST uid is sufficient in practice — but waiting on
        each one in turn means a failure in an early batch is reported
        against the batch that actually failed.

        The timeout is a SHARED budget across the whole set, so a
        multi-batch upsert cannot take N times the configured timeout.
        """
        uids = list(task_uids)
        budget = self.task_timeout if timeout is None else timeout
        interval = (
            self.task_poll_interval if poll_interval is None else poll_interval
        )
        deadline = time.monotonic() + budget
        results: list[dict] = []
        for uid in uids:
            remaining = max(0.0, deadline - time.monotonic())
            results.append(
                self.wait_for_task(
                    uid, timeout=remaining, poll_interval=interval
                )
            )
        return results

    def ensure_index(self) -> list[int]:
        """Create the index (if missing) and apply searchable / filterable
        settings + vector embedder config.

        Returns the Meilisearch task uids for the operations that were
        enqueued. Both steps are asynchronous: creating the index and
        updating the settings are background tasks, and the settings
        update is what triggers a rebuild when the embedder config
        changes. The caller must wait for these before upserting
        documents (a document POST to an index whose creation task is
        still pending is rejected with ``index_not_found``) and before
        reading the index count.
        """
        base = self.base_url.rstrip("/")
        task_uids: list[int] = []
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
            else:
                uid = _task_uid_from_response(r)
                if uid is not None:
                    task_uids.append(uid)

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
            else:
                uid = _task_uid_from_response(r)
                if uid is not None:
                    task_uids.append(uid)
        return task_uids

    def _post_with_retry(self, client: httpx.Client, payload: list[dict]) -> int | None:
        """POST a single batch with retry on transient failures.

        Returns the Meilisearch task uid the server assigned to the
        accepted batch (``None`` if the server did not report one). The
        uid is what the caller must wait on before the index can be
        counted — Meilisearch ingests asynchronously, so a successful POST
        only means the batch was ACCEPTED, not applied.

        Raises on persistent failure (the caller — ``upsert_documents`` /
        ``upsert_partial_documents`` — propagates the raise so the indexer
        exits non-zero and the smoke marker is NOT written; that's what
        keeps the marker's "this run succeeded end-to-end" meaning
        intact).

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
                return _task_uid_from_response(resp)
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
    ) -> list[int]:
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

        Returns the Meilisearch task uids for the accepted batches. The
        upsert is ASYNCHRONOUS: a 202 response means the batch was
        accepted, not applied. The caller must wait for these tasks to
        reach ``succeeded`` before reading the index count — see
        ``wait_for_tasks`` and kanban t_6510962c.
        """
        if not docs:
            return []
        budget = byte_budget if byte_budget is not None else self.batch_byte_budget
        total = len(docs)
        # Reuse one HTTP client across batches — connection pooling keeps
        # the per-batch overhead small.
        sent = 0
        task_uids: list[int] = []
        with httpx.Client(timeout=60.0) as client:
            for i, batch in enumerate(_chunked_by_bytes(docs, budget), start=1):
                uid = self._post_with_retry(client, batch)
                if uid is not None:
                    task_uids.append(uid)
                sent += len(batch)
                log.info(
                    "meili: upserted batch %d (%d documents, %d/%d total, task=%s)",
                    i,
                    len(batch),
                    sent,
                    total,
                    uid if uid is not None else "<none>",
                )
        return task_uids

    def upsert_partial_documents(
        self,
        docs: list[dict],
        *,
        byte_budget: int | None = None,
    ) -> list[int]:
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

        Returns the Meilisearch task uids for the accepted batches, for
        the same reason ``upsert_documents`` does: the write is
        asynchronous. The linker currently ignores them (it does not
        read a count afterwards), so this is an additive API change
        only — see kanban t_6510962c.
        """
        if not docs:
            return []
        # Strip _vectors from the body — server-side preservation handles
        # the embedding; sending it would just waste bandwidth.
        payload = [
            {k: v for k, v in d.items() if k != "_vectors"} for d in docs
        ]
        budget = byte_budget if byte_budget is not None else self.batch_byte_budget
        total = len(payload)
        sent = 0
        task_uids: list[int] = []
        with httpx.Client(timeout=60.0) as client:
            for i, batch in enumerate(_chunked_by_bytes(payload, budget), start=1):
                uid = self._post_with_retry(client, batch)
                if uid is not None:
                    task_uids.append(uid)
                sent += len(batch)
                log.info(
                    "meili: partial-upserted batch %d (%d documents, %d/%d total, task=%s)",
                    i,
                    len(batch),
                    sent,
                    total,
                    uid if uid is not None else "<none>",
                )
        return task_uids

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
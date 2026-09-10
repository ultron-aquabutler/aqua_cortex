"""Tests for cortex/meili.py byte-bounded batched upserts + retry.

Regression tests for kanban t_396ab456: the original `upsert_documents()`
POSTed all docs in one unbounded body and a single 3584-dim corpus (~160 MB)
crashed Meilisearch's default 95 MiB payload cap. The fix chunks by
serialized byte size (default 50 MB) and adds per-batch retry on
transient 5xx / transport errors.

We exercise both upsert paths directly against an in-process stub HTTP
server, asserting:

- a small corpus emits one POST (no batching overhead for the trivial case);
- a corpus larger than the byte budget emits multiple POSTs, each under the
  budget;
- a single doc larger than the budget still ships (one-element batch);
- transient 5xx is retried with exponential backoff and succeeds;
- persistent 5xx raises after `max_retries` and stops further batches;
- 4xx is NOT retried (request-shape bug — retrying with the same body
  doesn't help and just delays the real error);
- `upsert_partial_documents` strips `_vectors` AND applies the same
  batching.
"""
from __future__ import annotations

import json
import socket
import threading
import unittest
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from cortex.meili import (
    DEFAULT_BATCH_BYTE_BUDGET,
    MeiliClient,
    _chunked_by_bytes,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _RecordingHandler(BaseHTTPRequestHandler):
    """Generic handler.

    Reads the live responder from the module-level
    ``_CURRENT_RESPONDER`` shim. The handler records each POST body
    in arrival order so the test can assert batch boundaries.
    """

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(body) if body else []
        except json.JSONDecodeError:
            payload = []

        received_list: list[list[dict]] = getattr(self.server, "received")
        received_list.append(payload)

        status, response_body = _CURRENT_RESPONDER(len(received_list), payload)
        if isinstance(response_body, str):
            response_body = response_body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.endswith("/health"):
            self._json(200, {"status": "available"})
            return
        self._json(404, {"message": "not found"})

    def _json(self, status: int, body: Any) -> None:
        buf = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(buf)))
        self.end_headers()
        self.wfile.write(buf)

    def log_message(self, *args: Any, **kwargs: Any) -> None:
        return


class _RecordingServer:
    """ThreadingHTTPServer that records every POST body in arrival order."""

    def __init__(self) -> None:
        self.port = _free_port()
        self.received: list[list[dict]] = []
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", self.port), _RecordingHandler
        )
        self.server.received = self.received  # type: ignore[attr-defined]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            name="rec-meili",
            daemon=True,
        )

    def __enter__(self) -> "_RecordingServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def _set_responder(fn: Callable[[int, Any], tuple[int, str]]) -> None:
    """Test-time override of the handler's response generator."""
    global _CURRENT_RESPONDER
    _CURRENT_RESPONDER = fn


def _reset_responder() -> None:
    """Restore the default 202-OK responder between tests."""
    global _CURRENT_RESPONDER
    _CURRENT_RESPONDER = (
        lambda n, _p: (202, '{"taskUid":%d,"status":"enqueued"}' % n)
    )


def _make_doc(i: Any, body_len: int = 100) -> dict:
    """Doc with a payload of ~body_len chars under `chunk_text`."""
    return {
        "id": f"d{i}",
        "chunk_text": "x" * body_len,
        "_vectors": {"default": [0.1] * 3584},
    }


def _make_client(server: _RecordingServer, **kwargs: Any) -> MeiliClient:
    return MeiliClient(
        base_url=server.base_url,
        index="test",
        api_key="k",
        dim=3584,
        retry_base_delay=0.0,  # speed up tests
        **kwargs,
    )


# Per-test responder shim. The handler reads the responder off the
# dynamic class. Defining it at module scope (staticmethod) avoids the
# implicit-bound-method bug where calling `self.responder(...)` would
# pass `self` as the first arg.
_CURRENT_RESPONDER: Callable[[int, Any], tuple[int, str]] = (
    lambda n, _p: (202, '{"taskUid":%d,"status":"enqueued"}' % n)
)


# --- chunker unit tests ---------------------------------------------------


class ChunkedByBytesTest(unittest.TestCase):
    def test_empty(self) -> None:
        self.assertEqual(list(_chunked_by_bytes([], 1024)), [])

    def test_single_batch_small_corpus(self) -> None:
        # Each doc is ~18 KB (3584-dim vector dominates). Budget
        # 200 KB holds all 5 comfortably in one batch.
        docs = [_make_doc(i, 50) for i in range(5)]
        out = list(_chunked_by_bytes(docs, 200 * 1024))
        self.assertEqual(len(out), 1)
        self.assertEqual(len(out[0]), 5)

    def test_multi_batch_when_oversize(self) -> None:
        # Each doc ~18 KB. Budget 50 KB -> ~2 docs per batch.
        docs = [_make_doc(i, 50) for i in range(6)]
        out = list(_chunked_by_bytes(docs, 50 * 1024))
        self.assertGreaterEqual(len(out), 2)
        # No batch should exceed ~budget+1doc (~68 KB ceiling).
        for batch in out:
            size = sum(
                len(json.dumps(d, ensure_ascii=False).encode("utf-8"))
                for d in batch
            )
            self.assertLessEqual(size, 50 * 1024 + 20 * 1024)
        # All docs preserved across batches.
        self.assertEqual(
            sum(len(b) for b in out),
            len(docs),
        )

    def test_oversized_single_doc_is_force_flushed(self) -> None:
        # A doc larger than the budget must still ship alone.
        # Pick body_len so the doc itself is comfortably over budget.
        huge = _make_doc("huge", body_len=50_000)  # ~70 KB
        small = _make_doc("small", body_len=50)    # ~18 KB
        out = list(_chunked_by_bytes([huge, small], 1024))  # 1 KB budget
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0], [huge])  # huge alone
        self.assertEqual(out[1], [small])


# --- upsert_documents integration ----------------------------------------


class UpsertBatchingTest(unittest.TestCase):
    def test_single_batch_for_small_corpus(self) -> None:
        # 5 docs, ~18 KB each = ~90 KB; budget 10 MB holds them all.
        with _RecordingServer() as srv:
            cli = _make_client(srv, batch_byte_budget=10 * 1024 * 1024)
            docs = [_make_doc(i, 100) for i in range(5)]
            cli.upsert_documents(docs)
            self.assertEqual(len(srv.received), 1)
            self.assertEqual(len(srv.received[0]), 5)

    def test_multi_batch_with_byte_budget(self) -> None:
        # 8 docs of ~18 KB each = ~144 KB; budget 50 KB -> ≥3 POSTs.
        with _RecordingServer() as srv:
            cli = _make_client(srv, batch_byte_budget=50 * 1024)
            docs = [_make_doc(i, 50) for i in range(8)]
            cli.upsert_documents(docs)
            self.assertGreaterEqual(len(srv.received), 3)
            # No batch should exceed ~budget + 1doc (~68 KB ceiling).
            for batch in srv.received:
                size = sum(
                    len(json.dumps(d, ensure_ascii=False).encode("utf-8"))
                    for d in batch
                )
                self.assertLessEqual(size, 50 * 1024 + 20 * 1024)
            # Total docs preserved across all batches.
            self.assertEqual(
                sum(len(b) for b in srv.received),
                8,
            )

    def test_empty_input_does_not_post(self) -> None:
        with _RecordingServer() as srv:
            cli = _make_client(srv)
            cli.upsert_documents([])
            self.assertEqual(srv.received, [])

    def test_oversized_single_doc_ships_alone(self) -> None:
        # Budget 1 KB but doc is ~70 KB -> forced into a one-doc batch.
        with _RecordingServer() as srv:
            cli = _make_client(srv, batch_byte_budget=1024)
            docs = [
                _make_doc("huge", body_len=50_000),
                _make_doc("after", body_len=50),
            ]
            cli.upsert_documents(docs)
            self.assertEqual(len(srv.received), 2)
            self.assertEqual(len(srv.received[0]), 1)
            # _make_doc always prefixes id with "d"; just verify it's
            # the huge doc by body_len via the doc_path field which the
            # tests don't set, so fall back to id presence + order.
            self.assertEqual(srv.received[0][0]["chunk_text"], "x" * 50_000)
            self.assertEqual(srv.received[1][0]["chunk_text"], "x" * 50)


class UpsertRetryTest(unittest.TestCase):
    def setUp(self) -> None:
        _reset_responder()

    def tearDown(self) -> None:
        _reset_responder()

    def test_transient_5xx_retries_then_succeeds(self) -> None:
        with _RecordingServer() as srv:
            attempts = {"n": 0}

            def responder(_attempt_n: int, _payload: Any) -> tuple[int, str]:
                attempts["n"] += 1
                if attempts["n"] == 1:
                    return 503, '{"message":"transient","code":"internal"}'
                return 202, '{"taskUid":1,"status":"enqueued"}'

            _set_responder(responder)
            cli = _make_client(srv, max_retries=3)
            cli.upsert_documents([_make_doc(1)])
            # 1 (failed) + 1 (succeeded) = 2 received calls.
            self.assertEqual(len(srv.received), 2)
            self.assertEqual(attempts["n"], 2)

    def test_persistent_5xx_aborts_with_raise(self) -> None:
        with _RecordingServer() as srv:

            def always_503(_n: int, _p: Any) -> tuple[int, str]:
                return 503, '{"message":"down","code":"internal"}'

            _set_responder(always_503)
            cli = _make_client(srv, max_retries=2)
            with self.assertRaises(httpx.HTTPStatusError):
                cli.upsert_documents([_make_doc(1), _make_doc(2)])
            # 1 (initial) + 2 (retries) = 3 calls. Second doc never sent.
            self.assertEqual(len(srv.received), 3)

    def test_4xx_is_not_retried(self) -> None:
        with _RecordingServer() as srv:

            def always_400(_n: int, _p: Any) -> tuple[int, str]:
                return 400, '{"message":"bad","code":"bad_request"}'

            _set_responder(always_400)
            cli = _make_client(srv, max_retries=5)
            with self.assertRaises(httpx.HTTPStatusError):
                cli.upsert_documents([_make_doc(1)])
            # Exactly one call — no retries on 4xx.
            self.assertEqual(len(srv.received), 1)


# --- upsert_partial_documents --------------------------------------------


class UpsertPartialBatchingTest(unittest.TestCase):
    def setUp(self) -> None:
        _reset_responder()

    def tearDown(self) -> None:
        _reset_responder()

    def test_strips_vectors_and_batches(self) -> None:
        # Partial body is ~254 B per doc (no _vectors). 12 docs of
        # 200 chars each = ~3 KB. Budget 1 KB -> ≥3 POSTs.
        with _RecordingServer() as srv:
            cli = _make_client(srv, batch_byte_budget=1024)
            docs = [_make_doc(i, 200) for i in range(12)]
            cli.upsert_partial_documents(docs)
            self.assertGreaterEqual(len(srv.received), 3)
            # Every batched body MUST have _vectors stripped.
            for batch in srv.received:
                for d in batch:
                    self.assertNotIn("_vectors", d)
            # Total doc count preserved.
            self.assertEqual(
                sum(len(b) for b in srv.received),
                12,
            )

    def test_partial_empty_input_does_not_post(self) -> None:
        with _RecordingServer() as srv:
            cli = _make_client(srv)
            cli.upsert_partial_documents([])
            self.assertEqual(srv.received, [])


class DefaultBudgetTest(unittest.TestCase):
    def test_default_byte_budget_matches_constant(self) -> None:
        # Sanity: the default the field pulls from is the documented
        # 50 MB value. Catches accidental renames / unit drift.
        with _RecordingServer() as srv:
            cli = _make_client(srv)  # no overrides
            self.assertEqual(cli.batch_byte_budget, DEFAULT_BATCH_BYTE_BUDGET)
            self.assertEqual(cli.batch_byte_budget, 50 * 1024 * 1024)
            self.assertEqual(cli.max_retries, 3)


if __name__ == "__main__":
    unittest.main()
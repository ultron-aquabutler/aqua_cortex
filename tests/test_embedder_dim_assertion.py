"""Test that Embedder raises EmbeddingDimMismatch on dim drift.

Regression test for kanban t_29c21e9e — the previous behavior was a
WARNING + continue, which let a wrong-dim vector flow downstream and
produced a Meilisearch 400 that hid for 5+ days. The new behavior is
to raise at the very first mismatched batch so the daily cron exits
non-zero with a headline log line.

We don't need the full stub-server harness from test_smoke_index.py —
httpx's MockTransport is enough here.
"""
from __future__ import annotations

import unittest
from typing import Any

import httpx

from cortex.embedder import Embedder, EmbeddingDimMismatch


def _ok_response(dim: int) -> httpx.Response:
    body = {
        "object": "list",
        "data": [{"index": 0, "embedding": [0.1] * dim, "object": "embedding"}],
        "model": "stub",
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }
    return httpx.Response(200, json=body)


def _wrong_dim_response(wrong_dim: int) -> httpx.Response:
    body = {
        "object": "list",
        "data": [{"index": 0, "embedding": [0.1] * wrong_dim, "object": "embedding"}],
        "model": "stub",
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }
    return httpx.Response(200, json=body)


class DimAssertionTest(unittest.TestCase):
    def test_matching_dim_succeeds(self) -> None:
        """Smoke: 1536-dim configured, 1536-dim returned → no exception."""
        def handler(request: httpx.Request) -> httpx.Response:
            return _ok_response(1536)
        transport = httpx.MockTransport(handler)
        # Build a client-bound embedder manually so we can inject the mock transport.
        # Embedder doesn't currently accept a transport, so we instead point it
        # at a tiny local stub server using BaseHTTPRequestHandler. This keeps
        # the public API clean and exercises the real httpx.Client path.
        import http.server
        import json
        import socket
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        served: list[int] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8") if length else "{}"
                payload = json.loads(body)
                inputs = payload.get("input") or []
                served.append(len(inputs))
                resp = {
                    "object": "list",
                    "data": [
                        {"index": i, "embedding": [0.1] * 1536, "object": "embedding"}
                        for i in range(len(inputs))
                    ],
                    "model": payload.get("model", "stub"),
                    "usage": {"prompt_tokens": 0, "total_tokens": 0},
                }
                buf = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(buf)))
                self.end_headers()
                self.wfile.write(buf)

            def log_message(self, *args: Any, **kwargs: Any) -> None:
                return

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            emb = Embedder(
                base_url=f"http://127.0.0.1:{port}",
                model="stub",
                dim=1536,
                batch_size=2,
                timeout=5.0,
                max_retries=1,
            )
            vecs = emb.embed(["hello", "world"])
            self.assertEqual(len(vecs), 2)
            v0: list[float] = vecs[0]  # type: ignore[assignment]
            v1: list[float] = vecs[1]  # type: ignore[assignment]
            self.assertEqual(len(v0), 1536)
            self.assertEqual(len(v1), 1536)
            self.assertEqual(served, [2], "expected one batch")
        finally:
            server.shutdown()
            server.server_close()

    def test_mismatched_dim_raises(self) -> None:
        """Regression: configured 1536, server returns 3584 → EmbeddingDimMismatch."""
        import http.server
        import json
        import socket
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8") if length else "{}"
                payload = json.loads(body)
                inputs = payload.get("input") or []
                # Return 3584-dim regardless of input.
                resp = {
                    "object": "list",
                    "data": [
                        {"index": i, "embedding": [0.1] * 3584, "object": "embedding"}
                        for i in range(len(inputs))
                    ],
                    "model": payload.get("model", "stub"),
                    "usage": {"prompt_tokens": 0, "total_tokens": 0},
                }
                buf = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(buf)))
                self.end_headers()
                self.wfile.write(buf)

            def log_message(self, *args: Any, **kwargs: Any) -> None:
                return

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            emb = Embedder(
                base_url=f"http://127.0.0.1:{port}",
                model="stub",
                dim=1536,  # mismatch!
                batch_size=1,
                timeout=5.0,
                max_retries=0,
            )
            with self.assertRaises(EmbeddingDimMismatch) as cm:
                emb.embed(["hello"])
            msg = str(cm.exception)
            self.assertIn("expected dim=1536", msg)
            self.assertIn("got 3584", msg)
            self.assertIn("stub", msg)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
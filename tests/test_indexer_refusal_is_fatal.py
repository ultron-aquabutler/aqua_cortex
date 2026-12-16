"""The indexer must not silently skip refused chunks.

Regression coverage for kanban t_aa051eae.

The original defect was not only that the chunker mis-sized chunks - it
was that when the embedder refused one, ``index_obsidian.py`` logged a
WARNING, continued, and the run still exited 0 and wrote a success
marker. The marker recorded "docs=374" while three chunks were missing
from the index, so the failure was invisible for days.

These tests drive the real indexer as a subprocess against stub servers
and assert that a refusal is fatal: non-zero exit, no success marker,
and no documents upserted.

The embedder's 512-token physical limit is NOT mocked away here - the
stub reproduces the server's real refusal contract, including the
"input (N tokens) is too large to process" message the live server
returns. The live-measured equivalent is asserted in
``test_chunker_token_budget.py``.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

EMBED_DIM = 1536


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _FakeEmbedHandler(BaseHTTPRequestHandler):
    """Stub llama.cpp.

    ``state.refuse_tokens`` is the token count at which the server starts
    refusing, mirroring the live server's 512-token physical batch limit.
    A refusal returns the real server's HTTP 500 body.
    """

    state: "_EmbedState"

    def do_POST(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8") if length else ""
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            self.send_response(400)
            self.end_headers()
            return

        if url.path.endswith("/v1/embeddings"):
            inputs = payload.get("input") or []
            limit = self.state.refuse_tokens
            if limit is not None:
                for text in inputs:
                    tokens = self.state.count_tokens(text)
                    if tokens > limit:
                        self._json(
                            500,
                            {
                                "error": {
                                    "code": 500,
                                    "message": (
                                        f"input ({tokens} tokens) is too large "
                                        f"to process. increase the physical batch "
                                        f"size (current batch size: {limit})"
                                    ),
                                    "type": "server_error",
                                }
                            },
                        )
                        return
            data = [
                {"index": i, "embedding": self.state.embed(t), "object": "embedding"}
                for i, t in enumerate(inputs)
            ]
            self._json(
                200,
                {
                    "object": "list",
                    "data": data,
                    "model": payload.get("model", "stub"),
                    "usage": {"prompt_tokens": 0, "total_tokens": 0},
                },
            )
            return

        if url.path.endswith("/tokenize"):
            # The real server's tokenizer route.
            content = payload.get("content") or ""
            self._json(
                200,
                {"tokens": list(range(self.state.count_tokens(content)))},
            )
            return

        self._json(404, {"message": "not found"})

    def _json(self, status: int, payload: Any) -> None:
        buf = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(buf)))
        self.end_headers()
        self.wfile.write(buf)

    def log_message(self, *args: Any, **kwargs: Any) -> None:
        return


class _EmbedState:
    def __init__(self, refuse_tokens: int | None = None) -> None:
        self.refuse_tokens = refuse_tokens
        self.calls: list[str] = []

    @staticmethod
    def count_tokens(text: str) -> int:
        # Mirrors a real tokenizer closely enough for the tests: roughly
        # one token per four characters, plus a bit.
        return max(1, len(text) // 4 + 1)

    @staticmethod
    def embed(text: str) -> list[float]:
        import hashlib
        import math

        seed = hashlib.sha256(text.encode("utf-8")).digest()
        out: list[float] = []
        while len(out) < EMBED_DIM:
            seed = hashlib.sha256(seed).digest()
            for b in seed:
                out.append((b / 255.0) * 2.0 - 1.0)
                if len(out) == EMBED_DIM:
                    break
        norm = math.sqrt(sum(x * x for x in out)) or 1.0
        return [x / norm for x in out]


def _make_embed_handler(state: _EmbedState):
    """Closure over the state, so the handler has no instance attributes to
    shadow. ``socketserver`` assigns ``self.server`` on the instance, so a
    class-level ``server`` attribute does not survive."""

    class Handler(_FakeEmbedHandler):
        pass

    Handler.state = state  # type: ignore[attr-defined]
    return Handler


class _FakeEmbedServer:
    def __init__(self, state: _EmbedState) -> None:
        self.port = _free_port()
        self.state = state
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", self.port), _make_embed_handler(state)
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever, name="fake-embed", daemon=True
        )

    def __enter__(self) -> "_FakeEmbedServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


class _MeiliState:
    def __init__(self) -> None:
        self.docs: list[dict] = []


def _make_meili_handler(state: _MeiliState):
    class Handler(BaseHTTPRequestHandler):
        def _json(self, status: int, payload: Any) -> None:
            buf = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(buf)))
            self.end_headers()
            self.wfile.write(buf)

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if url.path.endswith("/health"):
                self._json(200, {"status": "available"})
                return
            # Async task status. Meilisearch ingests documents
            # asynchronously, so the indexer waits for this task before
            # reading the index count (kanban t_6510962c). The stub
            # reports 'succeeded' immediately — the committed-count
            # regression lives in tests/test_meili_task_wait.py.
            m = re.match(r"^/tasks/(\d+)$", url.path)
            if m:
                self._json(
                    200,
                    {
                        "uid": int(m.group(1)),
                        "status": "succeeded",
                        "type": "documentAdditionOrUpdate",
                        "error": None,
                    },
                )
                return
            m = re.match(r"^/indexes/([^/]+)/stats$", url.path)
            if m:
                self._json(
                    200,
                    {
                        "numberOfDocuments": len(state.docs),
                        "isIndexing": False,
                    },
                )
                return
            self._json(404, {"message": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8") if length else ""
            payload = json.loads(body) if body else {}

            if url.path == "/indexes":
                self._json(202, {"taskUid": 0, "status": "enqueued"})
                return
            m = re.match(r"^/indexes/([^/]+)/documents$", url.path)
            if m:
                items = payload if isinstance(payload, list) else [payload]
                state.docs.extend(items)
                self._json(202, {"taskUid": 1, "status": "enqueued"})
                return
            self._json(404, {"message": "not found"})

        def do_PATCH(self) -> None:  # noqa: N802
            self._json(202, {"taskUid": 2, "status": "enqueued"})

        def log_message(self, *args: Any, **kwargs: Any) -> None:
            return

    return Handler


class _FakeMeiliServer:
    def __init__(self) -> None:
        self.port = _free_port()
        self.state = _MeiliState()
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", self.port), _make_meili_handler(self.state)
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever, name="fake-meili", daemon=True
        )

    def __enter__(self) -> "_FakeMeiliServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


class RefusedChunkIsFatalTest(unittest.TestCase):
    """A refused chunk must fail the run, not shrink the index quietly."""

    def _run_indexer(self, refuse_tokens: int | None) -> tuple[int, str, str, list, Path]:
        repo_root = Path(__file__).resolve().parent.parent
        fixtures = repo_root / "tests" / "fixtures" / "vault"
        self.assertTrue(fixtures.is_dir(), f"missing fixtures at {fixtures}")

        fixture_cfg = repo_root / "tests" / "fixtures" / "aqua_cortex.test.toml"
        fixture_cfg.write_text(
            f"""[indexer]
application = "smoke"
vault_paths = ["{fixtures}"]
chunk_tokens = 100
chunk_overlap = 20
embed_dim = {EMBED_DIM}
"""
        )

        marker_dir = Path(tempfile.mkdtemp(prefix="aqua_cortex_refusal_"))
        state = _EmbedState(refuse_tokens=refuse_tokens)
        with _FakeEmbedServer(state) as embed, _FakeMeiliServer() as meili:
            env = os.environ.copy()
            env.update(
                {
                    "AQUA_CORTEX_APPLICATION": "smoke",
                    "LLAMA_URL": embed.base_url,
                    "LLAMA_MODEL": "stub",
                    "MEILI_URL": meili.base_url,
                    "MEILI_INDEX": "refusal-test",
                    "AQUA_CORTEX_MEILI_KEY": "smoke-key",
                    "AQUA_CORTEX_MARKER_DIR": str(marker_dir),
                    "PYTHONPATH": str(repo_root),
                    "PYTHONUNBUFFERED": "1",
                }
            )
            proc = subprocess.run(
                [sys.executable, "index_obsidian.py", "--config", str(fixture_cfg)],
                cwd=str(repo_root),
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
        return proc.returncode, proc.stdout, proc.stderr, meili.state.docs, marker_dir

    def test_refused_chunk_aborts_the_run(self) -> None:
        rc, out, err, docs, marker_dir = self._run_indexer(refuse_tokens=5)
        try:
            combined = out + err
            self.assertNotEqual(
                rc,
                0,
                f"indexer exited 0 despite refusals\nSTDOUT:\n{out}\nSTDERR:\n{err}",
            )
            self.assertIn(
                "INDEXER_ABORT",
                combined,
                f"no abort marker in output\nSTDOUT:\n{out}\nSTDERR:\n{err}",
            )
            self.assertIn(
                "refused by the embedder",
                combined,
                "the refusal was not reported as a refusal",
            )
            # Nothing may be upserted: the run must not leave a partial
            # index that reports success.
            self.assertEqual(docs, [], "documents were upserted despite refusals")
            # And critically: no success marker.
            markers = list(marker_dir.glob("success_*"))
            self.assertEqual(
                markers,
                [],
                f"a success marker was written despite refusals: {markers}",
            )
        finally:
            shutil.rmtree(marker_dir, ignore_errors=True)

    def test_clean_run_still_succeeds_and_writes_a_marker(self) -> None:
        """The abort path must not break the normal path."""
        rc, out, err, docs, marker_dir = self._run_indexer(refuse_tokens=None)
        try:
            self.assertEqual(
                rc,
                0,
                f"clean run failed\nSTDOUT:\n{out}\nSTDERR:\n{err}",
            )
            self.assertTrue(docs, "clean run upserted nothing")
            markers = list(marker_dir.glob("success_*"))
            self.assertEqual(len(markers), 1, f"expected 1 marker, got {markers}")
            body = markers[0].read_text(encoding="utf-8")
            self.assertIn("docs=", body)
            self.assertIn(f"embed_dim={EMBED_DIM}", body)
        finally:
            shutil.rmtree(marker_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

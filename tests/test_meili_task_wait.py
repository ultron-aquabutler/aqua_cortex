"""Regression coverage for kanban t_6510962c — the async count race.

Meilisearch ingests documents ASYNCHRONOUSLY. ``POST /indexes/{uid}/documents``
returns 202 Accepted with a task uid; the index only reflects the new
documents once that task reaches the ``succeeded`` state.

The 2026-12-16 controlled reindex (parent card t_4a8e1403) hit exactly
this: 514 documents were upserted, the indexer read ``meili.count()``
immediately and got 374 — the PRE-upsert total — then wrote the success
marker with ``docs=514`` / ``index_count=374``. Meilisearch task 1078
finished ~3 seconds later with ``indexedDocuments=514``, and the stats
then showed ``numberOfDocuments=514``.

These tests pin three behaviours:

1. The indexer waits for the upsert task to reach a terminal state before
   it reads the index count, and the marker records the COMMITTED count.
   The stub below deliberately keeps the count stale until the task
   completes, exactly like the live server did.
2. A task that ends ``failed`` or ``canceled`` aborts the run: non-zero
   exit, and NO success marker. A marker is a claim that the run landed;
   a rejected upsert cannot support that claim.
3. A task that never reaches a terminal state TIMES OUT and also aborts
   the run without a marker. A timeout is reported separately from a
   failure — the upsert may still be running, the server may be wedged —
   but neither may be reported as success.

The stub models the live task lifecycle faithfully: the documents are
invisible to ``/indexes/{uid}/stats`` until the task succeeds.
"""
from __future__ import annotations

import hashlib
import json
import math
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


def _fake_embed(text: str) -> list[float]:
    """Deterministic 1536-dim unit vector."""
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


# --- Stub llama.cpp --------------------------------------------------------

class _EmbedState:
    def __init__(self) -> None:
        self.calls: list[str] = []

    @staticmethod
    def count_tokens(text: str) -> int:
        # Roughly one token per four characters, like the real tokenizer.
        return max(1, len(text) // 4 + 1)

    @staticmethod
    def embed(text: str) -> list[float]:
        return _fake_embed(text)


class _FakeEmbedHandler(BaseHTTPRequestHandler):
    state: "_EmbedState"

    def do_POST(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8") if length else ""
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            self._json(400, {"error": "bad json"})
            return

        if url.path.endswith("/v1/embeddings"):
            inputs = payload.get("input") or []
            self._json(
                200,
                {
                    "object": "list",
                    "data": [
                        {"index": i, "embedding": _fake_embed(t), "object": "embedding"}
                        for i, t in enumerate(inputs)
                    ],
                    "model": payload.get("model", "stub"),
                    "usage": {"prompt_tokens": 0, "total_tokens": 0},
                },
            )
            return

        if url.path.endswith("/tokenize"):
            content = payload.get("content") or ""
            self._json(200, {"tokens": list(range(self.state.count_tokens(content)))})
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


class _FakeEmbedServer:
    def __init__(self) -> None:
        self.port = _free_port()
        self.state = _EmbedState()
        handler = type("Handler", (_FakeEmbedHandler,), {"state": self.state})
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), handler)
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


# --- Stub Meilisearch with a real async task lifecycle ---------------------

class _TaskPlan:
    """How a stub task behaves.

    ``outcome``:
      * ``"succeed"`` — the task reports ``enqueued`` for
        ``pending_polls`` polls, then ``processing`` once, then
        ``succeeded`` and the pending documents become visible.
      * ``"fail"``    — the task ends ``failed`` with an error message.
      * ``"cancel"``  — the task ends ``canceled``.
      * ``"hang"``    — the task never leaves ``processing``.
    """

    def __init__(
        self,
        outcome: str = "succeed",
        pending_polls: int = 2,
        error_message: str = "Index not found",
    ) -> None:
        self.outcome = outcome
        self.pending_polls = pending_polls
        self.error_message = error_message


class _FakeMeiliState:
    """Stub Meilisearch state.

    ``committed`` holds documents the index actually contains.
    ``pending`` holds documents accepted by a POST but not yet applied.
    The stats endpoint reports ONLY ``committed`` — that is the whole
    point: it is stale until the task succeeds, exactly like the live
    server was on 2026-12-16.

    Setup tasks (index creation, settings update) always succeed — they
    are not what this test is about. Only the DOCUMENT task follows the
    plan, because that is the task whose completion the index count
    depends on.
    """

    def __init__(self, plan: _TaskPlan) -> None:
        self.plan = plan
        self.committed: list[dict] = []
        self.pending: list[dict] = []
        self.tasks: dict[int, dict] = {}
        self.next_uid = 1
        self.polls: dict[int, int] = {}
        self.task_poll_count = 0

    def enqueue_setup(self, kind: str, index_uid: str | None = None) -> int:
        """Register a setup task (indexCreation / settingsUpdate)."""
        uid = self.next_uid
        self.next_uid += 1
        task: dict = {"uid": uid, "status": "enqueued", "type": kind}
        if index_uid is not None:
            task["indexUid"] = index_uid
        self.tasks[uid] = task
        self.polls[uid] = 0
        return uid

    def enqueue(self, docs: list[dict]) -> int:
        uid = self.next_uid
        self.next_uid += 1
        self.pending.extend(docs)
        self.tasks[uid] = {
            "uid": uid,
            "status": "enqueued",
            "type": "documentAdditionOrUpdate",
        }
        self.polls[uid] = 0
        return uid

    def poll(self, uid: int) -> dict:
        self.task_poll_count += 1
        task = self.tasks.get(uid)
        if task is None:
            return {"uid": uid, "status": "unknown"}
        n = self.polls.get(uid, 0)
        self.polls[uid] = n + 1

        # Setup tasks always succeed; they are not what the plan governs.
        if task.get("type") in ("indexCreation", "settingsUpdate"):
            task["status"] = "succeeded"
            return task

        if self.plan.outcome == "hang":
            task["status"] = "processing"
            return task
        if self.plan.outcome == "fail":
            task["status"] = "failed"
            task["error"] = {
                "message": self.plan.error_message,
                "code": "index_not_found",
                "type": "invalid_request",
            }
            return task
        if self.plan.outcome == "cancel":
            task["status"] = "canceled"
            return task

        # succeed
        if n < self.plan.pending_polls:
            task["status"] = "enqueued"
            return task
        if n == self.plan.pending_polls:
            task["status"] = "processing"
            return task
        task["status"] = "succeeded"
        task["details"] = {"indexedDocuments": len(self.pending)}
        # The documents only become visible NOW — at task completion.
        self.committed.extend(self.pending)
        self.pending = []
        return task

    def stats(self) -> dict:
        return {
            "numberOfDocuments": len(self.committed),
            "isIndexing": bool(self.pending),
        }


def _make_meili_handler(state: _FakeMeiliState):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if url.path.endswith("/health"):
                self._json(200, {"status": "available"})
                return
            m = re.match(r"^/tasks/(\d+)$", url.path)
            if m:
                self._json(200, state.poll(int(m.group(1))))
                return
            m = re.match(r"^/indexes/([^/]+)/stats$", url.path)
            if m:
                self._json(200, state.stats())
                return
            self._json(404, {"message": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8") if length else ""
            try:
                payload = json.loads(body) if body else {}
            except json.JSONDecodeError:
                self._json(400, {"message": "bad json"})
                return

            if url.path == "/indexes":
                uid = payload.get("uid")
                task_uid = state.enqueue_setup("indexCreation", index_uid=uid)
                self._json(
                    202,
                    {
                        "taskUid": task_uid,
                        "indexUid": uid,
                        "status": "enqueued",
                        "type": "indexCreation",
                    },
                )
                return

            m = re.match(r"^/indexes/([^/]+)/documents$", url.path)
            if m:
                items = payload if isinstance(payload, list) else [payload]
                task_uid = state.enqueue(items)
                self._json(
                    202,
                    {
                        "taskUid": task_uid,
                        "indexUid": m.group(1),
                        "status": "enqueued",
                        "type": "documentAdditionOrUpdate",
                    },
                )
                return

            self._json(404, {"message": "not found"})

        def do_PATCH(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
            task_uid = state.enqueue_setup("settingsUpdate")
            self._json(
                202,
                {
                    "taskUid": task_uid,
                    "status": "enqueued",
                    "type": "settingsUpdate",
                },
            )

        def _json(self, status: int, body: Any) -> None:
            buf = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(buf)))
            self.end_headers()
            self.wfile.write(buf)

        def log_message(self, *args: Any, **kwargs: Any) -> None:
            return

    return Handler


class _FakeMeiliServer:
    def __init__(self, state: _FakeMeiliState) -> None:
        self.port = _free_port()
        self.state = state
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", self.port), _make_meili_handler(state)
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


# --- The tests -------------------------------------------------------------

class AsyncTaskWaitTest(unittest.TestCase):
    """The indexer must wait for the Meilisearch upsert task before it
    counts the index or writes the success marker."""

    def _run_indexer(
        self,
        plan: _TaskPlan,
        *,
        task_timeout: str = "30",
    ) -> tuple[int, str, str, _FakeMeiliState, Path]:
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

        marker_dir = Path(tempfile.mkdtemp(prefix="aqua_cortex_taskwait_"))
        state = _FakeMeiliState(plan)
        with _FakeEmbedServer() as embed, _FakeMeiliServer(state) as meili:
            env = os.environ.copy()
            env.update(
                {
                    "AQUA_CORTEX_APPLICATION": "smoke",
                    "LLAMA_URL": embed.base_url,
                    "LLAMA_MODEL": "stub",
                    "MEILI_URL": meili.base_url,
                    "MEILI_INDEX": "taskwait-test",
                    "AQUA_CORTEX_MEILI_KEY": "smoke-key",
                    "AQUA_CORTEX_MARKER_DIR": str(marker_dir),
                    # Keep the timeout short so the hang case finishes fast.
                    "AQUA_CORTEX_MEILI_TASK_TIMEOUT": task_timeout,
                    "AQUA_CORTEX_MEILI_TASK_POLL_INTERVAL": "0.01",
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
                timeout=180,
            )
        return proc.returncode, proc.stdout, proc.stderr, state, marker_dir

    def test_marker_records_the_committed_count_not_the_stale_one(self) -> None:
        """The regression test for the 2026-12-16 incident.

        The stub keeps the count STALE (0 documents) until the upsert
        task completes. Before the fix the indexer read that stale 0 and
        wrote ``index_count=0`` next to ``docs=<n>``. It must now wait
        for the task and record the committed count.
        """
        rc, out, err, state, marker_dir = self._run_indexer(_TaskPlan("succeed"))
        try:
            combined = out + err
            self.assertEqual(
                rc, 0, f"indexer exited non-zero\nSTDOUT:\n{out}\nSTDERR:\n{err}"
            )
            markers = list(marker_dir.glob("success_*"))
            self.assertEqual(
                len(markers), 1, f"expected exactly 1 success marker, got {markers}"
            )
            body = markers[0].read_text(encoding="utf-8")

            docs_match = re.search(r"^docs=(\d+)$", body, re.M)
            count_match = re.search(r"^index_count=(\d+)$", body, re.M)
            self.assertIsNotNone(docs_match, f"no docs= field in marker:\n{body}")
            self.assertIsNotNone(
                count_match, f"no index_count= field in marker:\n{body}"
            )
            docs = int(docs_match.group(1))
            index_count = int(count_match.group(1))
            committed = len(state.committed)

            self.assertGreater(committed, 0, "the stub committed no documents")
            self.assertEqual(
                index_count,
                committed,
                f"marker's index_count does not match the committed count\n"
                f"marker body:\n{body}\nstderr:\n{err}",
            )
            self.assertNotEqual(
                index_count,
                0,
                f"marker recorded the STALE pre-task count\nmarker body:\n{body}",
            )
            self.assertEqual(
                docs,
                committed,
                f"marker's docs does not match the committed count\nmarker body:\n{body}",
            )
            # The task must actually have been polled — a run that never
            # asked about the task cannot know the count is committed.
            self.assertGreater(
                state.task_poll_count,
                0,
                "the indexer never polled a Meilisearch task",
            )
        finally:
            shutil.rmtree(marker_dir, ignore_errors=True)

    def test_failed_task_aborts_without_writing_a_marker(self) -> None:
        rc, out, err, state, marker_dir = self._run_indexer(_TaskPlan("fail"))
        try:
            combined = out + err
            self.assertNotEqual(
                rc, 0, f"indexer exited 0 despite a failed task\n{combined}"
            )
            self.assertIn("INDEXER_ABORT", combined, f"no abort line\n{combined}")
            markers = list(marker_dir.glob("success_*"))
            self.assertEqual(
                markers,
                [],
                f"a success marker was written despite a failed upsert: {markers}",
            )
        finally:
            shutil.rmtree(marker_dir, ignore_errors=True)

    def test_canceled_task_aborts_without_writing_a_marker(self) -> None:
        rc, out, err, state, marker_dir = self._run_indexer(_TaskPlan("cancel"))
        try:
            combined = out + err
            self.assertNotEqual(
                rc, 0, f"indexer exited 0 despite a canceled task\n{combined}"
            )
            self.assertIn("INDEXER_ABORT", combined, f"no abort line\n{combined}")
            markers = list(marker_dir.glob("success_*"))
            self.assertEqual(
                markers,
                [],
                f"a success marker was written despite a canceled upsert: {markers}",
            )
        finally:
            shutil.rmtree(marker_dir, ignore_errors=True)

    def test_unfinished_task_times_out_without_writing_a_marker(self) -> None:
        """A task that never terminates must time out, not hang forever
        and not be reported as success."""
        rc, out, err, state, marker_dir = self._run_indexer(
            _TaskPlan("hang"), task_timeout="3"
        )
        try:
            combined = out + err
            self.assertNotEqual(
                rc, 0, f"indexer exited 0 despite an unfinished task\n{combined}"
            )
            self.assertIn("INDEXER_ABORT", combined, f"no abort line\n{combined}")
            markers = list(marker_dir.glob("success_*"))
            self.assertEqual(
                markers,
                [],
                f"a success marker was written despite an unfinished upsert: {markers}",
            )
        finally:
            shutil.rmtree(marker_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

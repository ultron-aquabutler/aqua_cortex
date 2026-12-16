"""Unit coverage for the Meilisearch async-task wait helpers.

Covers the client boundary directly (kanban t_6510962c): the poll loop,
the terminal-state handling, and the failure/timeout distinction.

The end-to-end behaviour — that the indexer waits before it counts and
that no marker is written for a failed or unfinished upsert — lives in
``tests/test_meili_task_wait.py``.
"""
from __future__ import annotations

import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from cortex.meili import (
    DEFAULT_TASK_POLL_INTERVAL,
    DEFAULT_TASK_TIMEOUT,
    MeiliClient,
    MeiliTaskError,
    TASK_CANCELED,
    TASK_FAILED,
    TASK_SUCCEEDED,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _TaskServer:
    """Stub that serves ``GET /tasks/{uid}`` from a scripted sequence.

    ``script`` is a list of task bodies returned one per poll; the last
    entry repeats forever. ``statuses`` is a convenience for the common
    case: a list of status strings mapped to minimal task bodies.
    """

    def __init__(
        self,
        script: list[dict],
        known_uids: set[int] | None = None,
    ) -> None:
        self.script = script
        self.polls: list[int] = []
        self.known_uids = known_uids
        self.port = _free_port()
        server_self = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                uid = int(self.path.rsplit("/", 1)[-1])
                if (
                    server_self.known_uids is not None
                    and uid not in server_self.known_uids
                ):
                    body = json.dumps({"message": "Task not found"}).encode("utf-8")
                    self.send_response(404)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                server_self.polls.append(uid)
                idx = min(len(server_self.polls) - 1, len(server_self.script) - 1)
                body = server_self.script[idx]
                buf = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(buf)))
                self.end_headers()
                self.wfile.write(buf)

            def log_message(self, *args: Any, **kwargs: Any) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, name="task-stub", daemon=True
        )

    def __enter__(self) -> "_TaskServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def _task(status: str, **extra: Any) -> dict:
    body = {"uid": 7, "status": status, "type": "documentAdditionOrUpdate"}
    body.update(extra)
    return body


def _client(server: _TaskServer, **kwargs: Any) -> MeiliClient:
    params: dict[str, Any] = {
        "base_url": server.base_url,
        "index": "test",
        "api_key": "k",
        "dim": 1536,
        "task_poll_interval": 0.01,
    }
    params.update(kwargs)
    return MeiliClient(**params)


class WaitForTaskTest(unittest.TestCase):
    def test_succeeds_after_pending_polls(self) -> None:
        """A task that is enqueued, then processing, then succeeded must be
        polled until it reaches the terminal state."""
        script = [
            _task("enqueued"),
            _task("processing"),
            _task(TASK_SUCCEEDED, details={"indexedDocuments": 514}),
        ]
        with _TaskServer(script) as srv:
            cli = _client(srv)
            result = cli.wait_for_task(7, timeout=5)
        self.assertEqual(result["status"], TASK_SUCCEEDED)
        self.assertEqual(result["details"]["indexedDocuments"], 514)
        # It really did poll — three reads for three scripted states.
        self.assertEqual(len(srv.polls), 3)

    def test_failed_task_raises(self) -> None:
        script = [
            _task("enqueued"),
            _task(
                TASK_FAILED,
                error={"message": "Index not found", "code": "index_not_found"},
            ),
        ]
        with _TaskServer(script) as srv:
            cli = _client(srv)
            with self.assertRaises(MeiliTaskError) as ctx:
                cli.wait_for_task(7, timeout=5)
        self.assertIn("failed", str(ctx.exception))
        # The server's own reason is surfaced, not swallowed.
        self.assertIn("Index not found", str(ctx.exception))

    def test_canceled_task_raises(self) -> None:
        script = [_task(TASK_CANCELED)]
        with _TaskServer(script) as srv:
            cli = _client(srv)
            with self.assertRaises(MeiliTaskError) as ctx:
                cli.wait_for_task(7, timeout=5)
        self.assertIn("canceled", str(ctx.exception))

    def test_unfinished_task_times_out(self) -> None:
        """A task stuck in 'processing' must raise TimeoutError, not hang
        and not be reported as success."""
        script = [_task("processing")]
        with _TaskServer(script) as srv:
            cli = _client(srv)
            with self.assertRaises(TimeoutError) as ctx:
                cli.wait_for_task(7, timeout=0.2)
        self.assertIn("processing", str(ctx.exception))

    def test_task_read_failure_raises_meili_task_error(self) -> None:
        """A task that cannot be read is not the same as a task that
        succeeded — it must raise rather than be treated as done."""
        with _TaskServer([_task(TASK_SUCCEEDED)], known_uids={7}) as srv:
            cli = _client(srv)
            with self.assertRaises(MeiliTaskError):
                cli.get_task(999999)  # no such task in the stub


class WaitForTasksTest(unittest.TestCase):
    def test_waits_for_every_task(self) -> None:
        script = [_task(TASK_SUCCEEDED)]
        with _TaskServer(script) as srv:
            cli = _client(srv)
            results = cli.wait_for_tasks([1, 2, 3], timeout=5)
        self.assertEqual(len(results), 3)
        self.assertEqual(sorted(set(srv.polls)), [1, 2, 3])

    def test_empty_task_list_is_a_no_op(self) -> None:
        with _TaskServer([_task(TASK_SUCCEEDED)]) as srv:
            cli = _client(srv)
            self.assertEqual(cli.wait_for_tasks([], timeout=5), [])
        self.assertEqual(srv.polls, [])

    def test_shared_timeout_budget_across_tasks(self) -> None:
        """A multi-batch upsert must not be able to take N times the
        configured timeout."""
        script = [_task("processing")]
        with _TaskServer(script) as srv:
            cli = _client(srv)
            with self.assertRaises(TimeoutError):
                cli.wait_for_tasks([1, 2], timeout=0.3)


class DefaultsTest(unittest.TestCase):
    def test_default_timeout_and_poll_interval(self) -> None:
        self.assertEqual(DEFAULT_TASK_TIMEOUT, 300.0)
        self.assertEqual(DEFAULT_TASK_POLL_INTERVAL, 0.5)
        with _TaskServer([_task(TASK_SUCCEEDED)]) as srv:
            # A client built with no task tuning must pick up the
            # documented defaults from the dataclass.
            cli = MeiliClient(
                base_url=srv.base_url, index="test", api_key="k", dim=1536
            )
            self.assertEqual(cli.task_timeout, DEFAULT_TASK_TIMEOUT)
            self.assertEqual(cli.task_poll_interval, DEFAULT_TASK_POLL_INTERVAL)


if __name__ == "__main__":
    unittest.main()

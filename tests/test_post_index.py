"""Tests for the post-index enrichment trigger (cortex/post_index.py).

The trigger decides *whether* the Phase 2 live-state linker should run.
It is exercised here with entirely injected providers — no Docker socket,
no kanban SQLite file, no git checkout, no Meilisearch, no network.

Covered behaviours:

  * success gating — a fresh successful signal plus an attributable
    marker lets the linker run exactly once;
  * marker staleness / failure — a marker from an earlier run, a marker
    with no timestamp, a missing marker, and a marker whose document
    count disagrees with the index are all refused;
  * idempotency — re-triggering the same run does no work the second
    time, while a genuinely new run proceeds;
  * linker error reporting — a linker that raises is reported as a
    distinct, retryable failure, distinct from a gate skip and distinct
    from an index failure.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cortex.post_index import (
    CompletionLedger,
    CompletionSignal,
    DirectoryMarkerProvider,
    FileCompletionSignalProvider,
    LinkerUnconfiguredError,
    MarkerInfo,
    Outcome,
    PostIndexTrigger,
    TriggerConfig,
)

NOW = datetime(2026, 12, 15, 19, 0, 0, tzinfo=timezone.utc)
RUN_START = NOW - timedelta(minutes=20)
RUN_FINISH = NOW - timedelta(minutes=15)


def _signal(
    *,
    task_id: str = "task-abc123",
    started_at: datetime = RUN_START,
    finished_at: datetime | None = RUN_FINISH,
    success: bool = True,
    exit_code: int | None = 0,
) -> CompletionSignal:
    return CompletionSignal(
        task_id=task_id,
        started_at=started_at,
        success=success,
        finished_at=finished_at,
        exit_code=exit_code,
        source="test",
    )


class _StubSignalProvider:
    def __init__(self, signal: CompletionSignal | None):
        self._signal = signal

    def latest_signal(self) -> CompletionSignal | None:
        return self._signal


class _StubMarkerProvider:
    def __init__(self, marker: MarkerInfo | None):
        self._marker = marker

    def latest_marker(self) -> MarkerInfo | None:
        return self._marker


class _StubLinker:
    """Records its invocations; optionally raises."""

    def __init__(self, *, updated: int = 7, raises: Exception | None = None, index_count: int | None = 374):
        self.updated = updated
        self.raises = raises
        self.calls = 0
        if index_count is not None:
            self.index_count = lambda: index_count  # type: ignore[attr-defined]

    def __call__(self) -> int:
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        return self.updated


def _marker(
    *,
    indexed_at: datetime | None = RUN_FINISH,
    docs: int | None = 374,
    index_count: int | None = 374,
    path: str = "/var/lib/aqua_cortex/success_2026-12-15",
) -> MarkerInfo:
    return MarkerInfo(
        path=Path(path),
        indexed_at=indexed_at,
        docs=docs,
        index_count=index_count,
        model="Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",
        embed_dim=1536,
        application="aqua_cortex",
    )


class _TriggerTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name) / "state"
        self.addCleanup(self._tmp.cleanup)

    def make_trigger(
        self,
        *,
        signal: CompletionSignal | None,
        marker: MarkerInfo | None,
        linker: _StubLinker | None = None,
        config: TriggerConfig | None = None,
    ) -> tuple[PostIndexTrigger, _StubLinker]:
        linker = linker or _StubLinker()
        trigger = PostIndexTrigger(
            signal_provider=_StubSignalProvider(signal),
            marker_provider=_StubMarkerProvider(marker),
            ledger=CompletionLedger(self.state_dir),
            linker=linker,
            config=config,
            now=lambda: NOW,
        )
        return trigger, linker


# ---------------------------------------------------------------------------
# Success gating
# ---------------------------------------------------------------------------


class TestSuccessGating(_TriggerTestBase):
    def test_fresh_success_with_attributable_marker_enriches(self) -> None:
        trigger, linker = self.make_trigger(
            signal=_signal(),
            marker=_marker(),
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.ENRICHED)
        self.assertTrue(result.enriched)
        self.assertFalse(result.gated)
        self.assertEqual(linker.calls, 1)
        self.assertEqual(result.docs_updated, 7)
        self.assertEqual(result.task_id, "task-abc123")

    def test_missing_signal_is_a_gate_skip_not_a_failure(self) -> None:
        trigger, linker = self.make_trigger(signal=None, marker=_marker())
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.NO_COMPLETION_SIGNAL)
        self.assertTrue(result.gated)
        self.assertEqual(linker.calls, 0)

    def test_failed_index_run_is_reported_distinctly(self) -> None:
        trigger, linker = self.make_trigger(
            signal=_signal(success=False, exit_code=1),
            marker=_marker(),
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.INDEX_NOT_SUCCESSFUL)
        self.assertTrue(result.gated)
        self.assertNotEqual(result.outcome, Outcome.LINKER_FAILED)
        self.assertEqual(linker.calls, 0)

    def test_stale_signal_is_refused(self) -> None:
        stale_start = NOW - timedelta(days=2)
        trigger, linker = self.make_trigger(
            signal=_signal(started_at=stale_start, finished_at=stale_start + timedelta(minutes=5)),
            marker=_marker(indexed_at=stale_start + timedelta(minutes=5)),
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.STALE_COMPLETION_SIGNAL)
        self.assertTrue(result.gated)
        self.assertEqual(linker.calls, 0)


# ---------------------------------------------------------------------------
# Marker staleness / failure
# ---------------------------------------------------------------------------


class TestMarkerGating(_TriggerTestBase):
    def test_missing_marker_is_refused(self) -> None:
        trigger, linker = self.make_trigger(signal=_signal(), marker=None)
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.NO_MARKER)
        self.assertTrue(result.gated)
        self.assertEqual(linker.calls, 0)

    def test_marker_from_an_earlier_run_is_refused(self) -> None:
        # The marker predates the run: it belongs to the previous day's
        # index, not to this one.
        old = RUN_START - timedelta(days=1)
        trigger, linker = self.make_trigger(
            signal=_signal(),
            marker=_marker(indexed_at=old),
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.MARKER_NOT_ATTRIBUTABLE)
        self.assertTrue(result.gated)
        self.assertEqual(linker.calls, 0)

    def test_marker_without_timestamp_cannot_be_attributed(self) -> None:
        trigger, linker = self.make_trigger(
            signal=_signal(),
            marker=_marker(indexed_at=None),
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.MARKER_NOT_ATTRIBUTABLE)
        self.assertTrue(result.gated)
        self.assertEqual(linker.calls, 0)

    def test_marker_with_stale_document_count_is_refused(self) -> None:
        # The marker says 374 docs, the index says 120 — the marker is
        # describing a different index state.
        linker = _StubLinker(index_count=120)
        trigger, _ = self.make_trigger(
            signal=_signal(),
            marker=_marker(docs=374),
            linker=linker,
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.MARKER_INCONSISTENT)
        self.assertTrue(result.gated)
        self.assertEqual(linker.calls, 0)

    def test_marker_age_window_is_enforced(self) -> None:
        # The marker is inside the run's window but older than the
        # maximum marker age.
        config = TriggerConfig(max_marker_age=timedelta(minutes=10))
        trigger, linker = self.make_trigger(
            signal=_signal(),
            marker=_marker(indexed_at=NOW - timedelta(hours=6)),
            config=config,
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.MARKER_NOT_ATTRIBUTABLE)
        self.assertEqual(linker.calls, 0)


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


class TestIdempotency(_TriggerTestBase):
    def test_same_run_twice_enriches_once(self) -> None:
        trigger, linker = self.make_trigger(signal=_signal(), marker=_marker())
        first = trigger.run()
        second = trigger.run()
        self.assertEqual(first.outcome, Outcome.ENRICHED)
        self.assertEqual(second.outcome, Outcome.ALREADY_ENRICHED)
        self.assertTrue(second.enriched)
        self.assertEqual(linker.calls, 1)

    def test_a_new_run_enriches_again(self) -> None:
        trigger, linker = self.make_trigger(signal=_signal(), marker=_marker())
        trigger.run()
        # A different task with a different start time is a different run.
        trigger2, linker2 = self.make_trigger(
            signal=_signal(
                task_id="task-def456",
                started_at=RUN_START + timedelta(minutes=5),
                finished_at=RUN_FINISH + timedelta(minutes=5),
            ),
            marker=_marker(indexed_at=RUN_FINISH + timedelta(minutes=5)),
        )
        result = trigger2.run()
        self.assertEqual(result.outcome, Outcome.ENRICHED)
        self.assertEqual(linker2.calls, 1)

    def test_run_key_is_stable_for_the_same_run(self) -> None:
        a = _signal()
        b = _signal()
        self.assertEqual(a.run_key, b.run_key)
        c = _signal(task_id="other")
        self.assertNotEqual(a.run_key, c.run_key)

    def test_failed_enrichment_remains_retryable(self) -> None:
        # A linker failure must NOT be recorded as a completed
        # enrichment — otherwise the retry would be skipped.
        failing = _StubLinker(raises=RuntimeError("meilisearch unreachable"))
        trigger, _ = self.make_trigger(
            signal=_signal(),
            marker=_marker(),
            linker=failing,
        )
        first = trigger.run()
        self.assertEqual(first.outcome, Outcome.LINKER_FAILED)

        # Retry with a working linker: it must run, not be skipped.
        working = _StubLinker()
        trigger2, _ = self.make_trigger(
            signal=_signal(),
            marker=_marker(),
            linker=working,
        )
        second = trigger2.run()
        self.assertEqual(second.outcome, Outcome.ENRICHED)
        self.assertEqual(working.calls, 1)


# ---------------------------------------------------------------------------
# Linker error reporting
# ---------------------------------------------------------------------------


class TestLinkerErrorReporting(_TriggerTestBase):
    def test_linker_failure_is_distinct_from_a_gate_skip(self) -> None:
        failing = _StubLinker(raises=RuntimeError("boom"))
        trigger, _ = self.make_trigger(
            signal=_signal(),
            marker=_marker(),
            linker=failing,
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.LINKER_FAILED)
        self.assertFalse(result.gated)
        self.assertFalse(result.enriched)
        self.assertIn("RuntimeError", result.detail)
        self.assertIn("boom", result.detail)

    def test_linker_failure_is_distinct_from_index_failure(self) -> None:
        failing = _StubLinker(raises=RuntimeError("boom"))
        trigger, _ = self.make_trigger(
            signal=_signal(success=False, exit_code=2),
            marker=_marker(),
            linker=failing,
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.INDEX_NOT_SUCCESSFUL)
        self.assertNotEqual(result.outcome, Outcome.LINKER_FAILED)
        self.assertEqual(failing.calls, 0)

    def test_linker_failure_is_recorded_in_the_ledger(self) -> None:
        failing = _StubLinker(raises=RuntimeError("boom"))
        trigger, _ = self.make_trigger(
            signal=_signal(),
            marker=_marker(),
            linker=failing,
        )
        result = trigger.run()
        ledger = CompletionLedger(self.state_dir)
        record = ledger.get(result.run_key or "")
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.outcome, Outcome.LINKER_FAILED)

    def test_unconfigured_linker_is_distinct_from_a_linker_failure(self) -> None:
        # A missing input never touched the index — it must not be
        # reported as a linker runtime failure.
        unconfigured = _StubLinker(raises=LinkerUnconfiguredError("no swarm file"))
        trigger, _ = self.make_trigger(
            signal=_signal(),
            marker=_marker(),
            linker=unconfigured,
        )
        result = trigger.run()
        self.assertEqual(result.outcome, Outcome.CONFIGURATION_FAILED)
        self.assertNotEqual(result.outcome, Outcome.LINKER_FAILED)
        self.assertFalse(result.gated)
        self.assertIn("no swarm file", result.detail)


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------


class TestProviders(_TriggerTestBase):
    def test_file_signal_provider_reads_and_validates(self) -> None:
        path = Path(self._tmp.name) / "completion_signal.json"
        path.write_text(
            json.dumps(
                {
                    "task_id": "task-xyz",
                    "started_at": "2026-12-15T18:40:00Z",
                    "finished_at": "2026-12-15T18:55:00Z",
                    "success": True,
                    "exit_code": 0,
                    "source": "observer",
                }
            ),
            encoding="utf-8",
        )
        provider = FileCompletionSignalProvider(path)
        signal = provider.latest_signal()
        self.assertIsNotNone(signal)
        assert signal is not None
        self.assertEqual(signal.task_id, "task-xyz")
        self.assertTrue(signal.success)
        self.assertEqual(signal.started_at.year, 2026)

    def test_file_signal_provider_rejects_malformed_signal(self) -> None:
        path = Path(self._tmp.name) / "completion_signal.json"
        path.write_text(json.dumps({"task_id": "x"}), encoding="utf-8")
        provider = FileCompletionSignalProvider(path)
        self.assertIsNone(provider.latest_signal())

    def test_file_signal_provider_missing_file_is_none(self) -> None:
        provider = FileCompletionSignalProvider(Path(self._tmp.name) / "nope.json")
        self.assertIsNone(provider.latest_signal())

    def test_directory_marker_provider_picks_newest_marker(self) -> None:
        marker_dir = Path(self._tmp.name) / "markers"
        marker_dir.mkdir()
        (marker_dir / "success_2026-12-14").write_text(
            "indexed_at=2026-12-14T10:00:00+00:00\ndocs=100\n", encoding="utf-8"
        )
        newer = marker_dir / "success_2026-12-15"
        newer.write_text(
            "indexed_at=2026-12-15T10:00:00+00:00\ndocs=374\n", encoding="utf-8"
        )
        import os
        import time

        os.utime(newer, (time.time(), time.time() + 10))
        provider = DirectoryMarkerProvider(marker_dir)
        marker = provider.latest_marker()
        self.assertIsNotNone(marker)
        assert marker is not None
        self.assertEqual(marker.path.name, "success_2026-12-15")
        self.assertEqual(marker.docs, 374)

    def test_directory_marker_provider_no_markers_is_none(self) -> None:
        marker_dir = Path(self._tmp.name) / "empty"
        marker_dir.mkdir()
        provider = DirectoryMarkerProvider(marker_dir)
        self.assertIsNone(provider.latest_marker())

    def test_marker_parse_reads_all_fields(self) -> None:
        path = Path(self._tmp.name) / "success_2026-12-15"
        path.write_text(
            "indexed_at=2026-12-15T18:51:58+00:00\n"
            "docs=374\n"
            "index_count=374\n"
            "model=Qwen2.5-1.5B-Instruct-Q4_K_M.gguf\n"
            "embed_dim=1536\n"
            "application=aqua_cortex\n",
            encoding="utf-8",
        )
        info = MarkerInfo.parse(path)
        self.assertEqual(info.docs, 374)
        self.assertEqual(info.index_count, 374)
        self.assertEqual(info.embed_dim, 1536)
        self.assertEqual(info.application, "aqua_cortex")
        self.assertIsNotNone(info.indexed_at)


if __name__ == "__main__":
    unittest.main()

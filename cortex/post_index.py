"""Post-index enrichment trigger for aqua_cortex (Phase 2 live-state).

The linker in ``link_live_state.py`` joins each indexed chunk with live
aqua-swarm service state, kanban cards, and git commits.  It is
idempotent by construction — it upserts partial documents and never
deletes or recreates the index.

What it does *not* do is decide **whether** it should run.  Running the
linker against a half-written or failed index produces garbage joins, and
running it twice for the same index run re-does work for no benefit.

This module owns that decision.  It is deliberately built around
injectable providers so the trigger can be exercised end-to-end in tests
without a Docker socket, a kanban SQLite file, a git checkout, or a live
Meilisearch:

  * ``CompletionSignalProvider`` — where "the index run finished, and it
    succeeded" comes from.  The production implementation reads a
    signal file written by an approved constrained observer; tests
    inject a stub.
  * ``MarkerProvider`` — where the indexer's success marker comes from.
  * ``SwarmStateProvider`` / ``KanbanStateProvider`` / ``GitStateProvider``
    — read-only snapshots of the live-state sources.
  * ``MeiliDocumentWriter`` — an *index-scoped* Meilisearch write
    credential.

Gating rules (in order):

  1. There must be a completion signal.  A missing signal is a skip, not
     a failure — nothing has run yet.
  2. The signal must report success.  A failed or incomplete index run
     is reported distinctly from a linker failure.
  3. The signal must be *fresh* — recent enough that we are not
     enriching against a stale index.
  4. There must be a success marker, and that marker must be
     *attributable to this run*.  An unattributable marker (from a
     different run, or older than the run) is refused.

Attribution is the protection against "this marker belongs to a
different run".  The marker is deliberately NOT cross-checked against
the live index's document count: ``docs=`` is the number of documents
*that run* upserted, while the index count is the cumulative
population of an index that only ever grows (chunk-id churn leaves
orphans behind), so the two are not comparable quantities.  See
``_marker_gate`` for the full reasoning.

If the same run is presented again after a successful enrichment, the
trigger reports ``already_enriched`` and does no work — the idempotency
key is derived from the run identity, so a re-trigger of the same task
is a no-op while a genuinely new run proceeds.

Nothing here mutates the index beyond the linker's own partial upserts,
and nothing here needs privileges the linker itself does not already
require.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

log = logging.getLogger("aqua_cortex.post_index")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp, tolerating a trailing ``Z``."""
    if not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


# --------------------------------------------------------------------------
# Outcomes
# --------------------------------------------------------------------------


class Outcome(str, Enum):
    """Why the trigger did (or did not) enrich.

    The distinction that matters operationally is ``LINKER_FAILED`` versus
    everything else: a linker failure means the index is fine but the
    enrichment did not happen, and it is safe to retry the enrichment
    alone without re-running the indexer.
    """

    ENRICHED = "enriched"
    ALREADY_ENRICHED = "already_enriched"
    # Gate outcomes — nothing was attempted.
    NO_COMPLETION_SIGNAL = "no_completion_signal"
    INDEX_NOT_SUCCESSFUL = "index_not_successful"
    STALE_COMPLETION_SIGNAL = "stale_completion_signal"
    NO_MARKER = "no_marker"
    MARKER_NOT_ATTRIBUTABLE = "marker_not_attributable"
    # Failure outcomes — the enrichment could not be completed.
    LINKER_FAILED = "linker_failed"
    CONFIGURATION_FAILED = "configuration_failed"


#: Outcomes that mean "we deliberately did not enrich".
GATE_OUTCOMES = frozenset(
    {
        Outcome.NO_COMPLETION_SIGNAL,
        Outcome.INDEX_NOT_SUCCESSFUL,
        Outcome.STALE_COMPLETION_SIGNAL,
        Outcome.NO_MARKER,
        Outcome.MARKER_NOT_ATTRIBUTABLE,
    }
)


# --------------------------------------------------------------------------
# Value objects
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class CompletionSignal:
    """Evidence that one specific index run finished successfully.

    ``task_id`` plus ``started_at`` identify the run.  ``success`` is the
    authoritative verdict from the observer — an embedding HTTP 200 in a
    log line is *not* evidence of a completed run and must never be used
    to synthesise this object.
    """

    task_id: str
    started_at: datetime
    success: bool
    finished_at: datetime | None = None
    exit_code: int | None = None
    source: str = ""

    @property
    def run_key(self) -> str:
        """Stable identity of this run, used as the idempotency key."""
        material = f"{self.task_id}|{self.started_at.isoformat()}"
        return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CompletionSignal":
        started = _parse_ts(payload.get("started_at"))
        if not payload.get("task_id") or started is None:
            raise ValueError(
                "completion signal requires 'task_id' and 'started_at'"
            )
        finished = _parse_ts(payload.get("finished_at"))
        success = payload.get("success")
        if not isinstance(success, bool):
            raise ValueError("completion signal requires a boolean 'success'")
        exit_code = payload.get("exit_code")
        if exit_code is not None and type(exit_code) is not int:
            raise ValueError("completion signal 'exit_code' must be an integer")
        return cls(
            task_id=str(payload["task_id"]),
            started_at=started,
            success=success,
            finished_at=finished,
            exit_code=exit_code,
            source=str(payload.get("source") or ""),
        )


@dataclass(frozen=True)
class MarkerInfo:
    """A success marker written by the indexer.

    The production marker (``index_obsidian.py``) writes
    ``success_<YYYY-MM-DD>`` containing ``indexed_at=``, ``docs=``,
    ``index_count=``, ``model=``, ``embed_dim=`` and ``application=``.
    """

    path: Path
    indexed_at: datetime | None = None
    docs: int | None = None
    index_count: int | None = None
    model: str | None = None
    embed_dim: int | None = None
    application: str | None = None

    @classmethod
    def parse(cls, path: Path) -> "MarkerInfo":
        """Parse a marker file.  Unparseable fields stay ``None``."""
        info = cls(path=path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            log.warning("marker %s unreadable: %s", path, exc)
            return info
        values: dict[str, str] = {}
        for line in text.splitlines():
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()

        def _int(key: str) -> int | None:
            raw = values.get(key)
            if raw is None:
                return None
            try:
                return int(raw)
            except ValueError:
                return None

        return cls(
            path=path,
            indexed_at=_parse_ts(values.get("indexed_at")),
            docs=_int("docs"),
            index_count=_int("index_count"),
            model=values.get("model"),
            embed_dim=_int("embed_dim"),
            application=values.get("application"),
        )


@dataclass(frozen=True)
class MarkerAttribution:
    """Observer evidence tying one marker file to one completed task."""

    task_id: str
    started_at: datetime
    finished_at: datetime
    success: bool
    exit_code: int
    marker_path: Path
    marker_indexed_at: datetime
    marker_new_during_run: bool

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "MarkerAttribution":
        marker = payload.get("marker")
        if not isinstance(marker, dict):
            raise ValueError("attribution requires a marker object")
        task_id = payload.get("task_id")
        started_at = _parse_ts(payload.get("started_at"))
        finished_at = _parse_ts(payload.get("finished_at"))
        success = payload.get("success")
        exit_code = payload.get("exit_code")
        marker_path = marker.get("path")
        marker_indexed_at = _parse_ts(marker.get("indexed_at"))
        marker_new_during_run = marker.get("new_during_run")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("attribution requires task_id")
        if started_at is None or finished_at is None:
            raise ValueError("attribution requires started_at and finished_at")
        if not isinstance(success, bool):
            raise ValueError("attribution requires boolean success")
        if type(exit_code) is not int:
            raise ValueError("attribution requires integer exit_code")
        if not isinstance(marker_path, str) or not marker_path:
            raise ValueError("attribution requires marker.path")
        if marker_indexed_at is None:
            raise ValueError("attribution requires marker.indexed_at")
        if not isinstance(marker_new_during_run, bool):
            raise ValueError("attribution requires marker.new_during_run")
        return cls(
            task_id=task_id,
            started_at=started_at,
            finished_at=finished_at,
            success=success,
            exit_code=exit_code,
            marker_path=Path(marker_path),
            marker_indexed_at=marker_indexed_at,
            marker_new_during_run=marker_new_during_run,
        )


@dataclass
class EnrichmentResult:
    """The trigger's verdict, including why."""

    outcome: Outcome
    detail: str = ""
    run_key: str | None = None
    task_id: str | None = None
    docs_updated: int = 0

    @property
    def enriched(self) -> bool:
        return self.outcome in (Outcome.ENRICHED, Outcome.ALREADY_ENRICHED)

    @property
    def gated(self) -> bool:
        return self.outcome in GATE_OUTCOMES

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "detail": self.detail,
            "run_key": self.run_key,
            "task_id": self.task_id,
            "docs_updated": self.docs_updated,
        }


# --------------------------------------------------------------------------
# Providers (injectable)
# --------------------------------------------------------------------------


@runtime_checkable
class CompletionSignalProvider(Protocol):
    """Supplies evidence that an index run finished."""

    def latest_signal(self) -> CompletionSignal | None:
        """Return the most recent completion signal, or ``None``."""
        ...
        ...


@runtime_checkable
class MarkerProvider(Protocol):
    """Supplies the indexer's success marker."""

    def latest_marker(self) -> MarkerInfo | None:
        """Return the most recent success marker, or ``None``."""
        ...
        ...


@runtime_checkable
class MarkerAttributionProvider(Protocol):
    """Supplies observer evidence for the signal's exact marker file."""

    def attribution_for(self, signal: CompletionSignal) -> MarkerAttribution | None:
        """Return the run-specific attribution sidecar, or ``None``."""
        ...


@runtime_checkable
class SwarmStateProvider(Protocol):
    """Read-only snapshot of aqua-swarm service state."""

    def load(self) -> dict[str, Any]:
        """Return a ``service_name -> state`` mapping."""
        ...


@runtime_checkable
class KanbanStateProvider(Protocol):
    """Read-only snapshot of the kanban board."""

    def load(self) -> Any:
        """Return a populated kanban index."""
        ...


@runtime_checkable
class GitStateProvider(Protocol):
    """Read-only snapshot of the repo's git history."""

    def load(self) -> Any:
        """Return a populated git index."""
        ...


@runtime_checkable
class MeiliDocumentWriter(Protocol):
    """An index-scoped Meilisearch write credential."""

    def upsert_partial_documents(self, docs: list[dict]) -> None:
        """Upsert documents into the target index, preserving embeddings."""
        ...


# --------------------------------------------------------------------------
# Production providers
# --------------------------------------------------------------------------


class FileCompletionSignalProvider:
    """Read a completion signal from a JSON file.

    The file is written by an approved constrained observer that has
    already established the task's terminal state and exit code.  This
    keeps the trigger itself free of any Docker-socket or Swarm-manager
    credential: the observer does the privileged read, the trigger does
    the policy decision.

    The signal file's ``mtime`` bounds staleness — a signal file that
    has not been touched within ``max_age`` is treated as stale and is
    refused here, before the trigger ever sees it.  This is a *second*
    bound, independent of the trigger's ``max_signal_age`` (which
    measures the age of the run the signal describes, from the
    ``started_at`` inside the file).  The file mtime is the observer's
    own write time: a stale file left lying on disk cannot be mistaken
    for a fresh signal even if its contents still look current.
    """

    def __init__(self, path: str | os.PathLike[str], *, max_age: timedelta = timedelta(hours=6)):
        self.path = Path(path)
        self.max_age = max_age

    def _stale_by_mtime(self) -> bool:
        """True when the file has not been modified within ``max_age``."""
        try:
            mtime = datetime.fromtimestamp(
                self.path.stat().st_mtime, tz=timezone.utc
            )
        except OSError as exc:
            log.warning("completion signal %s unreadable: %s", self.path, exc)
            return True
        age = _utcnow() - mtime
        if age > self.max_age:
            log.info(
                "completion signal %s is %s old (max %s) — treated as stale",
                self.path,
                age,
                self.max_age,
            )
            return True
        return False

    def latest_signal(self) -> CompletionSignal | None:
        if not self.path.exists():
            log.info("no completion signal at %s", self.path)
            return None
        if self._stale_by_mtime():
            return None
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("completion signal %s unreadable: %s", self.path, exc)
            return None
        try:
            signal = CompletionSignal.from_dict(payload)
        except ValueError as exc:
            log.warning("completion signal %s invalid: %s", self.path, exc)
            return None
        return signal


class FileMarkerAttributionProvider:
    """Read the observer's per-task marker attribution sidecar."""

    def __init__(self, attribution_dir: str | os.PathLike[str]):
        self.attribution_dir = Path(attribution_dir)

    @staticmethod
    def _filename(task_id: str) -> str:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in task_id)
        return f"{safe}.json"

    def attribution_for(self, signal: CompletionSignal) -> MarkerAttribution | None:
        path = self.attribution_dir / self._filename(signal.task_id)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("marker attribution %s unreadable: %s", path, exc)
            return None
        if not isinstance(payload, dict):
            log.warning("marker attribution %s is not a JSON object", path)
            return None
        try:
            attribution = MarkerAttribution.from_dict(payload)
        except ValueError as exc:
            log.warning("marker attribution %s invalid: %s", path, exc)
            return None
        if attribution.task_id != signal.task_id:
            log.warning(
                "marker attribution %s task_id does not match signal task_id", path
            )
            return None
        return attribution


class DirectoryMarkerProvider:
    """Find the newest ``success_*`` marker in a directory."""

    def __init__(self, marker_dir: str | os.PathLike[str]):
        self.marker_dir = Path(marker_dir)

    def latest_marker(self) -> MarkerInfo | None:
        if not self.marker_dir.is_dir():
            log.info("no marker directory at %s", self.marker_dir)
            return None
        candidates = sorted(
            self.marker_dir.glob("success_*"),
            key=lambda p: (p.stat().st_mtime, p.name),
            reverse=True,
        )
        if not candidates:
            log.info("no success marker in %s", self.marker_dir)
            return None
        return MarkerInfo.parse(candidates[0])


class SwarmSnapshotProvider:
    """Read swarm service state from a JSON snapshot file.

    This is the read-only path: the snapshot is produced elsewhere by an
    approved observer, so the linker needs no Docker context at all.
    """

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        from cortex.swarm_state import load_from_json

        return load_from_json(self.path)


class KanbanSnapshotProvider:
    """Read the kanban board from a read-only SQLite snapshot."""

    def __init__(self, db_path: str | os.PathLike[str]):
        self.db_path = Path(db_path)

    def load(self) -> Any:
        from cortex.kanban_state import load

        return load(self.db_path)


class GitSnapshotProvider:
    """Read git history from a repository checkout."""

    def __init__(self, repo_path: str | os.PathLike[str]):
        self.repo_path = Path(repo_path)

    def load(self) -> Any:
        from cortex.git_state import load

        return load(self.repo_path)


# --------------------------------------------------------------------------
# Idempotency ledger
# --------------------------------------------------------------------------


@dataclass
class CompletionRecord:
    """What we know about a previous enrichment attempt for one run."""
    run_key: str
    task_id: str
    outcome: Outcome
    at: datetime = field(default_factory=_utcnow)
    docs_updated: int = 0
    detail: str = ""


class CompletionLedger:
    """A tiny on-disk ledger of completed enrichments.

    One JSON file per run key under ``state_dir``.  Writing is atomic
    (temp file + ``os.replace``) so a crash mid-write cannot leave a
    half-written record that would falsely mark a run as enriched.
    """

    def __init__(self, state_dir: str | os.PathLike[str]):
        self.state_dir = Path(state_dir)

    def _path_for(self, run_key: str) -> Path:
        return self.state_dir / f"{run_key}.json"

    def get(self, run_key: str) -> CompletionRecord | None:
        path = self._path_for(run_key)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("completion record %s unreadable: %s", path, exc)
            return None
        try:
            return CompletionRecord(
                run_key=str(payload["run_key"]),
                task_id=str(payload.get("task_id") or ""),
                outcome=Outcome(payload["outcome"]),
                at=_parse_ts(payload.get("at")) or _utcnow(),
                docs_updated=int(payload.get("docs_updated") or 0),
                detail=str(payload.get("detail") or ""),
            )
        except (KeyError, ValueError) as exc:
            log.warning("completion record %s invalid: %s", path, exc)
            return None

    def record(self, record: CompletionRecord) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        path = self._path_for(record.run_key)
        payload = {
            "run_key": record.run_key,
            "task_id": record.task_id,
            "outcome": record.outcome.value,
            "at": record.at.isoformat(),
            "docs_updated": record.docs_updated,
            "detail": record.detail,
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, path)


class LinkerUnconfiguredError(RuntimeError):
    """The linker's inputs could not be loaded at all.

    Distinct from a linker *runtime* failure: an unconfigured linker
    never touched the index, so retrying the enrichment alone is still
    the right move once the inputs are provisioned.
    """


# --------------------------------------------------------------------------
# The trigger
# --------------------------------------------------------------------------


@dataclass
class TriggerConfig:
    """Policy knobs for the post-index trigger."""

    #: How old a completion signal may be before we refuse to enrich
    #: against it.  The indexer runs daily, so a signal older than a day
    #: is describing an index we would be enriching against stale.
    max_signal_age: timedelta = timedelta(hours=12)

    #: How old a marker may be before we treat it as belonging to a
    #: different run than the completion signal.
    max_marker_age: timedelta = timedelta(hours=12)


class PostIndexTrigger:
    """Decide whether a successful index run should be enriched.

    The trigger owns policy only.  It calls ``linker`` — a callable that
    performs the actual enrichment — exactly once, and only when every
    gate has passed.
    """

    def __init__(
        self,
        *,
        signal_provider: CompletionSignalProvider,
        marker_provider: MarkerProvider,
        attribution_provider: MarkerAttributionProvider | None = None,
        ledger: CompletionLedger,
        linker: Any,
        config: TriggerConfig | None = None,
        now: Any = None,
    ) -> None:
        self.signal_provider = signal_provider
        self.marker_provider = marker_provider
        self.attribution_provider = attribution_provider
        self.ledger = ledger
        self.linker = linker
        self.config = config or TriggerConfig()
        self._now = now or _utcnow

    # -- gates ---------------------------------------------------------

    def _signal_gate(self, signal: CompletionSignal | None) -> EnrichmentResult | None:
        """Return a gate result to short-circuit, or ``None`` to proceed."""
        if signal is None:
            return EnrichmentResult(
                Outcome.NO_COMPLETION_SIGNAL,
                "no completion signal available",
            )
        if (
            not signal.success
            or signal.exit_code != 0
            or signal.finished_at is None
            or signal.finished_at < signal.started_at
        ):
            return EnrichmentResult(
                Outcome.INDEX_NOT_SUCCESSFUL,
                f"index run {signal.task_id} lacks terminal success evidence "
                f"(success={signal.success}, exit_code={signal.exit_code}, "
                f"finished_at={signal.finished_at})",
                run_key=signal.run_key,
                task_id=signal.task_id,
            )
        age = self._now() - signal.started_at
        if age > self.config.max_signal_age:
            return EnrichmentResult(
                Outcome.STALE_COMPLETION_SIGNAL,
                f"completion signal for {signal.task_id} is {age} old "
                f"(max {self.config.max_signal_age})",
                run_key=signal.run_key,
                task_id=signal.task_id,
            )
        return None

    def _marker_gate(
        self,
        signal: CompletionSignal,
        marker: MarkerInfo | None,
        attribution: MarkerAttribution | None,
    ) -> EnrichmentResult | None:
        """Require exact sidecar/task/marker agreement before time checks."""
        if marker is None:
            return EnrichmentResult(
                Outcome.NO_MARKER,
                f"no success marker found for run {signal.task_id}",
                run_key=signal.run_key,
                task_id=signal.task_id,
            )

        def refuse(detail: str) -> EnrichmentResult:
            return EnrichmentResult(
                Outcome.MARKER_NOT_ATTRIBUTABLE,
                detail,
                run_key=signal.run_key,
                task_id=signal.task_id,
            )

        if attribution is None:
            return refuse(
                f"no observer attribution sidecar for task {signal.task_id}"
            )
        if (
            attribution.task_id != signal.task_id
            or attribution.started_at != signal.started_at
            or attribution.finished_at != signal.finished_at
            or not attribution.success
            or attribution.exit_code != 0
        ):
            return refuse(
                f"observer attribution does not match successful signal for "
                f"task {signal.task_id}"
            )
        if attribution.marker_path.resolve() != marker.path.resolve():
            return refuse(
                f"observer marker path {attribution.marker_path} does not match "
                f"current marker {marker.path}"
            )
        if (
            marker.indexed_at is None
            or attribution.marker_indexed_at != marker.indexed_at
        ):
            return refuse(
                f"observer marker timestamp does not match current marker "
                f"{marker.path.name}"
            )

        # The task-specific sidecar binds the exact marker path/timestamp to
        # the observer's terminal run. The marker time must itself fall
        # inside that run; the sidecar's name-based new_during_run flag is
        # audit detail because a date marker may be overwritten in place.
        if marker.indexed_at is not None:
            if marker.indexed_at < signal.started_at:
                return EnrichmentResult(
                    Outcome.MARKER_NOT_ATTRIBUTABLE,
                    f"marker {marker.path.name} was written at "
                    f"{marker.indexed_at.isoformat()}, before run "
                    f"{signal.task_id} started at "
                    f"{signal.started_at.isoformat()}",
                    run_key=signal.run_key,
                    task_id=signal.task_id,
                )
            if signal.finished_at is not None and marker.indexed_at > signal.finished_at:
                return EnrichmentResult(
                    Outcome.MARKER_NOT_ATTRIBUTABLE,
                    f"marker {marker.path.name} was written after run "
                    f"{signal.task_id} finished",
                    run_key=signal.run_key,
                    task_id=signal.task_id,
                )
            marker_age = self._now() - marker.indexed_at
            if marker_age > self.config.max_marker_age:
                return EnrichmentResult(
                    Outcome.MARKER_NOT_ATTRIBUTABLE,
                    f"marker {marker.path.name} is {marker_age} old "
                    f"(max {self.config.max_marker_age})",
                    run_key=signal.run_key,
                    task_id=signal.task_id,
                )
        else:
            # No timestamp in the marker: we cannot prove attribution.
            return EnrichmentResult(
                Outcome.MARKER_NOT_ATTRIBUTABLE,
                f"marker {marker.path.name} carries no 'indexed_at' "
                "timestamp, so it cannot be attributed to a run",
                run_key=signal.run_key,
                task_id=signal.task_id,
            )

        # No document-count cross-check here, on purpose.
        #
        # The marker reports `docs=` — the number of documents *that run*
        # upserted.  The live index reports `numberOfDocuments` — the
        # cumulative population of an index that only ever grows (chunk
        # ids are `sha256(doc_path + chunk_index)`, so a change in
        # chunks-per-file shifts ids and leaves orphans behind).  Those
        # are different quantities: on the live cluster a marker reads
        # `docs=275 / index_count=3400`.  Requiring them to be equal
        # refuses every enrichment once the index accumulates, and it
        # does not buy the protection it claims: a marker from a
        # *different* run with the same doc count passes, because the
        # marker carries no task identity.
        #
        # Attribution is the real protection, and it is enforced above:
        # the marker's own timestamp must fall inside this run's window.
        return None

    # -- main ----------------------------------------------------------

    def run(self) -> EnrichmentResult:
        """Evaluate the gates and, if they pass, enrich once."""
        signal = self.signal_provider.latest_signal()
        gated = self._signal_gate(signal)
        if gated is not None:
            log.info("post-index gate: %s (%s)", gated.outcome.value, gated.detail)
            return gated
        assert signal is not None  # narrowed by the gate above

        marker = self.marker_provider.latest_marker()
        attribution = (
            self.attribution_provider.attribution_for(signal)
            if self.attribution_provider is not None
            else None
        )
        gated = self._marker_gate(signal, marker, attribution)
        if gated is not None:
            log.info("post-index gate: %s (%s)", gated.outcome.value, gated.detail)
            return gated

        # Idempotency: a run we have already enriched is a no-op.
        previous = self.ledger.get(signal.run_key)
        if previous is not None and previous.outcome == Outcome.ENRICHED:
            log.info(
                "post-index: run %s already enriched (%d docs) — nothing to do",
                signal.task_id,
                previous.docs_updated,
            )
            return EnrichmentResult(
                Outcome.ALREADY_ENRICHED,
                f"run {signal.task_id} was already enriched",
                run_key=signal.run_key,
                task_id=signal.task_id,
                docs_updated=previous.docs_updated,
            )

        # Every gate passed.  Enrich exactly once.
        try:
            docs_updated = int(self.linker())
        except LinkerUnconfiguredError as exc:
            # The linker's inputs were missing or unreadable.  The index
            # was never touched, so this is distinct from a linker
            # runtime failure and still retryable on its own.
            log.error("post-index linker is unconfigured: %s", exc)
            result = EnrichmentResult(
                Outcome.CONFIGURATION_FAILED,
                f"linker is unconfigured: {exc}",
                run_key=signal.run_key,
                task_id=signal.task_id,
            )
            self.ledger.record(
                CompletionRecord(
                    run_key=signal.run_key,
                    task_id=signal.task_id,
                    outcome=Outcome.CONFIGURATION_FAILED,
                    docs_updated=0,
                    detail=result.detail,
                )
            )
            return result
        except Exception as exc:
            log.exception("post-index linker failed")
            result = EnrichmentResult(
                Outcome.LINKER_FAILED,
                f"linker raised {type(exc).__name__}: {exc}",
                run_key=signal.run_key,
                task_id=signal.task_id,
            )
            # Record the failure so the ledger reflects reality, but NOT
            # as ENRICHED — a failed enrichment must remain retryable.
            self.ledger.record(
                CompletionRecord(
                    run_key=signal.run_key,
                    task_id=signal.task_id,
                    outcome=Outcome.LINKER_FAILED,
                    docs_updated=0,
                    detail=result.detail,
                )
            )
            return result

        result = EnrichmentResult(
            Outcome.ENRICHED,
            f"enriched run {signal.task_id}",
            run_key=signal.run_key,
            task_id=signal.task_id,
            docs_updated=docs_updated,
        )
        self.ledger.record(
            CompletionRecord(
                run_key=result.run_key or signal.run_key,
                task_id=signal.task_id,
                outcome=Outcome.ENRICHED,
                docs_updated=docs_updated,
                detail=result.detail,
            )
        )
        log.info(
            "post-index: enriched run %s (%d docs updated)",
            signal.task_id,
            docs_updated,
        )
        return result

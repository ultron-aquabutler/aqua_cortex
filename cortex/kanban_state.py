"""Local kanban DB reader.

Reads the SQLite kanban database (single-board, default `aquabutler`),
extracts recent cards, builds a title-fragment index for fast lookup, and
exposes helpers for matching chunks against cards.

Design choices:

  - We talk to sqlite3 directly (no ORM) because the schema is small,
    stable, and the kanban DB is local-only. Adding SQLAlchemy for one
    reader would be overkill.

  - We read ONLY the `tasks` table for the title index. `task_comments`
    is reserved for Phase-3 RAG context — Phase 2 just joins titles.

  - Card IDs are matched two ways:

      (a) Explicit `t_<hex>` references extracted from chunk text via
          regex. These are unambiguous.

      (b) Title-fragment similarity: split each card title into
          lowercase alpha tokens (length >= 3, deduplicated), and
          consider a card "linked" if at least 2 of its tokens appear
          in the chunk text.

    The 2-token threshold filters out trivially-common words like
    "the", "and", "set", "fix" while still catching
    "supabase auth" / "supabase storage" etc.

  - We index the LAST 30 DAYS only, per the spec. Older cards are
    ignored — the linker is for live operational context, not archive
    search.

  - Timestamps are stored in MIXED units.  The live `aquabutler` board
    holds 425 task rows at 10-digit UNIX *seconds* and 14 rows at
    13-digit UNIX *milliseconds* (`1788377048857` = 2026-09-02 in ms).
    Reading a millisecond value as seconds yields year 58640 and raises
    `ValueError` out of `datetime.fromtimestamp`.  Every timestamp is
    therefore normalised to seconds before it is compared or converted
    — see `_normalise_epoch` and `_to_unix_ts`.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path


log = logging.getLogger("aqua_cortex.kanban_state")


#: The canonical board slug.  The plural `aquabutlers` board was
#: migrated and retired on 2026-09-23 (kanban `t_566bda3e`) and no
#: longer exists on disk.
DEFAULT_BOARD = "aquabutler"

#: Timestamps above this value cannot be UNIX seconds for any plausible
#: date (1e11 s = year 5138), so they must be milliseconds.
_MILLISECOND_THRESHOLD = 100_000_000_000

_CARD_ID_RE = re.compile(r"\bt_[0-9a-f]{6,16}\b")
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_MIN_TITLE_TOKENS = 2  # need at least 2 tokens present in the chunk


def default_db_path(board: str = DEFAULT_BOARD) -> Path:
    """Resolve the canonical kanban SQLite path for ``board``.

    ``~/.hermes/kanban/boards/<board>/kanban.db``.  Callers that need a
    different board should pass one explicitly rather than relying on a
    default that names a retired board.
    """
    return Path(f"~/.hermes/kanban/boards/{board}/kanban.db").expanduser()



@dataclass
class KanbanCard:
    id: str
    title: str
    status: str
    indexed_at: str  # ISO8601 UTC second-precision
    tokens: list[str] = field(default_factory=list)  # deduped, lowercased

    def matches_text(self, text: str) -> bool:
        """Return True iff >= _MIN_TITLE_TOKENS of this card's tokens
        appear in `text` (case-insensitive)."""
        if not self.tokens:
            return False
        lower = text.lower()
        hits = sum(1 for tok in self.tokens if tok in lower)
        return hits >= _MIN_TITLE_TOKENS


@dataclass
class KanbanIndex:
    cards: list[KanbanCard] = field(default_factory=list)
    by_id: dict[str, KanbanCard] = field(default_factory=dict)
    by_token: dict[str, set[str]] = field(default_factory=dict)
    cutoff: str = ""

    def extract_explicit_ids(self, text: str) -> set[str]:
        """Pull `t_<hex>` references out of chunk text. Always case-insensitive
        on the hex part — we normalise to lowercase before lookup."""
        return {m.group(0).lower() for m in _CARD_ID_RE.finditer(text)}

    def find_matches(self, text: str) -> list[str]:
        """Return card ids matched against `text`.

        Combines:
          - explicit `t_<hex>` ids (must exist in `by_id`),
          - title-fragment similarity (>= _MIN_TITLE_TOKENS tokens present).
        Deduped, deterministic order.
        """
        seen: set[str] = set()
        ordered: list[str] = []

        for cid in self.extract_explicit_ids(text):
            if cid in self.by_id and cid not in seen:
                seen.add(cid)
                ordered.append(cid)

        # Title-fragment match.
        lower = text.lower()
        if lower.strip():
            candidate_tokens = set(_TOKEN_RE.findall(lower))
            # Count per-card hits.
            hit_counts: dict[str, int] = {}
            for tok in candidate_tokens:
                for cid in self.by_token.get(tok, ()):
                    if cid in seen:
                        continue
                    hit_counts[cid] = hit_counts.get(cid, 0) + 1
            for cid, n in hit_counts.items():
                if n >= _MIN_TITLE_TOKENS and cid not in seen:
                    seen.add(cid)
                    ordered.append(cid)

        return ordered


def _tokenize_title(title: str) -> list[str]:
    """Lowercase, split on alnum runs >= 3 chars, dedupe while preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for tok in _TOKEN_RE.findall(title.lower()):
        if tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
    return out


def _normalise_epoch(value: int | float) -> int:
    """Return ``value`` as UNIX **seconds**.

    The kanban DB stores timestamps in mixed units: the live
    ``aquabutler`` board holds 425 task rows at 10-digit seconds and 14
    rows at 13-digit milliseconds (``1788377048857`` = 2026-09-02 in
    ms).  Reading a millisecond value as seconds gives year 58640 and
    makes ``datetime.fromtimestamp`` raise ``ValueError``.

    Anything at or above 1e11 cannot be a plausible seconds value (that
    would be the year 5138), so it is treated as milliseconds and
    divided down.
    """
    ivalue = int(value)
    if abs(ivalue) >= _MILLISECOND_THRESHOLD:
        return ivalue // 1000
    return ivalue


def _to_unix_ts(value: Any) -> int:
    """Coerce a DB value to a UNIX-seconds int.

    The real kanban DB stores `created_at` as an integer. Test fixtures
    may write ISO8601 strings ("2026-08-26T15:00:00+00:00"). Handle both.

    Integer values may be in seconds *or* milliseconds — see
    `_normalise_epoch`.  Anything else returns 0 (filtered as
    out-of-window, which is the safe default).
    """
    if isinstance(value, (int, float)):
        return _normalise_epoch(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return 0
        if s.isdigit():
            return _normalise_epoch(int(s))
        # ISO 8601 — tolerate trailing Z.
        try:
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            return 0
    return 0


def _safe_iso(touched: int) -> str:
    """Render a UNIX-seconds int as ISO8601 UTC, or "" if out of range."""
    if not touched:
        return ""
    try:
        return datetime.fromtimestamp(touched, tz=timezone.utc).isoformat(
            timespec="seconds"
        )
    except (ValueError, OverflowError, OSError):
        log.warning("kanban_state: timestamp %s out of range — skipped", touched)
        return ""



def load(
    db_path: str | Path,
    days: int = 30,
    statuses: tuple[str, ...] = ("ready", "running", "blocked", "done"),
) -> KanbanIndex:
    """Read the local kanban SQLite DB and return a populated index.

    Args:
      db_path: absolute path to the kanban SQLite file. Resolved at call
        time — the linker reads this fresh on every run.
      days: include cards touched within this many days (default 30, per
        the spec). "Touched" means created_at OR most recent task_event.
      statuses: include cards in any of these statuses. Default is the
        lifecycle states a card can be in once it's left `todo`.

    Note on timestamps: the kanban DB stores `created_at` as a UNIX
    integer, but in MIXED units — the live `aquabutler` board holds both
    10-digit seconds and 13-digit milliseconds.  Both the window
    comparison and the per-task `MAX(created_at)` therefore normalise
    to seconds before they are used, otherwise a millisecond row always
    looks newer than every seconds row.

    A missing DB is an error, not an empty board: returning an empty
    index here would let the linker report success while silently
    dropping every card link.
    """
    p = Path(db_path).expanduser()
    if not p.exists():
        raise FileNotFoundError(
            f"kanban DB not found at {p} — refusing to build an empty card "
            f"index (the canonical board is '{DEFAULT_BOARD}', i.e. "
            f"{default_db_path()})"
        )

    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff_int = int(cutoff_dt.timestamp())  # unix seconds (UTC)
    cutoff_iso = cutoff_dt.isoformat(timespec="seconds")
    placeholders = ",".join("?" * len(statuses))

    # Pull cards that were either created within the window OR have a
    # recent task_event touching them. We do this with a single query that
    # selects `MAX(task_events.created_at)` over events per task.
    #
    # Timestamps are normalised to seconds *inside* the query, because
    # the DB holds both units (see the module docstring).  Two things
    # break without it:
    #   * `MAX(created_at)` compares raw values, so a millisecond row
    #     (13 digits) always beats a seconds row (10 digits) even when
    #     it is chronologically older — the wrong "last event" wins;
    #   * the window comparison `>= cutoff` is against seconds, so an
    #     old millisecond row looks recent and slips into the index.
    # Normalising before both comparisons makes the window correct for
    # the mixed population.  Rows whose unit is not an integer (the
    # ISO8601 strings used by test fixtures) pass through unchanged.
    placeholders = ",".join(f":status_{i}" for i in range(len(statuses)))
    sql = f"""
        WITH normalised_events AS (
          SELECT
            task_id,
            MAX(
              CASE WHEN typeof(created_at) = 'integer'
                        AND created_at >= :ms_threshold
                   THEN created_at / 1000
                   ELSE created_at
              END
            ) AS last_event
          FROM task_events
          GROUP BY task_id
        ),
        normalised_tasks AS (
          SELECT
            t.id AS id,
            t.title AS title,
            t.status AS status,
            CASE WHEN typeof(t.created_at) = 'integer'
                      AND t.created_at >= :ms_threshold
                 THEN t.created_at / 1000
                 ELSE t.created_at
            END AS created_at
          FROM tasks t
        )
        SELECT
          nt.id,
          nt.title,
          nt.status,
          COALESCE(re.last_event, nt.created_at) AS touched_at
        FROM normalised_tasks nt
        LEFT JOIN normalised_events re ON re.task_id = nt.id
        WHERE COALESCE(re.last_event, nt.created_at) >= :cutoff
          AND nt.status IN ({placeholders})
        ORDER BY touched_at DESC
    """
    params: dict = {
        "ms_threshold": _MILLISECOND_THRESHOLD,
        "cutoff": cutoff_int,
    }
    for i, status in enumerate(statuses):
        params[f"status_{i}"] = status

    with sqlite3.connect(str(p)) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(sql, params)
        rows = cur.fetchall()

    cards: list[KanbanCard] = []
    by_id: dict[str, KanbanCard] = {}
    by_token: dict[str, set[str]] = {}

    for r in rows:
        card_id = str(r["id"]).lower()
        title = str(r["title"] or "")
        if not card_id or not title:
            continue
        touched = _to_unix_ts(r["touched_at"])
        if not touched:
            # Out of window (or unparseable) — excluded, as before.
            continue
        tokens = _tokenize_title(title)
        card = KanbanCard(
            id=card_id,
            title=title,
            status=str(r["status"] or ""),
            indexed_at=_safe_iso(touched),
            tokens=tokens,
        )
        cards.append(card)
        by_id[card_id] = card
        for tok in tokens:
            by_token.setdefault(tok, set()).add(card_id)

    log.info(
        "kanban_state: %d cards indexed (cutoff=%s, statuses=%s)",
        len(cards),
        cutoff_iso,
        ",".join(statuses),
    )
    return KanbanIndex(cards=cards, by_id=by_id, by_token=by_token, cutoff=cutoff_iso)


def _utc_now_iso() -> str:
    """Current UTC time as ISO8601 second-precision."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    idx = load(default_db_path())
    print(f"cards: {len(idx.cards)}")
    for c in idx.cards[:5]:
        print(f"  {c.id}  {c.status:<10}  {c.title}")
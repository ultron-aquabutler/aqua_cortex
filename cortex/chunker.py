"""Markdown chunker. Heading-aware, with token-budget enforcement.

Token counting uses a conservative character ratio measured against the live
Qwen2.5-1.5B embedder so the indexer stays dependency-free while respecting
the server's 512-token physical batch limit.

The ratio is a *planning* estimate, not a guarantee. Measured against the
live model, tokens-per-char ranges from 0.009 to 1.82 depending on the
script (English Markdown ~0.39, Hangul ~1.82). The estimator therefore
covers the corpus this indexer actually reads - 98.1% ASCII, verified
token-by-token in tests/fixtures/corpus_token_measurements.json - and the
indexer additionally verifies every chunk against the embedder's own exact
tokenizer (cortex/tokenizer.py) before embedding it. See
``enforce_token_budget`` for that second layer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

# The embedding server's hard physical batch limit, in real tokens.
# Measured live on 2026-12-15: an input of exactly 512 tokens is accepted
# (HTTP 200); 513 tokens is refused with HTTP 500 "input (513 tokens) is
# too large to process".
PHYSICAL_BATCH_LIMIT = 512

# Conservative characters-per-token for the corpus this indexer reads.
# The old value of 4 (1 token per 4 chars) was derived from English prose
# and undercounted dense Markdown/code by up to 3x, which is how three
# chunks exceeded the server limit and were silently dropped.
#
# Measured against the live Qwen2.5-1.5B embedder over the 17 in-scope
# files: the worst refused sample was 535 tokens / 1361 chars, and the
# densest chunk the estimator produces is 320 real tokens - 192 below the
# 512-token limit.
_CHARS_PER_ESTIMATED_TOKEN = 2


def estimate_tokens(text: str) -> int:
    """Conservatively estimate Qwen tokens without a runtime tokenizer.

    Budgets at 0.5 tokens/char, i.e. two characters per estimated token.
    That is roughly 1.3x the densest observed Markdown (0.39 tokens/char),
    so the estimate stays above the real count for every chunk in the
    in-scope corpus. It is still a heuristic for content the corpus does
    not contain - the live model reaches 1.82 tokens/char on Hangul - so
    the indexer pairs this with an exact check via cortex.tokenizer.
    """
    return max(
        1,
        (len(text) + _CHARS_PER_ESTIMATED_TOKEN - 1) // _CHARS_PER_ESTIMATED_TOKEN,
    )


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
_PARAGRAPH_RE = re.compile(r"\n\s*\n+")


@dataclass
class Chunk:
    text: str
    section: str | None
    section_anchor: str | None
    chunk_index: int
    token_count: int


def _slugify(heading: str) -> str:
    s = heading.lower().strip()
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"\s+", "-", s)
    return s or "section"


def chunk_markdown(
    md: str,
    target_tokens: int = 500,
    overlap_tokens: int = 100,
) -> list[Chunk]:
    """Split markdown into chunks no larger than target_tokens.

    Strategy:
      1. Split on heading boundaries — keep each heading with its content.
      2. Within a section, split on blank-line paragraph breaks until
         target_tokens is respected. We use a tail-overlap window so context
         is preserved across cuts.
      3. Hard cut anything that still exceeds the budget (pathological
         paragraphs like code dumps or huge lists).

    The budget here is an ESTIMATE. ``enforce_token_budget`` is the second
    layer that makes the server's real limit authoritative.
    """
    chunks: list[Chunk] = []

    # Walk headings in order, slicing the text into (heading, body) blocks.
    matches = list(_HEADING_RE.finditer(md))
    if not matches:
        sections: list[tuple[str, str]] = [("", md)]
    else:
        sections = []
        if matches[0].start() > 0:
            sections.append(("", md[: matches[0].start()]))
        for i, m in enumerate(matches):
            heading = m.group(2).strip()
            body_start = m.end()
            body_end = matches[i + 1].start() if i + 1 < len(matches) else len(md)
            sections.append((heading, md[body_start:body_end]))

    for section_title, body in sections:
        anchor = f"#{_slugify(section_title)}" if section_title else None

        paragraphs = _PARAGRAPH_RE.split(body)
        paragraphs = [p.strip() for p in paragraphs if p.strip()]

        buffer: list[str] = []
        buf_tokens = 0

        def flush(buf: list[str], section_title: str, anchor: str | None) -> None:
            if not buf:
                return
            text = "\n\n".join(buf)
            chunks.append(
                Chunk(
                    text=text,
                    section=section_title or None,
                    section_anchor=anchor,
                    chunk_index=len(chunks),
                    token_count=estimate_tokens(text),
                )
            )

        for para in paragraphs:
            p_tokens = estimate_tokens(para)

            # Single paragraph exceeds budget — hard-cut it.
            if p_tokens > target_tokens:
                flush(buffer, section_title, anchor)
                buffer = []
                buf_tokens = 0
                step = max(1, target_tokens - overlap_tokens) * _CHARS_PER_ESTIMATED_TOKEN
                for i in range(0, len(para), step):
                    piece = para[i : i + target_tokens * _CHARS_PER_ESTIMATED_TOKEN]
                    if not piece:
                        continue
                    chunks.append(
                        Chunk(
                            text=piece,
                            section=section_title or None,
                            section_anchor=anchor,
                            chunk_index=len(chunks),
                            token_count=estimate_tokens(piece),
                        )
                    )
                continue

            if buf_tokens + p_tokens > target_tokens and buffer:
                flush(buffer, section_title, anchor)
                # Tail-overlap — keep the tail of the previous buffer.
                tail_chars = overlap_tokens * _CHARS_PER_ESTIMATED_TOKEN
                joined = "\n\n".join(buffer)
                tail = joined[-tail_chars:] if len(joined) > tail_chars else joined
                buffer = [tail] if tail else []
                buf_tokens = estimate_tokens(tail) if tail else 0

            buffer.append(para)
            buf_tokens += p_tokens

        flush(buffer, section_title, anchor)

    # Re-index chunk_index after all flushes.
    for i, c in enumerate(chunks):
        c.chunk_index = i
    return chunks


def enforce_token_budget(
    chunks: list[Chunk],
    count_tokens: Callable[[str], int],
    limit: int = PHYSICAL_BATCH_LIMIT,
) -> list[Chunk]:
    """Split any chunk whose REAL token count exceeds ``limit``.

    This is the authoritative half of the budget. ``chunk_markdown`` sizes
    chunks from a character ratio, which is a heuristic; the embedding
    server's limit is not. Every chunk is measured with the server's own
    tokenizer and split further if it does not fit, so an input the
    estimator misjudged can never be refused.

    Splitting preserves section metadata and re-indexes the result. It only
    ever produces MORE chunks than it consumed, so the set of chunk ids
    (doc_path, chunk_index) stays a superset of the pre-split set and the
    Meilisearch upsert cannot leave stale documents behind.
    """
    out: list[Chunk] = []
    for chunk in chunks:
        out.extend(_split_to_budget(chunk, count_tokens, limit))

    for i, c in enumerate(out):
        c.chunk_index = i
    return out


def _split_to_budget(
    chunk: Chunk,
    count_tokens: Callable[[str], int],
    limit: int,
) -> list[Chunk]:
    """Split one chunk until every piece fits ``limit`` real tokens."""
    text = chunk.text
    real = count_tokens(text)
    if real <= limit:
        return [chunk]

    # Split proportionally to the overshoot, then recurse: a chunk that is
    # twice the budget becomes two pieces, each expected to fit. Recursion
    # handles the case where the pieces are still too big.
    pieces = max(2, -(-real // limit))  # ceil division
    step = -(-len(text) // pieces)  # ceil division
    out: list[Chunk] = []
    for start in range(0, len(text), step):
        piece_text = text[start : start + step]
        if not piece_text:
            continue
        piece = Chunk(
            text=piece_text,
            section=chunk.section,
            section_anchor=chunk.section_anchor,
            chunk_index=chunk.chunk_index,
            token_count=estimate_tokens(piece_text),
        )
        piece_real = count_tokens(piece_text)
        if piece_real <= limit or len(piece_text) <= 1:
            out.append(piece)
        else:
            out.extend(_split_to_budget(piece, count_tokens, limit))
    return out

"""Exact token counting via the embedder's own tokenizer.

The Qwen2.5 model is served by llama.cpp, whose HTTP server exposes the
exact tokenizer it embeds with at ``POST /tokenize`` on the same origin
as ``/v1/embeddings``. That matters more than it sounds:

* The refusal message the server returns when a chunk is too large
  ("input (N tokens) is too large to process") counts tokens with this
  same tokenizer. Verified live on 2026-12-15: ``/tokenize`` returns
  535 / 515 / 516 for the three chunks the server refused with
  "input (535 tokens) ...", "input (515 tokens) ..." and
  "input (516 tokens) ...". So it is the authoritative counter, not an
  approximation of one.
* A character-ratio estimate is only ever a heuristic. Measured against
  the live model, tokens-per-char ranges from 0.009 (a run of spaces) to
  1.82 (Hangul). A ratio that is safe for English Markdown undercounts
  non-Latin text by more than 3x, which is exactly how the original
  1-token-per-4-chars estimate silently skipped three chunks.

Using the server's own tokenizer adds no dependency: the image already
ships ``httpx`` and already depends on the embedder being reachable to
embed at all. ``/tokenize`` is CPU-only tokenizer work - it does not
consume embedding capacity - and measured at 2-6 ms per call.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

log = logging.getLogger("aqua_cortex.tokenizer")


class TokenizerUnavailable(RuntimeError):
    """The embedder's /tokenize endpoint could not be reached.

    Raised only after the configured retries are exhausted. Callers decide
    whether that is fatal; it is deliberately not fatal by default, because
    a tokenizer outage should not take the whole index down when the
    conservative estimator still produces valid chunks.
    """


@dataclass
class ExactTokenizer:
    """Counts tokens exactly, using the embedding server's own tokenizer.

    ``base_url`` is the same value the embedder uses, e.g.
    ``https://embed.loc.wallacearizona.us``. The tokenizer lives at
    ``/tokenize`` on that origin - NOT under ``/v1`` (``/v1/tokenize``
    answers 404 on llama.cpp; only the OpenAI-compatible routes are
    versioned).
    """

    base_url: str
    timeout: float = 30.0
    max_retries: int = 2
    retry_base_delay: float = 1.0

    def __post_init__(self) -> None:
        # Once the endpoint proves unavailable we stop trying. Without
        # this, a missing /tokenize would be retried (with backoff) for
        # every chunk of every document - turning a degraded run into a
        # stalled one.
        self._unavailable: str | None = None

    @property
    def unavailable_reason(self) -> str | None:
        """Why the tokenizer cannot be used, or None if it is healthy."""
        return self._unavailable

    def _endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        # Tolerate a base URL that already carries the OpenAI prefix.
        if base.endswith("/v1"):
            base = base[: -len("/v1")]
        return f"{base}/tokenize"

    def count(self, text: str) -> int:
        """Return the exact token count for ``text``.

        Raises ``TokenizerUnavailable`` when the endpoint cannot be
        reached after retries - the caller must decide whether to degrade
        to an estimate or to abort.
        """
        if self._unavailable is not None:
            raise TokenizerUnavailable(self._unavailable)

        attempt = 0
        delay = self.retry_base_delay
        while True:
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(self._endpoint(), json={"content": text})
                    resp.raise_for_status()
                    payload = resp.json()
                tokens = payload.get("tokens")
                if not isinstance(tokens, list):
                    raise TokenizerUnavailable(
                        f"tokenizer returned no token list: {payload!r}"
                    )
                return len(tokens)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status == 404:
                    # No /tokenize route on this server. It will not appear
                    # on the next call either - fail fast and permanently.
                    self._unavailable = (
                        f"no /tokenize endpoint at {self._endpoint()} (HTTP 404)"
                    )
                    raise TokenizerUnavailable(self._unavailable) from exc
                attempt += 1
                if attempt > self.max_retries:
                    self._unavailable = (
                        f"tokenizer at {self._endpoint()} unavailable after "
                        f"{self.max_retries} retries: {exc}"
                    )
                    raise TokenizerUnavailable(self._unavailable) from exc
                log.warning(
                    "tokenizer: retry %d/%d after %s",
                    attempt,
                    self.max_retries,
                    exc,
                )
                time.sleep(delay)
                delay *= 2
            except (httpx.HTTPError, TokenizerUnavailable) as exc:
                attempt += 1
                if attempt > self.max_retries:
                    self._unavailable = (
                        f"tokenizer at {self._endpoint()} unavailable after "
                        f"{self.max_retries} retries: {exc}"
                    )
                    raise TokenizerUnavailable(self._unavailable) from exc
                log.warning(
                    "tokenizer: retry %d/%d after %s",
                    attempt,
                    self.max_retries,
                    exc,
                )
                time.sleep(delay)
                delay *= 2

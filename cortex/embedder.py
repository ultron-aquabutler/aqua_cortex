"""llama.cpp /v1/embeddings client (OpenAI-compatible)."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx


log = logging.getLogger("aqua_cortex.embedder")


class EmbeddingDimMismatch(RuntimeError):
    """Raised when the upstream returns vectors whose dimension does not
    match the configured ``dim``. The caller should let this propagate so
    the indexer exits non-zero — sending a wrong-dim vector downstream to
    Meilisearch silently produces a 400 there and the daily cron just
    'failed silently for 5+ days' (see kanban t_29c21e9e). Fail-fast here
    surfaces the problem in the very first log line of the run.
    """


@dataclass
class Embedder:
    base_url: str
    model: str
    dim: int
    batch_size: int = 16
    timeout: float = 60.0
    max_retries: int = 3
    retry_base_delay: float = 2.0

    def _endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if not base.endswith("/v1"):
            base = base + "/v1"
        return f"{base}/embeddings"

    def embed(self, texts: list[str]) -> list[list[float] | None]:
        """Return one vector per input text, or None for inputs that the
        upstream refused after retries (the caller decides whether to
        skip them — we never want one bad chunk to kill a 900-chunk run).

        Batches inputs to keep request payloads small (the llama.cpp RPC
        backend on the home swarm has been observed to crash under large
        batches — see https://github.com/ggml-org/llama.cpp RPC
        `Remote RPC server crashed or returned malformed response`. We
        default to batch_size=1 here so a single bad chunk doesn't poison
        the run; raise it cautiously once the RPC backend stabilises).
        On 5xx, retries with exponential backoff; on persistent failure,
        returns None for the whole batch.
        """
        if not texts:
            return []
        out: list[list[float] | None] = []
        with httpx.Client(timeout=self.timeout) as client:
            for i in range(0, len(texts), self.batch_size):
                batch = texts[i : i + self.batch_size]
                out.extend(self._embed_batch_with_retry(client, batch))
        return out

    def _embed_batch_with_retry(
        self, client: httpx.Client, batch: list[str]
    ) -> list[list[float] | None]:
        """Returns one entry per input — None where the input failed after
        all retries. Caller decides whether to skip or fail.
        """
        attempt = 0
        delay = self.retry_base_delay
        while True:
            try:
                resp = client.post(
                    self._endpoint(),
                    json={"input": batch, "model": self.model},
                )
                resp.raise_for_status()
                payload = resp.json()
                data = sorted(payload.get("data", []), key=lambda d: d.get("index", 0))
                vecs: list[list[float] | None] = []
                for item in data:
                    vec = item.get("embedding")
                    if vec is None:
                        vecs.append(None)
                        continue
                    if len(vec) != self.dim:
                        # Fail-fast on dim drift. The previous behavior was to
                        # log a WARNING and continue, which let the wrong-dim
                        # vector flow to Meilisearch's `userProvided` embedder
                        # settings (which validates dim server-side) — the
                        # upsert would 400, the indexer would exit 1, and the
                        # daily cron task would silently fail for days because
                        # the cron label hides it from the daily report
                        # (verified 2026-09-10, kanban t_29c21e9e).
                        #
                        # Raise with the actual returned dim + the configured
                        # dim + the model name so the on-call can fix the
                        # config (`embed_dim = N` in hermes_memory_cortex.toml) or
                        # swap the loaded model on the llama.cpp server.
                        raise EmbeddingDimMismatch(
                            f"embedder: expected dim={self.dim}, got {len(vec)} "
                            f"for model={self.model!r}. Either update "
                            f"embed_dim in hermes_memory_cortex.toml to {len(vec)}, or "
                            f"swap the model loaded on the llama.cpp server "
                            f"to one that returns {self.dim}-dim vectors."
                        )
                    vecs.append(vec)
                # Pad any missing positions so the index matches the batch.
                while len(vecs) < len(batch):
                    vecs.append(None)
                return vecs
            except httpx.HTTPStatusError as exc:
                attempt += 1
                if attempt > self.max_retries:
                    log.error(
                        "embedder: gave up on batch of %d after %d retries (status=%s) — returning None for all",
                        len(batch),
                        self.max_retries,
                        exc.response.status_code,
                    )
                    return [None] * len(batch)
                log.warning(
                    "embedder: batch retry %d/%d after status=%s",
                    attempt,
                    self.max_retries,
                    exc.response.status_code,
                )
                time.sleep(delay)
                delay *= 2
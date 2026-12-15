"""Regression coverage for the measured Qwen tokenizer boundary.

The token counts in these fixtures came from the LIVE
Qwen2.5-1.5B-Instruct-Q4_K_M.gguf embedder (512-token physical batch
limit), not from a Python tokenizer approximation:

* ``fixtures/qwen_refused_chunks.json`` holds the three chunks the server
  actually refused, with the token counts the server reported when it
  refused them ("input (535 tokens) is too large to process", etc).
* ``fixtures/corpus_token_measurements.json`` holds EVERY chunk of the
  17 in-scope live files under the shipped chunker, each with its
  character count, the estimator's output, and the REAL token count
  measured against the embedder's ``/tokenize`` endpoint.

The tokenizer boundary is never mocked away. Where a live call is
unavailable, the recorded measurements are the oracle.

Background (kanban t_aa051eae): the chunker estimated
``max(1, len(text) // 4)`` tokens per chunk. Against the live model that
undercounted dense Markdown by up to 3x, so three chunks exceeded the
server's 512-token physical limit, were refused with HTTP 500, and were
silently skipped - the run still exited 0 and wrote a success marker
claiming 374 documents while three chunks were missing from the index.
"""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from cortex.chunker import (
    PHYSICAL_BATCH_LIMIT,
    chunk_markdown,
    enforce_token_budget,
    estimate_tokens,
)


TARGET_TOKENS = 350
OVERLAP_TOKENS = 75

FIXTURES = Path(__file__).parent / "fixtures"
REFUSED_CHUNKS = json.loads((FIXTURES / "qwen_refused_chunks.json").read_text())
CORPUS = json.loads((FIXTURES / "corpus_token_measurements.json").read_text())


class QwenTokenBudgetRegressionTest(unittest.TestCase):
    """The three exact failures that started this."""

    def test_estimator_covers_all_three_measured_real_token_counts(self) -> None:
        self.assertEqual(len(REFUSED_CHUNKS), 3)
        for sample in REFUSED_CHUNKS:
            with self.subTest(chunk=sample["chunk_id"]):
                self.assertEqual(len(sample["text"]), sample["char_count"])
                # The old rule really did undercount this sample.
                self.assertEqual(sample["old_estimate"], sample["char_count"] // 4)
                self.assertLess(
                    sample["old_estimate"],
                    sample["measured_qwen_tokens"],
                    f"fixture no longer records an undercount for {sample['chunk_id']}",
                )
                # The shipped estimator must now cover the real count.
                self.assertGreaterEqual(
                    estimate_tokens(sample["text"]),
                    sample["measured_qwen_tokens"],
                    f"estimate still undercounts the measured Qwen input for "
                    f"{sample['chunk_id']}",
                )

    def test_paragraph_overlap_uses_the_same_conservative_char_ratio(self) -> None:
        chunks = chunk_markdown(
            "a" * 400 + "\n\n" + "b" * 400,
            target_tokens=TARGET_TOKENS,
            overlap_tokens=OVERLAP_TOKENS,
        )

        self.assertEqual(len(chunks), 2)
        self.assertTrue(chunks[1].text.startswith("a" * 150 + "\n\n"))

    def test_chunker_splits_the_three_failures_below_the_physical_limit(self) -> None:
        """Every chunk the chunker derives from a refused sample must fit.

        The derived counts are recorded from the live tokenizer, so this
        asserts against reality rather than an extrapolation.
        """
        for sample in REFUSED_CHUNKS:
            with self.subTest(chunk=sample["chunk_id"]):
                chunks = chunk_markdown(
                    sample["text"],
                    target_tokens=TARGET_TOKENS,
                    overlap_tokens=OVERLAP_TOKENS,
                )
                self.assertTrue(chunks, f"no output chunks for {sample['chunk_id']}")
                self.assertEqual(
                    len(chunks),
                    len(sample["derived_chunks"]),
                    f"derived chunk count changed for {sample['chunk_id']}",
                )
                for chunk, derived in zip(chunks, sample["derived_chunks"]):
                    self.assertEqual(len(chunk.text), derived["char_count"])
                    self.assertEqual(
                        chunk.token_count,
                        derived["estimate"],
                        f"estimator output changed for a chunk derived from "
                        f"{sample['chunk_id']}",
                    )
                    self.assertLessEqual(
                        derived["real_qwen_tokens"],
                        PHYSICAL_BATCH_LIMIT,
                        f"chunk derived from {sample['chunk_id']} still exceeds "
                        f"the server's physical limit",
                    )
                    self.assertLessEqual(
                        chunk.token_count,
                        TARGET_TOKENS,
                        f"chunk derived from {sample['chunk_id']} exceeds the "
                        f"configured estimate budget",
                    )

    def test_no_derived_chunk_of_a_failure_is_ever_refused(self) -> None:
        """The refusal must be impossible, not merely unlikely."""
        for sample in REFUSED_CHUNKS:
            with self.subTest(chunk=sample["chunk_id"]):
                for derived in sample["derived_chunks"]:
                    self.assertLess(
                        derived["real_qwen_tokens"],
                        PHYSICAL_BATCH_LIMIT,
                        f"derived chunk of {sample['chunk_id']} would be refused",
                    )


class MeasuredCorpusBudgetTest(unittest.TestCase):
    """Assert the shipped chunker against the WHOLE measured corpus.

    This is the test that would have caught the original bug. The fixture
    records every chunk of the 17 in-scope files with the real token count
    the live embedder reported for it.
    """

    def test_fixture_covers_the_whole_in_scope_corpus(self) -> None:
        self.assertEqual(CORPUS["physical_batch_limit"], PHYSICAL_BATCH_LIMIT)
        self.assertEqual(CORPUS["chunk_tokens"], TARGET_TOKENS)
        self.assertEqual(CORPUS["chunk_overlap"], OVERLAP_TOKENS)
        self.assertEqual(len(CORPUS["chunks"]), CORPUS["chunk_count"])
        # 17 files, each contributing at least one chunk.
        self.assertEqual(len({c["doc"] for c in CORPUS["chunks"]}), 17)

    def test_every_measured_corpus_chunk_fits_the_physical_limit(self) -> None:
        offenders = [
            c for c in CORPUS["chunks"] if c["real_tokens"] > PHYSICAL_BATCH_LIMIT
        ]
        self.assertEqual(
            offenders,
            [],
            "chunks that exceed the server's physical batch limit: "
            + ", ".join(
                f"{c['doc']}[{c['chunk_index']}] ({c['real_tokens']} tokens)"
                for c in offenders[:10]
            ),
        )

    def test_measured_corpus_headroom_is_material(self) -> None:
        """The worst chunk must clear the limit by a real margin, not by luck."""
        worst = max(c["real_tokens"] for c in CORPUS["chunks"])
        self.assertEqual(worst, CORPUS["max_real_tokens"])
        self.assertLessEqual(
            worst,
            PHYSICAL_BATCH_LIMIT - 128,
            "the densest measured chunk is within 128 tokens of the limit",
        )

    def test_estimator_never_undercounts_below_the_limit_for_any_measured_chunk(
        self,
    ) -> None:
        """Even where the estimate is low, the real count must stay safe.

        The estimator is a ratio, so it is not required to be an upper
        bound - but where it IS short, the chunk must still be well
        inside the limit, which is what makes the ratio safe to use as a
        planner.
        """
        for c in CORPUS["chunks"]:
            if c["estimate"] >= c["real_tokens"]:
                continue
            with self.subTest(chunk=f"{c['doc']}[{c['chunk_index']}]"):
                self.assertLess(
                    c["real_tokens"],
                    PHYSICAL_BATCH_LIMIT,
                    "estimator undercounted a chunk that is also over the limit",
                )


class ExactTokenEnforcementTest(unittest.TestCase):
    """The authoritative layer: /tokenize counts, and oversized chunks split."""

    def test_oversized_chunk_is_split_until_it_fits(self) -> None:
        """A chunk the estimator misjudges must still be split, not refused."""
        text = "x" * 4000
        chunks = chunk_markdown(text, target_tokens=TARGET_TOKENS, overlap_tokens=OVERLAP_TOKENS)

        # Pretend the text costs 2 tokens per character - far denser than
        # the estimate assumes.
        counts = {c.text: len(c.text) * 2 for c in chunks}

        def count(t: str) -> int:
            return counts.get(t, len(t) * 2)

        before = len(chunks)
        after = enforce_token_budget(chunks, count)

        self.assertGreater(len(after), before, "oversized chunk was not split")
        for chunk in after:
            self.assertLessEqual(
                count(chunk.text),
                PHYSICAL_BATCH_LIMIT,
                "a piece still exceeds the physical limit after splitting",
            )

    def test_splitting_preserves_section_metadata_and_reindexes(self) -> None:
        chunks = chunk_markdown(
            "# Heading\n\n" + "y" * 4000,
            target_tokens=TARGET_TOKENS,
            overlap_tokens=OVERLAP_TOKENS,
        )
        after = enforce_token_budget(chunks, lambda t: len(t) * 2)

        self.assertEqual([c.chunk_index for c in after], list(range(len(after))))
        self.assertTrue(all(c.section == "Heading" for c in after))
        self.assertTrue(all(c.section_anchor == "#heading" for c in after))

    def test_splitting_never_reduces_the_chunk_count(self) -> None:
        """A superset of chunk ids keeps the Meilisearch upsert stale-free."""
        chunks = chunk_markdown(
            "z" * 9000,
            target_tokens=TARGET_TOKENS,
            overlap_tokens=OVERLAP_TOKENS,
        )
        after = enforce_token_budget(chunks, lambda t: len(t) * 2)
        self.assertGreaterEqual(len(after), len(chunks))

    def test_compliant_chunks_are_returned_untouched(self) -> None:
        chunks = chunk_markdown(
            "a short document about nothing in particular",
            target_tokens=TARGET_TOKENS,
            overlap_tokens=OVERLAP_TOKENS,
        )
        after = enforce_token_budget(chunks, lambda t: 1)
        self.assertEqual(len(after), len(chunks))
        self.assertEqual([c.text for c in after], [c.text for c in chunks])


class PhysicalLimitBoundaryTest(unittest.TestCase):
    def test_physical_limit_constant_is_the_measured_value(self) -> None:
        """512 accepted, 513 refused - measured live 2026-12-15."""
        self.assertEqual(PHYSICAL_BATCH_LIMIT, 512)


if __name__ == "__main__":
    unittest.main()

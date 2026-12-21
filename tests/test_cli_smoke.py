"""Smoke test for the `hermes aqua-cortex` CLI plugin.

Acceptance (Phase 3, Lane B + round-1 review fixes):
  * `query "<question>"` exits 0, prints answer text, prints >=1 source
    citation.
  * The Meilisearch search request actually carries the `vector` and
    `hybrid` parameters (a hybrid search, not a lexical one).
  * When the embedding call fails the CLI does NOT silently continue as a
    hybrid search: the request body carries no vector/hybrid, the run is
    marked `[lexical-only]`, stderr carries a warning, and the exit code
    is 3.
  * When the chat call fails (or returns degenerate text) the answer is
    marked `[extractive]`, stderr carries a warning, and the exit code
    is 3. The CLI never claims a model-generated answer it did not get.
  * The embedding role and the chat role hit *different* endpoints.
  * The endpoint/model defaults are the live fleet ones (embed.loc for
    embeddings, llama.loc + alias `fast` for chat, meili.loc for search).
  * `ping` exits 0 when Meilisearch, the embedding router and the chat
    router are reachable.
  * `snapshot` emits valid JSON with the expected sections.

Strategy
--------
We stand up THREE fake services on free localhost ports: a fake
Meilisearch, a fake embedding router and a fake chat router. Pointing the
embedding role and the chat role at *separate* fakes is what proves the
role split: if the CLI still used one llama_url/llama_model pair for both
roles, the requests would land on the wrong server and these tests fail.

This test does NOT talk to the live home swarm - it must pass offline and
on CI. The live acceptance check happens at deploy time via
`hermes aqua-cortex ping`.
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import parse_qsl, urlparse


REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "hermes-plugin"
PLUGIN = PLUGIN_DIR / "hermes_aqua_cortex.py"

EMBED_DIM = 1536

# Live fleet defaults the CLI must ship with.
LIVE_EMBED_URL = "https://embed.loc.wallacearizona.us"
LIVE_CHAT_URL = "https://llama.loc.wallacearizona.us"
LIVE_MEILI_URL = "https://meili.loc.wallacearizona.us"
LIVE_CHAT_MODEL = "fast"
LIVE_EMBED_MODEL = "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"


def _load_cli_module():
    """Import the implementation module in-process (for config assertions)."""
    name = "aqua_cortex_cli_under_test"
    spec = importlib.util.spec_from_file_location(name, PLUGIN_DIR / "aqua_cortex_cli.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves string annotations via sys.modules[cls.__module__],
    # so the module must be registered before it is executed.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _fake_embed(text: str) -> list[float]:
    """Deterministic 1536-dim unit vector."""
    import hashlib
    seed = hashlib.sha256(text.encode("utf-8")).digest()
    out: list[float] = []
    while len(out) < EMBED_DIM:
        seed = hashlib.sha256(seed).digest()
        for b in seed:
            out.append((b / 255.0) * 2.0 - 1.0)
            if len(out) == EMBED_DIM:
                break
    norm = sum(x * x for x in out) ** 0.5 or 1.0
    return [x / norm for x in out]


# ---------------------------------------------------------------------------
# Fake Meilisearch
# ---------------------------------------------------------------------------


_CORPUS = [
    {
        "id": "doc-001",
        "source": "obsidian",
        "application": "pool",
        "doc_path": "Mosquitto/index.md",
        "doc_title": "Mosquitto MQTT Cluster",
        "section": "Cluster Topology",
        "section_anchor": "#cluster-topology",
        "chunk_index": 0,
        "chunk_text": (
            "Mosquitto cluster runs two independent broker instances "
            "(broker-aqua1, broker-aqua2) on Aqua Swarm behind a "
            "Traefik TCP load balancer."
        ),
        "chunk_tokens": 24,
        "linked_services": ["mosquitto_broker-aqua1", "mosquitto_broker-aqua2"],
        "linked_cards": ["t_6823b7e9"],
        "linked_commits": ["abc1234"],
        "live_state": {
            "service": "mosquitto_broker-aqua1",
            "swarm_state": "1/1",
            "stack": "mosquitto",
            "node": "Aqua1",
            "checked_at": "2026-08-26T15:45:50+00:00",
        },
        "indexed_at": "2026-08-26T14:45:13+00:00",
    },
    {
        "id": "doc-002",
        "source": "obsidian",
        "application": "pool",
        "doc_path": "Supabase/index.md",
        "doc_title": "Supabase Stack",
        "section": "Overview",
        "section_anchor": "#overview",
        "chunk_index": 0,
        "chunk_text": (
            "Supabase runs on Aqua Swarm with bind mounts from TrueNAS "
            "at 10.0.10.100. All four services are worker-only."
        ),
        "chunk_tokens": 21,
        "linked_services": ["supabase_auth", "supabase_storage"],
        "linked_cards": ["t_80557f7d"],
        "linked_commits": ["def5678"],
        "live_state": {
            "service": "supabase_auth",
            "swarm_state": "1/1",
            "stack": "supabase",
            "node": "Aqua4",
            "checked_at": "2026-08-26T15:45:50+00:00",
        },
        "indexed_at": "2026-08-26T14:45:14+00:00",
    },
    {
        "id": "doc-003",
        "source": "kanban_comment",
        "application": "pool",
        "doc_path": "",
        "doc_title": "kanban comment",
        "section": None,
        "section_anchor": "",
        "chunk_index": 0,
        "chunk_text": "Patroni failover is configured via DCS, see cards t_x and t_y.",
        "chunk_tokens": 12,
        "linked_services": [],
        "linked_cards": ["t_patroni1", "t_patroni2"],
        "linked_commits": [],
        "live_state": None,
        "indexed_at": "2026-08-26T14:46:00+00:00",
    },
]


class _FakeMeiliState:
    def __init__(self) -> None:
        self.docs = {d["id"]: d for d in _CORPUS}
        self.search_bodies: list[dict[str, Any]] = []


class _FakeMeiliHandler(BaseHTTPRequestHandler):
    state: _FakeMeiliState = _FakeMeiliState()  # class-level for the server

    def log_message(self, format: str, *args: Any) -> None:  # silence noisy stderr
        return

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        url = urlparse(self.path)
        if url.path == "/health":
            self._json(200, {"status": "available"})
            return
        if url.path == "/indexes/aqua_cortex/stats":
            self._json(200, {"numberOfDocuments": len(self.state.docs)})
            return
        if url.path == "/indexes/aqua_cortex/documents":
            qs = dict(parse_qsl(url.query))
            limit = int(qs.get("limit", "20"))
            offset = int(qs.get("offset", "0"))
            items = list(self.state.docs.values())[offset : offset + limit]
            self._json(200, {"results": items, "offset": offset, "limit": limit})
            return
        self._json(404, {"error": "not_found", "path": url.path})

    def do_POST(self) -> None:
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        body_raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            body = json.loads(body_raw)
        except Exception:
            body = {}

        if url.path == "/indexes/aqua_cortex/search":
            # Record the real request body so the test can assert the
            # vector / hybrid parameters actually went out on the wire.
            self.state.search_bodies.append(body)
            # Naive lexical match for the test corpus.
            q = (body.get("q") or "").lower()
            ranked = []
            for d in self.state.docs.values():
                score = 0
                hay = " ".join([
                    d.get("doc_title") or "",
                    d.get("section") or "",
                    d.get("chunk_text") or "",
                ]).lower()
                for tok in q.split():
                    if tok in hay:
                        score += 1
                if score:
                    ranked.append((score, d))
            ranked.sort(key=lambda r: r[0], reverse=True)
            limit = int(body.get("limit", 5))
            hits = [
                {**d, "_rankingScore": 1.0 - i * 0.01}
                for i, (_, d) in enumerate(ranked[:limit])
            ]
            self._json(200, {"hits": hits, "limit": limit, "estimatedTotalHits": len(hits)})
            return

        self._json(404, {"error": "not_found", "path": url.path})


# ---------------------------------------------------------------------------
# Fake embedding router  (embed.loc role)
# ---------------------------------------------------------------------------


class _FakeEmbedState:
    def __init__(self) -> None:
        self.fail = False
        self.requests: list[dict[str, Any]] = []


class _FakeEmbedHandler(BaseHTTPRequestHandler):
    state: _FakeEmbedState = _FakeEmbedState()  # class-level for the server

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if urlparse(self.path).path == "/v1/models":
            self._json(200, {"data": [{"id": LIVE_EMBED_MODEL}]})
            return
        self._json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        body_raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            body = json.loads(body_raw)
        except Exception:
            body = {}

        if url.path == "/v1/embeddings":
            self.state.requests.append({"path": url.path, "body": body})
            if self.state.fail:
                self._json(500, {"error": "embedding router is down"})
                return
            inputs = body.get("input") or []
            if isinstance(inputs, str):
                inputs = [inputs]
            data = [{"embedding": _fake_embed(i), "index": idx} for idx, i in enumerate(inputs)]
            self._json(200, {"data": data, "model": body.get("model")})
            return

        self._json(404, {"error": "not_found", "path": url.path})


# ---------------------------------------------------------------------------
# Fake chat router  (llama.loc role)
# ---------------------------------------------------------------------------


class _FakeChatState:
    def __init__(self) -> None:
        self.fail = False
        self.degenerate = False
        self.requests: list[dict[str, Any]] = []


class _FakeChatHandler(BaseHTTPRequestHandler):
    state: _FakeChatState = _FakeChatState()  # class-level for the server

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if urlparse(self.path).path == "/v1/models":
            # llama.loc's router serves aliases, not raw GGUF filenames.
            self._json(200, {"data": [{"id": "fast"}, {"id": "general"}]})
            return
        self._json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        body_raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            body = json.loads(body_raw)
        except Exception:
            body = {}

        if url.path == "/v1/chat/completions":
            self.state.requests.append({"path": url.path, "body": body})
            if self.state.fail:
                self._json(500, {"error": "chat router is down"})
                return
            if self.state.degenerate:
                # Deliberately degenerate output: one token repeated.
                content = "to to to to to to to to to to to to to to to to to"
            else:
                content = (
                    "The Mosquitto cluster runs two independent broker instances "
                    "behind a Traefik TCP load balancer on Aqua Swarm. (1)"
                )
            self._json(200, {
                "choices": [{
                    "finish_reason": "stop",
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                }],
                "model": body.get("model"),
                "usage": {"completion_tokens": len(content.split())},
            })
            return

        self._json(404, {"error": "not_found", "path": url.path})


# ---------------------------------------------------------------------------
# Test harness
# ---------------------------------------------------------------------------


def _run_cli(*args: str, env: dict[str, str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(PLUGIN), *args],
        env=env, capture_output=True, text=True, timeout=timeout,
    )


def _make_key_file(tmpdir: Path) -> str:
    p = tmpdir / "meili_key"
    p.write_text("test-key-not-secret\n")
    return str(p)


class _FakeService:
    """A threaded fake HTTP server with a settable state object."""

    def __init__(self, handler: type[BaseHTTPRequestHandler]) -> None:
        self.port = _free_port()
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class TestHermesAquaCortexCLI(unittest.TestCase):
    """Smoke tests for the `hermes aqua-cortex` plugin.

    These tests start a fake Meilisearch, a fake embedding router and a fake
    chat router on free ports and exercise the CLI against them. No network,
    no live state.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.meili = _FakeService(_FakeMeiliHandler)
        cls.embed = _FakeService(_FakeEmbedHandler)
        cls.chat = _FakeService(_FakeChatHandler)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.meili.close()
        cls.embed.close()
        cls.chat.close()

    def setUp(self) -> None:
        _FakeMeiliHandler.state.search_bodies.clear()
        _FakeEmbedHandler.state.fail = False
        _FakeEmbedHandler.state.requests.clear()
        _FakeChatHandler.state.fail = False
        _FakeChatHandler.state.degenerate = False
        _FakeChatHandler.state.requests.clear()

    def _env(self, tmp_key_file: str) -> dict[str, str]:
        env = os.environ.copy()
        env["HERMES_AQUA_CORTEX_MEILI_URL"] = self.meili.url
        env["HERMES_AQUA_CORTEX_MEILI_INDEX"] = "aqua_cortex"
        env["HERMES_AQUA_CORTEX_MEILI_KEY_FILE"] = tmp_key_file
        # Role-specific endpoints: the embedding role and the chat role
        # point at DIFFERENT fake servers on purpose.
        env["HERMES_AQUA_CORTEX_EMBED_URL"] = self.embed.url
        env["HERMES_AQUA_CORTEX_EMBED_MODEL"] = LIVE_EMBED_MODEL
        env["HERMES_AQUA_CORTEX_CHAT_URL"] = self.chat.url
        env["HERMES_AQUA_CORTEX_CHAT_MODEL"] = LIVE_CHAT_MODEL
        env["HERMES_AQUA_CORTEX_VERIFY_TLS"] = "0"
        # Pin the TOML to the repo copy so the CLI never resolves DNS for a
        # swarm-internal hostname.
        env["AQUA_CORTEX_CONFIG"] = str(REPO_ROOT / "aqua_cortex.toml")
        return env

    # -- happy path ---------------------------------------------------------

    def test_query_exits_zero_and_cites(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli(
                "query", "what is the mosquitto cluster topology",
                env=env, timeout=30,
            )
            self.assertEqual(
                proc.returncode, 0,
                msg=f"CLI exited {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("Sources:", proc.stdout)
            sources_section = proc.stdout.split("Sources:", 1)[1]
            citation_lines = [
                ln.strip() for ln in sources_section.splitlines()
                if ln.strip().startswith("- ")
            ]
            self.assertGreaterEqual(
                len(citation_lines), 1,
                msg=f"Expected >=1 citation; got {citation_lines!r}",
            )
            self.assertTrue(
                any("Mosquitto" in c or "Supabase" in c for c in citation_lines),
                msg=f"No doc citations in {citation_lines!r}",
            )
            # A healthy run must NOT claim degradation.
            self.assertNotIn("[lexical-only]", proc.stdout)
            self.assertNotIn("[extractive]", proc.stdout)

    def test_citation_formats(self) -> None:
        """doc_path#anchor, kanban:t_<hex>, swarm:<service>=<state>."""
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli(
                "query", "mosquitto supabase patroni",
                env=env, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            sources = proc.stdout.split("Sources:", 1)[1]
            self.assertRegex(sources, r"- \S+#\S+")
            self.assertRegex(sources, r"- kanban:t_[0-9a-zA-Z]+")
            self.assertRegex(sources, r"- swarm:[\w-]+=[\w/]+")

    # -- the actual search body --------------------------------------------

    def test_search_body_carries_vector_and_hybrid(self) -> None:
        """The Meilisearch request must be a real hybrid search."""
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli("query", "mosquitto", env=env, timeout=30)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(_FakeMeiliHandler.state.search_bodies, "no search request recorded")
            body = _FakeMeiliHandler.state.search_bodies[-1]
            self.assertIn("vector", body, msg=f"no vector in search body: {body}")
            self.assertEqual(len(body["vector"]), EMBED_DIM)
            self.assertIn("hybrid", body, msg=f"no hybrid in search body: {body}")
            self.assertEqual(body["hybrid"]["embedder"], "default")
            self.assertIn("semanticRatio", body["hybrid"])

    def test_embedding_failure_does_not_claim_hybrid(self) -> None:
        """Embedding down -> lexical only, loudly, and never 'hybrid'."""
        _FakeEmbedHandler.state.fail = True
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli("query", "mosquitto", env=env, timeout=30)

            self.assertEqual(
                proc.returncode, 3,
                msg=f"expected exit 3 (degraded); got {proc.returncode}\n"
                    f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("[lexical-only]", proc.stdout)
            self.assertIn("WARNING", proc.stderr)
            self.assertIn("LEXICAL-ONLY", proc.stderr.upper())

            # The search body must NOT claim a hybrid search.
            self.assertTrue(_FakeMeiliHandler.state.search_bodies)
            body = _FakeMeiliHandler.state.search_bodies[-1]
            self.assertNotIn("vector", body, msg=f"vector present after embed failure: {body}")
            self.assertNotIn("hybrid", body, msg=f"hybrid present after embed failure: {body}")

    def test_chat_failure_is_marked_extractive(self) -> None:
        """Chat down -> extractive answer, loudly, and never 'model answer'."""
        _FakeChatHandler.state.fail = True
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli("query", "mosquitto", env=env, timeout=30)

            self.assertEqual(
                proc.returncode, 3,
                msg=f"expected exit 3 (degraded); got {proc.returncode}\n"
                    f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn("[extractive]", proc.stdout)
            self.assertIn("WARNING", proc.stderr)

    def test_degenerate_chat_output_is_marked_extractive(self) -> None:
        """A degenerate model answer must not be passed off as a real answer."""
        _FakeChatHandler.state.degenerate = True
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli("query", "mosquitto", env=env, timeout=30)

            self.assertEqual(proc.returncode, 3, msg=f"stdout={proc.stdout}\nstderr={proc.stderr}")
            self.assertIn("[extractive]", proc.stdout)
            self.assertIn("WARNING", proc.stderr)

    # -- role split ---------------------------------------------------------

    def test_roles_hit_different_endpoints(self) -> None:
        """embeddings -> embed role, chat -> chat role. Never crossed."""
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli("query", "mosquitto", env=env, timeout=30)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            self.assertTrue(_FakeEmbedHandler.state.requests, "no embedding request was sent")
            self.assertTrue(_FakeChatHandler.state.requests, "no chat request was sent")

            embed_req = _FakeEmbedHandler.state.requests[-1]
            self.assertEqual(embed_req["path"], "/v1/embeddings")
            self.assertEqual(embed_req["body"]["model"], LIVE_EMBED_MODEL)

            chat_req = _FakeChatHandler.state.requests[-1]
            self.assertEqual(chat_req["path"], "/v1/chat/completions")
            self.assertEqual(chat_req["body"]["model"], LIVE_CHAT_MODEL)
            # The raw GGUF filename must never be sent to the chat role.
            self.assertNotIn(".gguf", str(chat_req["body"]["model"]))

    # -- endpoint/model defaults (no live calls) ----------------------------

    def test_default_endpoints_are_the_live_ones(self) -> None:
        cli = _load_cli_module()
        clean = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("HERMES_AQUA_CORTEX_", "AQUA_CORTEX_", "EMBED_", "CHAT_", "MEILI_", "LLAMA_"))
        }
        with mock.patch.dict(os.environ, clean, clear=True):
            cfg = cli.load_config(require_key=False)
        self.assertEqual(cfg.embed_url, LIVE_EMBED_URL)
        self.assertEqual(cfg.embed_model, LIVE_EMBED_MODEL)
        self.assertEqual(cfg.embed_dim, EMBED_DIM)
        self.assertEqual(cfg.chat_url, LIVE_CHAT_URL)
        self.assertEqual(cfg.chat_model, LIVE_CHAT_MODEL)
        self.assertEqual(cfg.meili_url, LIVE_MEILI_URL)

    def test_deprecated_llama_alias_still_works(self) -> None:
        """The old LLAMA_* env names must keep resolving (embedding role)."""
        cli = _load_cli_module()
        clean = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("HERMES_AQUA_CORTEX_", "AQUA_CORTEX_", "EMBED_", "CHAT_", "MEILI_", "LLAMA_"))
        }
        clean["LLAMA_URL"] = "https://legacy.example.test"
        clean["LLAMA_MODEL"] = "legacy-model"
        with mock.patch.dict(os.environ, clean, clear=True):
            cfg = cli.load_config(require_key=False)
        self.assertEqual(cfg.embed_url, "https://legacy.example.test")
        self.assertEqual(cfg.embed_model, "legacy-model")
        # ...and the chat role is untouched by the legacy alias.
        self.assertEqual(cfg.chat_url, LIVE_CHAT_URL)
        self.assertEqual(cfg.chat_model, LIVE_CHAT_MODEL)

    def test_repo_toml_matches_live_defaults(self) -> None:
        """aqua_cortex.toml must carry the same endpoint split."""
        import tomllib

        text = (REPO_ROOT / "aqua_cortex.toml").read_text(encoding="utf-8")
        self.assertIn(f'embed_url  = "{LIVE_EMBED_URL}"', text)
        self.assertIn(f'chat_url   = "{LIVE_CHAT_URL}"', text)
        self.assertIn(f'chat_model = "{LIVE_CHAT_MODEL}"', text)
        self.assertIn(f'meili_url   = "{LIVE_MEILI_URL}"', text)

        with (REPO_ROOT / "aqua_cortex.toml").open("rb") as fh:
            idx = tomllib.load(fh)["indexer"]
        self.assertEqual(idx["embed_url"], LIVE_EMBED_URL)
        self.assertEqual(idx["chat_url"], LIVE_CHAT_URL)
        self.assertEqual(idx["chat_model"], LIVE_CHAT_MODEL)
        self.assertEqual(idx["meili_url"], LIVE_MEILI_URL)
        # The swarm-overlay hostname does not resolve outside the overlay,
        # so it must not be a configured value anywhere.
        for key, value in idx.items():
            if isinstance(value, str):
                self.assertNotIn("docker-tools_meilisearch", value, msg=f"{key} still points at the overlay hostname")

    def test_indexer_config_agrees_with_plugin_config(self) -> None:
        """cortex/config.py and the plugin must not drift apart."""
        sys.path.insert(0, str(REPO_ROOT))
        try:
            from cortex.config import IndexerConfig  # type: ignore
        finally:
            sys.path.pop(0)

        clean = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("HERMES_AQUA_CORTEX_", "AQUA_CORTEX_", "EMBED_", "CHAT_", "MEILI_", "LLAMA_"))
        }
        with mock.patch.dict(os.environ, clean, clear=True):
            with mock.patch.dict(os.environ, {"AQUA_CORTEX_CONFIG": str(REPO_ROOT / "aqua_cortex.toml")}):
                indexer = IndexerConfig.load()
                cli = _load_cli_module()
                plugin_cfg = cli.load_config(require_key=False)

        self.assertEqual(indexer.embed_url, plugin_cfg.embed_url)
        self.assertEqual(indexer.embed_model, plugin_cfg.embed_model)
        self.assertEqual(indexer.chat_url, plugin_cfg.chat_url)
        self.assertEqual(indexer.chat_model, plugin_cfg.chat_model)
        self.assertEqual(indexer.meili_url, plugin_cfg.meili_url)
        self.assertEqual(indexer.embed_dim, plugin_cfg.embed_dim)

    # -- ping + snapshot ----------------------------------------------------

    def test_ping_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli("ping", env=env, timeout=20)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("meili  : OK", proc.stdout)
            self.assertIn("embed  : OK", proc.stdout)
            self.assertIn("chat   : OK", proc.stdout)

    def test_ping_reports_a_broken_embedding_role(self) -> None:
        _FakeEmbedHandler.state.fail = True
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli("ping", env=env, timeout=20)
            self.assertEqual(proc.returncode, 1, msg=proc.stdout)
            self.assertIn("embed  : FAIL", proc.stdout)
            self.assertIn("meili  : OK", proc.stdout)

    def test_snapshot_emits_valid_json_with_sections(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = self._env(_make_key_file(Path(td)))
            proc = _run_cli("snapshot", env=env, timeout=20)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            for key in ("doc_vs_running", "doc_freshness", "recent_activity", "counts"):
                self.assertIn(key, data, msg=f"snapshot missing {key}")
            self.assertGreater(data["counts"]["documents"], 0)


if __name__ == "__main__":
    unittest.main()

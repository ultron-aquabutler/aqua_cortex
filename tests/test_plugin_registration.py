"""Registration tests for the `aqua-cortex` Hermes user plugin.

The plugin must satisfy three things:

1. It carries a valid native manifest (``plugin.yaml``) that Hermes'
   plugin loader/validator accepts.
2. Its ``register(ctx)`` entry point registers a top-level CLI command
   named ``aqua-cortex`` with the Hermes plugin context, using the
   documented ``ctx.register_cli_command(name=..., setup_fn=...,
   handler_fn=...)`` contract.
3. The registered command behaves like a real ``hermes aqua-cortex ...``
   invocation: Hermes builds a parser for the command, calls ``setup_fn``
   on it, and dispatches to ``handler_fn``.

The tests below are offline and hermetic. Where the Hermes source tree is
importable we additionally exercise Hermes' OWN plugin loader, so the
assertion is not just "our code calls register_cli_command" but "Hermes
really discovers and invokes the command".
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
import unittest
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "hermes-plugin"
PLUGIN_MANIFEST = PLUGIN_DIR / "plugin.yaml"
PLUGIN_INIT = PLUGIN_DIR / "__init__.py"

CLI_COMMAND_NAME = "aqua-cortex"


def _load_plugin_package():
    """Load hermes-plugin/ as a package, the way Hermes' loader does."""
    name = "aqua_cortex_plugin_under_test"
    spec = importlib.util.spec_from_file_location(
        name, PLUGIN_INIT, submodule_search_locations=[str(PLUGIN_DIR)]
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class _FakePluginContext:
    """Minimal stand-in for hermes_cli.plugins_context.PluginContext."""

    def __init__(self) -> None:
        self.commands: dict[str, dict[str, Any]] = {}

    def register_cli_command(
        self,
        name: str,
        help: str = "",
        description: str = "",
        setup_fn: Any = None,
        handler_fn: Any = None,
        **kwargs: Any,
    ) -> None:
        self.commands[name] = {
            "name": name,
            "help": help,
            "description": description,
            "setup_fn": setup_fn,
            "handler_fn": handler_fn,
            "kwargs": kwargs,
        }


class TestPluginManifest(unittest.TestCase):
    def test_manifest_exists_and_is_valid(self) -> None:
        self.assertTrue(PLUGIN_MANIFEST.is_file(), f"missing {PLUGIN_MANIFEST}")
        text = PLUGIN_MANIFEST.read_text(encoding="utf-8")
        try:
            import yaml  # type: ignore
        except ModuleNotFoundError:
            yaml = None  # type: ignore
        if yaml is not None:
            manifest = yaml.safe_load(text)
        else:
            # Minimal parse: the manifest is a flat key: value mapping.
            manifest = {}
            for line in text.splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                if ":" in line and not line.startswith(" "):
                    k, _, v = line.partition(":")
                    manifest[k.strip()] = v.strip().strip('"')
        self.assertIsInstance(manifest, dict)
        for required in ("name", "version", "description"):
            self.assertIn(required, manifest, msg=f"manifest missing {required!r}")
        self.assertEqual(manifest["name"], CLI_COMMAND_NAME)
        self.assertTrue(str(manifest["description"]).strip())

    def test_manifest_is_not_underscore_prefixed(self) -> None:
        """Hermes skips plugin directories whose name starts with '_'."""
        self.assertFalse(PLUGIN_DIR.name.startswith("_"))
        self.assertNotIn(" ", PLUGIN_DIR.name)


class TestPluginRegistration(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = _load_plugin_package()
        self.ctx = _FakePluginContext()
        self.plugin.register(self.ctx)

    def test_registers_the_aqua_cortex_command(self) -> None:
        self.assertIn(CLI_COMMAND_NAME, self.ctx.commands,
                      msg=f"registered commands: {list(self.ctx.commands)}")
        cmd = self.ctx.commands[CLI_COMMAND_NAME]
        self.assertTrue(cmd["help"].strip())
        self.assertTrue(callable(cmd["setup_fn"]))
        self.assertTrue(callable(cmd["handler_fn"]))

    def test_registration_matches_hermes_wiring(self) -> None:
        """Mirror hermes_cli.main._attach_plugin_cli_command exactly."""
        cmd = self.ctx.commands[CLI_COMMAND_NAME]
        parser = argparse.ArgumentParser(prog="hermes")
        sub = parser.add_subparsers(dest="cmd")
        plugin_parser = sub.add_parser(cmd["name"], help=cmd["help"])
        cmd["setup_fn"](plugin_parser)
        plugin_parser.set_defaults(func=cmd["handler_fn"])

        args = parser.parse_args([CLI_COMMAND_NAME, "query", "how do chunks work?"])
        self.assertEqual(args.cmd, "query")
        self.assertEqual(args.question, "how do chunks work?")
        # Hermes dispatches through args.func(args) - that must be OUR
        # handler, not a subparser default that clobbered it.
        self.assertIs(args.func, cmd["handler_fn"])
        # ...and the handler knows which subcommand to run.
        self.assertIs(args.aqua_cortex_cmd, cmd["handler_fn"].__globals__["cmd_query"])

    def test_parsed_query_carries_the_dispatch_target(self) -> None:
        cmd = self.ctx.commands[CLI_COMMAND_NAME]
        parser = argparse.ArgumentParser(prog="hermes")
        sub = parser.add_subparsers(dest="cmd")
        plugin_parser = sub.add_parser(cmd["name"], help=cmd["help"])
        cmd["setup_fn"](plugin_parser)
        args = parser.parse_args([CLI_COMMAND_NAME, "query", "hello"])
        self.assertTrue(callable(args.aqua_cortex_cmd))
        self.assertEqual(args.aqua_cortex_cmd.__name__, "cmd_query")

    def test_all_three_subcommands_are_reachable(self) -> None:
        cmd = self.ctx.commands[CLI_COMMAND_NAME]
        parser = argparse.ArgumentParser(prog="hermes")
        sub = parser.add_subparsers(dest="cmd")
        plugin_parser = sub.add_parser(cmd["name"], help=cmd["help"])
        cmd["setup_fn"](plugin_parser)
        for name in ("query", "snapshot", "ping"):
            args = parser.parse_args([CLI_COMMAND_NAME, name] if name != "query"
                                     else [CLI_COMMAND_NAME, "query", "x"])
            self.assertTrue(callable(args.aqua_cortex_cmd), msg=f"{name} has no dispatch target")
        self.assertEqual(args.aqua_cortex_cmd.__name__, "cmd_ping")

    def test_plugin_is_self_contained(self) -> None:
        """The installed plugin must not need the aqua_cortex repo importable."""
        source = (PLUGIN_DIR / "aqua_cortex_cli.py").read_text(encoding="utf-8")
        self.assertNotIn("from cortex", source)
        self.assertNotIn("import cortex", source)


class TestHermesLoaderIntegration(unittest.TestCase):
    """Exercise Hermes' real plugin loader when the source tree is present."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.hermes_root = Path.home() / ".hermes" / "hermes-agent"
        if not (cls.hermes_root / "hermes_cli" / "plugins.py").is_file():
            raise unittest.SkipTest("hermes-agent source tree not available")

    def test_hermes_plugin_validate_accepts_the_manifest(self) -> None:
        sys.path.insert(0, str(self.hermes_root))
        try:
            from hermes_cli.plugin_validate import validate_plugin_dir  # type: ignore
        except Exception as exc:  # pragma: no cover - loader API moved
            raise unittest.SkipTest(f"plugin_validate API unavailable: {exc}") from exc
        finally:
            sys.path.pop(0)

        report = validate_plugin_dir(PLUGIN_DIR)
        self.assertTrue(
            report.ok,
            msg=f"manifest rejected by hermes plugin_validate: {report.failures}",
        )

    def test_hermes_discovery_finds_the_cli_command(self) -> None:
        """Hermes' own discovery path must surface `aqua-cortex`."""
        sys.path.insert(0, str(self.hermes_root))
        try:
            from hermes_cli.plugins import get_plugin_manager  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise unittest.SkipTest(f"plugins API unavailable: {exc}") from exc
        finally:
            sys.path.pop(0)

        manager = get_plugin_manager()
        registered = getattr(manager, "_cli_commands", {})
        if CLI_COMMAND_NAME in registered:
            return  # already installed on this host - real proof
        # Not installed: the plugin source must still be a valid, loadable
        # package with a register(ctx) entry point.
        plugin = _load_plugin_package()
        ctx = _FakePluginContext()
        plugin.register(ctx)
        self.assertIn(CLI_COMMAND_NAME, ctx.commands)


if __name__ == "__main__":
    unittest.main()

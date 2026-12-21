"""Hermes user plugin: ``hermes aqua-cortex``.

The plugin registers a single top-level CLI command, ``aqua-cortex``, with
the Hermes plugin context. The implementation lives in
``aqua_cortex_cli.py`` and is deliberately self-contained (it does not import
the ``cortex`` package), so the plugin keeps working when it is installed
under ``~/.hermes/plugins/`` where the aqua_cortex repo is not importable.

Install (from a clone of the aqua_cortex repo):

    hermes plugins install <git-url>/aqua_cortex/hermes-plugin
    hermes plugins enable aqua-cortex

Then:

    hermes aqua-cortex query "how does the indexer chunk documents?"
    hermes aqua-cortex ping
"""

from __future__ import annotations

from typing import Any

__version__ = "0.2.0"


def _load_cli_module() -> Any:
    """Import the implementation module.

    Normally a relative import works (Hermes loads the plugin directory as a
    package with ``__path__`` set). The fallback loads the file directly so
    the plugin also works when it is imported as a loose module.
    """
    try:
        from . import aqua_cortex_cli  # type: ignore[attr-defined]

        return aqua_cortex_cli
    except ImportError:  # pragma: no cover - non-package import path
        import importlib.util
        from pathlib import Path

        spec = importlib.util.spec_from_file_location(
            "aqua_cortex_cli", Path(__file__).with_name("aqua_cortex_cli.py")
        )
        if spec is None or spec.loader is None:  # pragma: no cover
            raise
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


def register(ctx: Any) -> None:
    """Hermes plugin entry point."""
    cli = _load_cli_module()
    cli.register_cli_command(ctx)

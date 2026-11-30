"""Validate grafana/aqua_cortex_panel.json against the Grafana dashboard model
and against the JSON API datasource's actual query contract.

Why this file is stricter than a generic "does the JSON parse" check
-----------------------------------------------------------------------
The panel is rendered by the `marcusolsson-json-datasource` plugin, not by
Grafana's own table renderer. Grafana stores the target query JSON
verbatim and hands it to the plugin, so Grafana cannot warn us about a
query the plugin does not understand. A target that Grafana accepts can
still make the plugin render **zero rows** — which is exactly what
happened to the first revision of this panel.

These tests encode the plugin's real contract, verified against the
upstream source of the version that runs on the target Grafana
(v1.3.24 — `grafana-json-datasource`):

  * `JsonApiQuery` has **no** `path` key. The keys are `fields`, `method`,
    `urlPath`, `queryParams`, `params`, `headers`, `body`,
    `cacheDurationSeconds` (+ legacy `jsonPath`). An unknown key is
    silently ignored, so a target carrying `"path": "doc_vs_running"`
    resolves against the document root and returns nothing.
  * A field's `jsonPath` is evaluated against the **root** of the fetched
    document (`jp({path, json})` in `src/jsonpath.ts`, `eval: false`).
    The snapshot's root keys are `counts`, `doc_freshness`,
    `doc_vs_running`, `generated_at`, `index`, `recent_activity` — there
    is no root-level `service` / `documented` / `when`. A section must
    therefore be selected *inside* the path: `$.doc_freshness[*].service`.
  * All fields of one target must resolve to the same number of values,
    otherwise the plugin throws `Fields have different lengths` and the
    whole target fails.
  * `urlPath` is **appended** to the datasource base URL
    (`req.url = this.baseUrl + path` in `src/api.ts`). The datasource URL
    is therefore the base directory that serves the snapshot, and the
    panel supplies the file name.

The value-mapping assertions below are equally deliberate: Grafana looks
up `vm.options[value]`, and a boolean `true` coerces to the string key
`"true"`. A mapping keyed `"0"` / `"1"` never matches a boolean cell.

Acceptance (Phase 3, Lane A):
  * The file parses as JSON and matches the Grafana dashboard model.
  * It declares >= 3 table sub-panels: Doc vs Running, Doc Freshness,
    Recent Activity.
  * Every panel target points at `${DS_AQUA_CORTEX_JSON}` and uses a
    query shape the plugin actually implements.
  * Every field path resolves to a non-empty, equal-length result set
    against the committed example snapshot.
"""

from __future__ import annotations

import json
import math
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
PANEL_PATH = REPO_ROOT / "grafana" / "aqua_cortex_panel.json"
SNAPSHOT_PATH = REPO_ROOT / "grafana" / "aqua_cortex_snapshot.example.json"
NOTES_PATH = REPO_ROOT / "deploy" / "grafana-import-notes.md"


def _panel_path() -> Path:
    return PANEL_PATH


REQUIRED_TOP_LEVEL = {
    "title",
    "uid",
    "schemaVersion",
    "panels",
    "__inputs",
    "__requires",
    "tags",
    "timezone",
}

REQUIRED_INPUTS_FIELDS = {"name", "label", "type", "pluginId", "pluginName"}

PANEL_DS_UID = "${DS_AQUA_CORTEX_JSON}"
PLUGIN_ID = "marcusolsson-json-datasource"

#: The only keys the plugin's `JsonApiQuery` model accepts. A target
#: carrying anything else has that key silently dropped.
PLUGIN_QUERY_KEYS = {
    "refId",
    "datasource",
    "hide",
    "fields",
    "method",
    "urlPath",
    "queryParams",
    "params",
    "headers",
    "body",
    "cacheDurationSeconds",
    "jsonPath",  # legacy, kept for backwards compatibility
    "experimentalGroupByField",
}

#: Top-level sections of the aqua_cortex snapshot document.
SNAPSHOT_SECTIONS = {"doc_vs_running", "doc_freshness", "recent_activity"}

#: The path shape the panel uses to select one section: `$.<section>[*].<field>`
SECTION_PATH_RE = re.compile(r"^\$\.(?P<section>[a-z_]+)\[\*\]\.(?P<field>[a-z_]+)$")


def load_snapshot() -> dict[str, Any]:
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def resolve_section_field(
    snapshot: dict[str, Any], section: str, field: str
) -> list[Any]:
    """Evaluate the `$.<section>[*].<field>` path the panel uses.

    This mirrors the plugin's `jp()` helper for the exact path shape the
    panel relies on: the path is evaluated against the document root and
    `[*]` walks every element of the section array.
    """
    rows = snapshot.get(section)
    if not isinstance(rows, list):
        raise AssertionError(f"snapshot has no section {section!r}")
    return [row[field] for row in rows if isinstance(row, dict) and field in row]


def match_section_path(path: str) -> re.Match[str]:
    """Match a section-scoped path, failing loudly if it is not one."""
    match = SECTION_PATH_RE.match(path)
    if match is None:
        raise AssertionError(
            f"path {path!r} is not of the form '$.<section>[*].<field>'"
        )
    return match


def match_jsonata_section(path: str) -> re.Match[str]:
    """Match the leading `<section>.` of a JSONata expression."""
    match = re.match(r"^(?P<section>[a-z_]+)\.", path)
    if match is None:
        raise AssertionError(f"JSONata expression {path!r} must start with a section name")
    return match


def threshold_steps(override: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the threshold steps declared on a field override."""
    thresholds = next(
        (
            p.get("value")
            for p in override.get("properties") or []
            if p.get("id") == "thresholds"
        ),
        None,
    )
    if thresholds is None:
        raise AssertionError("field override has no thresholds")
    steps = thresholds.get("steps") or []
    if not steps:
        raise AssertionError("field override has no threshold steps")
    return steps


class TestPanelJsonSchema(unittest.TestCase):
    """The panel matches the Grafana dashboard export model."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(_panel_path().read_text(encoding="utf-8"))

    def test_file_parses(self) -> None:
        self.assertIsInstance(self.data, dict)
        self.assertGreater(len(self.data), 0)

    def test_top_level_keys(self) -> None:
        missing = REQUIRED_TOP_LEVEL - set(self.data.keys())
        self.assertFalse(missing, msg=f"missing top-level keys: {sorted(missing)}")

    def test_uid_title_and_schema_version(self) -> None:
        self.assertEqual(self.data["uid"], "aqua-cortex")
        self.assertEqual(self.data["title"], "aqua_cortex")
        # Grafana 11.x dashboard export schema.
        self.assertEqual(self.data["schemaVersion"], 39)

    def test_declares_json_api_input(self) -> None:
        inputs = self.data["__inputs"]
        self.assertIsInstance(inputs, list)
        json_inputs = [i for i in inputs if i.get("pluginId") == PLUGIN_ID]
        self.assertEqual(
            len(json_inputs),
            1,
            msg=f"expected exactly 1 JSON API input, got {len(json_inputs)}",
        )
        inp = json_inputs[0]
        missing = REQUIRED_INPUTS_FIELDS - set(inp.keys())
        self.assertFalse(missing, msg=f"__input missing fields: {sorted(missing)}")
        self.assertEqual(inp["name"], "DS_AQUA_CORTEX_JSON")

    def test_declares_required_plugins(self) -> None:
        requires = self.data["__requires"]
        plugin_ids = {r.get("id") for r in requires}
        self.assertIn("table", plugin_ids)
        self.assertIn(PLUGIN_ID, plugin_ids)
        self.assertIn("grafana", plugin_ids)

    def test_datasource_requirement_pins_a_working_plugin_version(self) -> None:
        """The datasource requirement must not admit the broken releases.

        The target Grafana is 11.4.0. Releases 1.3.25+ declare
        `grafanaDependency >= 11.6.0` (1.3.28+ and 1.4.x need >= 12.0.0),
        so they cannot load there at all; 1.3.25-1.3.27 additionally ship
        the JSONata regression (jsonata 2.x returns a Promise that the
        plugin does not await — upstream issue #540). The floor is
        therefore 1.3.24, the newest release that loads on 11.4.0.
        """
        requires = self.data["__requires"]
        ds_req = next(r for r in requires if r.get("id") == PLUGIN_ID)
        version = str(ds_req.get("version", ""))
        self.assertTrue(
            version.startswith(">=1.3.24"),
            msg=f"datasource requirement {version!r} must floor at 1.3.24",
        )

    def test_grafana_requirement_matches_the_target(self) -> None:
        requires = self.data["__requires"]
        grafana_req = next(r for r in requires if r.get("id") == "grafana")
        self.assertEqual(grafana_req.get("version"), "11.0.0")

    def test_at_least_three_table_panels(self) -> None:
        table_panels = [p for p in self.data["panels"] if p.get("type") == "table"]
        self.assertGreaterEqual(
            len(table_panels),
            3,
            msg=f"expected >=3 table sub-panels, got {len(table_panels)}: "
                f"{[p.get('title') for p in table_panels]}",
        )

    def test_subpanel_titles(self) -> None:
        titles = {p.get("title") for p in self.data["panels"] if p.get("type") == "table"}
        for required in ("Doc vs Running", "Doc Freshness", "Recent Activity"):
            self.assertIn(required, titles, msg=f"missing sub-panel: {required}")

    def test_single_row_panel(self) -> None:
        rows = [p for p in self.data["panels"] if p.get("type") == "row"]
        self.assertEqual(len(rows), 1, msg=f"expected exactly 1 row, got {len(rows)}")

    def test_refresh_interval_set(self) -> None:
        self.assertIn("refresh", self.data)
        self.assertTrue(
            re.match(r"^\d+[smhd]$", self.data["refresh"]),
            msg=f"refresh={self.data['refresh']!r} not a valid Grafana interval",
        )


class TestPluginQueryContract(unittest.TestCase):
    """The targets use a query shape the plugin actually implements.

    These are the assertions that would have caught the zero-row panel.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(_panel_path().read_text(encoding="utf-8"))
        cls.table_panels = [p for p in cls.data["panels"] if p.get("type") == "table"]

    def test_targets_reference_json_datasource(self) -> None:
        for panel in self.table_panels:
            targets = panel.get("targets") or []
            self.assertGreater(len(targets), 0, msg=f"panel {panel.get('title')!r} has no targets")
            for tgt in targets:
                ds = tgt.get("datasource") or {}
                self.assertEqual(
                    ds.get("uid"),
                    PANEL_DS_UID,
                    msg=f"panel {panel.get('title')!r} target uid={ds.get('uid')!r} "
                        f"(expected {PANEL_DS_UID!r})",
                )
                self.assertEqual(ds.get("type"), PLUGIN_ID)

    def test_targets_carry_no_unknown_plugin_query_keys(self) -> None:
        """`path` is not part of `JsonApiQuery` — it is silently dropped.

        A dropped key means the section is never selected, the field paths
        resolve against the document root, and the table renders empty.
        """
        for panel in self.table_panels:
            for tgt in panel.get("targets") or []:
                unknown = set(tgt.keys()) - PLUGIN_QUERY_KEYS
                self.assertFalse(
                    unknown,
                    msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                        f"has keys the plugin ignores: {sorted(unknown)}",
                )
                self.assertNotIn(
                    "path",
                    tgt,
                    msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                        f"sets 'path'; the plugin's query model has no such key",
                )

    def test_every_target_sets_the_request_shape(self) -> None:
        for panel in self.table_panels:
            for tgt in panel.get("targets") or []:
                self.assertEqual(
                    tgt.get("method"),
                    "GET",
                    msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                        f"method={tgt.get('method')!r}",
                )
                self.assertTrue(
                    str(tgt.get("urlPath", "")).startswith("/"),
                    msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                        f"urlPath={tgt.get('urlPath')!r} must be an absolute path "
                        f"appended to the datasource base URL",
                )
                self.assertTrue(tgt.get("fields"), msg="target has no fields")

    def test_url_path_is_the_snapshot_file_name(self) -> None:
        """`urlPath` is appended to the datasource URL, so it carries the
        file name and nothing else — no section name."""
        for panel in self.table_panels:
            for tgt in panel.get("targets") or []:
                url_path = tgt.get("urlPath", "")
                self.assertEqual(
                    url_path,
                    "/aqua_cortex_snapshot.json",
                    msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                        f"urlPath={url_path!r}",
                )
                for section in SNAPSHOT_SECTIONS:
                    self.assertNotIn(
                        section,
                        url_path,
                        msg=f"urlPath must not name a section; the section is "
                            f"selected by each field's jsonPath",
                    )

    def test_field_paths_select_exactly_one_section(self) -> None:
        """Every field path must be `$.<section>[*].<field>`.

        A path that addresses the root (e.g. `$.service`) matches nothing
        in the snapshot, because the root holds sections, not rows.
        """
        for panel in self.table_panels:
            for tgt in panel.get("targets") or []:
                for field in tgt.get("fields") or []:
                    language = field.get("language", "jsonpath")
                    if language == "jsonata":
                        # JSONata expressions are evaluated against the
                        # root too, and are validated separately below.
                        continue
                    path = field.get("jsonPath", "")
                    match = match_section_path(path)
                    self.assertIn(
                        match.group("section"),
                        SNAPSHOT_SECTIONS,
                        msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                            f"field {field.get('name')!r} selects unknown section "
                            f"{match.group('section')!r}",
                    )

    def test_all_fields_of_a_target_share_one_section(self) -> None:
        """The plugin throws `Fields have different lengths` if a target
        mixes sections — and a JSONata field must line up with the
        JSONPath fields of the same target."""
        for panel in self.table_panels:
            for tgt in panel.get("targets") or []:
                sections = set()
                for field in tgt.get("fields") or []:
                    if field.get("language") == "jsonata":
                        # A JSONata expression is rooted at the document;
                        # it must address the same section as its siblings.
                        match = match_jsonata_section(field.get("jsonPath", ""))
                        sections.add(match.group("section"))
                        continue
                    match = match_section_path(field.get("jsonPath", ""))
                    sections.add(match.group("section"))
                self.assertEqual(
                    len(sections),
                    1,
                    msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                        f"mixes sections {sorted(sections)}; field lengths must match",
                )

    def test_field_names_are_unique_within_a_target(self) -> None:
        for panel in self.table_panels:
            for tgt in panel.get("targets") or []:
                names = [f.get("name") for f in tgt.get("fields") or []]
                self.assertEqual(
                    len(names),
                    len(set(names)),
                    msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                        f"has duplicate field names: {names}",
                )
                for name in names:
                    self.assertTrue(name, msg="field has no name")


class TestPanelResolvesAgainstSnapshot(unittest.TestCase):
    """The panel actually produces rows against the committed snapshot.

    This is the end-to-end check the first revision of the panel failed:
    every field path is evaluated against the real example snapshot and
    must yield a non-empty, equal-length result set.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(_panel_path().read_text(encoding="utf-8"))
        cls.snapshot = load_snapshot()
        cls.table_panels = [p for p in cls.data["panels"] if p.get("type") == "table"]

    def test_snapshot_root_has_the_sections_the_panel_expects(self) -> None:
        for section in SNAPSHOT_SECTIONS:
            self.assertIn(
                section,
                self.snapshot,
                msg=f"example snapshot is missing section {section!r}",
            )

    def test_every_field_path_resolves_to_rows(self) -> None:
        for panel in self.table_panels:
            for tgt in panel.get("targets") or []:
                for field in tgt.get("fields") or []:
                    if field.get("language") == "jsonata":
                        continue
                    match = match_section_path(field.get("jsonPath", ""))
                    values = resolve_section_field(
                        self.snapshot, match.group("section"), match.group("field")
                    )
                    self.assertGreater(
                        len(values),
                        0,
                        msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                            f"field {field.get('name')!r} resolves to 0 rows — the "
                            f"table would render empty",
                    )

    def test_field_lengths_match_within_each_target(self) -> None:
        for panel in self.table_panels:
            for tgt in panel.get("targets") or []:
                lengths = {}
                for field in tgt.get("fields") or []:
                    if field.get("language") == "jsonata":
                        continue
                    match = match_section_path(field.get("jsonPath", ""))
                    values = resolve_section_field(
                        self.snapshot, match.group("section"), match.group("field")
                    )
                    lengths[field.get("name")] = len(values)
                self.assertTrue(lengths, msg="target has no JSONPath fields")
                self.assertEqual(
                    len(set(lengths.values())),
                    1,
                    msg=f"panel {panel.get('title')!r} target {tgt.get('refId')!r} "
                        f"field lengths differ {lengths}; the plugin rejects the "
                        f"whole target with 'Fields have different lengths'",
                )

    def test_doc_vs_running_panel_has_the_documented_and_running_flags(self) -> None:
        panel = next(p for p in self.table_panels if p.get("title") == "Doc vs Running")
        field_names = {f.get("name") for f in panel["targets"][0]["fields"]}
        for required in ("service", "documented", "running", "swarm_state", "stack"):
            self.assertIn(required, field_names)
        rows = self.snapshot["doc_vs_running"]
        for row in rows:
            self.assertIsInstance(row["documented"], bool)
            self.assertIsInstance(row["running"], bool)

    def test_recent_activity_panel_has_when_source_and_summary(self) -> None:
        panel = next(p for p in self.table_panels if p.get("title") == "Recent Activity")
        field_names = {f.get("name") for f in panel["targets"][0]["fields"]}
        for required in ("when", "source", "summary"):
            self.assertIn(required, field_names)

    def test_doc_freshness_panel_columns(self) -> None:
        panel = next(p for p in self.table_panels if p.get("title") == "Doc Freshness")
        field_names = {f.get("name") for f in panel["targets"][0]["fields"]}
        for required in (
            "service",
            "doc_path",
            "doc_title",
            "oldest_doc_indexed_at",
            "last_compose_change",
            "age_days",
        ):
            self.assertIn(required, field_names)


class TestBooleanRendering(unittest.TestCase):
    """Value mappings for boolean cells must be keyed `"true"`/`"false"`.

    Grafana resolves a mapping with `vm.options[value]`. A boolean `true`
    coerces to the string key `"true"`, so a mapping keyed `"0"`/`"1"`
    silently never matches and the cell renders as a bare `true`.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(_panel_path().read_text(encoding="utf-8"))
        cls.table_panels = [p for p in cls.data["panels"] if p.get("type") == "table"]

    def _overrides_for(self, field_name: str) -> list[dict[str, Any]]:
        found = []
        for panel in self.table_panels:
            for override in (panel.get("fieldConfig") or {}).get("overrides") or []:
                matcher = override.get("matcher") or {}
                if matcher.get("id") == "byName" and matcher.get("options") == field_name:
                    found.append(override)
        return found

    def _mapping_options(self, override: dict[str, Any]) -> dict[str, Any]:
        for prop in override.get("properties") or []:
            if prop.get("id") == "mappings":
                mappings = prop.get("value") or []
                for mapping in mappings:
                    if mapping.get("type") == "value":
                        return mapping.get("options") or {}
        return {}

    def test_boolean_overrides_exist(self) -> None:
        for name in ("documented", "running"):
            self.assertTrue(
                self._overrides_for(name),
                msg=f"no override for the {name!r} column",
            )

    def test_boolean_mappings_are_keyed_true_and_false(self) -> None:
        for name in ("documented", "running"):
            for override in self._overrides_for(name):
                options = self._mapping_options(override)
                self.assertTrue(options, msg=f"{name!r} has no value mapping")
                self.assertEqual(
                    set(options.keys()),
                    {"true", "false"},
                    msg=f"{name!r} mapping is keyed {sorted(options.keys())}; "
                        f"boolean cells coerce to 'true'/'false'",
                )

    def test_boolean_columns_are_typed_boolean(self) -> None:
        panel = next(p for p in self.table_panels if p.get("title") == "Doc vs Running")
        types = {f.get("name"): f.get("type") for f in panel["targets"][0]["fields"]}
        for name in ("documented", "running"):
            self.assertEqual(
                types.get(name),
                "boolean",
                msg=f"{name!r} must be typed boolean, got {types.get(name)!r}",
            )

    def test_boolean_thresholds_separate_true_from_false(self) -> None:
        for name in ("documented", "running"):
            for override in self._overrides_for(name):
                steps = threshold_steps(override)
                self.assertIsNone(
                    steps[0].get("value"),
                    msg=f"{name!r} base threshold must be null",
                )
                self.assertEqual(
                    steps[-1].get("value"),
                    1,
                    msg=f"{name!r} must switch to its 'true' colour at 1",
                )


class TestAgeDaysColumn(unittest.TestCase):
    """The 30-day freshness rule is expressed as a computed numeric column.

    A threshold on the raw timestamp cannot express "older than 30 days":
    Grafana thresholds are absolute numbers, so the cut-off would have to
    be rewritten every day. The panel therefore computes `age_days` with a
    JSONata expression and thresholds that number at 30.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(_panel_path().read_text(encoding="utf-8"))
        cls.snapshot = load_snapshot()
        cls.panel = next(
            p for p in cls.data["panels"] if p.get("title") == "Doc Freshness"
        )
        cls.field = next(
            f for f in cls.panel["targets"][0]["fields"] if f.get("name") == "age_days"
        )

    def test_age_days_is_a_jsonata_number_field(self) -> None:
        self.assertEqual(self.field.get("language"), "jsonata")
        self.assertEqual(self.field.get("type"), "number")

    def test_age_days_expression_uses_epoch_millis_arithmetic(self) -> None:
        expression = self.field.get("jsonPath", "")
        self.assertIn("$millis()", expression)
        self.assertIn("$toMillis(oldest_doc_indexed_at)", expression)
        self.assertIn("86400000", expression)

    def test_age_days_expression_covers_the_section(self) -> None:
        self.assertTrue(
            self.field.get("jsonPath", "").startswith("doc_freshness."),
            msg="the expression must walk the doc_freshness section",
        )

    def test_age_days_computes_one_finite_number_per_row(self) -> None:
        """Re-implement the expression's arithmetic and check it lines up
        with the section, and that the value is a usable number of days."""
        rows = self.snapshot["doc_freshness"]
        now_ms = datetime.now(timezone.utc).timestamp() * 1000
        ages: list[float] = []
        for row in rows:
            raw = row.get("oldest_doc_indexed_at") or ""
            if not raw:
                ages.append(float("nan"))
                continue
            indexed_ms = datetime.fromisoformat(raw).timestamp() * 1000
            ages.append((now_ms - indexed_ms) / 86_400_000)
        self.assertEqual(
            len(ages),
            len(rows),
            msg="age_days must produce one value per doc_freshness row",
        )
        finite = [a for a in ages if math.isfinite(a)]
        self.assertTrue(finite, msg="no finite age computed")
        self.assertTrue(
            all(a >= 0 for a in finite),
            msg="a doc indexed in the future must not produce a negative age",
        )

    def test_doc_freshness_thresholds_at_thirty_days(self) -> None:
        overrides = [
            o
            for o in (self.panel.get("fieldConfig") or {}).get("overrides") or []
            if (o.get("matcher") or {}).get("options") == "age_days"
        ]
        self.assertEqual(len(overrides), 1, msg="expected exactly one age_days override")
        steps = threshold_steps(overrides[0])
        self.assertEqual(
            steps[-1].get("value"),
            30,
            msg="the red cut-off must be 30 days",
        )
        self.assertEqual(steps[-1].get("color"), "red")

    def test_age_days_is_not_thresholded_on_an_absolute_epoch(self) -> None:
        """Guard against the old absolute-epoch thresholds (1700000000 /
        1735689600), which could never express a rolling 30-day window."""
        thresholds_blob = json.dumps(self.panel.get("fieldConfig"))
        for stale in ("1700000000", "1735689600"):
            self.assertNotIn(
                stale,
                thresholds_blob,
                msg=f"absolute epoch threshold {stale} cannot express a rolling "
                    f"30-day window",
            )


class TestGrafanaImportNotes(unittest.TestCase):
    """Guard the operator recipe in deploy/grafana-import-notes.md."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.notes = NOTES_PATH.read_text(encoding="utf-8")

    def test_import_uses_the_required_envelope(self) -> None:
        self.assertIn("/api/dashboards/import", self.notes)
        for key in ('"dashboard"', '"inputs"', '"overwrite"'):
            self.assertIn(
                key,
                self.notes,
                msg=f"notes must build the import envelope with {key}",
            )

    def test_notes_do_not_tell_operators_to_post_raw_panel_json(self) -> None:
        self.assertNotIn(
            "--data @grafana/aqua_cortex_panel.json",
            self.notes,
            msg="raw panel JSON is rejected with HTTP 422; use the envelope",
        )

    def test_notes_use_the_supported_grafana_cli_form(self) -> None:
        for line in self.notes.splitlines():
            if "grafana-cli" in line:
                self.assertNotIn(
                    "docker",
                    line,
                    msg=f"notes must not recommend the deprecated standalone "
                    f"grafana-cli binary: {line.strip()!r}",
                )

    def test_notes_document_creating_the_datasource_first(self) -> None:
        self.assertIn("/api/datasources", self.notes)
        self.assertIn("aqua-cortex-json", self.notes)

    def test_notes_do_not_use_nonexistent_docker_service_exec(self) -> None:
        for block in self._code_blocks():
            self.assertNotIn(
                "service exec",
                block,
                msg="docker service exec is unavailable on Docker 29.9.3",
            )

    def test_notes_pin_the_plugin_version_that_works_on_the_target(self) -> None:
        """The target Grafana is 11.4.0. 1.3.25+ cannot load there
        (grafanaDependency >= 11.6.0), and 1.3.25-1.3.27 additionally
        break the JSONata column. The notes must name 1.3.24."""
        self.assertIn(
            "1.3.24",
            self.notes,
            msg="notes must state the plugin version that loads on Grafana 11.4.0",
        )
        self.assertNotIn(
            "Installed version at time of writing: **v1.4.5**",
            self.notes,
            msg="v1.4.5 requires Grafana >= 12.0.0 and cannot load on the 11.4.0 target",
        )

    def test_notes_do_not_claim_a_section_path_key(self) -> None:
        """The plugin has no `path` query key; the section is selected by
        each field's JSONPath."""
        self.assertNotIn(
            "plugin's `path` field",
            self.notes,
            msg="notes must not describe a per-target 'path' key — it does not exist",
        )

    def test_notes_state_the_datasource_url_is_the_base_directory(self) -> None:
        """`urlPath` is appended to the datasource URL, so the datasource
        URL must be the base directory, not the snapshot file itself."""
        self.assertIn(
            "base URL",
            self.notes,
            msg="notes must explain that urlPath is appended to the datasource URL",
        )

    def _code_blocks(self) -> list[str]:
        blocks: list[str] = []
        current: list[str] | None = None
        for line in self.notes.splitlines():
            if line.startswith("```"):
                if current is None:
                    current = []
                else:
                    blocks.append("\n".join(current))
                    current = None
                continue
            if current is not None:
                current.append(line)
        return blocks


if __name__ == "__main__":
    unittest.main()

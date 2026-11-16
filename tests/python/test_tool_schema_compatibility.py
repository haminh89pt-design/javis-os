"""Stage C verification: validate every hub/plugin tool schema after provider sanitization."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = tempfile.TemporaryDirectory(prefix="javis-schema-c-")
ROOT = Path(TMP.name)
BRAINS_DIR = ROOT / "brains"
STATE_DIR = ROOT / "state"
BRAIN = BRAINS_DIR / "BrainSchema"
BRAIN.mkdir(parents=True, exist_ok=True)
STATE_DIR.mkdir(parents=True, exist_ok=True)

os.environ["BRAINS_DIR"] = str(BRAINS_DIR)
os.environ["JAVIS_STATE_DIR"] = str(STATE_DIR)

SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

import engine  # noqa: E402
import mcp_hub  # noqa: E402
import plan_tool  # noqa: E402

GEMINI_FORBIDDEN_KEYS = {
    "$schema",
    "$id",
    "additionalProperties",
    "anyOf",
    "oneOf",
    "allOf",
    "default",
    "examples",
    "title",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "propertyNames",
    "patternProperties",
    "unevaluatedProperties",
    "nullable",
    "const",
}


def _validate_node(node: dict, target: str, path: str) -> list[str]:
    """Return a list of provider-specific schema violations for `node`."""
    errors = []
    if not isinstance(node, dict):
        return [f"{path}: expected dict node, got {type(node).__name__}"]
    t = node.get("type")
    if not isinstance(t, str) or t not in ("object", "array", "string", "integer", "number", "boolean"):
        errors.append(f"{path}: invalid scalar type {t!r}")
    if target == "gemini":
        bad = sorted(GEMINI_FORBIDDEN_KEYS.intersection(node.keys()))
        if bad:
            errors.append(f"{path}: forbidden Gemini keys {bad}")
        if "format" in node and node["format"] not in ("enum", "date-time"):
            errors.append(f"{path}: unsupported Gemini format {node['format']!r}")
    else:
        bad = sorted({"$schema", "$id", "oneOf", "const", "examples"}.intersection(node.keys()))
        if bad:
            errors.append(f"{path}: forbidden {target} keys {bad}")
    if t == "array":
        items = node.get("items")
        if not isinstance(items, dict):
            errors.append(f"{path}: array missing dict 'items'")
        else:
            errors.extend(_validate_node(items, target, f"{path}[]"))
    if t == "object":
        props = node.get("properties")
        if not isinstance(props, dict):
            errors.append(f"{path}: object missing dict 'properties'")
        else:
            for pk, pv in props.items():
                errors.extend(_validate_node(pv, target, f"{path}.{pk}"))
        req = node.get("required")
        if req is not None:
            if not isinstance(req, list):
                errors.append(f"{path}: required must be a list")
            else:
                if target == "gemini" and not req:
                    errors.append(f"{path}: Gemini should omit empty required list")
                for rk in req:
                    if not isinstance(props, dict) or rk not in props:
                        errors.append(f"{path}: required key {rk!r} missing from properties")
    return errors


class ToolSchemaCompatibilityTests(unittest.TestCase):
    def test_all_discovered_tools_pass_openai_gemini_and_anthropic(self):
        tools, route = asyncio.run(
            mcp_hub.discover_all("full", vault_root=str(BRAIN), force_lazy=False, staging=True)
        )
        builtin, broute = mcp_hub._builtin_tools("full", str(BRAIN), staging=True)
        plan_tool.add_to(tools, route)
        by_name = {t["fn"]: t for t in tools + builtin}
        self.assertTrue(len(by_name) >= 7)

        for target in ("openai", "gemini", "anthropic"):
            for fn, spec in by_name.items():
                sanitized = engine._sanitize_tool_schema(spec.get("schema"), target=target)
                errs = _validate_node(sanitized, target, f"{target}:{fn}")
                self.assertEqual(errs, [], f"Schema error for {fn} on {target}: {errs}")

    def test_synthetic_tricky_schemas_sanitize_cleanly(self):
        tricky = {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "nullable_field": {"anyOf": [{"type": "string"}, {"type": "null"}], "description": "Optional name"},
                "union_type": {"type": ["integer", "null"], "minimum": 1, "maximum": 10},
                "literal_mode": {"const": "fast"},
                "oneof_choice": {"oneOf": [{"type": "string", "enum": ["a", "b"]}, {"type": "number"}]},
                "tags": {"type": "array"},
                "free_obj": {"type": "object", "additionalProperties": False},
                "fmt_uri": {"type": "string", "format": "uri", "default": "https://example.com"},
            },
            "required": ["nullable_field", "ghost_missing_key"],
        }
        original_snapshot = json.dumps(tricky, sort_keys=True)

        gm = engine._sanitize_tool_schema(tricky, target="gemini")
        self.assertEqual(_validate_node(gm, "gemini", "gemini:tricky"), [])
        self.assertEqual(gm["properties"]["nullable_field"]["type"], "string")
        self.assertEqual(gm["properties"]["union_type"]["type"], "integer")
        self.assertEqual(gm["properties"]["literal_mode"]["enum"], ["fast"])
        self.assertEqual(gm["properties"]["tags"]["items"]["type"], "string")
        self.assertEqual(gm["required"], ["nullable_field"])

        oa = engine._sanitize_tool_schema(tricky, target="openai")
        self.assertEqual(_validate_node(oa, "openai", "openai:tricky"), [])
        self.assertEqual(oa["required"], ["nullable_field"])
        self.assertNotIn("additionalProperties", oa["properties"]["free_obj"])

        # Caller dict must remain unmutated
        self.assertEqual(json.dumps(tricky, sort_keys=True), original_snapshot)


if __name__ == "__main__":
    unittest.main(verbosity=2)

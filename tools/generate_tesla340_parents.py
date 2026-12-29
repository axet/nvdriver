#!/usr/bin/env python3
"""Generate the offline 340.108 RM parent-validation metadata table.

Input is the committed fixture
``analysis/closed-driver-340/evidence/Tesla340ParentRules.json`` compiled from
the class descriptor table, constructor/pre-handler REA checks and handle
record type constraints.  Every live class has a recovered rule.

Usage:
    generate_tesla340_parents.py [FIXTURE_JSON] [--out FILE] [--check]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "analysis/closed-driver-340/evidence/Tesla340ParentRules.json"
DEFAULT_OUTPUT = ROOT / "src/nvidia/src/rmapi/tesla340_parents.rs"

EXPECTED_SOURCE_SHA256 = "3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e"
EXPECTED_SOURCE_SIZE = 14_248_040
EXPECTED_CLASS_METADATA_SHA256 = "144b4a51f7a3a13fa5d6c477cb14fcda941baffcf9c1c50da1c1ad0f7eaf12c8"
EXPECTED_TOTAL = 110
EXPECTED_RESOLVED = 110
EXPECTED_UNRESOLVED = 0
PARENT_SET_IDENTS = {
    "empty": "PARENT_SET_EMPTY",
    "subdevice": "PARENT_SET_SUBDEVICE",
    "device-or-subdevice": "PARENT_SET_DEVICE_OR_SUBDEVICE",
    "device-or-subdevice-or-channel-group": "PARENT_SET_DEVICE_OR_SUBDEVICE_OR_CHANNEL_GROUP",
    "subdevice-or-channel-or-channel-group": "PARENT_SET_SUBDEVICE_OR_CHANNEL_OR_CHANNEL_GROUP",
    "group-5070": "PARENT_SET_GROUP_5070",
}


class GenerationError(RuntimeError):
    pass


def require_int(value: object, what: str, limit: int = 0xFFFF) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GenerationError(f"{what} is not an integer: {value!r}")
    if not 0 <= value <= limit:
        raise GenerationError(f"{what} is outside 0..={limit}: {value!r}")
    return value


def load(path: pathlib.Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GenerationError(f"{path}: invalid JSON: {exc}") from exc
    source = data.get("source", {})
    if source.get("sha256") != EXPECTED_SOURCE_SHA256 or source.get("size") != EXPECTED_SOURCE_SIZE:
        raise GenerationError("source identity does not match the 340.108 nv-kernel.o")
    if data.get("class_metadata_json_sha256") != EXPECTED_CLASS_METADATA_SHA256:
        raise GenerationError("class metadata SHA-256 does not match the committed fixture")
    counts = data.get("counts", {})
    if counts != {
        "total": EXPECTED_TOTAL,
        "resolved": EXPECTED_RESOLVED,
        "unresolved": EXPECTED_UNRESOLVED,
    }:
        raise GenerationError(f"unexpected parent-rule counts: {counts!r}")

    parent_sets_in = data.get("parent_sets", {})
    if set(parent_sets_in) != set(PARENT_SET_IDENTS):
        raise GenerationError(f"unexpected parent sets: {sorted(parent_sets_in)}")
    parent_sets = {}
    for name, values in parent_sets_in.items():
        if not isinstance(values, list) or len(values) > 32:
            raise GenerationError(f"parent set {name}: invalid list")
        parsed = [require_int(value, f"parent set {name} entry") for value in values]
        if parsed != sorted(set(parsed)):
            raise GenerationError(f"parent set {name}: not sorted/unique")
        parent_sets[name] = parsed

    classes = data.get("classes", [])
    if len(classes) != EXPECTED_RESOLVED:
        raise GenerationError(f"{len(classes)} resolved classes, expected {EXPECTED_RESOLVED}")
    rows = []
    seen = set()
    for item in classes:
        cls = require_int(item.get("class_id"), "class id")
        if cls in seen:
            raise GenerationError(f"duplicate resolved class {cls:#x}")
        seen.add(cls)
        rule = item.get("rule")
        if not isinstance(rule, str) or not rule:
            raise GenerationError(f"class {cls:#x}: invalid rule")
        parent_set = item.get("parent_set")
        if parent_set not in parent_sets:
            raise GenerationError(f"class {cls:#x}: unknown parent set {parent_set!r}")
        any_parent = item.get("any_parent")
        if not isinstance(any_parent, bool):
            raise GenerationError(f"class {cls:#x}: any_parent is not bool")
        handle_types_in = item.get("parent_handle_types", [])
        if not isinstance(handle_types_in, list) or len(handle_types_in) > 32:
            raise GenerationError(f"class {cls:#x}: invalid parent_handle_types")
        handle_types = [
            require_int(value, f"class {cls:#x} parent handle type", 0xFF)
            for value in handle_types_in
        ]
        if handle_types != sorted(set(handle_types)):
            raise GenerationError(
                f"class {cls:#x}: parent_handle_types are not sorted/unique")
        record_types_in = item.get("parent_record_parent_types", [])
        if not isinstance(record_types_in, list) or len(record_types_in) > 32:
            raise GenerationError(
                f"class {cls:#x}: invalid parent_record_parent_types")
        record_types = [
            require_int(value, f"class {cls:#x} record-parent handle type", 0xFF)
            for value in record_types_in
        ]
        if record_types != sorted(set(record_types)):
            raise GenerationError(
                f"class {cls:#x}: parent_record_parent_types are not sorted/unique")
        if any_parent:
            if parent_sets[parent_set] or handle_types or record_types:
                raise GenerationError(
                    f"class {cls:#x}: any_parent with a non-empty constraint")
        elif rule != "root" and not (
            parent_sets[parent_set] or handle_types or record_types
        ):
            raise GenerationError(f"class {cls:#x}: non-root rule has no constraint")
        evidence = item.get("evidence")
        if not isinstance(evidence, list) or not evidence or not all(
            isinstance(line, str) and line for line in evidence
        ):
            raise GenerationError(f"class {cls:#x}: invalid evidence")
        rows.append({
            "class_id": cls,
            "rule": rule,
            "parent_set": parent_set,
            "any_parent": any_parent,
            "parent_handle_types": handle_types,
            "parent_record_parent_types": record_types,
        })
    rows.sort(key=lambda row: row["class_id"])

    unresolved = data.get("unresolved_classes", [])
    if len(unresolved) != EXPECTED_UNRESOLVED:
        raise GenerationError(
            f"{len(unresolved)} unresolved classes, expected {EXPECTED_UNRESOLVED}")
    unresolved_parsed = [
        require_int(value, "unresolved class id") for value in unresolved
    ]
    if unresolved_parsed != sorted(set(unresolved_parsed)):
        raise GenerationError("unresolved classes are not sorted/unique")
    if seen & set(unresolved_parsed):
        raise GenerationError("a class is both resolved and unresolved")
    if len(seen) + len(unresolved_parsed) != EXPECTED_TOTAL:
        raise GenerationError("resolved and unresolved classes do not cover 110 rows")
    return {"rows": rows, "parent_sets": parent_sets, "unresolved": unresolved_parsed}, digest


def render(data: dict, digest: str) -> str:
    lines = [
        "// Generated by tools/generate_tesla340_parents.py; do not edit",
        "//! Offline metadata of the recovered 340.108 RM parent-validation rules:",
        f"//! {EXPECTED_RESOLVED} resolved classes and {EXPECTED_UNRESOLVED} unresolved classes.",
        "//!",
        f"//! Decoded from 340.108 `nv-kernel.o` SHA-256 `{EXPECTED_SOURCE_SHA256}`",
        f"//! ({EXPECTED_SOURCE_SIZE} bytes); fixture JSON SHA-256 `{digest}`.",
        "//!",
        "//! The 340 RM has no central allowed-parent table.  Rules come from the",
        "//! class pre-handlers, request-parent checks inside constructors, and",
        "//! internal handle-record type constraints.",
        "",
        "/// SHA-256 of the input `Tesla340ParentRules.json`.",
        "pub const PARENT_RULES_JSON_SHA256: &str =",
        f'    "{digest}";',
        "",
        "/// SHA-256 of the input `Tesla340ClassMetadata.json`.",
        "pub const CLASS_METADATA_JSON_SHA256: &str =",
        f'    "{EXPECTED_CLASS_METADATA_SHA256}";',
        "",
    ]
    for name, ident in PARENT_SET_IDENTS.items():
        values = data["parent_sets"][name]
        lines.append(f"/// Parent class set `{name}`.")
        lines.append("#[rustfmt::skip]")
        lines.append(f"pub static {ident}: [u16; {len(values)}] = [")
        if values:
            for index in range(0, len(values), 8):
                chunk = ", ".join(f"{value:#06x}" for value in values[index:index + 8])
                lines.append(f"    {chunk},")
        lines.append("];")
        lines.append("")

    lines += [
        "/// One recovered class parent rule.",
        "#[derive(Clone, Copy, Debug, PartialEq, Eq)]",
        "pub struct Tesla340ParentRule {",
        "    /// External class ID.",
        "    pub class_id: u16,",
        '    /// Recovered rule name (for example `"subdevice"` or `"unchecked"`).',
        "    pub rule: &'static str,",
        "    /// Whether the original accepts any parent class (no class check).",
        "    pub any_parent: bool,",
        "    /// Allowed parent external class IDs; empty when the rule checks a",
        "    /// handle-record type or has no allowed parent.",
        "    pub parents: &'static [u16],",
        "    /// Allowed request-parent handle-record types; empty when the rule is",
        "    /// expressed as parent classes or checks no class/type.",
        "    pub parent_handle_types: &'static [u8],",
        "    /// Allowed handle-record types of the parent record's own parent",
        "    /// handle (`record+4`); non-empty only for `parent-record-parent-channel`.",
        "    pub parent_record_parent_types: &'static [u8],",
        "}",
        "",
        "const fn p(",
        "    class_id: u16,",
        "    rule: &'static str,",
        "    any_parent: bool,",
        "    parents: &'static [u16],",
        "    parent_handle_types: &'static [u8],",
        "    parent_record_parent_types: &'static [u8],",
        ") -> Tesla340ParentRule {",
        "    Tesla340ParentRule {",
        "        class_id,",
        "        rule,",
        "        any_parent,",
        "        parents,",
        "        parent_handle_types,",
        "        parent_record_parent_types,",
        "    }",
        "}",
        "",
        "/// Recovered parent rules, sorted by class ID.",
        "#[rustfmt::skip]",
        f"pub static PARENT_RULES: [Tesla340ParentRule; {EXPECTED_RESOLVED}] = [",
    ]
    def byte_slice(values: list[int]) -> str:
        return "&[" + ", ".join(f"{value:#04x}" for value in values) + "]"

    for row in data["rows"]:
        ident = PARENT_SET_IDENTS[row["parent_set"]]
        lines.append(
            f'    p({row["class_id"]:#06x}, "{row["rule"]}", '
            f'{str(row["any_parent"]).lower()}, &{ident}, '
            f'{byte_slice(row["parent_handle_types"])}, '
            f'{byte_slice(row["parent_record_parent_types"])}),'
        )
    lines += [
        "];",
        "",
        "/// Classes whose parent rule is not recovered yet, sorted by class ID.",
        "#[rustfmt::skip]",
        f"pub static UNRESOLVED_CLASSES: [u16; {EXPECTED_UNRESOLVED}] = [",
    ]
    for index in range(0, len(data["unresolved"]), 8):
        chunk = ", ".join(f"{value:#06x}" for value in data["unresolved"][index:index + 8])
        lines.append(f"    {chunk},")
    lines.append("];")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("fixture", nargs="?", default=str(DEFAULT_INPUT))
    ap.add_argument("--out", default=str(DEFAULT_OUTPUT))
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    data, digest = load(pathlib.Path(args.fixture))
    text = render(data, digest)
    out = pathlib.Path(args.out)
    if args.check:
        if not out.exists() or out.read_text() != text:
            print(f"{out} is stale; run tools/generate_tesla340_parents.py", file=sys.stderr)
            return 1
        print(f"{out} is current")
        return 0
    out.write_text(text)
    print(
        f"wrote {out}: {len(data['rows'])} parent rules, "
        f"{len(data['unresolved'])} unresolved classes")
    return 0


if __name__ == "__main__":
    sys.exit(main())

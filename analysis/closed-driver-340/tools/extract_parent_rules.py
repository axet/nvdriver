#!/usr/bin/env python3
"""Compile the recovered 340.108 RM parent-validation rules into a fixture.

Most 340 classes have no central allowed-parent list.  Parent checks are
distributed over the class pre-handlers and constructors.  This script turns
the rules proven from the 340.108 class table, constructor and helper REA
into a machine-readable fixture over the committed class-descriptor table.

Most rules are expressed as allowed external parent classes.  Rules whose
check is on the internal handle-record type instead carry the exact allowed
`parent_handle_types`, and class `0x83de` checks the parent record's own
parent handle type (`parent_record_parent_types`).

Proven rules:
  * root classes (`0`/`1`/`0x41`) have no parent;
  * device classes use the generic constructor and do not check a parent class;
  * five classes (`0x40ca`, `0x30f1`, `0x30f2`, `0x83f3`, `0x503b`) only
    validate hRoot/hObjectNew/params and never read the request parent class;
  * pre-handler `0x4ff8b0` calls `_nv000286rm(hRoot, hParent)`, requiring a
    parent handle record of type 9 (subdevice classes `0x2080..0x2083`);
  * pre-handler `0x4ff7e0` normalizes a type-0x20 parent (class `0xa06c`) via
    `_nv000216rm`, then calls `_nv000362rm` (GPU device/subdevice table entry)
    or `_nv000367rm` (type-9 subdevice);
  * `_nv000362rm` acceptors require a device or subdevice parent
    (`0x0080..0x0087`/`0x00ff`/`0x2080..0x2083`);
  * `_nv000244rm` and `_nv001311rm` require a type-0xe handle (the `0x5070`
    family registered by `_nv000056rm`/`_nv000057rm`);
  * event constructors `0x5031f0` call `_nv000363rm`, whose jump table accepts
    parent handle record types `8`, `9`, `0xf`, `0x14` and `0x1e`;
  * class `0xf1` constructor `0x501740` calls `_nv000191rm`, requiring parent
    handle record type `0xc`;
  * class `0x90cc` constructor calls `_nv000076rm`, accepting parent handle
    record types `9`, `0xa` and `0x20` (subdevice, channel, channel group);
  * class `0x83de` constructor resolves the parent record's parent handle and
    requires it to resolve to a type-0xa channel (`_nv000232rm`).

Usage:
    extract_parent_rules.py Tesla340ClassMetadata.json --out Tesla340ParentRules.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

EXPECTED_SOURCE_SHA256 = "3f96873b00a2252fbb6610eb3ecc315ccc5b685a2fc7dd61a24a43ccac34b12e"
EXPECTED_SOURCE_SIZE = 14_248_040
EXPECTED_CLASS_JSON_SHA256 = "144b4a51f7a3a13fa5d6c477cb14fcda941baffcf9c1c50da1c1ad0f7eaf12c8"

# Concrete checks proven from the 340.108 constructors.  Each entry names the
# request-parent validator found in the constructor body, with its text offset.
SUBDEVICE_PARENT_CTOR_CLASSES = {
    0x503C: "_nv000286rm at constructor+0x14 reads request hParent (obj+8)",
    0x906E: "_nv000367rm/_nv000286rm at constructor+0x53/+0x6a read request hParent",
    0x9171: "_nv000367rm/_nv000286rm at constructor+0x16/+0x45 read request hParent",
    0x9271: "_nv000367rm/_nv000286rm at constructor+0x16/+0x45 read request hParent",
    0x9471: "_nv000367rm/_nv000286rm at constructor+0x16/+0x45 read request hParent",
    0x90DD: "_nv000367rm/_nv000286rm at constructor+0x16/+0x45 read request hParent",
    0x00DB: "_nv000286rm at constructor+0x10 reads request hParent (obj+8)",
    0x402C: "_nv000286rm at constructor+0x10 reads request hParent (obj+8)",
}
DEVICE_OR_SUBDEVICE_PARENT_CTOR_CLASSES = {
    0x2080: "subdevice ctor 0x4fff60 calls _nv000362rm(_hRoot_, hParent) and _nv000077rm uses _nv000234rm",
    0x2081: "subdevice ctor 0x4fff60 calls _nv000362rm(_hRoot_, hParent) and _nv000077rm uses _nv000234rm",
    0x2082: "subdevice ctor 0x4fff60 calls _nv000362rm(_hRoot_, hParent) and _nv000077rm uses _nv000234rm",
    0x2083: "subdevice ctor 0x4fff60 calls _nv000362rm(_hRoot_, hParent) and _nv000077rm uses _nv000234rm",
    0x307E: "constructor 0x501390 calls _nv000362rm(hRoot, request hParent)",
    0x9068: "constructor 0x501390 calls _nv000362rm(hRoot, request hParent)",
    0x844C: "constructor 0x502cf0 calls _nv000362rm(hRoot, request hParent)",
    0x90EC: "constructor 0x503bf0 calls _nv000362rm(hRoot, request hParent)",
    0xB069: "constructor 0x503c30 calls _nv000362rm/_nv000367rm(hRoot, request hParent)",
    0xA06C: "constructor 0x503ce0 calls _nv000362rm and _nv000036rm -> _nv000234rm on request hParent",
    0x9067: "constructor 0x503f70 calls _nv000362rm/_nv000234rm on request hParent",
    0x90F1: "constructor 0x5040f0 calls _nv000362rm/_nv000234rm on request hParent",
    0xA080: "constructor 0x504410 calls _nv000362rm on request hParent",
}
# These constructors never read the request hParent (+8); their helpers only
# validate hObjectNew or allocate object state.
UNCHECKED_PARENT_CTOR_CLASSES = {
    0x40CA: "constructor 0x4ffa00 calls _nv000084rm(hRoot, hObjectNew, params[0]) and never reads request hParent",
    0x30F1: "constructor 0x4ffa50 calls _nv000062rm(hRoot, hObjectNew, params[0]) and never reads request hParent",
    0x30F2: "constructor 0x4ffbd0 calls _nv000067rm(hRoot, hObjectNew, params[0]) and never reads request hParent",
    0x83F3: "constructor 0x4ffb70 calls _nv000064rm(hRoot, hObjectNew, params[0]) and never reads request hParent",
    0x503B: "constructor 0x4ffab0 checks params[0]/params[4] as subdevices then calls _nv000072rm(hRoot, hObjectNew, sub1, sub2); request hParent is unused",
}
GROUP_5070_FAMILY = [0x5070, 0x8270, 0x8370, 0x8570, 0x8870, 0x9070, 0x9170, 0x9270, 0x9470]
GROUP_5070_CHILD_CTORS = {
    0x502BC0: "class 0x5079 constructor 0x502bc0 calls _nv000244rm(hRoot, request hParent), requiring handle record type 0xe (0x5070 family)",
    0x502B80: "constructor 0x502b80 forwards request hParent to _nv001311rm, which calls _nv000244rm(hRoot, hParent), requiring type 0xe (0x5070 family)",
    0x502BA0: "constructor 0x502ba0 forwards request hParent to _nv001311rm, which calls _nv000244rm(hRoot, hParent), requiring type 0xe (0x5070 family)",
}
EVENT_CLASSES = [0x0005, 0x0078, 0x0079, 0x007E]
EVENT_PARENT_HANDLE_TYPES = [0x08, 0x09, 0x0F, 0x14, 0x1E]
# Classes whose constructors register handle record type 0xa (channel objects).
CHANNEL_CLASSES = [0x406E, 0x446E, 0x506F, 0x826F, 0x866F, 0x906F, 0xA06F, 0xA16F]


class RuleError(RuntimeError):
    pass


def load_class_metadata(path: pathlib.Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != EXPECTED_CLASS_JSON_SHA256:
        raise RuleError(
            f"class metadata SHA-256 {digest} is not the committed fixture "
            f"{EXPECTED_CLASS_JSON_SHA256}")
    data = json.loads(raw)
    source = data.get("source", {})
    if source.get("sha256") != EXPECTED_SOURCE_SHA256 or source.get("size") != EXPECTED_SOURCE_SIZE:
        raise RuleError("class metadata source identity is not the 340.108 nv-kernel.o")
    if data.get("table", {}).get("live_rows") != 110:
        raise RuleError("class metadata does not list 110 live classes")
    return {row["class_id"]: row for row in data["classes"]}, digest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("class_metadata")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    classes, class_digest = load_class_metadata(pathlib.Path(args.class_metadata))

    roots = sorted(cid for cid, row in classes.items() if row["alloc_handler"] == 0x4FF9D0)
    devices = sorted(cid for cid, row in classes.items() if row["alloc_handler"] == 0x4FFC30)
    subdevices = sorted(cid for cid, row in classes.items() if row["alloc_handler"] == 0x4FFF60)
    pre_subdevice = sorted(cid for cid, row in classes.items() if row["pre_handler"] == 0x4FF8B0)
    pre_channel = sorted(cid for cid, row in classes.items() if row["pre_handler"] == 0x4FF7E0)
    event_classes = sorted(cid for cid, row in classes.items() if row["alloc_handler"] == 0x5031F0)
    group_5070 = sorted(cid for cid, row in classes.items() if row["alloc_handler"] == 0x503770)
    group_children = sorted(
        cid for cid, row in classes.items()
        if row["alloc_handler"] in GROUP_5070_CHILD_CTORS)

    if roots != [0x0000, 0x0001, 0x0041]:
        raise RuleError(f"unexpected root classes: {roots}")
    if devices != [0x0080, 0x0081, 0x0082, 0x0083, 0x0084, 0x0085, 0x0086, 0x0087, 0x00FF]:
        raise RuleError(f"unexpected device classes: {devices}")
    if subdevices != [0x2080, 0x2081, 0x2082, 0x2083]:
        raise RuleError(f"unexpected subdevice classes: {subdevices}")
    if len(pre_subdevice) != 14 or len(pre_channel) != 8:
        raise RuleError(
            f"unexpected pre-handler class counts: 0x4ff8b0={len(pre_subdevice)}, "
            f"0x4ff7e0={len(pre_channel)}")
    if pre_channel != CHANNEL_CLASSES:
        raise RuleError(f"unexpected channel classes: {pre_channel}")
    if event_classes != EVENT_CLASSES:
        raise RuleError(f"unexpected event classes: {event_classes}")
    if group_5070 != sorted(GROUP_5070_FAMILY):
        raise RuleError(f"unexpected 0x5070 family classes: {group_5070}")
    if len(group_children) != 33:
        raise RuleError(f"unexpected 0x5070 child count: {len(group_children)}")

    device_or_subdevice = sorted(devices + subdevices)
    device_or_subdevice_or_channel_group = sorted(device_or_subdevice + [0xA06C])
    subdevice_or_channel_or_channel_group = sorted(subdevices + pre_channel + [0xA06C])
    parent_sets = {
        "empty": [],
        "subdevice": subdevices,
        "device-or-subdevice": device_or_subdevice,
        "device-or-subdevice-or-channel-group": device_or_subdevice_or_channel_group,
        "subdevice-or-channel-or-channel-group": subdevice_or_channel_or_channel_group,
        "group-5070": group_5070,
    }

    rules = {}

    def add(
        class_ids: list[int],
        rule: str,
        parent_set: str,
        any_parent: bool,
        evidence_for,
        parent_handle_types: list[int] | None = None,
        parent_record_parent_types: list[int] | None = None,
    ) -> None:
        handle_types = sorted(parent_handle_types or [])
        record_parent_types = sorted(parent_record_parent_types or [])
        for cid in class_ids:
            if cid not in classes:
                raise RuleError(f"rule references unknown class {cid:#x}")
            if cid in rules:
                raise RuleError(f"class {cid:#x} has two parent rules")
            evidence_rows = evidence_for(cid) if callable(evidence_for) else [evidence_for]
            for item in evidence_rows:
                if not isinstance(item, str) or not item:
                    raise RuleError(f"empty evidence for class {cid:#x}")
            rules[cid] = {
                "class_id": cid,
                "rule": rule,
                "parent_set": parent_set,
                "any_parent": any_parent,
                "parent_handle_types": handle_types,
                "parent_record_parent_types": record_parent_types,
                "evidence": evidence_rows,
            }

    add(
        roots,
        "root",
        "empty",
        False,
        "root class rewrite in _nv000789rm; root constructor 0x4ff9d0 allocates a client via _nv000038rm with no parent validation",
    )
    add(
        devices,
        "unchecked",
        "empty",
        True,
        "device constructor 0x4ffc30 calls _nv000042rm with hRoot/hObjectNew and does not validate the request parent class",
    )
    add(
        subdevices,
        "device-or-subdevice",
        "device-or-subdevice",
        False,
        lambda cid: [DEVICE_OR_SUBDEVICE_PARENT_CTOR_CLASSES[cid]],
    )
    add(
        pre_subdevice,
        "subdevice",
        "subdevice",
        False,
        "class pre-handler 0x4ff8b0 calls _nv000286rm(hRoot, hParent), requiring parent handle record type 9 (subdevice)",
    )
    add(
        pre_channel,
        "device-or-subdevice-or-channel-group",
        "device-or-subdevice-or-channel-group",
        False,
        "class pre-handler 0x4ff7e0 normalizes a type-0x20 parent (class 0xa06c) via _nv000216rm, then _nv000362rm requires a device/subdevice table entry or _nv000367rm requires type-9 subdevice",
    )
    add(
        sorted(SUBDEVICE_PARENT_CTOR_CLASSES),
        "subdevice",
        "subdevice",
        False,
        "constructor checks request hParent via _nv000286rm/_nv000367rm, requiring handle record type 9 (subdevice)",
    )
    direct_devsub = sorted(set(DEVICE_OR_SUBDEVICE_PARENT_CTOR_CLASSES) - set(subdevices))
    add(
        direct_devsub,
        "device-or-subdevice",
        "device-or-subdevice",
        False,
        lambda cid: [DEVICE_OR_SUBDEVICE_PARENT_CTOR_CLASSES[cid]],
    )
    add(
        sorted(UNCHECKED_PARENT_CTOR_CLASSES),
        "unchecked",
        "empty",
        True,
        lambda cid: [UNCHECKED_PARENT_CTOR_CLASSES[cid]],
    )
    add(
        group_5070 + [0x73],
        "device-or-subdevice",
        "device-or-subdevice",
        False,
        lambda cid: [
            "constructor 0x503770 calls _nv000362rm(hRoot, request hParent), requiring a device/subdevice table entry"
            if cid in group_5070 else
            "constructor 0x503a70 calls _nv000362rm(hRoot, request hParent), requiring a device/subdevice table entry"
        ],
    )
    add(
        group_children,
        "group-5070",
        "group-5070",
        False,
        lambda cid: [GROUP_5070_CHILD_CTORS[classes[cid]["alloc_handler"]]],
    )
    add(
        event_classes,
        "parent-handle-types",
        "empty",
        False,
        "constructor 0x5031f0 calls _nv000363rm; its jump table accepts parent handle record types 8, 9, 0xf, 0x14 and 0x1e and derives the GPU context from that parent",
        parent_handle_types=EVENT_PARENT_HANDLE_TYPES,
    )
    add(
        [0xF1],
        "parent-handle-types",
        "empty",
        False,
        "constructor 0x501740 calls _nv000191rm(hRoot, request hParent), which requires parent handle record type 0xc, then resolves record+4 via _nv000362rm",
        parent_handle_types=[0x0C],
    )
    add(
        [0x90CC],
        "subdevice-or-channel-or-channel-group",
        "subdevice-or-channel-or-channel-group",
        False,
        "constructor 0x502fb0 calls _nv000076rm, which accepts parent handle record type 9 (subdevice), 0xa (channel) or 0x20 (channel group)",
    )
    add(
        [0x83DE],
        "parent-record-parent-channel",
        "empty",
        False,
        "constructor 0x502e60 resolves request hParent, reads its record+4 parent handle and calls _nv000232rm, which requires that handle's record to be type 0xa (channel)",
        parent_record_parent_types=[0x0A],
    )

    resolved = sorted(rules)
    unresolved = sorted(set(classes) - set(resolved))
    if len(resolved) != 110 or unresolved:
        raise RuleError(
            f"expected 110 resolved classes, got {len(resolved)} and {len(unresolved)} unresolved: "
            + " ".join(f"{cid:#x}" for cid in unresolved))
    fixture = {
        "source": {
            "sha256": EXPECTED_SOURCE_SHA256,
            "size": EXPECTED_SOURCE_SIZE,
        },
        "class_metadata_json_sha256": class_digest,
        "parent_sets": parent_sets,
        "handle_record_types": {
            "1": {"meaning": "client/root", "classes": roots, "registrar": "_nv000038rm/_nv000349rm"},
            "2": {"meaning": "device", "classes": devices, "registrar": "_nv000042rm/_nv000349rm"},
            "9": {"meaning": "subdevice GPU handle", "classes": subdevices, "registrar": "_nv000077rm/_nv000349rm"},
            "0xa": {"meaning": "channel", "classes": pre_channel, "registrar": "_nv000043rm/_nv000349rm"},
            "0x20": {"meaning": "channel group", "classes": [0xA06C], "registrar": "_nv000036rm/_nv000349rm"},
            "0x24": {
                "meaning": "engine object",
                "classes": [0x50E0, 0x50E2, 0x90E0, 0x90E1, 0x90E2, 0x90E3, 0x90E6, 0x90E7, 0xA0E0, 0xA0E1],
                "registrar": "_nv000080rm/_nv000349rm",
            },
            "0xe": {"meaning": "0x5070 family", "classes": group_5070, "registrar": "_nv000056rm/_nv000057rm"},
        },
        "classes": [rules[cid] for cid in resolved],
        "unresolved_classes": unresolved,
        "counts": {
            "total": len(classes),
            "resolved": len(resolved),
            "unresolved": len(unresolved),
        },
    }
    pathlib.Path(args.out).write_text(json.dumps(fixture, indent=1) + "\n")
    print(
        f"{class_digest}: {len(resolved)} resolved parent rules, "
        f"{len(unresolved)} unresolved classes -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

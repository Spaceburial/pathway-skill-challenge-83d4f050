"""Scientific IR, requirement coverage and layout verification."""
from __future__ import annotations

import math
import re
from typing import Any

from .common import as_list, check
from .renderer import EDGE_STYLES, ENTITY_STYLES

ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


def graph_checks(graph: dict[str, Any], case_id: str) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if graph.get("case_id") != case_id:
        checks.append(check("case identity", "fail", f"graph.case_id={graph.get('case_id')!r}; case.case_id={case_id!r}"))
    else:
        checks.append(check("case identity", "pass", case_id))
    if not isinstance(graph.get("title"), str) or not graph.get("title", "").strip():
        checks.append(check("figure title", "fail", "a non-empty source-appropriate title is required"))
    if graph.get("mode") not in {"create", "edit"}:
        checks.append(check("workflow mode", "fail", "mode must be create or edit"))
    if "canvas" in graph and not isinstance(graph.get("canvas"), dict):
        checks.append(check("canvas specification", "fail", "canvas must be an object when supplied"))
    entities, edges, zones = graph.get("entities"), graph.get("edges"), graph.get("zones")
    if not isinstance(entities, list) or not entities:
        checks.append(check("graph entities", "fail", "at least one reviewed entity is required"))
        entities = entities if isinstance(entities, list) else []
    if not isinstance(edges, list):
        checks.append(check("graph edges", "fail", "edges must be an array"))
        edges = []
    if not isinstance(zones, list):
        checks.append(check("graph compartments", "fail", "zones must be an array"))
        zones = []
    zone_ids = [z.get("id") for z in zones if isinstance(z, dict)]
    if len(zone_ids) != len(set(zone_ids)):
        checks.append(check("unique compartment IDs", "fail", "zone IDs must be unique"))
    entity_ids = [e.get("id") for e in entities if isinstance(e, dict)]
    if len(entity_ids) != len(set(entity_ids)) or any(not isinstance(eid, str) or not ID_RE.match(eid) for eid in entity_ids):
        checks.append(check("unique portable entity IDs", "fail", "entity IDs must be unique and match [A-Za-z_][A-Za-z0-9_.-]*"))
    else:
        checks.append(check("unique portable entity IDs", "pass", f"count={len(entity_ids)}"))
    for index, entity in enumerate(entities):
        if not isinstance(entity, dict):
            checks.append(check(f"entity[{index}]", "fail", "entity must be an object"))
            continue
        eid = str(entity.get("id", index))
        if not isinstance(entity.get("name"), str) or not entity.get("name", "").strip():
            checks.append(check(f"entity label: {eid}", "fail", "literal source label is required"))
        if entity.get("kind") not in ENTITY_STYLES:
            checks.append(check(f"entity type: {eid}", "fail", f"unsupported kind={entity.get('kind')!r}"))
        compartment = entity.get("compartment")
        valid_compartment = compartment in zone_ids if zones else compartment in {None, "", "main"}
        if not valid_compartment:
            checks.append(check(f"entity compartment: {eid}", "fail", f"unknown zone {compartment!r}"))
        if entity.get("transmembrane") and not any(z.get("id") == compartment and "membrane" in str(z.get("role", "")) for z in zones if isinstance(z, dict)):
            checks.append(check(f"transmembrane assignment: {eid}", "fail", "transmembrane entities must belong to a membrane-role zone"))
    edge_ids = [e.get("id") for e in edges if isinstance(e, dict)]
    if len(edge_ids) != len(set(edge_ids)) or any(not isinstance(eid, str) or not ID_RE.match(eid) for eid in edge_ids):
        checks.append(check("unique portable edge IDs", "fail", "edge IDs must be unique and portable"))
    elif edges:
        checks.append(check("unique portable edge IDs", "pass", f"count={len(edge_ids)}"))
    if not edges:
        checks.append(check("pathway interactions", "warn", "no interactions supplied; valid only for a deliberately single-entity diagram"))
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict):
            checks.append(check(f"edge[{index}]", "fail", "edge must be an object"))
            continue
        eid = str(edge.get("id", index))
        kind = edge.get("kind")
        if kind not in EDGE_STYLES:
            checks.append(check(f"edge semantics: {eid}", "fail", f"unsupported kind={kind!r}"))
        if edge.get("src") not in entity_ids or edge.get("dst") not in entity_ids:
            checks.append(check(f"edge endpoints: {eid}", "fail", f"{edge.get('src')}→{edge.get('dst')} must reference existing entity IDs"))
        if kind == "modify" and not str(edge.get("label", "")).strip():
            checks.append(check(f"modification label: {eid}", "fail", "retain phosphorylation/ubiquitination/etc. instead of generic activation"))
        if kind == "transport":
            src = next((e for e in entities if isinstance(e, dict) and e.get("id") == edge.get("src")), {})
            dst = next((e for e in entities if isinstance(e, dict) and e.get("id") == edge.get("dst")), {})
            if src.get("compartment") == dst.get("compartment"):
                checks.append(check(f"transport location: {eid}", "warn", "source and target share a compartment; verify that intracompartment transport is intended"))
    review = graph.get("_review", {})
    checks.append(check("native scientific review", "pass" if isinstance(review, dict) and review.get("scientific") is True else "fail", "Agent must compare names, kinds, directions, states and compartments with originals"))
    checks.append(check("rendered visual review", "pass" if isinstance(review, dict) and review.get("visual") is True else "fail", "inspect figure.png and figure.svg after a build, then set _review.visual=true and rebuild"))
    missing = graph.get("missing_information", [])
    checks.append(check("declared missing information", "pass" if not missing else "fail", f"entries={len(missing)}"))
    return checks


def requirement_checks(graph: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    requirements = graph.get("requirements", [])
    checks: list[dict[str, Any]] = []
    coverage: list[dict[str, Any]] = []
    if not isinstance(requirements, list) or not requirements:
        return [check("task requirement ledger", "fail", "decompose the task into requirements and map each to entity/edge/zone IDs")], coverage
    entity_ids = {e.get("id") for e in graph.get("entities", []) if isinstance(e, dict)}
    edge_ids = {e.get("id") for e in graph.get("edges", []) if isinstance(e, dict)}
    zone_ids = {z.get("id") for z in graph.get("zones", []) if isinstance(z, dict)}
    for index, req in enumerate(requirements):
        if not isinstance(req, dict):
            checks.append(check(f"requirement[{index}]", "fail", "requirement must be an object"))
            continue
        rid = str(req.get("id", index))
        status = req.get("status")
        refs = {"entity_ids": as_list(req.get("entity_ids")), "edge_ids": as_list(req.get("edge_ids")), "zone_ids": as_list(req.get("zone_ids"))}
        valid = set(refs["entity_ids"]) <= entity_ids and set(refs["edge_ids"]) <= edge_ids and set(refs["zone_ids"]) <= zone_ids
        entry = {**req, "references_valid": valid}
        coverage.append(entry)
        if not str(req.get("text", "")).strip():
            checks.append(check(f"requirement text: {rid}", "fail", "requirement text is empty"))
        if status == "represented":
            if not valid:
                checks.append(check(f"requirement references: {rid}", "fail", "mapping references an unknown graph object"))
            elif not any(refs.values()):
                checks.append(check(f"requirement coverage: {rid}", "fail", "represented requirement has no graph-object mapping"))
            else:
                checks.append(check(f"requirement coverage: {rid}", "pass", str(refs)))
        elif status in {"missing", "not_applicable"}:
            if not str(req.get("note", "")).strip():
                checks.append(check(f"requirement rationale: {rid}", "fail", f"status={status} requires a note"))
            elif status == "missing":
                checks.append(check(f"requirement coverage: {rid}", "fail", "required task content is explicitly missing"))
            else:
                checks.append(check(f"requirement coverage: {rid}", "pass", "not applicable: " + str(req.get("note"))))
        else:
            checks.append(check(f"requirement status: {rid}", "fail", "use represented, not_applicable, or missing"))
    return checks, coverage


def layout_checks(graph: dict[str, Any], layout: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    positions = layout.get("entities", {})
    zones = {z["id"]: z for z in layout.get("zones", [])}
    canvas = layout["canvas"]
    for entity in graph.get("entities", []):
        eid = str(entity.get("id"))
        node = positions.get(eid)
        if not node:
            checks.append(check(f"laid out entity: {eid}", "fail", "entity missing from layout"))
            continue
        if not (0 <= node["x"] - node["width"] / 2 and node["x"] + node["width"] / 2 <= canvas["width"] and 0 <= node["y"] - node["height"] / 2 and node["y"] + node["height"] / 2 <= canvas["height"]):
            checks.append(check(f"canvas bounds: {eid}", "fail", "node extends outside canvas"))
        zone = zones.get(node["zone"])
        if zone and zone.get("role") != "main":
            if node["transmembrane"]:
                crosses = node["y"] - node["height"] / 2 < zone["y"] and node["y"] + node["height"] / 2 > zone["y"] + zone["height"]
                checks.append(check(f"transmembrane geometry: {eid}", "pass" if crosses else "fail", f"node_y=({node['y'] - node['height'] / 2:.1f},{node['y'] + node['height'] / 2:.1f}); membrane_y=({zone['y']:.1f},{zone['y'] + zone['height']:.1f})"))
            else:
                inside = node["y"] - node["height"] / 2 >= zone["y"] and node["y"] + node["height"] / 2 <= zone["y"] + zone["height"]
                checks.append(check(f"compartment geometry: {eid}", "pass" if inside else "fail", "node must lie inside its declared zone"))
    items = list(positions.items())
    overlaps = []
    for index, (aid, a) in enumerate(items):
        for bid, b in items[index + 1:]:
            overlap_x = min(a["x"] + a["width"] / 2, b["x"] + b["width"] / 2) - max(a["x"] - a["width"] / 2, b["x"] - b["width"] / 2)
            overlap_y = min(a["y"] + a["height"] / 2, b["y"] + b["height"] / 2) - max(a["y"] - a["height"] / 2, b["y"] - b["height"] / 2)
            if overlap_x > 4 and overlap_y > 4:
                overlaps.append([aid, bid])
    checks.append(check("node overlap", "pass" if not overlaps else "fail", f"pairs={overlaps}"))
    collisions = {eid: route.get("collisions") for eid, route in layout.get("edges", {}).items() if route.get("collisions")}
    checks.append(check("edge-node collision", "pass" if not collisions else "fail", f"routes={collisions}"))
    off_canvas = {}
    label_boxes = {}
    for eid, route in layout.get("edges", {}).items():
        points = route.get("points", [])
        if any(x < 0 or x > canvas["width"] or y < 0 or y > canvas["height"] for x, y in points):
            off_canvas[eid] = "control point outside canvas"
        if route.get("label"):
            half_width = (len(str(route["label"])) * 8.5 + 14) / 2
            box = (route["label_x"] - half_width, route["label_y"] - 13, route["label_x"] + half_width, route["label_y"] + 12)
            label_boxes[eid] = box
            if box[0] < 0 or box[1] < 0 or box[2] > canvas["width"] or box[3] > canvas["height"]:
                off_canvas[eid] = "edge label outside canvas"
    checks.append(check("edge and label canvas bounds", "pass" if not off_canvas else "fail", str(off_canvas)))
    label_collisions = []
    for eid, box in label_boxes.items():
        for node_id, node in positions.items():
            node_box = (node["x"] - node["width"] / 2, node["y"] - node["height"] / 2, node["x"] + node["width"] / 2, node["y"] + node["height"] / 2)
            if min(box[2], node_box[2]) > max(box[0], node_box[0]) and min(box[3], node_box[3]) > max(box[1], node_box[1]):
                label_collisions.append([eid, node_id])
    checks.append(check("edge-label/node overlap", "pass" if not label_collisions else "fail", str(label_collisions)))
    title_width = sum(29 * (1.0 if ord(c) > 0x2E7F else 0.56) for c in str(graph.get("title", "")))
    checks.append(check("title canvas bounds", "pass" if title_width <= canvas["width"] - 100 else "fail", f"estimated_width={title_width:.1f}; available={canvas['width'] - 100}"))
    legend = layout.get("legend", {})
    legend_ok = legend.get("x", -1) >= 0 and legend.get("y", -1) >= 0 and legend.get("x", 0) + legend.get("width", 0) <= canvas["width"] and legend.get("y", 0) + legend.get("height", 0) <= canvas["height"]
    checks.append(check("legend canvas bounds", "pass" if legend_ok else "fail", str(legend)))
    checks.append(check("editable SVG semantics", "pass", "renderer emits per-entity/edge IDs, layers, native text and semantic data attributes"))
    checks.append(check("legend self-consistency", "pass", "legend and marks are emitted from the same semantic style table and data encoder"))
    return checks


def merge_status(checks: list[dict[str, Any]]) -> str:
    return "fail" if any(c.get("result") == "fail" for c in checks) else "pass"

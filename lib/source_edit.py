"""Namespace-aware, targeted SVG edits with whole-tree preservation auditing."""
from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path
from typing import Any

from .common import check, normalize_ws, read_text, sha256_file
from .renderer import EDGE_STYLES, ENTITY_STYLES

try:
    from lxml import etree as XET
    LXML = True
except Exception:  # standard-library fallback
    from xml.etree import ElementTree as XET
    LXML = False

SVG_NS = "http://www.w3.org/2000/svg"


class EditError(ValueError):
    pass


def resolve_base_svg(reference: str, sources: list[dict[str, Any]]) -> Path:
    if not isinstance(reference, str) or not reference:
        raise EditError("mode=edit requires base_svg")
    direct = Path(reference)
    if direct.is_file():
        path = direct.resolve()
    else:
        matches = [s for s in sources if reference in {s.get("source_id"), s.get("name"), s.get("path")}]
        if len(matches) != 1:
            raise EditError("base_svg must identify exactly one existing input SVG")
        path = Path(matches[0]["path"]).resolve()
    if path.suffix.lower() != ".svg":
        raise EditError("base_svg must be an SVG file")
    return path


def _parser() -> Any:
    return XET.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False) if LXML else XET.XMLParser()


def _parse(text: str) -> Any:
    try:
        return XET.fromstring(text.encode("utf-8"), parser=_parser())
    except Exception as exc:
        raise EditError(f"invalid base SVG: {exc}") from exc


def _tag(element: Any) -> str:
    return str(element.tag).split("}")[-1]


def _id(element: Any) -> str | None:
    return element.get("id")


def _by_id(root: Any, element_id: str) -> Any:
    matches = [el for el in root.iter() if _id(el) == element_id]
    if len(matches) != 1:
        raise EditError(f"SVG id {element_id!r} occurs {len(matches)} times; exactly one is required")
    return matches[0]


def _parent(root: Any, target: Any) -> Any:
    for element in root.iter():
        if target in list(element):
            return element
    raise EditError("cannot remove the SVG root")


def _remove_preserving_tail(parent: Any, target: Any) -> None:
    children = list(parent)
    index = children.index(target)
    tail = target.tail or ""
    if tail:
        if index:
            previous = children[index - 1]
            previous.tail = (previous.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
    parent.remove(target)


def _canonical(root: Any) -> bytes:
    if LXML:
        return XET.tostring(root, method="c14n", with_comments=True)
    return XET.tostring(root, encoding="utf-8")


def _check_safe_tree(root: Any) -> None:
    ids = [_id(el) for el in root.iter() if _id(el)]
    if len(ids) != len(set(ids)):
        raise EditError("edited SVG contains duplicate IDs")
    for element in root.iter():
        if _tag(element).lower() in {"script", "foreignobject", "iframe", "object", "embed"}:
            raise EditError(f"unsafe or non-portable SVG element: {_tag(element)}")
        for key, value in element.attrib.items():
            lowered = key.lower()
            if lowered.startswith("on"):
                raise EditError("event-handler attributes are not accepted")
            if lowered.endswith("href") and isinstance(value, str) and not value.startswith("#"):
                raise EditError("external SVG references are not accepted; embed source-preserving artwork instead")


def _snippet(xml: str) -> Any:
    if not isinstance(xml, str) or not xml.strip():
        raise EditError("append operation requires non-empty xml")
    wrapped = f'<svg xmlns="{SVG_NS}">{xml}</svg>'
    root = _parse(wrapped)
    children = list(root)
    if len(children) != 1:
        raise EditError("append xml must contain exactly one top-level SVG element")
    child = children[0]
    if not _id(child):
        raise EditError("appended top-level element must have a unique id")
    return child


def _prune(root: Any, ids: set[str]) -> None:
    # One traversal over parents is sufficient: root.iter() already visits
    # descendants. Recursing here as well would revisit subtrees exponentially.
    for parent in list(root.iter()):
        for child in list(parent):
            if _id(child) in ids:
                _remove_preserving_tail(parent, child)


def apply_edits(base_path: Path, operations: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    original_bytes = base_path.read_bytes()
    original_text = original_bytes.decode("utf-8-sig")
    root = _parse(original_text)
    _check_safe_tree(root)
    before_hash = hashlib.sha256(_canonical(root)).hexdigest()
    records: list[dict[str, Any]] = []
    target_ids: set[str] = set()
    appended: set[str] = set()
    if not isinstance(operations, list) or not operations:
        raise EditError("edit mode requires a non-empty edits array")
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            raise EditError(f"edits[{index}] must be an object")
        op = operation.get("op")
        record: dict[str, Any] = {"index": index, "op": op, "status": "pending"}
        try:
            if op == "append":
                parent_id = operation.get("parent_id")
                parent = _by_id(root, str(parent_id))
                child = _snippet(operation.get("xml", ""))
                child_id = _id(child)
                if any(_id(el) == child_id for el in root.iter()):
                    raise EditError(f"append id {child_id!r} already exists")
                record["before"] = None
                parent.append(child)
                appended.add(child_id)
                target_ids.add(child_id)
                record.update({"parent_id": parent_id, "id": child_id, "after": XET.tostring(child, encoding="unicode")})
            else:
                element_id = operation.get("id")
                if not isinstance(element_id, str) or not element_id:
                    raise EditError(f"{op} requires an existing SVG element id")
                target = _by_id(root, element_id)
                target_ids.add(element_id)
                record["id"] = element_id
                if op == "set_text":
                    text_element = target if _tag(target) == "text" else next((el for el in target.iter() if _tag(el) == "text"), None)
                    if text_element is None:
                        raise EditError("set_text target must be a text element or a group containing text")
                    record["before"] = "".join(text_element.itertext())
                    for child in list(text_element):
                        text_element.remove(child)
                    text_element.text = str(operation.get("text", ""))
                    record["after"] = text_element.text
                elif op == "set_attribute":
                    name, value = operation.get("name"), operation.get("value")
                    if not isinstance(name, str) or not name or name.lower() == "id" or name.lower().startswith("on"):
                        raise EditError("set_attribute requires a safe non-id attribute name")
                    if name.lower().endswith("href") and isinstance(value, str) and not value.startswith("#"):
                        raise EditError("external href attributes are not accepted")
                    record["attribute"] = name
                    record["before"] = target.get(name)
                    if value is None:
                        target.attrib.pop(name, None)
                    else:
                        target.set(name, str(value))
                    record["after"] = target.get(name)
                elif op == "move":
                    dx, dy = operation.get("dx", 0), operation.get("dy", 0)
                    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (dx, dy)):
                        raise EditError("move dx/dy must be finite numbers")
                    record["before"] = target.get("transform")
                    transform = (target.get("transform", "") + f" translate({dx} {dy})").strip()
                    target.set("transform", transform)
                    record["after"] = transform
                elif op == "remove":
                    record["before"] = XET.tostring(target, encoding="unicode")
                    _remove_preserving_tail(_parent(root, target), target)
                    record["after"] = None
                else:
                    raise EditError(f"unsupported edit operation: {op!r}")
            _check_safe_tree(root)
            record["status"] = "applied"
        except Exception as exc:
            record.update({"status": "failed", "reason": str(exc)})
            records.append(record)
            raise EditError(f"edits[{index}] failed: {exc}") from exc
        records.append(record)
    after_hash = hashlib.sha256(_canonical(root)).hexdigest()
    # Prune every intentional target from both trees. Any remaining canonical
    # difference is an unrelated structural/content change and blocks delivery.
    original_root = _parse(original_text)
    edited_compare = copy.deepcopy(root)
    _prune(original_root, target_ids)
    _prune(edited_compare, target_ids)
    unrelated_original = hashlib.sha256(_canonical(original_root)).hexdigest()
    unrelated_edited = hashlib.sha256(_canonical(edited_compare)).hexdigest()
    preservation_pass = unrelated_original == unrelated_edited
    if not preservation_pass:
        raise EditError("whole-tree preservation audit found an unrelated SVG change")
    report = {
        "base_svg": str(base_path),
        "base_sha256": sha256_file(base_path),
        "parser": "lxml" if LXML else "xml.etree.ElementTree",
        "semantic_tree_sha256_before": before_hash,
        "semantic_tree_sha256_after": after_hash,
        "unrelated_tree_sha256_before": unrelated_original,
        "unrelated_tree_sha256_after": unrelated_edited,
        "unrelated_content_preserved": preservation_pass,
        "operations": records,
        "note": "Canonical XML comparison covers elements with and without IDs after pruning only intentional edit targets; lexical prefix/formatting changes are not scientific content changes.",
    }
    if LXML:
        output = XET.tostring(root, encoding="utf-8", xml_declaration=True, pretty_print=False).decode("utf-8") + "\n"
    else:
        output = XET.tostring(root, encoding="unicode") + "\n"
    return output, report


def _text_of(element: Any) -> str:
    return normalize_ws("".join(element.itertext()))


def _number_attr(element: Any, name: str, default: float = 0.0) -> float:
    value = element.get(name, default)
    return float(value)


def _bbox(element: Any) -> tuple[float, float, float, float] | None:
    if _tag(element) in {"g", "text"}:
        element = next((child for child in element.iter() if _tag(child) in {"rect", "ellipse", "circle", "polygon", "polyline"}), None)
        if element is None:
            return None
    if element.get("transform"):
        return None
    tag = _tag(element)
    try:
        if tag == "rect":
            x, y = _number_attr(element, "x"), _number_attr(element, "y")
            return x, y, x + _number_attr(element, "width"), y + _number_attr(element, "height")
        if tag == "ellipse":
            cx, cy, rx, ry = (_number_attr(element, k) for k in ("cx", "cy", "rx", "ry"))
            return cx - rx, cy - ry, cx + rx, cy + ry
        if tag == "circle":
            cx, cy, radius = (_number_attr(element, k) for k in ("cx", "cy", "r"))
            return cx - radius, cy - radius, cx + radius, cy + radius
        if tag in {"polygon", "polyline"}:
            values = [float(v) for v in __import__("re").findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", element.get("points", ""))]
            xs, ys = values[0::2], values[1::2]
            if xs and ys:
                return min(xs), min(ys), max(xs), max(ys)
    except (TypeError, ValueError):
        return None
    return None


def _style_map(element: Any) -> dict[str, str]:
    declarations = {}
    for part in (element.get("style") or "").split(";"):
        if ":" in part:
            key, value = part.split(":", 1)
            declarations[key.strip().lower()] = value.strip()
    return declarations


def _font_style(element: Any) -> str:
    inline = _style_map(element)
    return (inline.get("font-style") or element.get("font-style") or "normal").lower()


def semantic_edit_checks(graph: dict[str, Any], svg_path: Path) -> list[dict[str, Any]]:
    """Reconcile the post-edit semantic graph with actual SVG IDs and marks."""
    try:
        root = _parse(Path(svg_path).read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return [check("edited SVG semantic reconciliation", "fail", str(exc))]
    checks: list[dict[str, Any]] = []
    css_rules = ["".join(el.itertext()) for el in root.iter() if _tag(el) == "style"]
    semantic_css = [rule[:200] for rule in css_rules if any(token in rule for token in ("stroke", "marker", "font-style"))]
    checks.append(check("edit CSS cascade audit", "fail" if semantic_css else "pass", "stylesheet rules affecting scientific marks require conversion to explicit mapped attributes" if semantic_css else "no stylesheet overrides for scientific marks"))
    title_id = graph.get("title_svg_id")
    try:
        actual_title = _text_of(_by_id(root, str(title_id)))
        checks.append(check("edit figure title", "pass" if actual_title == normalize_ws(str(graph.get("title", ""))) else "fail", f"expected={graph.get('title')!r}; actual={actual_title!r}"))
    except Exception as exc:
        checks.append(check("edit figure title", "fail", f"title_svg_id is required: {exc}"))
    zones = {z.get("id"): z for z in graph.get("zones", []) if isinstance(z, dict)}
    for zone in zones.values():
        zid = str(zone.get("id"))
        try:
            label = _by_id(root, str(zone.get("label_svg_id")))
            checks.append(check(f"edit compartment label: {zid}", "pass" if _text_of(label) == normalize_ws(str(zone.get("label", ""))) else "fail", f"expected={zone.get('label')!r}; actual={_text_of(label)!r}"))
        except Exception as exc:
            checks.append(check(f"edit compartment label: {zid}", "fail", f"label_svg_id is required: {exc}"))
    for entity in graph.get("entities", []):
        if not isinstance(entity, dict):
            continue
        eid = str(entity.get("id"))
        svg_id, label_id = entity.get("svg_id"), entity.get("label_svg_id")
        if not svg_id or not label_id:
            checks.append(check(f"edit entity mapping: {eid}", "fail", "svg_id and label_svg_id are required"))
            continue
        try:
            mapped, label = _by_id(root, str(svg_id)), _by_id(root, str(label_id))
            checks.append(check(f"edit entity label: {eid}", "pass" if _text_of(label) == normalize_ws(str(entity.get("name", ""))) else "fail", f"SVG text={_text_of(label)!r}; graph name={entity.get('name')!r}"))
            metadata_ok = mapped.get("data-entity-id") == eid and mapped.get("data-kind") == entity.get("kind") and mapped.get("data-compartment") == entity.get("compartment")
            checks.append(check(f"edit entity metadata: {eid}", "pass" if metadata_ok else "fail", "data-entity-id/data-kind/data-compartment must match graph.json"))
            style = _font_style(label)
            needs_italic = entity.get("kind") in {"gene", "rna"}
            style_ok = "italic" in style if needs_italic else "italic" not in style
            checks.append(check(f"edit entity typography: {eid}", "pass" if style_ok else "fail", f"font-style={style}"))
            if entity.get("transmembrane"):
                zone = zones.get(entity.get("compartment"), {})
                zone_svg_id = zone.get("svg_id")
                entity_box = _bbox(mapped)
                zone_box = _bbox(_by_id(root, str(zone_svg_id))) if zone_svg_id else None
                crosses = bool(entity_box and zone_box and entity_box[1] < zone_box[1] and entity_box[3] > zone_box[3])
                metadata_cross = mapped.get("data-transmembrane") == "true"
                checks.append(check(f"edit transmembrane geometry: {eid}", "pass" if crosses and metadata_cross else "fail", f"entity_bbox={entity_box}; membrane_bbox={zone_box}; data-transmembrane={mapped.get('data-transmembrane')}"))
        except Exception as exc:
            checks.append(check(f"edit entity mapping: {eid}", "fail", str(exc)))
    legend = graph.get("legend_encoding", {})
    svg_ids = legend.get("svg_ids", {}) if isinstance(legend, dict) else {}
    entity_kinds = list(dict.fromkeys(e.get("kind") for e in graph.get("entities", []) if isinstance(e, dict)))
    for kind in entity_kinds:
        text_id = svg_ids.get(f"entity:{kind}") if isinstance(svg_ids, dict) else None
        try:
            actual = _text_of(_by_id(root, str(text_id)))
            expected = ENTITY_STYLES[kind]["label"]
            checks.append(check(f"edit entity legend: {kind}", "pass" if actual == normalize_ws(expected) else "fail", f"expected={expected!r}; actual={actual!r}"))
        except Exception as exc:
            checks.append(check(f"edit entity legend: {kind}", "fail", f"legend_encoding.svg_ids entity:{kind}: {exc}"))
    edge_kinds = list(dict.fromkeys(e.get("kind") for e in graph.get("edges", []) if isinstance(e, dict)))
    for kind in edge_kinds:
        if kind not in EDGE_STYLES:
            continue
        text_id = svg_ids.get(f"edge:{kind}") if isinstance(svg_ids, dict) else None
        try:
            actual = _text_of(_by_id(root, str(text_id)))
            expected = EDGE_STYLES[kind]["label"]
            checks.append(check(f"edit edge legend: {kind}", "pass" if actual == normalize_ws(expected) else "fail", f"expected={expected!r}; actual={actual!r}"))
        except Exception as exc:
            checks.append(check(f"edit edge legend: {kind}", "fail", f"legend_encoding.svg_ids edge:{kind}: {exc}"))
    for edge in graph.get("edges", []):
        if not isinstance(edge, dict):
            continue
        eid, kind = str(edge.get("id")), edge.get("kind")
        svg_id = edge.get("svg_id")
        if not svg_id or kind not in EDGE_STYLES:
            checks.append(check(f"edit edge mapping: {eid}", "fail", "valid svg_id and kind are required"))
            continue
        style = EDGE_STYLES[kind]
        try:
            mapped = _by_id(root, str(svg_id))
            metadata_ok = mapped.get("data-edge-id") == eid and mapped.get("data-kind") == kind and mapped.get("data-src") == edge.get("src") and mapped.get("data-dst") == edge.get("dst")
            checks.append(check(f"edit edge metadata: {eid}", "pass" if metadata_ok else "fail", "data-edge-id/data-kind/data-src/data-dst must match graph.json"))
            inline = _style_map(mapped)
            actual_stroke = (inline.get("stroke") or mapped.get("stroke") or "").lower()
            actual_dash = inline.get("stroke-dasharray") or mapped.get("stroke-dasharray") or ""
            expected_dash = "2 5" if edge.get("uncertain") else style["dash"]
            visual_ok = actual_stroke == style["stroke"].lower() and actual_dash == expected_dash
            for endpoint in ("start", "end"):
                expected_marker = style[f"marker_{endpoint}"]
                actual_marker = inline.get(f"marker-{endpoint}") or mapped.get(f"marker-{endpoint}", "")
                expected_ref = f"url(#{expected_marker})" if expected_marker else ""
                visual_ok = visual_ok and actual_marker == expected_ref
                if expected_marker:
                    _by_id(root, expected_marker)
            checks.append(check(f"edit edge visual semantics: {eid}", "pass" if visual_ok else "fail", f"stroke={actual_stroke}; dash={actual_dash!r}; marker-start={mapped.get('marker-start')}; marker-end={mapped.get('marker-end')}"))
            if edge.get("label"):
                label_id = edge.get("label_svg_id")
                actual_label = _text_of(_by_id(root, str(label_id))) if label_id else ""
                checks.append(check(f"edit edge label: {eid}", "pass" if actual_label == normalize_ws(str(edge["label"])) else "fail", f"expected={edge['label']!r}; actual={actual_label!r}"))
        except Exception as exc:
            checks.append(check(f"edit edge mapping: {eid}", "fail", str(exc)))
    return checks


def _structural_ids(root: Any) -> set[str]:
    safe: set[str] = set()
    if _id(root):
        safe.add(_id(root))
    for element in root.iter():
        eid = _id(element)
        if not eid:
            continue
        if _tag(element) == "defs":
            safe.update(_id(child) for child in element.iter() if _id(child))
        if _tag(element) == "g" and eid.startswith("layer-"):
            safe.add(eid)
        if eid == "background" and _tag(element) == "rect":
            safe.add(eid)
    return safe


def semantic_inventory_checks(graph: dict[str, Any], original_svg: Path, edited_svg: Path) -> list[dict[str, Any]]:
    """Require every pre-existing/new semantic ID to be represented or justified."""
    try:
        original = _parse(original_svg.read_text(encoding="utf-8-sig"))
        edited = _parse(edited_svg.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return [check("edit source inventory", "fail", str(exc))]
    mapped: set[str] = set()
    if graph.get("title_svg_id"):
        mapped.add(str(graph["title_svg_id"]))
    for collection in ("zones", "entities", "edges"):
        for item in graph.get(collection, []):
            if not isinstance(item, dict):
                continue
            for key in ("svg_id", "label_svg_id"):
                if item.get(key):
                    mapped.add(str(item[key]))
    legend = graph.get("legend_encoding", {})
    svg_ids = legend.get("svg_ids", {}) if isinstance(legend, dict) else {}
    if isinstance(svg_ids, dict):
        mapped.update(str(value) for value in svg_ids.values())
    ignored: set[str] = set()
    checks: list[dict[str, Any]] = []
    inventory = graph.get("svg_inventory", {})
    ignored_items = inventory.get("ignored", []) if isinstance(inventory, dict) else []
    if not isinstance(ignored_items, list):
        ignored_items = []
        checks.append(check("edit ignored-element ledger", "fail", "svg_inventory.ignored must be an array"))
    for item in ignored_items:
        if not isinstance(item, dict) or not item.get("id") or not str(item.get("reason", "")).strip():
            checks.append(check("edit ignored-element rationale", "fail", "every ignored SVG ID needs a non-empty reason"))
        else:
            ignored.add(str(item["id"]))
    for operation in graph.get("edits", []):
        if isinstance(operation, dict) and operation.get("op") == "remove" and operation.get("id"):
            mapped.add(str(operation["id"]))
    missing_by_document = {}
    for label, root in (("original", original), ("edited", edited)):
        all_ids = {_id(el) for el in root.iter() if _id(el)}
        accounted = _structural_ids(root) | mapped | ignored
        missing = sorted(all_ids - accounted)
        if missing:
            missing_by_document[label] = missing
    checks.append(check("edit source inventory", "pass" if not missing_by_document else "fail", "all original and edited IDs are semantically mapped or justified" if not missing_by_document else f"unaccounted IDs={missing_by_document}"))
    known_ids = {_id(el) for el in original.iter() if _id(el)} | {_id(el) for el in edited.iter() if _id(el)}
    unknown_ignored = sorted(ignored - known_ids)
    checks.append(check("edit ignored-element existence", "pass" if not unknown_ignored else "fail", f"unknown ignored IDs={unknown_ignored}"))
    return checks

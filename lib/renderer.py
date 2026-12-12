"""Deterministic compartment-aware SVG layout and visual encoding."""
from __future__ import annotations

import math
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from .fonts import text_width

ENTITY_STYLES = {
    "gene": {"shape": "parallelogram", "font_style": "italic", "label": "Gene (italic)"},
    "protein": {"shape": "rounded_rectangle", "font_style": "normal", "label": "Protein"},
    "complex": {"shape": "hexagon", "font_style": "normal", "label": "Complex"},
    "cell": {"shape": "ellipse", "font_style": "normal", "label": "Cell type"},
    "rna": {"shape": "rectangle", "font_style": "italic", "label": "RNA"},
    "metabolite": {"shape": "ellipse", "font_style": "normal", "label": "Metabolite"},
    "ion": {"shape": "diamond", "font_style": "normal", "label": "Ion"},
    "drug": {"shape": "hexagon", "font_style": "normal", "label": "Drug"},
    "organelle": {"shape": "double_ellipse", "font_style": "normal", "label": "Organelle"},
    "other": {"shape": "rectangle", "font_style": "normal", "label": "Other entity"},
}
EDGE_STYLES = {
    "activate": {"stroke": "#2563eb", "dash": "", "marker_start": "", "marker_end": "arrow", "width": 2.6, "label": "Activation"},
    "inhibit": {"stroke": "#dc2626", "dash": "", "marker_start": "", "marker_end": "inhibition", "width": 2.8, "label": "Inhibition"},
    "bind": {"stroke": "#7c3aed", "dash": "", "marker_start": "binding-dot", "marker_end": "binding-dot", "width": 2.4, "label": "Binding (non-directed)"},
    "modify": {"stroke": "#d97706", "dash": "3 3", "marker_start": "", "marker_end": "diamond", "width": 2.6, "label": "Modification (label required)"},
    "transport": {"stroke": "#0891b2", "dash": "10 6", "marker_start": "", "marker_end": "open-arrow", "width": 3.0, "label": "Transport / translocation"},
}
ZONE_COLORS = {
    "extracellular": "#f8fafc", "membrane": "#fef3c7", "cytoplasm": "#eff6ff",
    "nucleus": "#f5f3ff", "nuclear_membrane": "#ede9fe", "main": "#ffffff",
}


def _fmt(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _field(item: dict[str, Any], channel: dict[str, Any]) -> Any:
    name = str(channel.get("data_field", ""))
    name = name.replace("entities[].", "").replace("edges[].", "")
    value: Any = item
    for part in name.split("."):
        if not part or not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    if len(value) != 6:
        return 229, 231, 235
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return 229, 231, 235


def _blend(colors: list[str], fraction: float) -> str:
    if not colors:
        return "#e5e7eb"
    if len(colors) == 1:
        return colors[0]
    position = min(1.0, max(0.0, fraction)) * (len(colors) - 1)
    left = min(int(position), len(colors) - 2)
    part = position - left
    a, b = _hex_rgb(colors[left]), _hex_rgb(colors[left + 1])
    rgb = [round(a[i] + part * (b[i] - a[i])) for i in range(3)]
    return "#" + "".join(f"{v:02x}" for v in rgb)


class DataEncoder:
    def __init__(self, graph: dict[str, Any]):
        legend = graph.get("legend_encoding", {})
        channels = legend.get("channels", []) if isinstance(legend, dict) else []
        self.channels = channels if isinstance(channels, list) else []
        self.data_map: list[dict[str, Any]] = []

    def _channel(self, visual_channel: str) -> dict[str, Any] | None:
        return next((c for c in self.channels if isinstance(c, dict) and c.get("visual_channel") == visual_channel), None)

    def value(self, item: dict[str, Any], visual_channel: str, owner: str) -> tuple[Any, dict[str, Any] | None]:
        channel = self._channel(visual_channel)
        if not channel:
            return None, None
        value = _field(item, channel)
        encoding = channel.get("encoding", {})
        if value is not None:
            self.data_map.append({
                "mark": owner, "visual_channel": visual_channel, "data_field": channel.get("data_field"),
                "value": value, "evidence": item.get("evidence", []),
            })
        return value, encoding if isinstance(encoding, dict) else {}

    def fill(self, entity: dict[str, Any]) -> str:
        value, encoding = self.value(entity, "node.fill", f"entity:{entity.get('id')}")
        if encoding is None:
            return "#ffffff"
        missing = encoding.get("missing", "#e5e7eb") if isinstance(encoding.get("missing", "#e5e7eb"), str) else "#e5e7eb"
        if value is None:
            return missing
        mapping = encoding.get("mapping")
        if isinstance(mapping, dict):
            return str(mapping.get(str(value), missing))
        number = _number(value)
        domain = encoding.get("domain", [0, 1])
        colors = encoding.get("colors", encoding.get("range", ["#eff6ff", "#1d4ed8"]))
        if number is None or not isinstance(domain, list) or len(domain) != 2 or not isinstance(colors, list):
            return missing
        low, high = _number(domain[0]), _number(domain[1])
        if low is None or high is None or high == low:
            return missing
        return _blend([str(c) for c in colors], (number - low) / (high - low))

    def node_scale(self, entity: dict[str, Any]) -> float:
        value, encoding = self.value(entity, "node.size", f"entity:{entity.get('id')}")
        number = _number(value)
        if encoding is None or number is None:
            return 1.0
        domain, values = encoding.get("domain", [0, 1]), encoding.get("range", [0.8, 1.25])
        if not isinstance(domain, list) or not isinstance(values, list) or len(domain) != 2 or len(values) != 2:
            return 1.0
        low, high, a, b = _number(domain[0]), _number(domain[1]), _number(values[0]), _number(values[1])
        if None in {low, high, a, b} or high == low:
            return 1.0
        fraction = min(1.0, max(0.0, (number - low) / (high - low)))
        return a + fraction * (b - a)

    def edge_width(self, edge: dict[str, Any]) -> float:
        style = EDGE_STYLES.get(edge.get("kind"))
        base = style["width"] if style else 2.0
        value, encoding = self.value(edge, "edge.stroke_width", f"edge:{edge.get('id')}")
        number = _number(value)
        if encoding is None or number is None:
            return float(base)
        domain, values = encoding.get("domain", [0, 1]), encoding.get("range", [1.5, 5])
        if not isinstance(domain, list) or not isinstance(values, list) or len(domain) != 2 or len(values) != 2:
            return float(base)
        low, high, a, b = _number(domain[0]), _number(domain[1]), _number(values[0]), _number(values[1])
        if None in {low, high, a, b} or high == low:
            return float(base)
        fraction = min(1.0, max(0.0, (number - low) / (high - low)))
        return a + fraction * (b - a)


def _ranks(graph: dict[str, Any]) -> dict[str, int]:
    entities = graph.get("entities", [])
    ids = [str(e.get("id")) for e in entities]
    incoming = {eid: 0 for eid in ids}
    outgoing = {eid: [] for eid in ids}
    for edge in graph.get("edges", []):
        src, dst = str(edge.get("src")), str(edge.get("dst"))
        if src not in incoming or dst not in incoming or edge.get("kind") == "bind" or edge.get("feedback"):
            continue
        outgoing[src].append(dst)
        incoming[dst] += 1
    ranks = {eid: int(next((e.get("rank") for e in entities if str(e.get("id")) == eid and isinstance(e.get("rank"), int)), 0)) for eid in ids}
    queue = sorted([eid for eid, degree in incoming.items() if degree == 0])
    visited = set()
    while queue:
        src = queue.pop(0)
        if src in visited:
            continue
        visited.add(src)
        for dst in outgoing[src]:
            ranks[dst] = max(ranks[dst], ranks[src] + 1)
            incoming[dst] -= 1
            if incoming[dst] == 0:
                queue.append(dst)
        queue.sort()
    for index, eid in enumerate(ids):
        if eid not in visited and not any(isinstance(e.get("rank"), int) for e in entities if e.get("id") == eid):
            ranks[eid] = index
    return ranks


def _wrap(name: str, font: dict[str, Any], max_width: float, size: int = 21) -> list[str]:
    if text_width(name, font, size) <= max_width:
        return [name]
    tokens = name.split(" ")
    lines, current = [], ""
    for token in tokens:
        candidate = (current + " " + token).strip()
        if current and text_width(candidate, font, size) > max_width:
            lines.append(current)
            current = token
        else:
            current = candidate
    if current:
        lines.append(current)
    # Last-resort character wrapping for long identifiers; characters are not altered.
    final = []
    for line in lines:
        if text_width(line, font, size) <= max_width:
            final.append(line)
            continue
        part = ""
        for char in line:
            if part and text_width(part + char, font, size) > max_width:
                final.append(part)
                part = char
            else:
                part += char
        if part:
            final.append(part)
    return final[:4]


def layout_graph(graph: dict[str, Any], font: dict[str, Any]) -> tuple[dict[str, Any], DataEncoder]:
    encoder = DataEncoder(graph)
    canvas = graph.get("canvas", {})
    if not isinstance(canvas, dict):
        canvas = {}
    width = max(1100, int(canvas.get("width", 1600)))
    ranks = _ranks(graph)
    source_zones = graph.get("zones") or [{"id": "main", "label": "", "role": "main"}]
    zones: list[dict[str, Any]] = []
    entities_by_zone = {str(z.get("id")): [] for z in source_zones}
    for entity in graph.get("entities", []):
        compartment = str(entity.get("compartment", "main"))
        if compartment not in entities_by_zone and not source_zones:
            entities_by_zone[compartment] = []
        entities_by_zone.setdefault(compartment, []).append(entity)
    membrane_max = max(
        (len(entities_by_zone.get(str(z.get("id")), [])) for z in source_zones if z.get("role") == "membrane"),
        default=0,
    )
    width = max(width, 250 + 250 * membrane_max)
    plot_left, plot_right = 180.0, width - 70.0
    y = 100.0
    for zone in source_zones:
        zid = str(zone.get("id"))
        members = entities_by_zone.get(zid, [])
        is_membrane = zone.get("role") == "membrane"
        rows = 1 if is_membrane else max(1, math.ceil(len(members) / 4))
        minimum = 112 if is_membrane else 220
        height = max(float(zone.get("height", minimum)), rows * 142 + 54, minimum)
        zones.append({**zone, "y": y, "height": height})
        y += height
    positions: dict[str, dict[str, Any]] = {}
    for zone in zones:
        zid = str(zone["id"])
        members = sorted(entities_by_zone.get(zid, []), key=lambda e: (ranks.get(str(e.get("id")), 0), e.get("order", 0), str(e.get("id"))))
        for index, entity in enumerate(members):
            eid = str(entity.get("id"))
            scale = encoder.node_scale(entity)
            base_w = 190 if entity.get("kind") not in {"metabolite", "ion"} else 145
            w, h = base_w * scale, (74 if not entity.get("transmembrane") else zone["height"] + 24) * scale
            lines = _wrap(str(entity.get("name", eid)), font, w - 24)
            h = max(h, (len(lines) * 25 + 30) * scale)
            is_membrane = zone.get("role") == "membrane"
            row, col = (0, index) if is_membrane else divmod(index, 4)
            count = len(members) if is_membrane else min(4, len(members) - row * 4)
            cell_width = (plot_right - plot_left) / max(1, count)
            x = plot_left + (col + 0.5) * cell_width
            cy = zone["y"] + zone["height"] / 2 if is_membrane else zone["y"] + 28 + row * 142 + h / 2
            if isinstance(entity.get("x"), (int, float)):
                x = float(entity["x"])
            if isinstance(entity.get("y"), (int, float)):
                cy = float(entity["y"])
            positions[eid] = {
                "id": eid, "x": x, "y": cy, "width": w, "height": h, "lines": lines,
                "zone": zid, "rank": ranks.get(eid, 0), "fill": encoder.fill(entity),
                "kind": entity.get("kind", "other"), "transmembrane": bool(entity.get("transmembrane")),
            }
    edge_routes = route_edges(graph, positions, plot_left, plot_right, encoder)
    legend_rows = max(1, math.ceil(len({e.get("kind") for e in graph.get("entities", [])}) / 3)) + max(1, math.ceil(len({e.get("kind") for e in graph.get("edges", [])}) / 2))
    data_channels = [c for c in encoder.channels if isinstance(c, dict) and c.get("visual_channel") in {"node.fill", "node.size", "edge.stroke_width"}]
    legend_height = 110 + 38 * (legend_rows + len(data_channels))
    height = max(int(canvas.get("height", 1000)), int(y + legend_height + 45))
    layout = {
        "canvas": {"width": width, "height": height, "background": canvas.get("background", "#ffffff")},
        "zones": zones, "entities": positions, "edges": edge_routes,
        "legend": {"x": 55, "y": y + 28, "width": width - 110, "height": legend_height - 20, "data_channels": data_channels},
    }
    return layout, encoder


def _boundary(node: dict[str, Any], toward: tuple[float, float]) -> tuple[float, float]:
    dx, dy = toward[0] - node["x"], toward[1] - node["y"]
    if not dx and not dy:
        return node["x"], node["y"]
    sx = (node["width"] / 2) / abs(dx) if dx else float("inf")
    sy = (node["height"] / 2) / abs(dy) if dy else float("inf")
    scale = min(sx, sy)
    return node["x"] + dx * scale, node["y"] + dy * scale


def _bezier(points: tuple[tuple[float, float], ...], t: float) -> tuple[float, float]:
    p0, p1, p2, p3 = points
    u = 1 - t
    return (
        u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
        u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1],
    )


def _hits(points: tuple[tuple[float, float], ...], positions: dict[str, dict[str, Any]], src: str, dst: str) -> list[str]:
    hits = []
    samples = [_bezier(points, i / 40) for i in range(3, 38)]
    for eid, node in positions.items():
        if eid in {src, dst}:
            continue
        if any(abs(x - node["x"]) < node["width"] / 2 + 5 and abs(y - node["y"]) < node["height"] / 2 + 5 for x, y in samples):
            hits.append(eid)
    return hits


def route_edges(graph: dict[str, Any], positions: dict[str, dict[str, Any]], left: float, right: float, encoder: DataEncoder) -> dict[str, Any]:
    routes = {}
    for edge in graph.get("edges", []):
        eid, src, dst = str(edge.get("id")), str(edge.get("src")), str(edge.get("dst"))
        if src not in positions or dst not in positions:
            continue
        a, b = positions[src], positions[dst]
        feedback = bool(edge.get("feedback")) or src == dst
        candidates = []
        if feedback:
            # Try both outer margins and three target tangents. Approaching a
            # feedback target from above/below often avoids a node on its side.
            for side in (1, -1):
                for offset in (25, 43):
                    far = right + offset if side == 1 else left - offset
                    for approach in ("top", "bottom", "side"):
                        start = _boundary(a, (far, a["y"]))
                        target = (far, b["y"])
                        tangent_shift = 0
                        if approach == "top":
                            target = (b["x"], b["y"] - 3 * b["height"])
                            tangent_shift = -75
                        elif approach == "bottom":
                            target = (b["x"], b["y"] + 3 * b["height"])
                            tangent_shift = 75
                        end = _boundary(b, target)
                        points = (start, (far, start[1]), (far, end[1] + tangent_shift), end)
                        hits = _hits(points, positions, src, dst)
                        sampled = [_bezier(points, i / 30) for i in range(31)]
                        outside = sum(1 for x, y in sampled if not (15 <= x <= right + 55 and 15 <= y))
                        candidates.append((len(hits), outside, offset + (0 if approach == "top" else 20), points, hits))
        else:
            for bend in (0, 95, -95, 180, -180):
                if a["zone"] == b["zone"] and abs(a["y"] - b["y"]) < 100:
                    start, end = _boundary(a, (b["x"], b["y"])), _boundary(b, (a["x"], a["y"]))
                    points = (start, (start[0] + (end[0] - start[0]) / 2, start[1] + bend), (start[0] + (end[0] - start[0]) / 2, end[1] + bend), end)
                else:
                    start, end = _boundary(a, (b["x"], b["y"])), _boundary(b, (a["x"], a["y"]))
                    points = (start, (start[0] + bend, start[1] + (end[1] - start[1]) * 0.45), (end[0] + bend, start[1] + (end[1] - start[1]) * 0.55), end)
                hits = _hits(points, positions, src, dst)
                candidates.append((len(hits), 0, abs(bend), points, hits))
                if not hits:
                    break
        _, _, _, points, hits = min(candidates, key=lambda item: item[:3])
        midpoint = _bezier(points, 0.5)
        routes[eid] = {
            "id": eid, "src": src, "dst": dst, "kind": edge.get("kind"), "points": points,
            "d": "M " + " ".join([_fmt(points[0][0]), _fmt(points[0][1]), "C"] + [_fmt(v) for point in points[1:] for v in point]),
            "label": edge.get("label", ""), "label_x": midpoint[0], "label_y": midpoint[1] - 13,
            "stroke_width": encoder.edge_width(edge), "collisions": hits,
        }
    return routes


def _text(x: float, y: float, lines: list[str], font: dict[str, Any], size: int = 21, style: str = "normal", css_class: str = "label") -> str:
    family = escape(str(font.get("family", "sans-serif")), {'"': "&quot;"})
    spans = []
    start = y - (len(lines) - 1) * (size + 4) / 2
    for index, line in enumerate(lines):
        spans.append(f'<tspan x="{_fmt(x)}" y="{_fmt(start + index * (size + 4))}">{escape(line)}</tspan>')
    return f'<text class="{css_class}" text-anchor="middle" dominant-baseline="middle" font-family="{family}, sans-serif" font-size="{size}" font-style="{style}" fill="#111827">' + "".join(spans) + "</text>"


def _node_shape(node: dict[str, Any]) -> str:
    x, y, w, h, fill = node["x"], node["y"], node["width"], node["height"], node["fill"]
    left, top = x - w / 2, y - h / 2
    shape = ENTITY_STYLES.get(node["kind"], ENTITY_STYLES["other"])["shape"]
    common = f'fill="{fill}" stroke="#334155" stroke-width="2"'
    if shape == "ellipse":
        return f'<ellipse cx="{_fmt(x)}" cy="{_fmt(y)}" rx="{_fmt(w / 2)}" ry="{_fmt(h / 2)}" {common}/>'
    if shape == "double_ellipse":
        return f'<ellipse cx="{_fmt(x)}" cy="{_fmt(y)}" rx="{_fmt(w / 2)}" ry="{_fmt(h / 2)}" {common}/><ellipse cx="{_fmt(x)}" cy="{_fmt(y)}" rx="{_fmt(w / 2 - 8)}" ry="{_fmt(h / 2 - 8)}" fill="none" stroke="#64748b"/>'
    if shape == "parallelogram":
        slant = min(22, w * 0.18)
        points = [(left + slant, top), (left + w, top), (left + w - slant, top + h), (left, top + h)]
    elif shape == "hexagon":
        bevel = min(24, w * 0.22)
        points = [(left + bevel, top), (left + w - bevel, top), (left + w, y), (left + w - bevel, top + h), (left + bevel, top + h), (left, y)]
    elif shape == "diamond":
        points = [(x, top), (left + w, y), (x, top + h), (left, y)]
    else:
        radius = min(18, h / 4, w / 8) if shape == "rounded_rectangle" else 3
        return f'<rect x="{_fmt(left)}" y="{_fmt(top)}" width="{_fmt(w)}" height="{_fmt(h)}" rx="{radius}" {common}/>'
    return f'<polygon points="{" ".join(f"{_fmt(a)},{_fmt(b)}" for a, b in points)}" {common}/>'


def _defs() -> str:
    return """<defs>
  <marker id="arrow" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="8" markerHeight="8" orient="auto" markerUnits="strokeWidth"><path d="M 1 1 L 11 6 L 1 11 z" fill="#2563eb"/></marker>
  <marker id="open-arrow" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="8" markerHeight="8" orient="auto" markerUnits="strokeWidth"><path d="M 1 1 L 11 6 L 1 11" fill="none" stroke="#0891b2" stroke-width="1.8"/></marker>
  <marker id="inhibition" viewBox="0 0 12 14" refX="10" refY="7" markerWidth="8" markerHeight="9" orient="auto" markerUnits="strokeWidth"><path d="M 10 1 L 10 13" stroke="#dc2626" stroke-width="2.2"/></marker>
  <marker id="diamond" viewBox="0 0 14 14" refX="12" refY="7" markerWidth="8" markerHeight="8" orient="auto" markerUnits="strokeWidth"><path d="M 1 7 L 7 1 L 13 7 L 7 13 z" fill="#fff7ed" stroke="#d97706" stroke-width="1.6"/></marker>
  <marker id="binding-dot" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse" markerUnits="strokeWidth"><circle cx="5" cy="5" r="3" fill="#7c3aed"/></marker>
</defs>"""


def _legend_svg(graph: dict[str, Any], layout: dict[str, Any], font: dict[str, Any]) -> str:
    legend = layout["legend"]
    x, y, w, h = legend["x"], legend["y"], legend["width"], legend["height"]
    parts = [f'<g id="layer-legend"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="#f8fafc" stroke="#94a3b8"/>', _text(x + 72, y + 28, ["Legend"], font, 20)]
    entity_kinds = list(dict.fromkeys(e.get("kind", "other") for e in graph.get("entities", [])))
    for index, kind in enumerate(entity_kinds):
        col, row = index % 3, index // 3
        ix, iy = x + 40 + col * (w / 3), y + 72 + row * 38
        node = {"x": ix + 18, "y": iy, "width": 36, "height": 25, "fill": "#ffffff", "kind": kind}
        parts.append(_node_shape(node))
        parts.append(_text(ix + 130, iy, [ENTITY_STYLES.get(kind, ENTITY_STYLES["other"])["label"]], font, 16))
    edge_kinds = list(dict.fromkeys(e.get("kind") for e in graph.get("edges", [])))
    edge_start_y = y + 75 + math.ceil(len(entity_kinds) / 3) * 38
    for index, kind in enumerate(edge_kinds):
        style = EDGE_STYLES[kind]
        col, row = index % 2, index // 2
        ix, iy = x + 45 + col * (w / 2), edge_start_y + row * 40
        attrs = f'stroke="{style["stroke"]}" stroke-width="{style["width"]}" fill="none"'
        if style["dash"]:
            attrs += f' stroke-dasharray="{style["dash"]}"'
        if style["marker_start"]:
            attrs += f' marker-start="url(#{style["marker_start"]})"'
        if style["marker_end"]:
            attrs += f' marker-end="url(#{style["marker_end"]})"'
        parts.append(f'<path d="M {ix} {iy} L {ix + 75} {iy}" {attrs}/>')
        parts.append(_text(ix + 205, iy, [style["label"]], font, 16))
    channel_y = edge_start_y + math.ceil(len(edge_kinds) / 2) * 40 + 5
    for index, channel in enumerate(legend["data_channels"]):
        label = channel.get("label", channel.get("data_field", channel.get("visual_channel")))
        encoding = channel.get("encoding", {})
        detail = ""
        if isinstance(encoding, dict):
            if "domain" in encoding:
                detail = f" domain={encoding['domain']}"
            if "mapping" in encoding:
                detail += f" categories={list(encoding['mapping'])}"
            if "missing" in encoding:
                detail += f"; missing={encoding['missing']}"
        parts.append(_text(x + w / 2, channel_y + index * 36, [f"{channel.get('visual_channel')}: {label}{detail}"], font, 15))
    parts.append("</g>")
    return "".join(parts)


def render_svg(graph: dict[str, Any], layout: dict[str, Any], font: dict[str, Any]) -> str:
    width, height = layout["canvas"]["width"], layout["canvas"]["height"]
    background = layout["canvas"]["background"]
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="figure-title figure-desc">',
        _defs(),
        f'<title id="figure-title">{escape(str(graph.get("title", "Biological mechanism")))}</title>',
        '<desc id="figure-desc">Evidence-bound editable biological mechanism diagram. Entity and edge identifiers correspond to entities.json and edges.json.</desc>',
        f'<metadata>case_id={escape(str(graph.get("case_id", "")))}; semantic_source=graph.json; editable_text=true</metadata>',
        f'<g id="layer-background"><rect x="0" y="0" width="{width}" height="{height}" fill="{quoteattr(background)[1:-1]}"/></g>',
        _text(width / 2, 45, [str(graph.get("title", "Biological mechanism"))], font, 29, css_class="title"),
        '<g id="layer-compartments">',
    ]
    for zone in layout["zones"]:
        if zone.get("role") == "main" and not zone.get("label"):
            continue
        color = ZONE_COLORS.get(zone.get("role"), "#f8fafc")
        parts.append(f'<g id="zone-{escape(str(zone["id"]))}" data-zone-role="{escape(str(zone.get("role")))}"><rect x="35" y="{_fmt(zone["y"])}" width="{width - 70}" height="{_fmt(zone["height"])}" rx="8" fill="{color}" stroke="#cbd5e1"/>')
        parts.append(_text(92, zone["y"] + 26, [str(zone.get("label", zone["id"]))], font, 17, css_class="compartment-label"))
        if zone.get("role") == "membrane":
            parts.append(f'<path d="M 35 {_fmt(zone["y"] + 12)} H {width - 35} M 35 {_fmt(zone["y"] + zone["height"] - 12)} H {width - 35}" stroke="#d6b656" stroke-width="3" fill="none"/>')
        parts.append("</g>")
    parts.append("</g><g id=\"layer-edges\">")
    for edge in graph.get("edges", []):
        eid = str(edge.get("id"))
        route = layout["edges"].get(eid)
        if not route:
            continue
        style = EDGE_STYLES[edge["kind"]]
        attrs = f'stroke="{style["stroke"]}" stroke-width="{_fmt(route["stroke_width"])}" fill="none" stroke-linecap="round" stroke-linejoin="round"'
        dash = "2 5" if edge.get("uncertain") else style["dash"]
        if dash:
            attrs += f' stroke-dasharray="{dash}"'
        if style["marker_start"]:
            attrs += f' marker-start="url(#{style["marker_start"]})"'
        if style["marker_end"]:
            attrs += f' marker-end="url(#{style["marker_end"]})"'
        parts.append(f'<g id="edge-group-{escape(eid)}" data-edge-id="{escape(eid)}" data-kind="{edge["kind"]}" data-src="{escape(str(edge.get("src")))}" data-dst="{escape(str(edge.get("dst")))}">')
        parts.append(f'<path id="edge-{escape(eid)}" d="{route["d"]}" {attrs}><title>{escape(eid)}: {escape(edge["kind"])}</title></path>')
        label = str(route.get("label") or "")
        if edge.get("uncertain"):
            label = (label + " " if label else "") + "?"
        if label:
            lx, ly = route["label_x"], route["label_y"]
            lw = text_width(label, font, 16) + 14
            parts.append(f'<rect x="{_fmt(lx - lw / 2)}" y="{_fmt(ly - 13)}" width="{_fmt(lw)}" height="25" rx="5" fill="#ffffff" fill-opacity="0.92"/>')
            parts.append(_text(lx, ly, [label], font, 16, css_class="edge-label"))
        parts.append("</g>")
    parts.append("</g><g id=\"layer-entities\">")
    for entity in graph.get("entities", []):
        eid = str(entity.get("id"))
        node = layout["entities"][eid]
        kind = entity.get("kind", "other")
        style = ENTITY_STYLES.get(kind, ENTITY_STYLES["other"])
        parts.append(f'<g id="entity-{escape(eid)}" data-entity-id="{escape(eid)}" data-kind="{escape(str(kind))}" data-compartment="{escape(str(entity.get("compartment", "")))}" data-transmembrane="{str(node["transmembrane"]).lower()}">')
        parts.append(_node_shape(node))
        parts.append(f'<title>{escape(str(entity.get("name", eid)))}; {escape(str(kind))}; compartment={escape(str(entity.get("compartment", "")))}</title>')
        parts.append(_text(node["x"], node["y"], node["lines"], font, 21, style["font_style"], "entity-label"))
        parts.append("</g>")
    parts.append("</g>")
    parts.append(_legend_svg(graph, layout, font))
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def encoding_report(graph: dict[str, Any], layout: dict[str, Any], encoder: DataEncoder) -> dict[str, Any]:
    legend = graph.get("legend_encoding", {})
    channels = legend.get("channels", []) if isinstance(legend, dict) else []
    notes = legend.get("notes", []) if isinstance(legend, dict) else []
    return {
        "channels": channels if isinstance(channels, list) else [],
        "actual_entity_styles": ENTITY_STYLES,
        "actual_edge_styles": EDGE_STYLES,
        "computed_marks": {
            "entities": {eid: {"fill": n["fill"], "width": n["width"], "height": n["height"], "shape": ENTITY_STYLES.get(n["kind"], ENTITY_STYLES["other"])["shape"]} for eid, n in layout["entities"].items()},
            "edges": {eid: {"stroke_width": e["stroke_width"], **EDGE_STYLES.get(e["kind"], {"label": "invalid semantic kind"})} for eid, e in layout["edges"].items()},
        },
        "data_map": encoder.data_map,
        "notes": notes,
    }

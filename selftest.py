#!/usr/bin/env python3
"""Executable synthetic regression suite; writes only to temporary directories."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from lib.caseio import compile_contract
from lib.common import read_json, sha256_file
from lib.contracts import materialize_aliases, resolve_contract
from lib.evidence import audit_graph_evidence
from lib.fonts import discover_font, font_check
from lib.renderer import layout_graph
from lib.source_edit import semantic_edit_checks
from lib.verify import layout_checks

ROOT = Path(__file__).resolve().parent
RUN = ROOT / "run.py"
ASSERTIONS = 0


def require(condition: bool, message: str) -> None:
    global ASSERTIONS
    ASSERTIONS += 1
    if not condition:
        raise AssertionError(message)


def invoke(arguments: list[str], timeout: int = 150) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run([sys.executable, str(RUN), *arguments], text=True, capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise AssertionError(f"command failed {proc.returncode}: {proc.stdout}\n{proc.stderr}")
    return proc


def result(path: Path) -> dict:
    return read_json(path / "result.json")


def common_arguments(case: Path, work: Path, out: Path) -> list[str]:
    return ["--case", str(case), "--task", str(case.parent / "task.md"), "--input-dir", str(case.parent), "--work", str(work), "--out", str(out)]


def test_contract() -> None:
    fields = compile_contract({"type": "object", "properties": {"optional": {"type": "string"}}, "required": []})
    require(len(fields) == 1 and fields[0]["required"] is False, "explicit empty required list was not preserved")
    fields = compile_contract([{"key": "a", "type": "array", "required": False}, {"key": "b", "type": "string", "required": True}])
    require([f["required"] for f in fields] == [False, True], "field-list optionality was not preserved")
    fields = compile_contract({"editable_source": "Path to editable SVG"})
    require(fields[0]["required"] is True, "plain contract fields should be required by default")
    fields = compile_contract({"evidence": {"type": "string", "filename": "evidence_table.json"}})
    values, _, aliases, _ = resolve_contract(fields, {"evidence": [{"claim": "x"}]}, {})
    require(values["evidence"] == "evidence_table.json", "file-valued canonical field was replaced by embedded data")
    require(aliases[0]["source"] == "evidence.json", "file-valued canonical field did not map to its sidecar")
    fields = compile_contract({"a": "Required by default", "b": {"type": "string", "required": False}})
    require([f["required"] for f in fields] == [True, False], "one optional sibling must not make other fields optional")
    fields = compile_contract({"format": {"type": "string", "enum": ["svg"]}})
    _, _, _, constraint_checks = resolve_contract(fields, {}, {"format": "png"})
    require(any(c["result"] == "fail" for c in constraint_checks), "enum constraint was not enforced")
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory)
        (out / "evidence.json").write_text("[]\n")
        for protected in ("result.json", "requirements.json", "coverage.json", "uncertainty.json"):
            try:
                materialize_aliases([{"source": "evidence.json", "target": protected}], out)
                collision_blocked = False
            except ValueError:
                collision_blocked = True
            require(collision_blocked, f"alias was allowed to overwrite {protected}")


def test_create(tmp: Path) -> None:
    case = ROOT / "examples/create/case.json"
    work, out = tmp / "create-work", tmp / "create-out"
    invoke(["prepare", *common_arguments(case, work, out)])
    draft = read_json(work / "graph.draft.json")
    require(draft["_review"]["scientific"] is False, "prepare draft must remain unreviewed")
    sources = read_json(work / "source_index.json")
    reviewed = read_json(ROOT / "examples/reviewed_graph.json")
    claimless = copy.deepcopy(reviewed)
    for collection in ("entities", "edges"):
        for item in claimless[collection]:
            for evidence in item["evidence"]:
                evidence.pop("claim", None)
    _, claimless_checks = audit_graph_evidence(claimless, sources)
    require(any(c["result"] == "fail" for c in claimless_checks), "claim-less evidence was accepted")
    bad_locator = copy.deepcopy(reviewed)
    for collection in ("entities", "edges"):
        for item in bad_locator[collection]:
            for evidence in item["evidence"]:
                evidence["section"] = "/definitely/not/the/quote/location"
    _, locator_checks = audit_graph_evidence(bad_locator, sources)
    require(any(c["result"] == "fail" for c in locator_checks), "invalid section locator fell back to whole-document search")
    fractional = copy.deepcopy(reviewed)
    fractional["entities"][0]["evidence"][0].pop("section", None)
    fractional["entities"][0]["evidence"][0]["page"] = 1.75
    _, fractional_checks = audit_graph_evidence(fractional, sources)
    require(any(c["result"] == "fail" for c in fractional_checks), "fractional page locator was silently truncated")
    numeric = copy.deepcopy(reviewed)
    numeric["entities"][0]["untracked_metric"] = 0.5
    numeric["legend_encoding"]["channels"].append({"visual_channel": "node.fill", "data_field": "entities[].untracked_metric", "encoding": {"domain": [0, 1], "colors": ["#ffffff", "#000000"]}})
    _, numeric_checks = audit_graph_evidence(numeric, sources)
    require(any(c["check"].startswith("numeric provenance: entity:egf.untracked_metric") and c["result"] == "fail" for c in numeric_checks), "custom numeric channel bypassed provenance audit")
    preview_graph = read_json(ROOT / "examples/reviewed_graph.json")
    preview_graph["_review"]["visual"] = False
    preview_path = tmp / "preview-graph.json"
    preview_path.write_text(json.dumps(preview_graph))
    invoke(["build", *common_arguments(case, work, out), "--graph", str(preview_path)])
    require(result(out)["case_status"] == "incomplete", "unreviewed visual render must remain incomplete")
    require((out / "figure.png").is_file(), "first visual-review build must still create a real preview")
    args = ["build", *common_arguments(case, work, out), "--graph", str(ROOT / "examples/reviewed_graph.json")]
    invoke(args)
    first = result(out)
    require(first["case_status"] == "complete", f"create fixture incomplete: {first['case_status']}")
    require(first["parse"]["status"] == "ok", "create parse status should be ok")
    require(first["editable_source"] == "mechanism.svg", "named SVG contract was not mapped")
    require(first["entities_path"] == "entity_table.json", "named JSON contract was not mapped")
    require(sha256_file(out / "figure.svg") == sha256_file(out / "mechanism.svg"), "SVG alias differs")
    require(sha256_file(out / "entities.json") == sha256_file(out / "entity_table.json"), "entity alias differs")
    require(first["verification_path"] == "checks.json", "clean-build verification_path was not mapped")
    require(sha256_file(out / "verification.json") == sha256_file(out / "checks.json"), "final verification alias is stale")
    require(first["optional_note"] is None, "optional field should remain empty without blocking")
    require(len(first["evidence"]) == 20 and all(e["match"] == "exact" for e in first["evidence"]), "evidence recovery incomplete")
    svg = (out / "figure.svg").read_text()
    require("<image" not in svg and 'font-style="italic"' in svg, "SVG must retain editable text and italic gene labels")
    require((out / "figure.pdf").read_bytes()[:5] == b"%PDF-", "invalid PDF")
    require((out / "figure.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", "invalid PNG")
    verification = read_json(out / "verification.json")
    require(verification["failed"] == 0, "create verification has failures")
    svg_hash = sha256_file(out / "figure.svg")
    invoke(args)
    require(sha256_file(out / "figure.svg") == svg_hash, "repeat build changed SVG geometry/content")
    require(result(out)["case_status"] == "complete", "repeat build did not remain complete")
    invoke(["build", *common_arguments(case, work, out), "--graph", str(work / "does-not-exist.json")])
    require(result(out)["case_status"] == "incomplete", "missing graph after success should be incomplete")
    require(not (out / "figure.svg").exists() and not (out / "mechanism.svg").exists(), "early failure retained stale figures")
    require(read_json(out / "manifest.json")["status"] == "incomplete", "early failure retained a stale complete manifest")


def test_missing_and_malformed(tmp: Path) -> None:
    missing_dir = tmp / "missing-input"
    missing_dir.mkdir()
    (missing_dir / "case.json").write_text('{"output_contract": {"editable_source": "Path to SVG"}}\n')
    (missing_dir / "task.md").write_text("Synthetic missing-identifier fixture.\n")
    work, out = tmp / "missing-work", tmp / "missing-out"
    invoke(["prepare", *common_arguments(missing_dir / "case.json", work, out)])
    require(result(out)["case_status"] == "blocked", "missing case_id must block")
    invoke(["build", *common_arguments(missing_dir / "case.json", work, out)])
    require(result(out)["case_status"] == "blocked", "missing input must remain blocked without graph")
    case = ROOT / "examples/create/case.json"
    bad_graph = read_json(ROOT / "examples/reviewed_graph.json")
    bad_graph["edges"][0]["kind"] = "unknown"
    bad_graph["legend_encoding"] = None
    bad_graph["canvas"] = None
    bad_path = tmp / "bad-graph.json"
    bad_path.write_text(json.dumps(bad_graph))
    bad_out, bad_work = tmp / "bad-out", tmp / "bad-work"
    invoke(["build", *common_arguments(case, bad_work, bad_out), "--graph", str(bad_path)])
    require(result(bad_out)["case_status"] == "incomplete", "invalid relation must be incomplete, never complete")
    require(any(c["result"] == "fail" for c in read_json(bad_out / "verification.json")["checks"]), "invalid relation lacks failed check")
    malformed_result = result(bad_out)
    require(malformed_result["case_id"] == "synthetic-pathway-example" and all(k in malformed_result for k in ("editable_source", "exports", "entities_path", "optional_note")), "failure envelope lost case identity or contract keys")


def test_layout_and_font() -> None:
    graph = {
        "case_id": "layout-probe", "title": "Membrane layout probe", "mode": "create", "canvas": {"width": 1100, "height": 700},
        "zones": [{"id": "membrane", "label": "Membrane", "role": "membrane"}],
        "entities": [{"id": f"e{i}", "name": f"R{i}", "kind": "protein", "compartment": "membrane", "transmembrane": True} for i in range(5)],
        "edges": [], "legend_encoding": {"channels": []},
    }
    layout, _ = layout_graph(graph, discover_font("Membrane layout probe R0 R1 R2 R3 R4"))
    checks = layout_checks(graph, layout)
    require(not any(c["check"] == "node overlap" and c["result"] == "fail" for c in checks), "five membrane entities were forced into overlapping rows")
    require(len({round(node["x"], 2) for node in layout["entities"].values()}) == 5, "membrane entities do not have distinct columns")
    warning = font_check({"family": "Probe", "path": "/tmp/probe.ttf", "missing_glyphs": "", "font_tools_available": False})
    require(warning["result"] == "warn", "unavailable fontTools was misreported as measured missing glyphs")


def edit_graph(source_ids: list[str]) -> dict:
    evidence = [{"source": "source.md", "section": "receptor statement", "claim": "EGF binds transmembrane EGFR", "quote": "Extracellular EGF binds the transmembrane EGFR at the plasma membrane."}]
    return {
        "case_id": "synthetic-edit-example", "title": "Synthetic receptor edit fixture", "mode": "edit",
        "base_svg": "base.svg", "title_svg_id": "visible-title",
        "zones": [{"id": "extracellular", "label": "Extracellular", "role": "extracellular", "label_svg_id": "extracellular-label"}, {"id": "membrane", "label": "Plasma membrane", "role": "membrane", "svg_id": "membrane", "label_svg_id": "membrane-label"}],
        "entities": [
            {"id": "egf", "name": "EGF", "kind": "protein", "compartment": "extracellular", "svg_id": "ligand", "label_svg_id": "ligand-label", "evidence": evidence},
            {"id": "egfr", "name": "EGFR", "kind": "protein", "compartment": "membrane", "transmembrane": True, "svg_id": "receptor", "label_svg_id": "receptor-label", "evidence": evidence},
        ],
        "edges": [{"id": "binding", "src": "egf", "dst": "egfr", "kind": "bind", "label": "binding", "svg_id": "edge-old", "label_svg_id": "edge-label", "evidence": evidence}],
        "edits": [
            {"op": "set_text", "id": "ligand-label", "text": "EGF"},
            {"op": "set_text", "id": "receptor-label", "text": "EGFR"},
            {"op": "set_text", "id": "edge-label", "text": "binding"},
            {"op": "set_attribute", "id": "edge-old", "name": "stroke", "value": "#7c3aed"},
            {"op": "set_attribute", "id": "edge-old", "name": "marker-start", "value": "url(#binding-dot)"},
            {"op": "set_attribute", "id": "edge-old", "name": "marker-end", "value": "url(#binding-dot)"},
            {"op": "set_attribute", "id": "edge-old", "name": "d", "value": "M 245 133 L 326 190"},
            {"op": "set_text", "id": "legend-edge", "text": "Binding (non-directed)"},
            {"op": "set_attribute", "id": "ligand", "name": "data-entity-id", "value": "egf"},
            {"op": "set_attribute", "id": "ligand", "name": "data-kind", "value": "protein"},
            {"op": "set_attribute", "id": "ligand", "name": "data-compartment", "value": "extracellular"},
            {"op": "set_attribute", "id": "receptor", "name": "data-entity-id", "value": "egfr"},
            {"op": "set_attribute", "id": "receptor", "name": "data-kind", "value": "protein"},
            {"op": "set_attribute", "id": "receptor", "name": "data-compartment", "value": "membrane"},
            {"op": "set_attribute", "id": "receptor", "name": "data-transmembrane", "value": "true"},
            {"op": "set_attribute", "id": "edge-old", "name": "data-edge-id", "value": "binding"},
            {"op": "set_attribute", "id": "edge-old", "name": "data-kind", "value": "bind"},
            {"op": "set_attribute", "id": "edge-old", "name": "data-src", "value": "egf"},
            {"op": "set_attribute", "id": "edge-old", "name": "data-dst", "value": "egfr"},
        ],
        "requirements": [{"id": "edit", "text": "Change ligand/receptor labels and activation styling to source-supported binding while preserving unrelated content.", "status": "represented", "entity_ids": ["egf", "egfr"], "edge_ids": ["binding"]}],
        "legend_encoding": {"channels": [{"visual_channel": "edge.stroke_dash_and_terminal", "data_field": "edges[].kind", "encoding": "semantic_edge_styles", "label": "Interaction type"}], "svg_ids": {"entity:protein": "legend-protein", "edge:bind": "legend-edge"}},
        "svg_inventory": {"ignored": [{"id": "legend-title", "reason": "Neutral heading with no biological or data semantics"}]},
        "source_review": {sid: {"status": "reviewed", "reason": "Synthetic source and original SVG inspected"} for sid in source_ids},
        "_review": {"scientific": True, "visual": True, "notes": "Synthetic before/after images compared"},
        "contract_values": {}, "uncertainty": [], "missing_information": [], "change_log": [],
    }


def test_source_edit(tmp: Path) -> None:
    case_dir = tmp / "edit-input"
    case_dir.mkdir()
    shutil.copyfile(ROOT / "examples/edit_source.txt", case_dir / "base.svg")
    shutil.copyfile(ROOT / "examples/create/source.md", case_dir / "source.md")
    (case_dir / "task.md").write_text("Synthetic edit only: replace Old ligand with EGF, Receptor with EGFR, and activation styling with binding; preserve every unrelated element.\n")
    (case_dir / "case.json").write_text(json.dumps({"case_id": "synthetic-edit-example", "sources": ["base.svg", "source.md"], "output_contract": {"editable_source": "Path to edited SVG", "exports": "Rendered exports"}}))
    work, out = tmp / "edit-work", tmp / "edit-out"
    case = case_dir / "case.json"
    invoke(["prepare", *common_arguments(case, work, out)])
    sources = read_json(work / "source_index.json")
    graph_path = tmp / "edit-graph.json"
    graph_path.write_text(json.dumps(edit_graph([s["source_id"] for s in sources])))
    original_hash = sha256_file(case_dir / "base.svg")
    invoke(["build", *common_arguments(case, work, out), "--graph", str(graph_path)])
    require(result(out)["case_status"] == "complete", f"source edit incomplete: {[c for c in read_json(out / 'verification.json')['checks'] if c['result'] == 'fail']}")
    require(sha256_file(case_dir / "base.svg") == original_hash, "input SVG was mutated")
    require(sha256_file(case_dir / "base.svg") == sha256_file(out / "source_original.svg"), "original source copy differs")
    report = read_json(out / "edit_report.json")
    require(report["unrelated_content_preserved"] is True, "unrelated XML content changed")
    require(len(report["operations"]) == 19 and all(o["status"] == "applied" for o in report["operations"]), "not all edits applied")
    edited = (out / "figure.svg").read_text()
    require("Old ligand" not in edited and ">EGF</text>" in edited, "text edit did not take effect")
    require('id="membrane"' in edited and 'id="background"' in edited, "unrelated IDs disappeared")
    inline_path = tmp / "inline-override.svg"
    inline_path.write_text(edited.replace('id="edge-old"', 'id="edge-old" style="stroke:#2563eb;marker-end:url(#arrow)"', 1))
    inline_checks = semantic_edit_checks(read_json(graph_path), inline_path)
    require(any(c["check"] == "edit edge visual semantics: binding" and c["result"] == "fail" for c in inline_checks), "inline CSS overrode certified binding semantics")
    bad_graph = read_json(graph_path)
    bad_graph["edits"] = bad_graph["edits"][:2]
    bad_path = tmp / "edit-labels-only.json"
    bad_path.write_text(json.dumps(bad_graph))
    bad_out, bad_work = tmp / "edit-bad-out", tmp / "edit-bad-work"
    invoke(["build", *common_arguments(case, bad_work, bad_out), "--graph", str(bad_path)])
    require(result(bad_out)["case_status"] == "incomplete", "labels-only edit must not complete with stale activation semantics")
    bad_checks = read_json(bad_out / "verification.json")["checks"]
    require(any(c["check"] == "edit edge visual semantics: binding" and c["result"] == "fail" for c in bad_checks), "stale activation styling was not detected")
    omitted = read_json(graph_path)
    omitted["edges"] = []
    omitted["requirements"][0]["edge_ids"] = []
    omitted["legend_encoding"]["svg_ids"].pop("edge:bind", None)
    omitted["edits"] = [op for op in omitted["edits"] if op.get("id") in {"ligand-label", "receptor-label", "ligand", "receptor"}]
    omitted_path = tmp / "edit-omitted-edge.json"
    omitted_path.write_text(json.dumps(omitted))
    omitted_out, omitted_work = tmp / "edit-omitted-out", tmp / "edit-omitted-work"
    invoke(["build", *common_arguments(case, omitted_work, omitted_out), "--graph", str(omitted_path)])
    require(result(omitted_out)["case_status"] == "incomplete", "omitting a stale SVG edge must not complete")
    omitted_checks = read_json(omitted_out / "verification.json")["checks"]
    require(any(c["check"] == "edit source inventory" and c["result"] == "fail" for c in omitted_checks), "unaccounted original SVG IDs were not detected")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pathway-skill-selftest-") as directory:
        tmp = Path(directory)
        test_contract()
        test_create(tmp)
        test_missing_and_malformed(tmp)
        test_layout_and_font()
        test_source_edit(tmp)
    print(json.dumps({"status": "pass", "assertions": ASSERTIONS, "scope": "synthetic software fixtures only; no formal cases or benchmark scores"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

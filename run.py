#!/usr/bin/env python3
"""Prepare, build and verify one evidence-bound biological pathway case."""
from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent
if str(SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(SKILL_DIR))

from lib.caseio import compile_contract, discover_sources, embedded_graph, load_case, output_contract, reading_packet
from lib.common import artifact_record, check, read_json, sha256_file, utc_now, write_json, write_text
from lib.contracts import materialize_aliases, resolve_contract, validate_contract_files
from lib.evidence import audit_graph_evidence, source_review_checks
from lib.exporter import export_figure, runtime_probe
from lib.fonts import discover_font, font_check
from lib.renderer import DataEncoder, encoding_report, layout_graph, render_svg
from lib.source_edit import apply_edits, resolve_base_svg, semantic_edit_checks, semantic_inventory_checks
from lib.verify import graph_checks, layout_checks, requirement_checks


def _args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--case", required=True, help="Actual case.json")
    parser.add_argument("--task", help="Actual task.md; defaults beside case.json")
    parser.add_argument("--input-dir", help="Input material root; defaults to case directory")
    parser.add_argument("--work", default="/app/work", help="Case work directory")
    parser.add_argument("--out", required=True, help="Final case output directory")
    parser.add_argument("--graph", help="Reviewed graph.json; build defaults to WORK/graph.json")


def _load_template() -> dict[str, Any]:
    return read_json(SKILL_DIR / "templates" / "pathway.json")


def _case_id(case: dict[str, Any]) -> str:
    value = case.get("case_id", case.get("id", "unknown_case"))
    return str(value) if value else "unknown_case"


def _base_result(case: dict[str, Any], fields: list[dict[str, Any]], missing: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "case_id": _case_id(case),
        "parse": {"status": "failed" if any(m["field"] == "case_json" for m in missing) else "ok", "notes": notes},
        "case_status": "blocked" if missing else "incomplete",
        "status": "blocked" if missing else "incomplete",
        "artifact": {"editable_source": None, "exports": [], "preview": None},
        "evidence": [], "sources": [], "verification": [], "uncertainty": [],
        "change_log": [], "missing_information": copy.deepcopy(missing),
        "requirements": [], "coverage": [],
    }
    if "case_version" in case:
        result["case_version"] = case["case_version"]
    for field in fields:
        result.setdefault(field["name"], None)
    return result


def _write_prepare_outputs(case: dict[str, Any], task: str, fields: list[dict[str, Any]], sources: list[dict[str, Any]], work: Path, out: Path) -> dict[str, Any]:
    write_json(work / "source_index.json", sources)
    write_json(out / "sources.json", sources)
    write_text(work / "reading_packet.md", reading_packet(task, case, fields, sources))
    draft = embedded_graph(case, sources) or _load_template()
    draft["case_id"] = _case_id(case)
    draft["_review"] = {"scientific": False, "visual": False, "notes": "Draft only; compare against original scientific sources and rendered output."}
    review = draft.get("source_review") if isinstance(draft.get("source_review"), dict) else {}
    draft["source_review"] = {s["source_id"]: review.get(s["source_id"], {"status": "pending", "reason": "not yet reviewed"}) for s in sources}
    if not draft.get("requirements"):
        draft["requirements"] = [{"id": "req-task", "text": task or "Task text unavailable", "status": "missing", "note": "Draft placeholder: decompose the actual task and replace this entry."}]
    write_json(work / "graph.draft.json", draft)
    return draft


def prepare(options: argparse.Namespace) -> int:
    case_path = Path(options.case).resolve()
    work, out = Path(options.work).resolve(), Path(options.out).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    _clear_previous_outputs(out)
    write_json(out / "probe.json", runtime_probe())
    case, task, missing, notes = load_case(case_path, Path(options.task).resolve() if options.task else None)
    fields = compile_contract(output_contract(case))
    result = _base_result(case, fields, missing, notes)
    write_json(out / "result.json", result)
    sources = discover_sources(case, case_path, options.input_dir, work)
    result["sources"] = sources
    for source in sources:
        if source.get("extraction_status") == "missing":
            result["missing_information"].append({"field": "source:" + source["source_id"], "reason": source.get("path", "missing")})
    if len(result["missing_information"]) > len(missing):
        result["case_status"] = result["status"] = "blocked"
    result["parse"]["status"] = "partial" if any(s.get("extraction_status") not in {"ok"} for s in sources) else result["parse"]["status"]
    _write_prepare_outputs(case, task, fields, sources, work, out)
    result["verification"] = [
        check("input inventory", "pass" if sources else "fail", f"sources={len(sources)}"),
        check("early result checkpoint", "pass", "result.json, probe.json, source index, reading packet and unreviewed graph draft written"),
        check("scientific graph review", "fail", "draft is not a deliverable; Agent must write WORK/graph.json"),
    ]
    write_json(out / "result.json", result)
    print(json.dumps({"phase": "prepare", "case_id": _case_id(case), "sources": len(sources), "draft": str(work / "graph.draft.json"), "status": result["case_status"]}, ensure_ascii=False))
    return 0


def _clear_previous_outputs(out: Path) -> None:
    """Remove only prior generated case artifacts, retaining early input reports."""
    keep = {"probe.json", "result.json", "sources.json"}
    candidates = {p for p in out.iterdir() if p.is_file()}
    manifest = out / "manifest.json"
    if manifest.is_file():
        try:
            for record in read_json(manifest).get("artifacts", []):
                if isinstance(record, dict) and isinstance(record.get("path"), str):
                    candidate = (out / record["path"]).resolve()
                    if candidate.is_file() and out.resolve() in candidate.parents:
                        candidates.add(candidate)
        except Exception:
            pass
    for path in candidates:
        if path.name not in keep:
            path.unlink()
    for directory in sorted((p for p in out.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            directory.rmdir()
        except OSError:
            pass


def _copy_stage(stage: Path, out: Path, name: str, required: bool = False) -> bool:
    source = stage / name
    target = out / name
    if source.is_file() and source.stat().st_size > 0:
        shutil.copyfile(source, target)
        return True
    if target.exists():
        target.unlink()
    return not required


def _graph_text(graph: dict[str, Any]) -> str:
    values = [str(graph.get("title", ""))]
    for collection in ("zones", "entities", "edges"):
        for item in graph.get(collection, []) if isinstance(graph.get(collection), list) else []:
            if isinstance(item, dict):
                values.extend(str(item.get(k, "")) for k in ("label", "name"))
    return " ".join(values)


def _items(graph: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = graph.get(key, [])
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _channels(graph: dict[str, Any]) -> list[Any]:
    legend = graph.get("legend_encoding", {})
    channels = legend.get("channels", []) if isinstance(legend, dict) else []
    return channels if isinstance(channels, list) else []


def _semantic_entities(graph: dict[str, Any], layout: dict[str, Any] | None) -> list[dict[str, Any]]:
    answer = []
    for entity in _items(graph, "entities"):
        item = copy.deepcopy(entity)
        if layout and entity.get("id") in layout.get("entities", {}):
            item["geometry"] = layout["entities"][entity["id"]]
        answer.append(item)
    return answer


def _semantic_edges(graph: dict[str, Any], layout: dict[str, Any] | None) -> list[dict[str, Any]]:
    answer = []
    for edge in _items(graph, "edges"):
        item = copy.deepcopy(edge)
        if layout and edge.get("id") in layout.get("edges", {}):
            route = layout["edges"][edge["id"]]
            item["geometry"] = {k: route[k] for k in ("d", "label_x", "label_y", "stroke_width", "collisions")}
        answer.append(item)
    return answer


def _edit_encoding(graph: dict[str, Any]) -> dict[str, Any]:
    encoder = DataEncoder(graph)
    for entity in _items(graph, "entities"):
        encoder.fill(entity)
        encoder.node_scale(entity)
    for edge in _items(graph, "edges"):
        encoder.edge_width(edge)
    return {
        "mode": "edit",
        "channels": _channels(graph),
        "data_map": encoder.data_map,
        "notes": ["Post-edit semantic encoding; actual preserved SVG marks must be inspected in figure.png and confirmed by _review.visual."],
    }


def build(options: argparse.Namespace) -> int:
    case_path = Path(options.case).resolve()
    work, out = Path(options.work).resolve(), Path(options.out).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    _clear_previous_outputs(out)
    write_json(out / "probe.json", runtime_probe())
    case, task, load_missing, notes = load_case(case_path, Path(options.task).resolve() if options.task else None)
    fields = compile_contract(output_contract(case))
    early = _base_result(case, fields, load_missing, notes)
    write_json(out / "result.json", early)
    sources = discover_sources(case, case_path, options.input_dir, work)
    write_json(out / "sources.json", sources)
    write_json(work / "source_index.json", sources)
    graph_path = Path(options.graph).resolve() if options.graph else work / "graph.json"
    checks: list[dict[str, Any]] = []
    graph: dict[str, Any] = {}
    if not graph_path.is_file():
        checks.append(check("reviewed graph.json", "fail", f"missing: {graph_path}; copy and review graph.draft.json first"))
        return _finalize_failure(case, fields, sources, checks, load_missing, notes, out, "incomplete")
    try:
        graph = read_json(graph_path)
        if not isinstance(graph, dict):
            raise ValueError("graph JSON root must be an object")
    except Exception as exc:
        checks.append(check("reviewed graph.json", "fail", str(exc)))
        return _finalize_failure(case, fields, sources, checks, load_missing, notes, out, "incomplete")
    # Known outputs from previous runs are never accepted as current evidence.
    for name in ("figure.svg", "figure.pdf", "figure.png", "source_original.svg"):
        target = out / name
        if target.exists():
            target.unlink()
    run_root = work / "runs"
    run_root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="build-", dir=run_root))
    mode = graph.get("mode", "create")
    layout = None
    edit_report = None
    try:
        font = discover_font(_graph_text(graph))
        write_json(out / "font_report.json", font)
        if mode == "edit":
            base = resolve_base_svg(graph.get("base_svg", ""), sources)
            svg_text, edit_report = apply_edits(base, graph.get("edits", []))
            write_text(stage / "figure.svg", svg_text)
            shutil.copyfile(base, stage / "source_original.svg")
            write_json(stage / "edit_report.json", edit_report)
            checks.append(check("source-preserving SVG edit", "pass" if edit_report.get("unrelated_content_preserved") else "fail", f"operations={len(edit_report.get('operations', []))}; unrelated canonical tree compared with and without IDs"))
        else:
            layout, encoder = layout_graph(graph, font)
            svg_text = render_svg(graph, layout, font)
            write_text(stage / "figure.svg", svg_text)
            write_json(stage / "layout.json", layout)
        _copy_stage(stage, out, "figure.svg", required=True)
        if mode == "edit":
            _copy_stage(stage, out, "source_original.svg")
        expected = [str(e.get("name", "")) for e in graph.get("entities", [])] + [str(z.get("label", "")) for z in graph.get("zones", [])] + [str(e.get("label", "")) for e in graph.get("edges", []) if e.get("label")] + [str(graph.get("title", ""))]
        export_report = export_figure(stage / "figure.svg", stage, work, [x for x in expected if x], dpi=200)
        write_json(stage / "export_report.json", export_report)
        _copy_stage(stage, out, "figure.pdf")
        _copy_stage(stage, out, "figure.png")
        _copy_stage(stage, out, "export_report.json")
        checks.extend(export_report["checks"])
    except Exception as exc:
        export_report = {"source_svg_sha256": sha256_file(stage / "figure.svg") if (stage / "figure.svg").is_file() else None, "error": str(exc), "checks": []}
        write_json(out / "export_report.json", export_report)
        checks.append(check("render or export", "fail", f"{type(exc).__name__}: {exc}"))
    checks.extend(graph_checks(graph, _case_id(case)))
    if mode == "edit" and (out / "figure.svg").is_file():
        checks.extend(semantic_edit_checks(graph, out / "figure.svg"))
        if (out / "source_original.svg").is_file():
            checks.extend(semantic_inventory_checks(graph, out / "source_original.svg", out / "figure.svg"))
    req_checks, coverage = requirement_checks(graph)
    checks.extend(req_checks)
    resolved_evidence, evidence_checks = audit_graph_evidence(graph, sources)
    checks.extend(evidence_checks)
    checks.extend(source_review_checks(graph, sources))
    if 'font' in locals():
        checks.append(font_check(font))
    if layout is not None:
        checks.extend(layout_checks(graph, layout))
    entities = _semantic_entities(graph, layout)
    edges = _semantic_edges(graph, layout)
    if mode == "edit":
        legend = _edit_encoding(graph)
        data_map = legend["data_map"]
    elif layout is not None:
        legend = encoding_report(graph, layout, encoder)
        data_map = encoder.data_map
    else:
        legend = {"mode": "create", "channels": _channels(graph), "data_map": [], "notes": ["Layout/rendering failed; no visual encoding was certified."]}
        data_map = []
    changes = copy.deepcopy(graph.get("change_log", [])) if isinstance(graph.get("change_log"), list) else []
    changes.append({"file": "figure.svg", "change": "targeted source edit" if mode == "edit" else "generated from reviewed graph.json", "reason": "current case source material", "graph_sha256": sha256_file(graph_path)})
    uncertainty = graph.get("uncertainty", []) if isinstance(graph.get("uncertainty"), list) else []
    sidecars = {
        "entities.json": entities, "edges.json": edges, "evidence.json": resolved_evidence,
        "legend_encoding.json": legend, "data_map.json": data_map,
        "requirements.json": graph.get("requirements", []), "coverage.json": coverage,
        "change_log.json": changes, "uncertainty.json": uncertainty,
    }
    if edit_report is not None:
        sidecars["edit_report.json"] = edit_report
    for name, value in sidecars.items():
        write_json(out / name, value)
    artifact = {
        "editable_source": "figure.svg" if (out / "figure.svg").is_file() else None,
        "exports": [name for name in ("figure.pdf", "figure.png") if (out / name).is_file()],
        "preview": "figure.png" if (out / "figure.png").is_file() else None,
        "semantic_tables": ["entities.json", "edges.json", "legend_encoding.json", "evidence.json"],
    }
    if mode == "edit" and (out / "source_original.svg").is_file():
        artifact["source_original"] = "source_original.svg"
        artifact["edit_report"] = "edit_report.json"
    all_missing = copy.deepcopy(load_missing)
    for source in sources:
        if source.get("extraction_status") == "missing":
            all_missing.append({"field": "source:" + source["source_id"], "reason": source.get("path", "missing")})
    if isinstance(graph.get("missing_information"), list):
        all_missing.extend(graph["missing_information"])
    canonical: dict[str, Any] = {
        "case_id": _case_id(case), "parse": {"status": "partial" if any(s.get("extraction_status") != "ok" for s in sources) else "ok", "notes": notes},
        "case_status": "incomplete", "status": "incomplete", "artifact": artifact,
        "entities": entities, "edges": edges, "evidence": resolved_evidence, "sources": sources,
        "verification": checks, "uncertainty": uncertainty, "change_log": changes,
        "missing_information": all_missing, "requirements": graph.get("requirements", []), "coverage": coverage,
        "edit_report": edit_report, "export_report": export_report, "data_map": data_map, "legend_encoding": legend,
    }
    if "case_version" in case:
        canonical["case_version"] = case["case_version"]
    contract_values, contract_missing, aliases, contract_checks = resolve_contract(fields, canonical, graph.get("contract_values", {}))
    all_missing.extend(contract_missing)
    checks.extend(contract_checks)
    # A provisional file makes verification_path valid on a clean first build;
    # final bytes are refreshed before the last alias synchronization.
    write_json(out / "verification.json", {"status": "provisional", "checks": checks})
    try:
        alias_records = materialize_aliases(aliases, out)
        checks.append(check("named contract artifact copies", "pass" if all(a.get("bytes_identical") for a in alias_records) else "fail", json.dumps(alias_records, ensure_ascii=False)))
    except Exception as exc:
        alias_records = []
        checks.append(check("named contract artifact copies", "fail", str(exc)))
    checks.extend(validate_contract_files(fields, contract_values, out))
    blocked = bool(load_missing) or any(s.get("extraction_status") == "missing" for s in sources)
    failed_checks = [c for c in checks if c.get("result") == "fail"]
    status = "blocked" if blocked else ("complete" if not failed_checks and not all_missing else "incomplete")
    canonical["case_status"] = canonical["status"] = status
    canonical["verification"] = checks
    canonical["missing_information"] = all_missing
    # Refresh only mutable canonical envelope fields; file-valued contract fields remain paths.
    for name in ("case_status", "status", "verification", "missing_information"):
        if name in contract_values:
            contract_values[name] = canonical[name]
    summary = {
        "status": status,
        "passed": sum(c.get("result") == "pass" for c in checks),
        "warnings": sum(c.get("result") == "warn" for c in checks),
        "failed": len(failed_checks),
        "checks": checks,
        "named_artifacts": alias_records,
        "visual_review_required_for_any_change": True,
    }
    write_json(out / "verification.json", summary)
    result = dict(canonical)
    result.update(contract_values)
    result["case_id"] = _case_id(case)
    result["case_status"] = result["status"] = status
    result["generated_at"] = utc_now()
    write_json(out / "result.json", result)
    # Refresh JSON aliases only after final verification/result bytes exist; no status mutation follows.
    if aliases:
        try:
            materialize_aliases(aliases, out)
        except Exception:
            pass
    manifest = {
        "case_id": _case_id(case), "status": status,
        "graph_sha256": sha256_file(graph_path),
        "figure_svg_sha256": sha256_file(out / "figure.svg") if (out / "figure.svg").is_file() else None,
        "artifacts": [artifact_record(p, out) for p in sorted(out.rglob("*")) if p.is_file() and p.name != "manifest.json"],
    }
    write_json(out / "manifest.json", manifest)
    print(json.dumps({"phase": "build", "case_id": _case_id(case), "status": status, "passed": summary["passed"], "warnings": summary["warnings"], "failed": summary["failed"], "output": str(out)}, ensure_ascii=False))
    return 0


def _finalize_failure(case: dict[str, Any], fields: list[dict[str, Any]], sources: list[dict[str, Any]], checks: list[dict[str, Any]], missing: list[dict[str, Any]], notes: list[str], out: Path, status: str) -> int:
    if missing or any(s.get("extraction_status") == "missing" for s in sources):
        status = "blocked"
    result = _base_result(case, fields, missing, notes)
    result.update({"case_status": status, "status": status, "sources": sources, "verification": checks})
    write_json(out / "verification.json", {"status": status, "checks": checks})
    write_json(out / "result.json", result)
    write_json(out / "manifest.json", {"case_id": _case_id(case), "status": status, "artifacts": [artifact_record(p, out) for p in sorted(out.iterdir()) if p.is_file() and p.name != "manifest.json"]})
    print(json.dumps({"phase": "build", "case_id": _case_id(case), "status": status, "failed": sum(c.get("result") == "fail" for c in checks)}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("prepare", "Extract sources and write an unreviewed draft"), ("build", "Render and verify a reviewed graph")):
        command = sub.add_parser(name, help=help_text)
        _args(command)
    options = parser.parse_args(argv)
    try:
        return prepare(options) if options.command == "prepare" else build(options)
    except Exception as exc:
        # Last-resort boundary: retain a machine-readable failure wherever possible.
        try:
            out = Path(options.out).resolve()
            out.mkdir(parents=True, exist_ok=True)
            case, _, missing, notes = load_case(Path(options.case).resolve(), Path(options.task).resolve() if options.task else None)
            fields = compile_contract(output_contract(case))
            failure = _base_result(case, fields, missing, notes)
            failure.update({
                "parse": {"status": "failed", "notes": notes},
                "case_status": "failed", "status": "failed",
                "verification": [check("unexpected runtime failure", "fail", f"{type(exc).__name__}: {exc}")],
            })
            failure["missing_information"].append({"field": "runtime", "reason": str(exc)})
            write_json(out / "result.json", failure)
        except Exception:
            pass
        print(f"fatal: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc(limit=3)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

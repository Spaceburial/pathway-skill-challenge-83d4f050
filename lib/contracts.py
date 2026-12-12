"""Typed output-contract mapping, named artifacts and delivery validation."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .common import check, inside_path, read_json, require_relative_path, sha256_file

CANONICAL_KEYS = {
    "case_id", "case_version", "parse", "case_status", "status", "artifact", "entities", "edges",
    "evidence", "sources", "verification", "uncertainty", "change_log", "missing_information",
    "requirements", "coverage", "edit_report", "export_report", "data_map", "legend_encoding",
}
FILE_KEYS = {
    "editable_source": "figure.svg", "editable_source_path": "figure.svg", "svg": "figure.svg", "svg_path": "figure.svg", "figure_svg": "figure.svg",
    "pdf": "figure.pdf", "pdf_path": "figure.pdf", "figure_pdf": "figure.pdf",
    "png": "figure.png", "png_path": "figure.png", "preview": "figure.png", "preview_path": "figure.png",
    "figure": "figure.svg", "figure_path": "figure.svg", "diagram": "figure.svg", "diagram_path": "figure.svg",
    "entities_path": "entities.json", "edges_path": "edges.json", "evidence_path": "evidence.json",
    "sources_path": "sources.json", "source_files_path": "sources.json", "legend_path": "legend_encoding.json",
    "legend_encoding_path": "legend_encoding.json", "verification_path": "verification.json", "export_report_path": "export_report.json",
    "change_log_path": "change_log.json", "data_map_path": "data_map.json", "edit_report_path": "edit_report.json",
}
DATA_FILES = {
    "entities": "entities.json", "edges": "edges.json", "evidence": "evidence.json", "sources": "sources.json",
    "verification": "verification.json", "legend_encoding": "legend_encoding.json", "change_log": "change_log.json",
    "data_map": "data_map.json", "edit_report": "edit_report.json", "export_report": "export_report.json",
}
CANONICAL_OUTPUTS = {
    "figure.svg", "figure.pdf", "figure.png", "source_original.svg", "result.json", "manifest.json",
    "probe.json", "font_report.json", "verification.json", "sources.json", "export_report.json",
    "requirements.json", "coverage.json", "uncertainty.json",
    *DATA_FILES.values(),
}


def _file_field(field: dict[str, Any]) -> bool:
    if field.get("filename"):
        return True
    declared = field.get("type", "any")
    if declared not in {"string", "any", ""}:
        return False
    if field["name"] in FILE_KEYS:
        return True
    text = (field["name"] + " " + field.get("description", "")).lower()
    return declared == "string" and bool(re.search(r"\b(path|file|filename|svg|pdf|png)\b|文件|路径", text))


def _artifact_for(field: dict[str, Any]) -> str | None:
    name = field["name"]
    if name in FILE_KEYS:
        return FILE_KEYS[name]
    filename = field.get("filename", "")
    suffix = Path(filename).suffix.lower()
    if suffix == ".svg":
        return "figure.svg"
    if suffix == ".pdf":
        return "figure.pdf"
    if suffix == ".png":
        return "figure.png"
    if suffix == ".json" and name in DATA_FILES:
        return DATA_FILES[name]
    text = (name + " " + field.get("description", "")).lower()
    if "editable" in text and ("source" in text or "svg" in text):
        return "figure.svg"
    if "pdf" in text:
        return "figure.pdf"
    if "png" in text or "preview" in text:
        return "figure.png"
    if "svg" in text or "diagram" in text:
        return "figure.svg"
    return DATA_FILES.get(name)


def _type_ok(value: Any, declared: str) -> bool:
    if declared in {"any", "", "null"}:
        return True
    if declared == "array":
        return isinstance(value, list)
    if declared == "object":
        return isinstance(value, dict)
    if declared == "string":
        return isinstance(value, str)
    if declared == "boolean":
        return isinstance(value, bool)
    if declared == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if declared == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return True


def _constraint_errors(value: Any, schema: dict[str, Any], path: str) -> list[str]:
    if value is None:
        return []
    errors = []
    if not _type_ok(value, schema.get("type", "any")):
        errors.append(f"{path}: declared={schema.get('type')}; actual={type(value).__name__}")
        return errors
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if "const" in schema and encoded != json.dumps(schema["const"], ensure_ascii=False, sort_keys=True):
        errors.append(f"{path}: value does not equal const")
    if isinstance(schema.get("enum"), list) and encoded not in {json.dumps(v, ensure_ascii=False, sort_keys=True) for v in schema["enum"]}:
        errors.append(f"{path}: value is outside enum={schema['enum']}")
    if isinstance(value, str):
        if isinstance(schema.get("pattern"), str):
            try:
                if not re.search(schema["pattern"], value):
                    errors.append(f"{path}: string does not match pattern")
            except re.error as exc:
                errors.append(f"{path}: invalid contract pattern: {exc}")
        if isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]:
            errors.append(f"{path}: string is shorter than minLength")
        if isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
            errors.append(f"{path}: string exceeds maxLength")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        for key, label in (("minimum", "minimum"), ("maximum", "maximum"), ("exclusiveMinimum", "exclusiveMinimum"), ("exclusiveMaximum", "exclusiveMaximum")):
            bound = schema.get(key)
            if not isinstance(bound, (int, float)) or isinstance(bound, bool):
                continue
            violated = value < bound if key == "minimum" else value > bound if key == "maximum" else value <= bound if key == "exclusiveMinimum" else value >= bound
            if violated:
                errors.append(f"{path}: value violates {label}={bound}")
    if isinstance(value, list):
        if isinstance(schema.get("minItems"), int) and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than minItems")
        if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than maxItems")
        if schema.get("uniqueItems") is True:
            items = [json.dumps(v, ensure_ascii=False, sort_keys=True) for v in value]
            if len(items) != len(set(items)):
                errors.append(f"{path}: array items are not unique")
        if isinstance(schema.get("items"), dict):
            for index, item in enumerate(value):
                errors.extend(_constraint_errors(item, schema["items"], f"{path}[{index}]"))
    if isinstance(value, dict):
        required = schema.get("schema_required", schema.get("required", []))
        if isinstance(required, list):
            for key in required:
                if key not in value or value[key] is None or value[key] == "":
                    errors.append(f"{path}: required property {key!r} is missing")
        properties = schema.get("properties", {})
        if isinstance(properties, dict):
            for key, nested in properties.items():
                if key in value and isinstance(nested, dict):
                    errors.extend(_constraint_errors(value[key], nested, f"{path}.{key}"))
        if schema.get("additionalProperties") is False and isinstance(properties, dict):
            extras = set(value) - set(properties)
            if extras:
                errors.append(f"{path}: additional properties are forbidden: {sorted(extras)}")
    return errors


def resolve_contract(fields: list[dict[str, Any]], canonical: dict[str, Any], explicit: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(explicit, dict):
        explicit = {}
    values: dict[str, Any] = {}
    missing: list[dict[str, Any]] = []
    aliases: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    for field in fields:
        name = field["name"]
        required = bool(field.get("required"))
        value = explicit.get(name, None)
        has_value = name in explicit
        canonical_file = name in DATA_FILES and _file_field(field)
        if name in CANONICAL_KEYS and not canonical_file:
            if has_value and value != canonical.get(name):
                checks.append(check(f"contract canonical field: {name}", "fail", "contract_values cannot override a canonical result field"))
            value = canonical.get(name)
            has_value = True
        elif name == "exports":
            value = {"pdf": "figure.pdf", "png": "figure.png"} if field.get("type") == "object" else ["figure.pdf", "figure.png"]
            has_value = True
        elif name in {"main_result", "primary_result", "deliverable"}:
            value = canonical.get("artifact")
            has_value = True
        elif _file_field(field):
            artifact = _artifact_for(field)
            filename = field.get("filename")
            if filename:
                try:
                    target = str(require_relative_path(filename))
                except ValueError as exc:
                    checks.append(check(f"contract filename: {name}", "fail", str(exc)))
                    target = ""
                if has_value and value not in {target, str((Path('/app/output') / target))}:
                    checks.append(check(f"contract filename conflict: {name}", "fail", f"expected {target!r}, got {value!r}"))
                value = target or None
                has_value = bool(target)
                if artifact and target:
                    aliases.append({"field": name, "source": artifact, "target": target})
            elif not has_value and artifact:
                value = artifact
                has_value = True
        elif not has_value and name in DATA_FILES:
            value = canonical.get(name)
            has_value = True
        if has_value and isinstance(value, str) and _file_field(field) and Path(value).is_absolute():
            value = str(Path(value).relative_to("/app/output")) if value.startswith("/app/output/") else value
        if not has_value or value is None or value == "":
            value = None
            if required:
                missing.append({"field": name, "reason": "no defensible automatic or Agent-supplied contract value", "specification": field})
        constraint_errors = _constraint_errors(value, field, name)
        for error in constraint_errors:
            checks.append(check(f"contract constraint: {name}", "fail", error))
        values[name] = value
    return values, missing, aliases, checks


def materialize_aliases(aliases: list[dict[str, Any]], output: str | Path) -> list[dict[str, Any]]:
    output = Path(output).resolve()
    records = []
    target_sources: dict[str, str] = {}
    alias_sources = {str(a.get("source")) for a in aliases}
    for alias in aliases:
        source_name = str(alias.get("source", ""))
        target_name = str(require_relative_path(str(alias.get("target", ""))))
        if target_name in CANONICAL_OUTPUTS and target_name != source_name:
            raise ValueError(f"contract alias would overwrite canonical artifact {target_name}: {alias}")
        if target_name in target_sources and target_sources[target_name] != source_name:
            raise ValueError(f"multiple contract aliases target {target_name}")
        if target_name in alias_sources and target_name != source_name:
            raise ValueError(f"chained contract aliases are not allowed at {target_name}")
        target_sources[target_name] = source_name
        source = (output / source_name).resolve()
        target = (output / target_name).resolve()
        record = dict(alias)
        if not inside_path(target, output):
            raise ValueError("contract alias escapes output directory")
        if source == target:
            record.update({"status": "canonical", "bytes_identical": True})
        elif not source.is_file():
            record.update({"status": "missing_source", "bytes_identical": False})
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            identical = sha256_file(source) == sha256_file(target)
            record.update({"status": "copied", "bytes_identical": identical, "sha256": sha256_file(target)})
            if not identical:
                raise IOError(f"alias copy differs: {target}")
        records.append(record)
    return records


def validate_contract_files(fields: list[dict[str, Any]], values: dict[str, Any], output: str | Path) -> list[dict[str, Any]]:
    output = Path(output).resolve()
    checks = []
    for field in fields:
        name = field["name"]
        if not _file_field(field) or values.get(name) is None:
            continue
        value = values[name]
        if not isinstance(value, str):
            checks.append(check(f"artifact path type: {name}", "fail", "file-valued contract fields must be path strings"))
            continue
        try:
            path = (output / require_relative_path(value)).resolve()
        except ValueError as exc:
            checks.append(check(f"artifact path safety: {name}", "fail", str(exc)))
            continue
        if not inside_path(path, output) or not path.is_file() or path.stat().st_size == 0:
            checks.append(check(f"artifact delivered: {name}", "fail", f"missing or empty: {value}"))
            continue
        suffix = path.suffix.lower()
        valid = True
        detail = f"{path.name}; {path.stat().st_size} bytes; sha256={sha256_file(path)}"
        if suffix == ".pdf":
            valid = path.read_bytes()[:5] == b"%PDF-"
        elif suffix == ".png":
            valid = path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        elif suffix == ".svg":
            valid = b"<svg" in path.read_bytes()[:5000]
        elif suffix == ".json":
            try:
                read_json(path)
            except Exception:
                valid = False
        checks.append(check(f"artifact delivered: {name}", "pass" if valid else "fail", detail))
    return checks

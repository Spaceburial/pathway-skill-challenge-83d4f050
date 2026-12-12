"""Case loading, scientific-source extraction and output-contract compilation."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .common import as_list, read_json, read_text, safe_name, sha256_file, unique_strings, write_text

SOURCE_KEYS = {"sources", "source_files", "materials", "material_files", "inputs", "references", "artifacts"}
TEXT_EXTENSIONS = {".md", ".txt", ".csv", ".tsv", ".json", ".xml", ".svg", ".yaml", ".yml"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff"}


def load_case(case_path: str | Path, task_path: str | Path | None) -> tuple[dict[str, Any], str, list[dict[str, Any]], list[str]]:
    missing: list[dict[str, Any]] = []
    notes: list[str] = []
    try:
        case = read_json(case_path)
        if not isinstance(case, dict):
            raise ValueError("case JSON root must be an object")
    except Exception as exc:
        case = {}
        missing.append({"field": "case_json", "reason": f"unreadable: {exc}"})
    if not task_path:
        candidate = Path(case_path).resolve().parent / "task.md"
        task_path = candidate
    try:
        task = read_text(task_path)
        if not task.strip():
            raise ValueError("task.md is empty")
    except Exception as exc:
        task = ""
        missing.append({"field": "task_md", "reason": f"unreadable: {exc}"})
    case_id = case.get("case_id", case.get("id"))
    if not isinstance(case_id, str) or not case_id.strip():
        missing.append({"field": "case_id", "reason": "a non-empty case identifier is required"})
    elif case_id != case.get("case_id", case_id):
        notes.append("case.id was used because case.case_id is absent")
    return case, task, missing, notes


def output_contract(case: dict[str, Any]) -> Any:
    for key in ("output_contract", "output-contract", "contract", "contracts"):
        if key in case:
            return case[key]
    spec = case.get("spec")
    if isinstance(spec, dict) and any(k in spec for k in ("fields", "properties", "required")):
        return spec
    return {}


def _normalize_field(name: str, raw: Any, required: bool) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = {"description": raw}
    elif raw is None:
        raw = {}
    elif not isinstance(raw, dict):
        raw = {"description": str(raw), "default": raw}
    field = dict(raw)
    field["name"] = name
    field["required"] = bool(raw.get("required", required))
    if isinstance(raw.get("required"), list):
        field["schema_required"] = raw["required"]
    field["description"] = str(raw.get("description", raw.get("title", "")))
    declared = raw.get("type", raw.get("value_type", "any"))
    if isinstance(declared, list):
        declared = next((x for x in declared if x != "null"), "any")
    field["type"] = declared if isinstance(declared, str) else "any"
    for source_key, target_key in (("filename", "filename"), ("file_name", "filename"), ("file", "filename")):
        if isinstance(raw.get(source_key), str):
            field[target_key] = raw[source_key]
    if isinstance(raw.get("path"), str) and not isinstance(raw.get("default"), str):
        field["filename"] = raw["path"]
    return field


def compile_contract(contract: Any) -> list[dict[str, Any]]:
    if isinstance(contract, str):
        try:
            contract = json.loads(contract)
        except json.JSONDecodeError:
            return [_normalize_field("result", {"description": contract, "type": "object"}, True)] if contract else []
    if not contract:
        return []
    fields: list[dict[str, Any]] = []
    if isinstance(contract, list):
        # Per-field flags override the default; they do not make siblings optional.
        default_required = True
        for index, raw in enumerate(contract):
            if isinstance(raw, str):
                fields.append(_normalize_field(raw, {}, True))
            elif isinstance(raw, dict):
                name = raw.get("name", raw.get("key", raw.get("field")))
                if isinstance(name, str) and name:
                    fields.append(_normalize_field(name, raw, default_required))
        return fields
    if not isinstance(contract, dict):
        return []
    required_names = set(contract.get("required", [])) if isinstance(contract.get("required"), list) else set()
    container_key = next((k for k in ("fields", "properties") if k in contract), None)
    body = contract.get(container_key) if container_key else contract
    reserved = {"$schema", "$id", "title", "description", "type", "required", "additionalProperties"}
    if isinstance(body, list):
        parsed = compile_contract(body)
        if "required" in contract:
            raw_fields = {}
            for raw in body:
                if isinstance(raw, dict):
                    raw_name = raw.get("name", raw.get("key", raw.get("field")))
                    if isinstance(raw_name, str):
                        raw_fields[raw_name] = raw
            for field in parsed:
                raw = raw_fields.get(field["name"], {})
                field["required"] = field["name"] in required_names or bool(raw.get("required", False))
        return parsed
    if not isinstance(body, dict):
        return []
    names = [str(k) for k in body if container_key or k not in reserved]
    default_required = True
    for name in names:
        required = name in required_names if "required" in contract else default_required
        fields.append(_normalize_field(name, body[name], required))
    return fields


def _source_items(case: dict[str, Any]) -> list[Any]:
    items: list[Any] = []
    for key in SOURCE_KEYS:
        value = case.get(key)
        if value is not None:
            items.extend(as_list(value))
    return items


def _path_from_item(item: Any, base: Path) -> Path | None:
    value: Any = item
    if isinstance(item, dict):
        value = next((item[k] for k in ("path", "file", "filename", "file_path", "uri") if isinstance(item.get(k), str)), None)
    if not isinstance(value, str) or "://" in value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = base / path
    try:
        return path.resolve()
    except OSError:
        return None


def _pdf_text(path: Path) -> tuple[str, str, list[str]]:
    notes: list[str] = []
    executable = shutil.which("pdftotext")
    if executable:
        try:
            proc = subprocess.run([executable, "-layout", str(path), "-"], capture_output=True, timeout=75, check=False)
            if proc.returncode == 0:
                text = proc.stdout.decode("utf-8", errors="replace")
                if text.strip():
                    return text, "pdftotext -layout", notes
                notes.append("pdftotext returned no text; the PDF may be scanned")
            else:
                notes.append("pdftotext failed: " + proc.stderr.decode("utf-8", errors="replace")[:300])
        except (OSError, subprocess.TimeoutExpired) as exc:
            notes.append(f"pdftotext unavailable or timed out: {exc}")
    try:
        import fitz  # optional
        document = fitz.open(str(path))
        pages = [page.get_text("text") for page in document]
        document.close()
        text = "\f".join(pages)
        method = "pymupdf"
        if not text.strip():
            notes.append("PyMuPDF returned no text; visual/OCR review is required")
        return text, method, notes
    except Exception as exc:
        notes.append(f"PyMuPDF fallback unavailable: {exc}")
    return "", "unavailable", notes


def _office_text(path: Path) -> tuple[str, str, list[str]]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.startswith(("word/document", "ppt/slides/slide")) and n.endswith(".xml")]
            chunks = []
            for name in sorted(names):
                root = ET.fromstring(archive.read(name))
                text = " ".join(t.strip() for t in root.itertext() if t and t.strip())
                chunks.append(f"[{name}]\n{text}")
            return "\n\n".join(chunks), "OOXML text extraction", []
    except Exception as exc:
        return "", "unavailable", [f"OOXML extraction failed: {exc}"]


def discover_sources(case: dict[str, Any], case_path: str | Path, input_dir: str | Path | None, work: str | Path) -> list[dict[str, Any]]:
    case_file = Path(case_path).resolve()
    base = Path(input_dir).resolve() if input_dir else case_file.parent
    task_file = base / "task.md"
    paths: list[Path] = []
    if base.is_dir():
        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in {"__pycache__", "node_modules"})
            for name in sorted(files):
                path = (Path(root) / name).resolve()
                if path not in {case_file, task_file.resolve()} and path.is_file():
                    paths.append(path)
    # The workorder itself may explicitly state a relation or an edit requirement.
    # It is indexed as a task instruction, never confused with an external paper.
    if task_file.is_file():
        paths.append(task_file.resolve())
    metadata: dict[str, dict[str, Any]] = {}
    for item in _source_items(case):
        path = _path_from_item(item, case_file.parent)
        if path and path not in {case_file, task_file.resolve()}:
            paths.append(path)
            if isinstance(item, dict):
                metadata[str(path)] = item
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    source_dir = Path(work) / "sources"
    source_dir.mkdir(parents=True, exist_ok=True)
    previous: dict[str, dict[str, Any]] = {}
    try:
        previous = {str(s.get("path")): s for s in read_json(Path(work) / "source_index.json") if isinstance(s, dict)}
    except Exception:
        previous = {}
    for path in paths:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        source_id = f"S{len(records) + 1:03d}"
        extension = path.suffix.lower()
        record: dict[str, Any] = {
            "source_id": source_id,
            "path": str(path),
            "name": path.name,
            "extension": extension,
            "role": "task_instruction" if path == task_file.resolve() else ("base_svg" if extension == ".svg" else "scientific_material"),
            "exists": path.is_file(),
        }
        item_meta = metadata.get(key, {})
        for meta_key in ("version", "version_id", "revision", "doi", "url", "title"):
            if meta_key in item_meta:
                record[meta_key] = item_meta[meta_key]
        text = ""
        method = "unavailable"
        notes: list[str] = []
        if not path.is_file():
            record.update({"extraction_status": "missing", "notes": ["declared source file does not exist"]})
        else:
            try:
                record.update({"bytes": path.stat().st_size, "sha256": sha256_file(path), "content_version": "sha256:" + sha256_file(path)})
                cached = previous.get(key)
                if cached and cached.get("sha256") == record.get("sha256") and (not cached.get("text_path") or Path(cached["text_path"]).is_file()):
                    for cached_key in ("text_path", "page_count", "character_count", "extraction_method", "extraction_status", "notes"):
                        if cached_key in cached:
                            record[cached_key] = cached[cached_key]
                    record["extraction_cache"] = "hit"
                    records.append(record)
                    continue
                if extension == ".pdf":
                    text, method, notes = _pdf_text(path)
                elif extension in TEXT_EXTENSIONS:
                    if path.stat().st_size > 25 * 1024 * 1024:
                        notes.append("source exceeds 25 MB and was not embedded in the text packet; inspect it directly")
                        method = "direct-file-review-required"
                    else:
                        text = read_text(path)
                        method = "UTF-8 text"
                elif extension in {".docx", ".pptx"}:
                    text, method, notes = _office_text(path)
                elif extension in IMAGE_EXTENSIONS:
                    method = "visual-review-required"
                    notes.append("image source requires inspection of the original pixels")
                else:
                    notes.append("unsupported text extractor; inspect the original with an appropriate tool")
                text_path = source_dir / f"{source_id}.txt"
                if text:
                    write_text(text_path, text)
                    record["text_path"] = str(text_path)
                page_count = len(text.split("\f")) if text else 0
                record.update({
                    "page_count": page_count,
                    "character_count": len(text),
                    "extraction_method": method,
                    "extraction_status": "ok" if text.strip() else ("needs_visual_review" if extension in IMAGE_EXTENSIONS or extension == ".pdf" else "unreadable"),
                    "notes": notes,
                })
                if extension == ".svg" and text.strip():
                    try:
                        svg_root = ET.fromstring(text)
                        ids = [el.get("id") for el in svg_root.iter() if el.get("id")]
                        record["svg_ids"] = ids[:1000]
                        record["svg_layer_ids"] = [el.get("id") for el in svg_root.iter() if el.get("id", "").startswith("layer-")][:100]
                        record["svg_id_count"] = len(ids)
                    except ET.ParseError as exc:
                        record["notes"].append(f"SVG ID inventory failed: {exc}")
            except Exception as exc:
                record.update({"extraction_status": "unreadable", "notes": notes + [str(exc)]})
        records.append(record)
    # Embedded scientific source text is supported without treating output contracts as sources.
    for item in _source_items(case):
        if not isinstance(item, dict):
            continue
        text = next((item[k] for k in ("text", "content", "source_text") if isinstance(item.get(k), str) and item[k].strip()), None)
        if not text:
            continue
        source_id = f"S{len(records) + 1:03d}"
        text_path = source_dir / f"{source_id}.txt"
        write_text(text_path, text)
        record = {
            "source_id": source_id,
            "name": item.get("name", item.get("id", f"embedded-{source_id}")),
            "path": f"case.json#/{source_id}",
            "role": "scientific_material",
            "exists": True,
            "text_path": str(text_path),
            "page_count": 1,
            "character_count": len(text),
            "extraction_method": "embedded case source text",
            "extraction_status": "ok",
            "notes": [],
        }
        for meta_key in ("version", "version_id", "revision", "doi", "url", "title", "page"):
            if meta_key in item:
                record[meta_key] = item[meta_key]
        records.append(record)
    return records


def reading_packet(task: str, case: dict[str, Any], fields: list[dict[str, Any]], sources: list[dict[str, Any]]) -> str:
    lines = [
        "# Case reading packet",
        "",
        "This packet indexes inputs; it is not a scientific extraction. Read the original files and extracted page text before authoring graph.json.",
        "",
        "## Task",
        "",
        task or "[missing task.md]",
        "",
        "## Case metadata (output contract and source declarations only)",
        "",
        "```json",
        json.dumps({"case_id": case.get("case_id", case.get("id")), "case_version": case.get("case_version"), "output_contract": output_contract(case)}, ensure_ascii=False, indent=2),
        "```",
        "",
        "## Compiled output fields",
        "",
        "```json",
        json.dumps(fields, ensure_ascii=False, indent=2),
        "```",
        "",
        "## Scientific sources",
        "",
    ]
    for source in sources:
        lines.extend([
            f"### {source['source_id']}: {source.get('name')}",
            "",
            f"- Original: `{source.get('path')}`",
            f"- Extracted text: `{source.get('text_path', '[none]')}`",
            f"- Status: `{source.get('extraction_status')}`; pages: {source.get('page_count', 0)}; characters: {source.get('character_count', 0)}",
            f"- Content version: `{source.get('content_version', source.get('version', 'not reported'))}`",
            "",
        ])
    return "\n".join(lines) + "\n"


def embedded_graph(case: dict[str, Any], sources: list[dict[str, Any]]) -> dict[str, Any] | None:
    for key in ("graph", "pathway_graph", "mechanism_graph"):
        value = case.get(key)
        if isinstance(value, dict) and isinstance(value.get("entities"), list) and isinstance(value.get("edges"), list):
            return copy.deepcopy(value)
    for source in sources:
        if source.get("extension") != ".json" or not source.get("exists"):
            continue
        try:
            value = read_json(source["path"])
            if isinstance(value, dict) and isinstance(value.get("entities"), list) and isinstance(value.get("edges"), list):
                return copy.deepcopy(value)
        except Exception:
            pass
    return None


def source_names(sources: list[dict[str, Any]]) -> list[str]:
    return unique_strings([s.get("source_id", "") for s in sources])

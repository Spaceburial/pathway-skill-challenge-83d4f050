"""Claim-level evidence resolution and quantitative data provenance checks."""
from __future__ import annotations

import csv
import io
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .common import as_list, check, normalize_ws, read_text

NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


class EvidenceStore:
    def __init__(self, sources: list[dict[str, Any]]):
        self.sources = sources

    def resolve_source(self, value: Any) -> tuple[dict[str, Any] | None, str]:
        if not isinstance(value, str) or not value:
            return None, "source is required"
        matches = []
        for source in self.sources:
            aliases = {source.get("source_id"), source.get("name"), source.get("path")}
            try:
                aliases.add(str(Path(source.get("path", "")).resolve()))
            except OSError:
                pass
            if value in aliases:
                matches.append(source)
        if not matches:
            # Basename matching is accepted only when unique.
            matches = [s for s in self.sources if Path(str(s.get("path", ""))).name == value]
        if len(matches) != 1:
            return None, "source is unknown" if not matches else "source alias is ambiguous"
        return matches[0], ""

    @staticmethod
    def _json_value(source: dict[str, Any]) -> Any:
        path = Path(str(source.get("path", "")))
        if path.suffix.lower() != ".json" or not path.is_file():
            raise ValueError("JSON locators require an actual JSON source file")
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def _located_text(self, text: str, evidence: dict[str, Any], source: dict[str, Any]) -> tuple[str, str]:
        pages = text.split("\f")
        if "json_pointer" in evidence:
            pointer = evidence["json_pointer"]
            if not isinstance(pointer, str) or (pointer and not pointer.startswith("/")):
                return "", "json_pointer must be an RFC 6901 pointer string"
            try:
                value = self._json_value(source)
                if pointer:
                    for raw in pointer.split("/")[1:]:
                        token = raw.replace("~1", "/").replace("~0", "~")
                        value = value[int(token)] if isinstance(value, list) else value[token]
                return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)), ""
            except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
                return "", f"json_pointer did not resolve: {exc}"
        if "page" in evidence:
            raw_page = evidence["page"]
            if not isinstance(raw_page, int) or isinstance(raw_page, bool):
                return "", "page locator must be an integer without fractional truncation"
            page = raw_page
            if page < 1 or page > len(pages):
                return "", f"page {page} is outside 1..{len(pages)}"
            return pages[page - 1], ""
        if "field" in evidence:
            field = evidence["field"]
            extension = Path(str(source.get("path", ""))).suffix.lower()
            if extension == ".json":
                try:
                    value = self._json_value(source)
                    for token in str(field).split("."):
                        value = value[int(token)] if isinstance(value, list) else value[token]
                    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)), ""
                except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
                    return "", f"field did not resolve in JSON source: {exc}"
            if extension in {".csv", ".tsv"} and "row" in evidence:
                try:
                    row_number = int(evidence["row"])
                    rows = list(csv.DictReader(io.StringIO(text), delimiter="\t" if extension == ".tsv" else ","))
                    row = rows[row_number - 1]
                    if field not in row:
                        return "", f"CSV/TSV column {field!r} does not exist"
                    return str(row[field]), ""
                except (ValueError, IndexError, TypeError, csv.Error) as exc:
                    return "", f"CSV/TSV row/field did not resolve: {exc}"
            return "", "field requires a JSON source, or a CSV/TSV source with an explicit row"
        locator = evidence.get("line", evidence.get("row"))
        if locator is not None:
            match = re.fullmatch(r"(?:line|row)?\s*(\d+)", str(locator), re.I)
            if not match:
                return "", "line/row locator must be an integer or 'line N'/'row N'"
            number = int(match.group(1))
            lines = text.replace("\f", "\n").splitlines()
            if number < 1 or number > len(lines):
                return "", f"line {number} is outside 1..{len(lines)}"
            return lines[number - 1], ""
        if "section" in evidence:
            wanted = normalize_ws(str(evidence["section"])).strip("# ")
            lines = text.replace("\f", "\n").splitlines()
            heading = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
            for index, line in enumerate(lines):
                match = heading.match(line)
                if match and normalize_ws(match.group(2)) == wanted:
                    level = len(match.group(1))
                    content = []
                    for following in lines[index + 1:]:
                        next_heading = heading.match(following)
                        if next_heading and len(next_heading.group(1)) <= level:
                            break
                        content.append(following)
                    return "\n".join(content), ""
            return "", f"Markdown section {wanted!r} was not found"
        return "", "no supported locator was supplied"

    def verify_item(self, evidence: Any, owner: str) -> dict[str, Any]:
        base = {"owner": owner, "source": evidence.get("source") if isinstance(evidence, dict) else None}
        if not isinstance(evidence, dict):
            return {**base, "match": "fail", "reason": "evidence item must be an object"}
        quote = evidence.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            return {**base, "match": "fail", "reason": "a non-empty verbatim quote is required"}
        if not isinstance(evidence.get("claim"), str) or not evidence.get("claim", "").strip():
            return {**base, "match": "fail", "reason": "a non-empty claim describing the supported graph assertion is required"}
        if not any(k in evidence for k in ("page", "line", "row", "field", "section", "json_pointer")):
            return {**base, "match": "fail", "reason": "a page, line, row, field, section or JSON-pointer locator is required"}
        source, error = self.resolve_source(evidence.get("source"))
        if not source:
            return {**base, "match": "fail", "reason": error}
        base["source_id"] = source["source_id"]
        if source.get("extraction_status") == "missing":
            return {**base, "match": "fail", "reason": "source file is missing"}
        text_path = source.get("text_path")
        if not text_path or not Path(text_path).is_file():
            return {**base, "match": "fail", "reason": "source has no extracted text; visual/OCR review must be recorded separately"}
        text = read_text(text_path)
        located, error = self._located_text(text, evidence, source)
        if error:
            return {**base, "match": "fail", "reason": error}
        result = "exact" if quote in located else ("whitespace_normalized" if normalize_ws(quote) in normalize_ws(located) else "fail")
        answer = {**base, "match": result, "locator": {k: evidence[k] for k in ("page", "line", "row", "field", "section", "json_pointer") if k in evidence}}
        if result == "fail":
            answer["reason"] = "quote does not occur verbatim at the cited locator"
        if "claim" in evidence:
            answer["claim"] = evidence["claim"]
        answer["quote"] = quote
        return answer


def _numeric_tokens(text: str) -> set[str]:
    values = set()
    for token in NUMBER_RE.findall(text or ""):
        try:
            values.add(str(Decimal(token).normalize()))
        except InvalidOperation:
            pass
    return values


def _value_number(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return str(Decimal(str(value)).normalize())
    except InvalidOperation:
        return None


def _numeric_fields(graph: dict[str, Any]) -> dict[str, set[str]]:
    fields = {
        "entities": {"expression", "value", "activity", "abundance", "confidence", "time", "concentration"},
        "edges": {"evidence_strength", "confidence", "value"},
    }
    legend = graph.get("legend_encoding", {})
    channels = legend.get("channels", []) if isinstance(legend, dict) else []
    for channel in channels if isinstance(channels, list) else []:
        if not isinstance(channel, dict):
            continue
        visual = channel.get("visual_channel")
        collection = "entities" if visual in {"node.fill", "node.size"} else ("edges" if visual == "edge.stroke_width" else None)
        field = channel.get("data_field")
        if collection and isinstance(field, str) and field:
            fields[collection].add(field.replace("entities[].", "").replace("edges[].", ""))
    return fields


def _nested_value(item: dict[str, Any], field: str) -> Any:
    value: Any = item
    for part in field.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def audit_graph_evidence(graph: dict[str, Any], sources: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    store = EvidenceStore(sources)
    numeric_fields = _numeric_fields(graph)
    resolved: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    for collection, owner_prefix in (("entities", "entity"), ("edges", "edge")):
        items = graph.get(collection, [])
        if not isinstance(items, list):
            checks.append(check(f"{collection} evidence", "fail", f"{collection} must be an array"))
            continue
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                checks.append(check(f"{collection}[{index}] evidence", "fail", "item must be an object"))
                continue
            owner = f"{owner_prefix}:{item.get('id', index)}"
            evidence_items = as_list(item.get("evidence"))
            if not evidence_items:
                checks.append(check(f"evidence coverage: {owner}", "fail", "no source evidence supplied"))
                continue
            owner_results = [store.verify_item(ev, owner) for ev in evidence_items]
            resolved.extend(owner_results)
            failed = [r for r in owner_results if r["match"] == "fail"]
            checks.append(check(
                f"evidence coverage: {owner}", "fail" if failed else "pass",
                f"{len(owner_results) - len(failed)}/{len(owner_results)} evidence items recovered",
            ))
            quoted_numbers = set()
            for ev in evidence_items:
                if isinstance(ev, dict):
                    quoted_numbers |= _numeric_tokens(str(ev.get("quote", "")))
            for field in sorted(numeric_fields[collection]):
                raw_value = _nested_value(item, field)
                number = _value_number(raw_value)
                if number is not None and number not in quoted_numbers:
                    checks.append(check(f"numeric provenance: {owner}.{field}", "fail", f"value {raw_value} is absent from the item's evidence quotes"))
    checks.append(check(
        "evidence quote recovery", "pass" if resolved and all(r["match"] != "fail" for r in resolved) else "fail",
        f"{sum(r['match'] != 'fail' for r in resolved)}/{len(resolved)} quotes recovered; whitespace-normalized matches are identified explicitly",
    ))
    return resolved, checks


def source_review_checks(graph: dict[str, Any], sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    reviews = graph.get("source_review", {})
    if not isinstance(reviews, dict):
        return [check("source review ledger", "fail", "source_review must be an object keyed by source_id")]
    checks = []
    for source in sources:
        sid = source["source_id"]
        review = reviews.get(sid)
        if source.get("extraction_status") == "missing":
            checks.append(check(f"source available: {sid}", "fail", source.get("path", "missing source")))
            continue
        if not isinstance(review, dict) or review.get("status") not in {"reviewed", "partial", "not_used"}:
            checks.append(check(f"source reviewed: {sid}", "fail", "mark reviewed, partial, or not_used with a reason"))
            continue
        status = review["status"]
        if status in {"partial", "not_used"} and not str(review.get("reason", "")).strip():
            checks.append(check(f"source review rationale: {sid}", "fail", f"status={status} requires a reason"))
        elif status == "partial":
            checks.append(check(f"source reviewed: {sid}", "warn", str(review.get("reason"))))
        else:
            checks.append(check(f"source reviewed: {sid}", "pass", status))
    return checks

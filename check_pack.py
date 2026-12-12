#!/usr/bin/env python3
"""Validate the text-resource limits and root Skill metadata before submission."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ALLOWED = {".md", ".json", ".csv", ".txt", ".py", ".sh"}


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    errors: list[str] = []
    files = []
    for path in root.rglob("*"):
        if any(part in {".git", "__pycache__", ".venv", "venv", "node_modules"} for part in path.parts):
            if path.is_symlink():
                errors.append(f"symlink: {path.relative_to(root)}")
            continue
        if path.is_symlink():
            errors.append(f"symlink: {path.relative_to(root)}")
        elif path.is_file():
            files.append(path)
    total = sum(p.stat().st_size for p in files)
    if len(files) > 50:
        errors.append(f"too many files: {len(files)} > 50")
    if total > 2_000_000:
        errors.append(f"total bytes: {total} > 2000000")
    for path in files:
        relative = path.relative_to(root)
        size = path.stat().st_size
        if size > 500_000:
            errors.append(f"file too large: {relative} = {size}")
        if path.suffix.lower() not in ALLOWED:
            errors.append(f"disallowed extension: {relative}")
        data = path.read_bytes()
        if data.startswith(b"\xef\xbb\xbf"):
            errors.append(f"UTF-8 BOM: {relative}")
        if b"\r" in data:
            errors.append(f"CR/CRLF: {relative}")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"not UTF-8: {relative}")
    skill = root / "SKILL.md"
    metadata = {}
    if not skill.is_file():
        errors.append("root SKILL.md missing")
    else:
        text = skill.read_text(encoding="utf-8")
        match = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
        if not match:
            errors.append("invalid SKILL.md frontmatter delimiters")
        else:
            try:
                import yaml
                metadata = yaml.safe_load(match.group(1))
            except Exception as exc:
                errors.append(f"frontmatter YAML: {exc}")
            if not isinstance(metadata, dict) or not all(isinstance(metadata.get(k), str) and metadata[k].strip() for k in ("name", "description")):
                errors.append("frontmatter needs non-empty name and description")
            elif not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", metadata["name"]):
                errors.append("frontmatter name must be a lowercase slug")
        if len(text.splitlines()) > 60:
            errors.append(f"SKILL.md has {len(text.splitlines())} lines > 60")
    report = {
        "ok": not errors, "root": str(root), "file_count": len(files), "total_bytes": total,
        "largest_file_bytes": max((p.stat().st_size for p in files), default=0),
        "skill_name": metadata.get("name") if isinstance(metadata, dict) else None,
        "extensions": sorted({p.suffix.lower() for p in files}), "errors": errors,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())

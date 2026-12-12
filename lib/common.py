"""Dependency-free utilities shared by the pathway workflow."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_bytes(path: str | Path, limit: int | None = None) -> bytes:
    with Path(path).open("rb") as handle:
        return handle.read() if limit is None else handle.read(limit + 1)


def read_text(path: str | Path, limit: int | None = None) -> str:
    data = read_bytes(path, limit)
    return data.decode("utf-8-sig", errors="replace")


def read_json(path: str | Path) -> Any:
    return json.loads(read_text(path))


def write_bytes(path: str | Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_text(path: str | Path, text: str) -> None:
    write_bytes(path, text.encode("utf-8"))


def write_json(path: str | Path, value: Any) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    write_text(path, text)


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def safe_name(value: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("._")
    return cleaned[:100] or fallback


def require_relative_path(value: str) -> Path:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or not value:
        raise ValueError(f"unsafe relative artifact path: {value!r}")
    return path


def inside_path(path: str | Path, root: str | Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def artifact_record(path: str | Path, root: str | Path, role: str = "artifact") -> dict[str, Any]:
    p = Path(path)
    record: dict[str, Any] = {
        "role": role,
        "path": str(p.relative_to(Path(root))),
        "exists": p.is_file(),
    }
    if p.is_file():
        record.update({"bytes": p.stat().st_size, "sha256": sha256_file(p)})
    return record


def check(name: str, result: str, detail: str = "", **extra: Any) -> dict[str, Any]:
    item = {"check": name, "result": result}
    if detail:
        item["detail"] = detail
    item.update(extra)
    return item


def unique_strings(values: list[Any]) -> list[str]:
    seen: set[str] = set()
    answer: list[str] = []
    for value in values:
        if isinstance(value, str) and value and value not in seen:
            seen.add(value)
            answer.append(value)
    return answer

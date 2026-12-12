"""Font discovery, glyph coverage and text measurement with safe fallbacks."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from .common import check

try:
    from PIL import ImageFont
except Exception:  # optional at runtime
    ImageFont = None

try:
    from fontTools.ttLib import TTFont
except Exception:  # optional at runtime
    TTFont = None


def _command(args: list[str], timeout: int = 15) -> str:
    try:
        proc = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
        return proc.stdout if proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _coverage(path: str, chars: set[int]) -> tuple[set[int], set[int]]:
    if not TTFont or not path:
        # Unknown coverage is not evidence of missing glyphs.
        return set(), set()
    try:
        font = TTFont(path, fontNumber=0, lazy=True)
        cmap = set()
        for table in font["cmap"].tables:
            cmap.update(table.cmap)
        font.close()
        return set(chars) & cmap, set(chars) - cmap
    except Exception:
        return set(), set(chars)


def discover_font(text: str = "") -> dict[str, Any]:
    chars = {ord(c) for c in text if not c.isspace()}
    candidates: list[tuple[str, str]] = []
    fc_list = shutil.which("fc-list")
    if fc_list:
        output = _command([fc_list, "-f", "%{file}\t%{family}\n"])
        for line in output.splitlines():
            if "\t" not in line:
                continue
            path, families = line.split("\t", 1)
            family = families.split(",")[0].strip()
            if path and family and Path(path).is_file():
                candidates.append((family, path))
    preferred = [
        "Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei",
        "Noto Sans", "DejaVu Sans", "Liberation Sans", "Arial", "sans-serif",
    ]
    if chars and max(chars) < 0x2E80:
        preferred = ["DejaVu Sans", "Liberation Sans", "Noto Sans", "Arial"] + preferred
    unique = []
    seen = set()
    for family, path in candidates:
        key = (family, path)
        if key not in seen:
            seen.add(key)
            unique.append((family, path))
    # Large Linux images can expose thousands of font files. Scan only
    # metrically useful/preferred families instead of opening every font.
    candidates = [
        (family, path) for family, path in unique
        if family in preferred or any(token in family for token in ("CJK", "Han", "Hei", "Song", "Ming"))
    ]
    if not candidates:
        candidates = unique[:24]
    candidates = candidates[:64]
    candidates.sort(key=lambda item: (preferred.index(item[0]) if item[0] in preferred else len(preferred) + 10, item[1]))
    best: dict[str, Any] | None = None
    for family, path in candidates:
        covered, missing = _coverage(path, chars)
        coverage = len(covered) / max(1, len(chars))
        preference = preferred.index(family) if family in preferred else len(preferred) + 10
        score = (coverage, -preference)
        if best is None or score > best["score"]:
            best = {"family": family, "path": path, "missing": missing, "coverage": coverage, "score": score}
        if coverage == 1.0 or (not chars and family == "DejaVu Sans"):
            break
    if best is None:
        match = shutil.which("fc-match")
        path = ""
        family = "sans-serif"
        if match:
            path = _command([match, "-f", "%{file}", "sans-serif"]).strip()
            family = _command([match, "-f", "%{family}", "sans-serif"]).split(",")[0] or family
        _, missing = _coverage(path, chars)
        best = {"family": family, "path": path, "missing": missing, "coverage": 0.0}
    best.pop("score", None)
    missing_chars = sorted(best.pop("missing", set()))
    best.update({
        "requested_characters": len(chars),
        "glyph_coverage": round(best["coverage"], 6),
        "missing_glyphs": "".join(chr(c) for c in missing_chars),
        "missing_codepoints": [f"U+{c:04X}" for c in missing_chars],
        "font_tools_available": bool(TTFont),
        "pil_available": bool(ImageFont),
    })
    return best


def text_width(text: str, font: dict[str, Any], size: int = 22) -> float:
    if ImageFont and font.get("path"):
        try:
            face = ImageFont.truetype(font["path"], size=size)
            return float(face.getlength(text))
        except Exception:
            pass
    # Conservative fallback: wide CJK characters count twice.
    return sum(size * (1.0 if ord(c) > 0x2E7F else 0.56) for c in text)


def font_check(font: dict[str, Any]) -> dict[str, Any]:
    if not font.get("path"):
        return check("font glyph coverage", "warn", "no measurable font file was discovered; rendered labels require visual review")
    if font.get("missing_glyphs"):
        return check(
            "font glyph coverage", "fail",
            f"{font.get('family')} lacks {font.get('missing_codepoints')}; replace labels only if the task permits or install a covering font",
        )
    if not font.get("font_tools_available"):
        return check("font glyph coverage", "warn", "fontTools unavailable; glyph coverage could not be measured")
    return check("font glyph coverage", "pass", f"{font.get('family')}; measured coverage={font.get('glyph_coverage')}")

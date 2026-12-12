"""Real SVG→PDF→PNG export with current-source and rendered-content checks."""
from __future__ import annotations

import importlib.util
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .common import artifact_record, check, normalize_ws, read_text, sha256_file

try:
    from PIL import Image, ImageStat
except Exception:
    Image = None
    ImageStat = None


def runtime_probe() -> dict[str, Any]:
    commands = {}
    for name in ("pdftotext", "pdftoppm", "pdfinfo", "pdffonts", "rsvg-convert", "libreoffice", "soffice", "inkscape", "fc-list", "fc-match", "tesseract"):
        commands[name] = shutil.which(name)
    modules = {name: importlib.util.find_spec(name) is not None for name in ("cairosvg", "fitz", "PIL", "fontTools", "lxml", "jsonschema")}
    return {"commands": commands, "modules": modules, "network_required": False, "pip_install_attempted": False}


def _run(args: list[str], timeout: int = 90, cwd: Path | None = None) -> dict[str, Any]:
    try:
        proc = subprocess.run(args, capture_output=True, timeout=timeout, cwd=str(cwd) if cwd else None, check=False)
        return {
            "command": args, "returncode": proc.returncode,
            "stdout": proc.stdout.decode("utf-8", errors="replace")[-1500:],
            "stderr": proc.stderr.decode("utf-8", errors="replace")[-1500:],
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"command": args, "returncode": None, "error": str(exc)}


def _valid_pdf(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 500:
        return False
    with path.open("rb") as handle:
        return handle.read(5) == b"%PDF-"


def _pdf_info(path: Path) -> dict[str, Any]:
    answer: dict[str, Any] = {}
    executable = shutil.which("pdfinfo")
    if executable:
        result = _run([executable, str(path)], timeout=20)
        if result.get("returncode") == 0:
            for line in result.get("stdout", "").splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    answer[key.strip()] = value.strip()
    return answer


def _pdf_fonts(path: Path) -> tuple[list[dict[str, Any]], str]:
    executable = shutil.which("pdffonts")
    if not executable:
        return [], "pdffonts unavailable"
    result = _run([executable, str(path)], timeout=20)
    if result.get("returncode") != 0:
        return [], result.get("stderr", result.get("error", "pdffonts failed"))
    fonts = []
    lines = result.get("stdout", "").splitlines()
    for line in lines[2:]:
        columns = line.split()
        if len(columns) >= 6:
            fonts.append({"name": columns[0], "type": " ".join(columns[1:-5]), "embedded": columns[-5], "subset": columns[-4], "unicode": columns[-3]})
    return fonts, ""


def _pdf_text(path: Path) -> str:
    executable = shutil.which("pdftotext")
    if not executable:
        return ""
    result = _run([executable, str(path), "-"], timeout=30)
    return result.get("stdout", "") if result.get("returncode") == 0 else ""


def _png_details(path: Path) -> dict[str, Any]:
    details: dict[str, Any] = {"exists": path.is_file()}
    if not path.is_file():
        return details
    details["bytes"] = path.stat().st_size
    with path.open("rb") as handle:
        details["signature_ok"] = handle.read(8) == b"\x89PNG\r\n\x1a\n"
    if Image:
        try:
            with Image.open(path) as image:
                rgb = image.convert("RGB")
                details.update({"width": image.width, "height": image.height, "mode": image.mode})
                stat = ImageStat.Stat(rgb)
                details["channel_stddev"] = [round(v, 4) for v in stat.stddev]
                small = rgb.copy()
                small.thumbnail((300, 300))
                colors = small.getcolors(maxcolors=1000000) or []
                details["sampled_unique_colors"] = len(colors)
                details["nonblank"] = len(colors) >= 4 and max(stat.stddev) > 1.0
                details["content_bbox"] = list(rgb.getbbox()) if rgb.getbbox() else None
        except Exception as exc:
            details["error"] = str(exc)
    else:
        details["nonblank"] = path.stat().st_size > 1024
        details["warning"] = "PIL unavailable; only signature/size checks performed"
    return details


def _svg_dimensions(svg_path: Path) -> tuple[float, float] | None:
    match = re.search(r"<svg\b[^>]*\bwidth=[\"']([0-9.]+)(?:px)?[\"'][^>]*\bheight=[\"']([0-9.]+)(?:px)?[\"']", read_text(svg_path, 20000), re.S)
    if not match:
        match = re.search(r"<svg\b[^>]*\bviewBox=[\"'][^\"']*?([0-9.]+)[ ,]+([0-9.]+)[\"']", read_text(svg_path, 20000), re.S)
        if match:
            return float(match.group(1)), float(match.group(2))
        return None
    return float(match.group(1)), float(match.group(2))


def _export_pdf(svg_path: Path, target: Path, work: Path) -> list[dict[str, Any]]:
    attempts = []
    if importlib.util.find_spec("cairosvg"):
        try:
            import cairosvg
            cairosvg.svg2pdf(url=str(svg_path), write_to=str(target))
            attempts.append({"renderer": "cairosvg", "success": _valid_pdf(target)})
        except Exception as exc:
            attempts.append({"renderer": "cairosvg", "success": False, "error": str(exc)})
        if _valid_pdf(target):
            return attempts
    executable = shutil.which("rsvg-convert")
    if executable:
        result = _run([executable, "-f", "pdf", "-o", str(target), str(svg_path)])
        attempts.append({"renderer": "rsvg-convert", "success": result.get("returncode") == 0 and _valid_pdf(target), "process": result})
        if _valid_pdf(target):
            return attempts
    executable = shutil.which("inkscape")
    if executable:
        result = _run([executable, str(svg_path), "--export-type=pdf", f"--export-filename={target}"])
        attempts.append({"renderer": "inkscape", "success": result.get("returncode") == 0 and _valid_pdf(target), "process": result})
        if _valid_pdf(target):
            return attempts
    executable = shutil.which("libreoffice") or shutil.which("soffice")
    if executable:
        profile = work / "libreoffice-profile"
        profile.mkdir(parents=True, exist_ok=True)
        args = [executable, "--headless", f"-env:UserInstallation={profile.resolve().as_uri()}", "--convert-to", "pdf", "--outdir", str(target.parent), str(svg_path)]
        result = _run(args, timeout=100)
        attempts.append({"renderer": "libreoffice", "success": result.get("returncode") == 0 and _valid_pdf(target), "process": result})
        if _valid_pdf(target):
            return attempts
    if importlib.util.find_spec("fitz"):
        try:
            import fitz
            document = fitz.open(str(svg_path))
            data = document.convert_to_pdf()
            document.close()
            target.write_bytes(data)
            attempts.append({"renderer": "pymupdf", "success": _valid_pdf(target)})
        except Exception as exc:
            attempts.append({"renderer": "pymupdf", "success": False, "error": str(exc)})
    return attempts


def _export_png(pdf_path: Path, svg_path: Path, target: Path, dpi: int) -> list[dict[str, Any]]:
    attempts = []
    executable = shutil.which("pdftoppm")
    if executable and _valid_pdf(pdf_path):
        prefix = target.with_suffix("")
        result = _run([executable, "-r", str(dpi), "-png", "-singlefile", str(pdf_path), str(prefix)], timeout=90)
        attempts.append({"renderer": "pdftoppm", "success": result.get("returncode") == 0 and target.is_file(), "process": result})
        if target.is_file():
            return attempts
    if importlib.util.find_spec("fitz") and _valid_pdf(pdf_path):
        try:
            import fitz
            document = fitz.open(str(pdf_path))
            page = document[0]
            pixmap = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), alpha=False)
            pixmap.save(str(target))
            document.close()
            attempts.append({"renderer": "pymupdf", "success": target.is_file()})
            if target.is_file():
                return attempts
        except Exception as exc:
            attempts.append({"renderer": "pymupdf", "success": False, "error": str(exc)})
    if importlib.util.find_spec("cairosvg"):
        try:
            import cairosvg
            cairosvg.svg2png(url=str(svg_path), write_to=str(target), dpi=dpi)
            attempts.append({"renderer": "cairosvg direct-svg", "success": target.is_file(), "note": "PDF unavailable; direct SVG fallback"})
        except Exception as exc:
            attempts.append({"renderer": "cairosvg direct-svg", "success": False, "error": str(exc)})
    return attempts


def export_figure(svg_path: str | Path, stage: str | Path, work: str | Path, expected_labels: list[str], dpi: int = 200) -> dict[str, Any]:
    svg_path, stage, work = Path(svg_path), Path(stage), Path(work)
    stage.mkdir(parents=True, exist_ok=True)
    pdf_path, png_path = stage / "figure.pdf", stage / "figure.png"
    svg_hash = sha256_file(svg_path)
    pdf_attempts = _export_pdf(svg_path, pdf_path, work)
    png_attempts = _export_png(pdf_path, svg_path, png_path, dpi)
    info = _pdf_info(pdf_path) if _valid_pdf(pdf_path) else {}
    fonts, font_error = _pdf_fonts(pdf_path) if _valid_pdf(pdf_path) else ([], "no valid PDF")
    text = _pdf_text(pdf_path) if _valid_pdf(pdf_path) else ""
    normalized_pdf = normalize_ws(text)
    compact_pdf = re.sub(r"\s+", "", text)
    missing_labels = [
        label for label in expected_labels
        if normalize_ws(label) and normalize_ws(label) not in normalized_pdf and re.sub(r"\s+", "", label) not in compact_pdf
    ]
    png = _png_details(png_path)
    dimensions = _svg_dimensions(svg_path)
    aspect_ok = False
    if dimensions and png.get("width") and png.get("height"):
        expected_ratio = dimensions[0] / dimensions[1]
        actual_ratio = png["width"] / png["height"]
        aspect_ok = math.isclose(expected_ratio, actual_ratio, rel_tol=0.01)
    checks = [
        check("current SVG export binding", "pass", f"source_sha256={svg_hash}"),
        check("real PDF export", "pass" if _valid_pdf(pdf_path) else "fail", f"valid={_valid_pdf(pdf_path)}; pages={info.get('Pages', 'unknown')}"),
        check("real PNG export", "pass" if png.get("signature_ok") and png.get("nonblank") else "fail", f"pixels={png.get('width')}x{png.get('height')}; nonblank={png.get('nonblank')}"),
        check("PNG aspect ratio", "pass" if aspect_ok else "fail", f"svg_dimensions={dimensions}; png={png.get('width')}x{png.get('height')}"),
        check("PDF text labels", "pass" if text and not missing_labels else "fail", f"missing_labels={missing_labels[:20]}"),
    ]
    if font_error:
        checks.append(check("PDF font inspection", "warn", font_error))
    else:
        not_embedded = [f["name"] for f in fonts if f.get("embedded") != "yes"]
        checks.append(check("PDF fonts embedded", "pass" if fonts and not not_embedded else "fail", f"fonts={fonts}; not_embedded={not_embedded}"))
    report = {
        "source_svg": svg_path.name, "source_svg_sha256": svg_hash, "requested_png_dpi": dpi,
        "pdf_attempts": pdf_attempts, "png_attempts": png_attempts,
        "pdf_info": info, "pdf_fonts": fonts, "pdf_text_character_count": len(text),
        "missing_pdf_labels": missing_labels, "png": png, "checks": checks,
        "artifacts": [artifact_record(p, stage, "rendered_export") for p in (pdf_path, png_path)],
    }
    return report

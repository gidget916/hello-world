#!/usr/bin/env python3
"""
Exhibit Organizer
-----------------
Scans a directory of exhibit files (images, PDFs, documents),
extracts metadata to determine the date and object/subject,
then renames each file using the pattern: <object>_<YYYY-MM-DD>.<ext>
"""

import os
import sys
import argparse
import datetime
import json
import re
import struct
from pathlib import Path


# ---------------------------------------------------------------------------
# Metadata extraction helpers (pure-Python, no external dependencies)
# ---------------------------------------------------------------------------

def _read_exif_date(filepath):
    """Read the DateTimeOriginal or DateTime tag from JPEG/TIFF EXIF data."""
    try:
        with open(filepath, "rb") as f:
            header = f.read(12)
            # JPEG
            if header[:2] == b"\xff\xd8":
                return _parse_jpeg_exif(f)
            # TIFF (little-endian or big-endian)
            if header[:2] in (b"II", b"MM"):
                f.seek(0)
                return _parse_tiff_exif(f)
    except Exception:
        pass
    return None


def _parse_jpeg_exif(f):
    """Walk JPEG markers to find the APP1/EXIF segment and extract a date."""
    f.seek(2)
    while True:
        marker = f.read(2)
        if len(marker) < 2 or marker[0:1] != b"\xff":
            break
        segment_type = marker[1]
        if segment_type in (0xDA, 0xD9):  # SOS / EOI – stop
            break
        length_bytes = f.read(2)
        if len(length_bytes) < 2:
            break
        length = struct.unpack(">H", length_bytes)[0]
        segment_data = f.read(length - 2)
        # APP1 marker with Exif header
        if segment_type == 0xE1 and segment_data[:6] in (b"Exif\x00\x00",):
            return _extract_date_from_tiff(segment_data[6:])
    return None


def _parse_tiff_exif(f):
    data = f.read()
    return _extract_date_from_tiff(data)


def _extract_date_from_tiff(data):
    """Parse TIFF IFD entries to find DateTimeOriginal (0x9003) or DateTime (0x0132)."""
    if len(data) < 8:
        return None
    byte_order = data[:2]
    if byte_order == b"II":
        endian = "<"
    elif byte_order == b"MM":
        endian = ">"
    else:
        return None

    ifd_offset = struct.unpack(endian + "I", data[4:8])[0]
    date_tags = {0x9003: None, 0x9004: None, 0x0132: None}  # priority order

    offsets_to_visit = [ifd_offset]
    visited = set()
    while offsets_to_visit:
        offset = offsets_to_visit.pop(0)
        if offset in visited or offset + 2 > len(data):
            continue
        visited.add(offset)
        num_entries = struct.unpack(endian + "H", data[offset:offset + 2])[0]
        pos = offset + 2
        for _ in range(num_entries):
            if pos + 12 > len(data):
                break
            tag = struct.unpack(endian + "H", data[pos:pos + 2])[0]
            dtype = struct.unpack(endian + "H", data[pos + 2:pos + 4])[0]
            count = struct.unpack(endian + "I", data[pos + 4:pos + 8])[0]
            value_offset_raw = data[pos + 8:pos + 12]
            if tag in date_tags:
                # ASCII type, length typically 20 for datetime
                if dtype == 2 and count <= 32:
                    if count > 4:
                        str_offset = struct.unpack(endian + "I", value_offset_raw)[0]
                    else:
                        str_offset = pos + 8
                    date_str = data[str_offset:str_offset + count].decode("ascii", errors="ignore").strip("\x00 ")
                    parsed = _parse_exif_datetime(date_str)
                    if parsed:
                        date_tags[tag] = parsed
            # Check for ExifIFD pointer (tag 0x8769)
            if tag == 0x8769:
                sub_offset = struct.unpack(endian + "I", value_offset_raw)[0]
                offsets_to_visit.append(sub_offset)
            pos += 12
        # Next IFD
        next_ifd_pos = pos
        if next_ifd_pos + 4 <= len(data):
            next_ifd = struct.unpack(endian + "I", data[next_ifd_pos:next_ifd_pos + 4])[0]
            if next_ifd > 0:
                offsets_to_visit.append(next_ifd)

    # Return best available date in priority order
    for tag in (0x9003, 0x9004, 0x0132):
        if date_tags.get(tag):
            return date_tags[tag]
    return None


def _parse_exif_datetime(s):
    """Parse 'YYYY:MM:DD HH:MM:SS' into a date object."""
    try:
        return datetime.datetime.strptime(s, "%Y:%m:%d %H:%M:%S").date()
    except (ValueError, TypeError):
        return None


def _read_pdf_date(filepath):
    """Read the CreationDate or ModDate from PDF metadata (basic parser)."""
    try:
        with open(filepath, "rb") as f:
            # Read last 2KB to find the trailer/info dict, or first 4KB for linearized
            content = f.read()
        text = content.decode("latin-1", errors="ignore")
        # Look for /CreationDate or /ModDate
        for pattern in (r"/CreationDate\s*\(([^)]+)\)", r"/ModDate\s*\(([^)]+)\)"):
            match = re.search(pattern, text)
            if match:
                date = _parse_pdf_date(match.group(1))
                if date:
                    return date
    except Exception:
        pass
    return None


def _parse_pdf_date(s):
    """Parse PDF date format D:YYYYMMDDHHmmSS into a date object."""
    s = s.strip()
    if s.startswith("D:"):
        s = s[2:]
    try:
        return datetime.datetime.strptime(s[:8], "%Y%m%d").date()
    except (ValueError, TypeError):
        pass
    # Fallback: try ISO-like
    try:
        return datetime.datetime.strptime(s[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _read_png_date(filepath):
    """Read tEXt/iTXt chunks from PNG for date metadata."""
    try:
        with open(filepath, "rb") as f:
            sig = f.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return None
            while True:
                chunk_header = f.read(8)
                if len(chunk_header) < 8:
                    break
                length = struct.unpack(">I", chunk_header[:4])[0]
                chunk_type = chunk_header[4:8].decode("ascii", errors="ignore")
                chunk_data = f.read(length)
                f.read(4)  # CRC
                if chunk_type in ("tEXt", "iTXt"):
                    text = chunk_data.decode("latin-1", errors="ignore")
                    # Look for date-like keys
                    if "date" in text.lower() or "time" in text.lower():
                        date_match = re.search(r"(\d{4}[-/:]\d{2}[-/:]\d{2})", text)
                        if date_match:
                            ds = date_match.group(1).replace("/", "-").replace(":", "-")
                            try:
                                return datetime.datetime.strptime(ds, "%Y-%m-%d").date()
                            except ValueError:
                                pass
                if chunk_type == "IEND":
                    break
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Object / subject detection from filename
# ---------------------------------------------------------------------------

_DATE_PATTERNS = [
    r"\d{4}[-_]\d{2}[-_]\d{2}",
    r"\d{8}",
    r"\d{2}[-_]\d{2}[-_]\d{4}",
]


def _extract_object_name(filename):
    """Derive a human-readable object/subject name from the original filename."""
    stem = Path(filename).stem
    # Remove common prefixes like IMG_, DSC_, SCAN_, etc.
    stem = re.sub(r"^(IMG|DSC|DSCN|SCAN|DOC|FILE|PHOTO|VID|MVI|P|DCIM)[-_ ]?", "", stem, flags=re.IGNORECASE)
    # Remove date-like patterns
    for pat in _DATE_PATTERNS:
        stem = re.sub(pat, "", stem)
    # Remove long numeric sequences (camera counters)
    stem = re.sub(r"\d{4,}", "", stem)
    # Replace separators with spaces, collapse whitespace
    stem = re.sub(r"[-_]+", " ", stem).strip()
    stem = re.sub(r"\s+", " ", stem).strip()
    if not stem:
        stem = "exhibit"
    # Title-case and replace spaces with underscores for filename
    stem = stem.strip().title().replace(" ", "_")
    return stem


# ---------------------------------------------------------------------------
# Date extraction from filename as fallback
# ---------------------------------------------------------------------------

def _extract_date_from_filename(filename):
    """Try to parse a date from the filename itself."""
    stem = Path(filename).stem
    # YYYY-MM-DD or YYYY_MM_DD
    match = re.search(r"(\d{4})[-_](\d{2})[-_](\d{2})", stem)
    if match:
        try:
            return datetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            pass
    # YYYYMMDD
    match = re.search(r"(\d{4})(\d{2})(\d{2})", stem)
    if match:
        try:
            return datetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            pass
    # MM-DD-YYYY or MM_DD_YYYY
    match = re.search(r"(\d{2})[-_](\d{2})[-_](\d{4})", stem)
    if match:
        try:
            return datetime.date(int(match.group(3)), int(match.group(1)), int(match.group(2)))
        except ValueError:
            pass
    return None


# ---------------------------------------------------------------------------
# Main organizer logic
# ---------------------------------------------------------------------------

SUPPORTED_EXTENSIONS = {
    ".jpg", ".jpeg", ".tif", ".tiff",  # EXIF images
    ".png",                             # PNG
    ".pdf",                             # PDF documents
    ".bmp", ".gif", ".webp",            # Other images (filesystem date fallback)
    ".doc", ".docx", ".txt", ".rtf",    # Documents (filesystem date fallback)
}


def get_file_date(filepath):
    """Return the best-available date for a file using metadata, filename, or filesystem."""
    ext = Path(filepath).suffix.lower()
    date = None

    # 1. Try embedded metadata
    if ext in (".jpg", ".jpeg", ".tif", ".tiff"):
        date = _read_exif_date(filepath)
    elif ext == ".png":
        date = _read_png_date(filepath)
    elif ext == ".pdf":
        date = _read_pdf_date(filepath)

    # 2. Try filename-based date
    if date is None:
        date = _extract_date_from_filename(filepath)

    # 3. Fall back to filesystem modification time
    if date is None:
        mtime = os.path.getmtime(filepath)
        date = datetime.date.fromtimestamp(mtime)

    return date


def build_rename_plan(directory, recursive=False):
    """Scan directory and build a list of (old_path, new_path) rename pairs."""
    directory = Path(directory).resolve()
    if recursive:
        files = [p for p in directory.rglob("*") if p.is_file()]
    else:
        files = [p for p in directory.iterdir() if p.is_file()]

    plan = []
    used_names = set()

    for filepath in sorted(files):
        if filepath.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        ext = filepath.suffix.lower()
        date = get_file_date(str(filepath))
        obj_name = _extract_object_name(filepath.name)
        date_str = date.isoformat()  # YYYY-MM-DD

        new_name = f"{obj_name}_{date_str}{ext}"

        # Handle duplicates by appending a counter
        base_new_name = new_name
        counter = 1
        while new_name.lower() in used_names or (
            (filepath.parent / new_name).exists() and (filepath.parent / new_name) != filepath
        ):
            stem_part = f"{obj_name}_{date_str}_{counter}"
            new_name = f"{stem_part}{ext}"
            counter += 1

        used_names.add(new_name.lower())
        new_path = filepath.parent / new_name

        if new_path != filepath:
            plan.append((str(filepath), str(new_path)))

    return plan


def execute_rename(plan, dry_run=False):
    """Execute or preview the rename plan."""
    results = {"renamed": [], "skipped": [], "errors": []}

    for old_path, new_path in plan:
        if dry_run:
            results["renamed"].append({"from": old_path, "to": new_path})
            continue
        try:
            os.rename(old_path, new_path)
            results["renamed"].append({"from": old_path, "to": new_path})
        except OSError as e:
            results["errors"].append({"from": old_path, "to": new_path, "error": str(e)})

    return results


def print_report(results, dry_run=False):
    """Print a human-readable summary."""
    mode = "DRY RUN" if dry_run else "RENAMED"
    print(f"\n{'=' * 60}")
    print(f"  Exhibit Organizer — {mode}")
    print(f"{'=' * 60}\n")

    if results["renamed"]:
        for item in results["renamed"]:
            old_name = Path(item["from"]).name
            new_name = Path(item["to"]).name
            arrow = "→ (preview)" if dry_run else "→"
            print(f"  {old_name}  {arrow}  {new_name}")
    else:
        print("  No files to rename.")

    if results.get("errors"):
        print(f"\n  Errors ({len(results['errors'])}):")
        for err in results["errors"]:
            print(f"    {Path(err['from']).name}: {err['error']}")

    total = len(results["renamed"]) + len(results.get("errors", []))
    print(f"\n  Total: {total} file(s) processed, "
          f"{len(results['renamed'])} renamed, "
          f"{len(results.get('errors', []))} errors.\n")


def export_json(results, output_path):
    """Export results to a JSON file."""
    with open(output_path, "w") as f:
        json.dump(results, f, indent=2)
    print(f"  Results exported to {output_path}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Exhibit Organizer — Rename exhibit files using metadata dates.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s /path/to/exhibits                   # Dry-run preview
  %(prog)s /path/to/exhibits --execute         # Rename files
  %(prog)s /path/to/exhibits -r --json out.json # Recursive + JSON export
        """,
    )
    parser.add_argument("directory", help="Directory containing exhibit files")
    parser.add_argument("--execute", action="store_true",
                        help="Actually rename files (default is dry-run preview)")
    parser.add_argument("-r", "--recursive", action="store_true",
                        help="Scan subdirectories recursively")
    parser.add_argument("--json", metavar="FILE",
                        help="Export results to a JSON file")

    args = parser.parse_args()

    directory = Path(args.directory)
    if not directory.is_dir():
        print(f"Error: '{args.directory}' is not a valid directory.", file=sys.stderr)
        sys.exit(1)

    plan = build_rename_plan(directory, recursive=args.recursive)

    if not plan:
        print("\nNo supported exhibit files found to rename.")
        sys.exit(0)

    dry_run = not args.execute
    results = execute_rename(plan, dry_run=dry_run)
    print_report(results, dry_run=dry_run)

    if args.json:
        export_json(results, args.json)


if __name__ == "__main__":
    main()

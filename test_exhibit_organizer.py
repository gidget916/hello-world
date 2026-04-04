"""Tests for the Exhibit Organizer."""

import datetime
import os
import struct
import tempfile
from pathlib import Path

from exhibit_organizer import (
    _extract_date_from_filename,
    _extract_object_name,
    _parse_pdf_date,
    build_rename_plan,
    execute_rename,
    get_file_date,
)


# ---------------------------------------------------------------------------
# Object name extraction
# ---------------------------------------------------------------------------

class TestExtractObjectName:
    def test_removes_img_prefix(self):
        assert _extract_object_name("IMG_1234.jpg") == "Exhibit"

    def test_removes_dsc_prefix(self):
        assert _extract_object_name("DSC_5678.jpg") == "Exhibit"

    def test_preserves_meaningful_name(self):
        assert _extract_object_name("sunset_beach.jpg") == "Sunset_Beach"

    def test_removes_date_from_name(self):
        result = _extract_object_name("photo_2024-03-15_vacation.jpg")
        assert "2024" not in result
        assert "Vacation" in result

    def test_empty_after_cleanup_becomes_exhibit(self):
        assert _extract_object_name("12345678.jpg") == "Exhibit"

    def test_mixed_separators(self):
        result = _extract_object_name("my-cool_exhibit.pdf")
        assert result == "My_Cool_Exhibit"


# ---------------------------------------------------------------------------
# Date extraction from filename
# ---------------------------------------------------------------------------

class TestExtractDateFromFilename:
    def test_yyyy_mm_dd(self):
        assert _extract_date_from_filename("photo_2024-03-15.jpg") == datetime.date(2024, 3, 15)

    def test_yyyymmdd(self):
        assert _extract_date_from_filename("IMG_20231225.jpg") == datetime.date(2023, 12, 25)

    def test_mm_dd_yyyy(self):
        assert _extract_date_from_filename("scan_03-15-2024.pdf") == datetime.date(2024, 3, 15)

    def test_no_date(self):
        assert _extract_date_from_filename("sunset.jpg") is None

    def test_underscore_separator(self):
        assert _extract_date_from_filename("doc_2024_01_20.pdf") == datetime.date(2024, 1, 20)


# ---------------------------------------------------------------------------
# PDF date parsing
# ---------------------------------------------------------------------------

class TestParsePdfDate:
    def test_standard_pdf_date(self):
        assert _parse_pdf_date("D:20240315120000") == datetime.date(2024, 3, 15)

    def test_iso_date(self):
        assert _parse_pdf_date("2024-03-15") == datetime.date(2024, 3, 15)

    def test_invalid(self):
        assert _parse_pdf_date("not-a-date") is None


# ---------------------------------------------------------------------------
# File date with filesystem fallback
# ---------------------------------------------------------------------------

class TestGetFileDate:
    def test_falls_back_to_mtime(self):
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            f.write(b"hello")
            path = f.name
        try:
            date = get_file_date(path)
            assert isinstance(date, datetime.date)
        finally:
            os.unlink(path)

    def test_filename_date_preferred_over_mtime(self):
        with tempfile.NamedTemporaryFile(
            suffix=".txt", prefix="doc_2023-06-01_", delete=False
        ) as f:
            f.write(b"hello")
            path = f.name
        try:
            date = get_file_date(path)
            assert date == datetime.date(2023, 6, 1)
        finally:
            os.unlink(path)


# ---------------------------------------------------------------------------
# Rename plan
# ---------------------------------------------------------------------------

class TestBuildRenamePlan:
    def test_plan_for_single_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            filepath = Path(tmpdir) / "IMG_20240101.jpg"
            filepath.write_bytes(b"\x00")
            plan = build_rename_plan(tmpdir)
            assert len(plan) == 1
            old, new = plan[0]
            new_name = Path(new).name
            assert "2024-01-01" in new_name
            assert new_name.endswith(".jpg")

    def test_skips_unsupported_extensions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            filepath = Path(tmpdir) / "data.csv"
            filepath.write_text("a,b,c")
            plan = build_rename_plan(tmpdir)
            assert len(plan) == 0

    def test_handles_duplicates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            for i in range(3):
                filepath = Path(tmpdir) / f"IMG_{i}_20240101.jpg"
                filepath.write_bytes(b"\x00")
            plan = build_rename_plan(tmpdir)
            new_names = [Path(p[1]).name for p in plan]
            # All names should be unique
            assert len(new_names) == len(set(n.lower() for n in new_names))

    def test_recursive_scan(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            subdir = Path(tmpdir) / "sub"
            subdir.mkdir()
            (Path(tmpdir) / "a.jpg").write_bytes(b"\x00")
            (subdir / "b.jpg").write_bytes(b"\x00")
            plan_flat = build_rename_plan(tmpdir, recursive=False)
            plan_recursive = build_rename_plan(tmpdir, recursive=True)
            assert len(plan_flat) == 1
            assert len(plan_recursive) == 2


# ---------------------------------------------------------------------------
# Execute rename
# ---------------------------------------------------------------------------

class TestExecuteRename:
    def test_dry_run_does_not_rename(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old = Path(tmpdir) / "old.jpg"
            old.write_bytes(b"\x00")
            new = str(Path(tmpdir) / "new.jpg")
            results = execute_rename([(str(old), new)], dry_run=True)
            assert len(results["renamed"]) == 1
            assert old.exists()  # File NOT renamed
            assert not Path(new).exists()

    def test_actual_rename(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old = Path(tmpdir) / "old.jpg"
            old.write_bytes(b"\x00")
            new = str(Path(tmpdir) / "new.jpg")
            results = execute_rename([(str(old), new)], dry_run=False)
            assert len(results["renamed"]) == 1
            assert not old.exists()
            assert Path(new).exists()


# ---------------------------------------------------------------------------
# EXIF round-trip (minimal JPEG with EXIF date)
# ---------------------------------------------------------------------------

def _make_minimal_jpeg_with_exif(date_str="2024:06:15 10:30:00"):
    """Build a tiny valid JPEG with an EXIF DateTimeOriginal tag."""
    # TIFF header (little-endian)
    tiff = bytearray()
    tiff += b"II"                          # byte order
    tiff += struct.pack("<H", 42)          # magic
    tiff += struct.pack("<I", 8)           # offset to IFD0

    # IFD0 with one entry pointing to ExifIFD
    ifd0_offset = 8
    ifd0_entries = 1
    tiff += struct.pack("<H", ifd0_entries)
    # ExifIFD pointer (tag 0x8769)
    exif_ifd_offset = ifd0_offset + 2 + 12 * ifd0_entries + 4
    tiff += struct.pack("<HHI", 0x8769, 4, 1)  # tag, LONG type, count=1
    tiff += struct.pack("<I", exif_ifd_offset)
    tiff += struct.pack("<I", 0)  # next IFD = 0

    # ExifIFD with DateTimeOriginal
    date_bytes = date_str.encode("ascii") + b"\x00"
    exif_entries = 1
    tiff += struct.pack("<H", exif_entries)
    string_offset = exif_ifd_offset + 2 + 12 * exif_entries + 4
    tiff += struct.pack("<HHI", 0x9003, 2, len(date_bytes))  # ASCII type
    tiff += struct.pack("<I", string_offset)
    tiff += struct.pack("<I", 0)  # next IFD = 0
    tiff += date_bytes

    # Wrap in JPEG APP1
    app1_data = b"Exif\x00\x00" + bytes(tiff)
    app1_length = len(app1_data) + 2

    jpeg = bytearray()
    jpeg += b"\xff\xd8"  # SOI
    jpeg += b"\xff\xe1"  # APP1 marker
    jpeg += struct.pack(">H", app1_length)
    jpeg += app1_data
    jpeg += b"\xff\xd9"  # EOI

    return bytes(jpeg)


class TestExifExtraction:
    def test_read_exif_date_from_jpeg(self):
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
            f.write(_make_minimal_jpeg_with_exif("2024:06:15 10:30:00"))
            path = f.name
        try:
            date = get_file_date(path)
            assert date == datetime.date(2024, 6, 15)
        finally:
            os.unlink(path)

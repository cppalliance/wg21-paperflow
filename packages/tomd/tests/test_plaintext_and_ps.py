#
# Copyright (c) 2026 C++ Alliance
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""Tests for .txt / .asc plaintext conversion and .ps typed skip."""

from __future__ import annotations

from pathlib import Path

from tomd.api import convert_paper_full
from tomd.domain.document import SkipReason


def test_convert_asc_prepends_front_matter_and_handles_latin1(tmp_path: Path):
    src = tmp_path / "n0222.asc"
    src.write_bytes("Case-study: Casting in C++\r\nAuthor: Dag Br\xfcck\r\n\r\nBody text.\r\n".encode("latin-1"))
    meta = {
        "paper_id": "N0222",
        "title": "Case-study: Casting in C++",
        "document_date": "1993-01-15",
        "authors": ["Dag Brück"],
    }

    res = convert_paper_full("N0222", src, meta)
    assert not res.skipped
    assert res.skip_reason is None
    assert "\r" not in res.markdown
    assert res.markdown.startswith("---\n")
    assert "document: N0222" in res.markdown
    assert "Body text." in res.markdown
    assert "Brück" in res.markdown


def test_convert_txt_utf8(tmp_path: Path):
    src = tmp_path / "n1315.txt"
    src.write_text("Business Plan and Convenor's Report\n\nDetails here.\n", encoding="utf-8")
    meta = {
        "paper_id": "N1315",
        "title": "Business Plan and Convenor's Report",
        "document_date": "2001-08-10",
        "authors": ["Thomas Plum"],
    }

    res = convert_paper_full("N1315", src, meta)
    assert not res.skipped
    assert "document: N1315" in res.markdown
    assert "Details here." in res.markdown


def test_convert_ps_returns_unsupported_format_skip(tmp_path: Path):
    src = tmp_path / "n0130.ps"
    src.write_bytes(b"%!PS-Adobe-3.0\n%%EOF\n")

    res = convert_paper_full("N0130", src, {"paper_id": "N0130"})
    assert res.skipped is True
    assert res.skip_reason == SkipReason.UNSUPPORTED_FORMAT
    assert res.markdown == ""
    assert res.images == []

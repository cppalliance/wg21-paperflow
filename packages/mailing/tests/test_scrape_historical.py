#
# Copyright (c) 2026 C++ Alliance
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""Historical open-std.org scraper tests across all eras (1992-2026)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from mailing.historical_meetings import HISTORICAL_MEETINGS, resolve_historical_meeting
from mailing.scrape import BASE_URL, parse_all_mailings

FIXTURES_DIR = Path(__file__).parent / "fixtures"
MAILING_ID_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
J16_NUMBER_RE = re.compile(r"^(?:\d{2}-\d{4}(?:R\d+)?|J16/\d{2}-\d{4}|PL22\.16/\d{2}-\d{4})$")

ALL_FIXTURE_YEARS = [
    1992, 1993, 1995, 1996, 1999,
    2000, 2001, 2002, 2003, 2004,
    2006, 2010, 2011, 2012, 2013, 2015, 2026,
]


def _parse_fixture(year: int) -> dict[str, list[dict]]:
    html = (FIXTURES_DIR / f"{year}.html").read_text(encoding="utf-8")
    return parse_all_mailings(html, f"{BASE_URL}/{year}/")


def test_historical_meetings_table_all_valid_yyyy_mm():
    for (year, _anchor), (mailing_id, _label) in HISTORICAL_MEETINGS.items():
        assert MAILING_ID_RE.match(mailing_id), f"Invalid mailing_id {mailing_id!r}"
        assert mailing_id.startswith(f"{year}-")


def test_resolve_historical_meeting_normalizes_case_and_separators():
    assert resolve_historical_meeting(1998, "Pre-Sophia Antipolis") == (
        "1998-02",
        "pre-Sophia Antipolis",
    )
    assert resolve_historical_meeting(2004, "2004-09-pre-Redmond") == (
        "2004-09",
        "pre-Redmond",
    )


@pytest.mark.parametrize("year", ALL_FIXTURE_YEARS)
def test_every_fixture_produces_valid_mailing_ids_and_no_j16_title_shift(year: int):
    mailings = _parse_fixture(year)
    assert mailings, f"No mailings parsed for {year}"
    for mid, papers in mailings.items():
        assert MAILING_ID_RE.match(mid), f"{year}: invalid mailing ID {mid!r}"
        assert papers, f"{year}/{mid}: empty paper list"
        for p in papers:
            assert p["paper_id"], f"{year}/{mid}: missing paper_id"
            assert p["mailing_date"] == mid
            assert not J16_NUMBER_RE.match(p["title"]), (
                f"{year}/{mid}/{p['paper_id']}: title shifted to J16 number {p['title']!r}"
            )


def test_1992_era2_flat_list_prefers_pdf_over_ps():
    mailings = _parse_fixture(1992)
    assert sorted(mailings.keys()) == ["1992-06", "1992-11"]
    papers = mailings["1992-06"]
    assert len(papers) == 1
    n0130 = papers[0]
    assert n0130["paper_id"] == "n0130"
    assert n0130["type"] == "pdf"
    assert n0130["url"].endswith("/1992/N0130.pdf")
    assert n0130["document_date"] == "1992-06-02"
    assert n0130["mailing_label"] == ""
    assert "Merging Lvalue" in n0130["title"]
    assert n0130["authors"] == ["Samuel C. Kendall"]
    assert len(n0130["raw_links"]) == 2


def test_1993_era2_revisioned_n_paper_and_ascii():
    mailings = _parse_fixture(1993)
    assert all(mid.startswith("1993-") for mid in mailings)
    by_id = {p["paper_id"]: p for ps in mailings.values() for p in ps}
    assert by_id["n0220r2"]["mailing_date"] == "1993-12"
    assert "n0220r2" in by_id
    assert by_id["n0220r2"]["type"] == "asc"
    assert by_id["n0220r2"]["title"] == "A Proposal for Two Bitset Classes"
    assert by_id["n0222"]["type"] == "pdf"


def test_1995_era3_mixed_ul_and_kv_pre_and_unlinked():
    mailings = _parse_fixture(1995)
    assert set(mailings.keys()) == {"1995-01", "1995-07", "1995-09"}

    pre_austin = {p["paper_id"]: p for p in mailings["1995-01"]}
    assert pre_austin["n0601r1"]["type"] == "asc"
    assert pre_austin["n0601r1"]["mailing_label"] == "pre-Austin"
    assert "n0609" in pre_austin
    assert pre_austin["n0609"]["url"] == ""
    assert pre_austin["n0609"]["type"] == ""

    post_monterey = {p["paper_id"]: p for p in mailings["1995-07"]}
    assert "sd-1-1995" in post_monterey
    assert post_monterey["sd-1-1995"]["type"] == "htm"
    assert post_monterey["sd-1-1995"]["mailing_label"] == "post-Monterey"


def test_1996_era3_unlinked_catalog_row_preserved():
    mailings = _parse_fixture(1996)
    assert set(mailings.keys()) == {"1996-01", "1996-03"}
    post_sc = {p["paper_id"]: p for p in mailings["1996-03"]}
    assert "n0790r1" in post_sc
    assert post_sc["n0790r1"]["url"] == ""
    assert post_sc["n0790r1"]["title"] != ""


def test_1999_era3_missing_from_distribution_rows():
    mailings = _parse_fixture(1999)
    assert set(mailings.keys()) == {"1999-02", "1999-05"}
    post_dub = {p["paper_id"]: p for p in mailings["1999-05"]}
    assert "n1198" in post_dub
    assert post_dub["n1198"]["url"] == ""
    assert "sd-5-1999" in post_dub
    assert post_dub["sd-5-1999"]["url"] == ""


def test_2000_era4_fixed_width_pre_wrapped_title_and_author():
    mailings = _parse_fixture(2000)
    assert set(mailings.keys()) == {"2000-01", "2000-11"}
    post_tor = {p["paper_id"]: p for p in mailings["2000-11"]}
    n1268 = post_tor["n1268"]
    assert n1268["type"] == "pdf"
    assert n1268["title"] == "Member Access Control and Nested Classes"
    assert n1268["authors"] == ["Alan Griffiths", "Mark Radford"]
    n1269 = post_tor["n1269"]
    assert "(Revision 16)" in n1269["title"]
    assert n1269["url"] == ""


def test_2001_era4_mixed_pre_and_5col_table():
    mailings = _parse_fixture(2001)
    assert set(mailings.keys()) == {"2001-03", "2001-09"}
    pre_cop = {p["paper_id"]: p for p in mailings["2001-03"]}
    assert pre_cop["n1288"]["authors"] == ["Stephen D. Clamage"]
    assert "April 30-May 4, 2001" in pre_cop["n1288"]["title"]

    pre_red = {p["paper_id"]: p for p in mailings["2001-09"]}
    assert pre_red["sd-1-2001"]["document_date"] == "2001-09-11"
    assert pre_red["sd-1-2001"]["title"] == "2001 J16 Document List"


def test_2002_era4_5col_and_4col_tables():
    mailings = _parse_fixture(2002)
    assert set(mailings.keys()) == {"2002-03", "2002-05"}
    pre_cur = {p["paper_id"]: p for p in mailings["2002-03"]}
    assert pre_cur["n1344"]["document_date"] == "2002-03-01"
    assert pre_cur["n1344"]["authors"] == ["Herb Sutter"]

    post_cur = {p["paper_id"]: p for p in mailings["2002-05"]}
    assert post_cur["n1357"]["authors"] == ["Herb Sutter"]
    assert "Minutes" in post_cur["n1357"]["title"]


def test_2003_era4_4col_table():
    mailings = _parse_fixture(2003)
    assert list(mailings.keys()) == ["2003-03"]
    pre_ox = {p["paper_id"]: p for p in mailings["2003-03"]}
    assert pre_ox["n1420"]["authors"] == ["Carl Daniel"]
    assert pre_ox["n1420"]["mailing_label"] == "pre-Oxford"


def test_2004_era5_header_inheritance_for_headerless_redmond_table():
    mailings = _parse_fixture(2004)
    assert set(mailings.keys()) == {"2004-02", "2004-07", "2004-09"}
    pre_red = {p["paper_id"]: p for p in mailings["2004-09"]}
    assert pre_red["sd-5-2004"]["mailing_label"] == "pre-Redmond"
    assert pre_red["sd-5-2004"]["document_date"] == "2004-09-10"
    assert "Joint Mailing" in pre_red["sd-5-2004"]["title"]


def test_2006_era5_hyphenated_anchor_label_and_subgroup():
    mailings = _parse_fixture(2006)
    assert set(mailings.keys()) == {"2006-02", "2006-09"}
    assert mailings["2006-02"][0]["mailing_label"] == "pre-Berlin"
    sep = {p["paper_id"]: p for p in mailings["2006-09"]}
    assert sep["n2052"]["subgroup"] == "Core/Evolution"


def test_2010_era5_pl2216_and_previousxa0version_header():
    mailings = _parse_fixture(2010)
    assert list(mailings.keys()) == ["2010-03"]
    papers = mailings["2010-03"]
    assert any(p["title"] == "2010 PL22.16/WG21 document list" for p in papers)


def test_2011_era5_fixes_j16_and_pl2216_column_shift():
    mailings = _parse_fixture(2011)
    assert set(mailings.keys()) == {"2011-02", "2011-04"}
    for mid in ("2011-02", "2011-04"):
        by_id = {p["paper_id"]: p for p in mailings[mid]}
        assert by_id["sd-1-2011"]["title"] == "2011 PL22.16/WG21 document list"
        assert by_id["sd-1-2011"]["authors"] == ["Clark Nelson"]
        assert by_id["sd-1-2011"]["document_date"].startswith("2011-")


def test_2012_era5_9col_pl2216_with_disposition():
    mailings = _parse_fixture(2012)
    assert list(mailings.keys()) == ["2012-01"]
    by_id = {p["paper_id"]: p for p in mailings["2012-01"]}
    assert by_id["sd-1-2012"]["title"] == "2012 PL22.16/WG21 document list"
    assert by_id["sd-1-2012"]["authors"] == ["Clark Nelson"]


def test_2013_era6_colspan_phase_label_and_inherited_headers():
    mailings = _parse_fixture(2013)
    assert set(mailings.keys()) == {"2013-01", "2013-03"}
    assert mailings["2013-01"][0]["mailing_label"] == ""
    assert mailings["2013-03"][0]["mailing_label"] == "pre-Bristol"


def test_2015_era6_space_separated_colspan_label_and_missing_row():
    mailings = _parse_fixture(2015)
    assert set(mailings.keys()) == {"2015-02", "2015-04"}
    assert mailings["2015-02"][0]["mailing_label"] == "mid-meeting"
    assert mailings["2015-04"][0]["mailing_label"] == "pre-Lenexa"
    feb = {p["paper_id"]: p for p in mailings["2015-02"]}
    assert "n4341" in feb
    assert feb["n4341"]["url"] == ""


def test_2026_era6_unclosed_th_and_anchor_label():
    mailings = _parse_fixture(2026)
    assert set(mailings.keys()) == {"2026-01", "2026-02"}
    assert mailings["2026-01"][0]["paper_id"] == "n5034"
    assert mailings["2026-01"][0]["mailing_label"] == ""
    assert mailings["2026-02"][0]["mailing_label"] == "pre-Croydon"


def test_format_priority_order():
    html = """\
<html><body><ul>
<li>WG21/N0901 <a href="N0901.ps">[PS]</a> <a href="N0901.asc">[ASCII]</a> <a href="N0901.pdf">[PDF]</a> <a href="N0901.html">[HTML]</a><br><b>All formats</b><br><i>Alice</i>
<li>WG21/N0902 <a href="N0902.ps">[PS]</a> <a href="N0902.asc">[ASCII]</a> <a href="N0902.txt">[TXT]</a><br><b>Text over ASCII over PS</b><br><i>Bob</i>
<li>WG21/N0903 <a href="N0903.ps">[PS]</a> <a href="N0903.asc">[ASCII]</a><br><b>ASCII over PS</b><br><i>Carol</i>
</ul></body></html>
"""
    mailings = parse_all_mailings(html, f"{BASE_URL}/1994/")
    by_id = {p["paper_id"]: p for p in mailings["1994-01"]}
    assert by_id["n0901"]["type"] == "html"
    assert by_id["n0902"]["type"] == "txt"
    assert by_id["n0903"]["type"] == "asc"


def test_secondary_link_to_other_paper_does_not_hijack_paper_id():
    html = """\
<html><body><ul>
<li>WG21/N0609 <a href="N0609.ps">[PS]</a> <a href="N0609.pdf">[PDF]</a> (replaces <a href="N0500.html">N0500</a>)<br><b>Voting Rights</b><br><i>Dmitry Lenkov</i>
<li>WG21/SD-1 <a href="SD1.pdf">[PDF]</a> (see <a href="N0501.html">N0501</a>)<br><b>Document List</b><br><i>Clark Nelson</i>
</ul></body></html>
"""
    mailings = parse_all_mailings(html, f"{BASE_URL}/1994/")
    papers = mailings["1994-01"]
    by_id = {p["paper_id"]: p for p in papers}
    assert set(by_id.keys()) == {"n0609", "sd-1-1994"}
    assert by_id["n0609"]["type"] == "pdf"
    assert by_id["n0609"]["url"].endswith("/1994/N0609.pdf")
    assert by_id["sd-1-1994"]["type"] == "pdf"
    assert by_id["sd-1-1994"]["url"].endswith("/1994/SD1.pdf")


def test_non_anchor_section_tags_match_and_extract_labels():
    html = """\
<html><body>
<h2 id="mailing2026-05">mailing2026-05 post-Croydon</h2>
<table>
<tr><td><a href="p3000r1.pdf">P3000R1</a></td><td>Paper Five</td><td>Alice</td><td>2026-05-01</td><td>2026-05</td><td></td><td>EWG</td><td></td></tr>
</table>

<div id="mailing2026-04">mailing2026-04 pre-Croydon</div>
<table>
<tr><td><a href="p3001r0.pdf">P3001R0</a></td><td>Paper Four</td><td>Bob</td><td>2026-04-01</td><td>2026-04</td><td></td><td>CWG</td><td></td></tr>
</table>

<section id="mailing2026-03">
<table>
<tr><th colspan="8">mailing2026-03 pre-Spring</th></tr>
<tr><td><a href="p3002r0.pdf">P3002R0</a></td><td>Paper Three</td><td>Carol</td><td>2026-03-01</td><td>2026-03</td><td></td><td>LWG</td><td></td></tr>
</table>
</section>

<table id="mailing2026-02">
<tr><th colspan="8">mailing2026-02 pre-Winter</th></tr>
<tr><td><a href="p3003r0.pdf">P3003R0</a></td><td>Paper Two</td><td>Dave</td><td>2026-02-01</td><td>2026-02</td><td></td><td>LEWG</td><td></td></tr>
</table>

<span id="mailing2026-01">mailing2026-01 mid-meeting</span>
<table>
<tr><td><a href="p3004r0.pdf">P3004R0</a></td><td>Paper One</td><td>Eve</td><td>2026-01-01</td><td>2026-01</td><td></td><td>SG1</td><td></td></tr>
</table>
</body></html>
"""
    mailings = parse_all_mailings(html, f"{BASE_URL}/2026/")
    assert set(mailings.keys()) == {
        "2026-05",
        "2026-04",
        "2026-03",
        "2026-02",
        "2026-01",
    }
    assert mailings["2026-05"][0]["paper_id"] == "p3000r1"
    assert mailings["2026-05"][0]["mailing_label"] == "post-Croydon"
    assert mailings["2026-04"][0]["paper_id"] == "p3001r0"
    assert mailings["2026-04"][0]["mailing_label"] == "pre-Croydon"
    assert mailings["2026-03"][0]["paper_id"] == "p3002r0"
    assert mailings["2026-03"][0]["mailing_label"] == "pre-Spring"
    assert mailings["2026-02"][0]["paper_id"] == "p3003r0"
    assert mailings["2026-02"][0]["mailing_label"] == "pre-Winter"
    assert mailings["2026-01"][0]["paper_id"] == "p3004r0"
    assert mailings["2026-01"][0]["mailing_label"] == "mid-meeting"


def test_colspan_one_does_not_drop_headers_or_rows():
    html = """\
<html><body>
<a id="mailing2026-05">mailing2026-05</a>
<table>
<tr><th colspan="9">mailing2026-05 post-Croydon</th></tr>
<tr>
  <th colspan="1">WG21 Number</th>
  <th colspan="1">J16 Number</th>
  <th colspan="1">Title</th>
  <th colspan="1">Author</th>
  <th colspan="1">Document Date</th>
  <th colspan="1">Mailing Date</th>
  <th colspan="1">Previous Version</th>
  <th colspan="1">Subgroup</th>
  <th colspan="1">Disposition</th>
</tr>
<tr><td colspan="9">Section separator note</td></tr>
<tr>
  <td colspan="1"><a href="p4100r0.pdf">P4100R0</a></td>
  <td colspan="1">26-0001</td>
  <td colspan="1">Valid Colspan One Row</td>
  <td colspan="1">Alice Smith</td>
  <td colspan="1">2026-05-01</td>
  <td colspan="1">2026-05</td>
  <td colspan="1"></td>
  <td colspan="1">EWG</td>
  <td colspan="1"></td>
</tr>
<tr>
  <td colspan="abc"><a href="p4101r0.html">P4101R0</a></td>
  <td>26-0002</td>
  <td>Non-numeric Colspan Row</td>
  <td>Bob Jones</td>
  <td>2026-05-02</td>
  <td>2026-05</td>
  <td></td>
  <td>CWG</td>
  <td></td>
</tr>
</table>
</body></html>
"""
    mailings = parse_all_mailings(html, f"{BASE_URL}/2026/")
    assert "2026-05" in mailings
    by_id = {p["paper_id"]: p for p in mailings["2026-05"]}
    assert set(by_id.keys()) == {"p4100r0", "p4101r0"}
    assert by_id["p4100r0"]["title"] == "Valid Colspan One Row"
    assert by_id["p4100r0"]["mailing_label"] == "post-Croydon"
    assert by_id["p4101r0"]["title"] == "Non-numeric Colspan Row"


def test_multiple_tables_in_single_section_slice():
    html = """\
<html><body>
<a id="mailing2026-05">mailing2026-05</a>
<table>
<tr><td>Navigation / banner layout table</td></tr>
</table>
<table>
<tr><th colspan="9">mailing2026-05 post-Croydon</th></tr>
<tr>
  <th>WG21 Number</th><th>J16 Number</th><th>Title</th><th>Author</th>
  <th>Document Date</th><th>Mailing Date</th><th>Previous Version</th>
  <th>Subgroup</th><th>Disposition</th>
</tr>
<tr>
  <td><a href="p4200r0.pdf">P4200R0</a></td><td>26-0010</td><td>First Table Paper</td><td>Alice</td>
  <td>2026-05-01</td><td>2026-05</td><td></td><td>EWG</td><td></td>
</tr>
</table>
<table>
<tr>
  <td><a href="p4201r0.html">P4201R0</a></td><td>26-0011</td><td>Second Table Paper</td><td>Bob</td>
  <td>2026-05-02</td><td>2026-05</td><td></td><td>CWG</td><td></td>
</tr>
</table>
</body></html>
"""
    mailings = parse_all_mailings(html, f"{BASE_URL}/2026/")
    assert "2026-05" in mailings
    by_id = {p["paper_id"]: p for p in mailings["2026-05"]}
    assert set(by_id.keys()) == {"p4200r0", "p4201r0"}
    assert by_id["p4200r0"]["title"] == "First Table Paper"
    assert by_id["p4200r0"]["mailing_label"] == "post-Croydon"
    assert by_id["p4201r0"]["title"] == "Second Table Paper"
    assert by_id["p4201r0"]["mailing_label"] == "post-Croydon"


def test_dedupe_by_paper_id_prefers_url_and_better_format():
    html = """\
<html><body>
<a id="mailing2026-05">mailing2026-05</a>
<table>
<tr><td><a href="p4300r0.pdf">P4300R0</a></td><td>PDF First</td><td>Alice</td><td>2026-05-01</td><td>2026-05</td><td></td><td>EWG</td><td></td></tr>
<tr><td><a href="p4300r0.html">P4300R0</a></td><td>HTML Second</td><td>Alice</td><td>2026-05-01</td><td>2026-05</td><td></td><td>EWG</td><td></td></tr>
<tr><td>P4301R0</td><td>Unlinked First</td><td>Bob</td><td>2026-05-01</td><td>2026-05</td><td></td><td>CWG</td><td></td></tr>
<tr><td><a href="p4301r0.ps">P4301R0</a></td><td>Linked PS Second</td><td>Bob</td><td>2026-05-01</td><td>2026-05</td><td></td><td>CWG</td><td></td></tr>
<tr><td><a href="p4302r0.html">P4302R0</a></td><td>HTML First</td><td>Carol</td><td>2026-05-01</td><td>2026-05</td><td></td><td>LWG</td><td></td></tr>
<tr><td><a href="p4302r0.pdf">P4302R0</a></td><td>PDF Second</td><td>Carol</td><td>2026-05-01</td><td>2026-05</td><td></td><td>LWG</td><td></td></tr>
</table>
</body></html>
"""
    mailings = parse_all_mailings(html, f"{BASE_URL}/2026/")
    papers = mailings["2026-05"]
    assert [p["paper_id"] for p in papers] == ["p4300r0", "p4301r0", "p4302r0"]
    by_id = {p["paper_id"]: p for p in papers}
    assert by_id["p4300r0"]["type"] == "html"
    assert by_id["p4300r0"]["url"].endswith("/2026/p4300r0.html")
    assert by_id["p4301r0"]["type"] == "ps"
    assert by_id["p4301r0"]["url"].endswith("/2026/p4301r0.ps")
    assert by_id["p4302r0"]["type"] == "html"
    assert by_id["p4302r0"]["url"].endswith("/2026/p4302r0.html")


def test_compound_extensions_not_matched_as_ps_or_tar():
    html = """\
<html><body><ul>
<li>WG21/N0130 <a href="N0130.ps.gz">[PS.GZ]</a> <a href="N0130.asc">[ASCII]</a><br><b>ASCII Beats Compound PS</b><br><i>Alice</i>
<li>WG21/N0131 <a href="N0131.ps.gz">[PS.GZ]</a> <a href="N0131.txt">[TXT]</a><br><b>TXT Beats Compound PS</b><br><i>Bob</i>
<li>WG21/N0132 <a href="N0132.ps.gz">[PS.GZ]</a> <a href="N0132.pdf">[PDF]</a><br><b>PDF Beats Compound PS</b><br><i>Carol</i>
<li>WG21/N0133 <a href="N0133.ps.gz">[PS.GZ]</a><br><b>Only Compound PS</b><br><i>Dave</i>
<li>WG21/N0134 <a href="n0134.tar.gz">[TAR.GZ]</a><br><b>Only Compound TAR</b><br><i>Eve</i>
</ul></body></html>
"""
    mailings = parse_all_mailings(html, f"{BASE_URL}/1992/")
    by_id = {p["paper_id"]: p for ps in mailings.values() for p in ps}
    assert by_id["n0130"]["type"] == "asc"
    assert by_id["n0130"]["url"].endswith("/1992/N0130.asc")
    assert by_id["n0131"]["type"] == "txt"
    assert by_id["n0131"]["url"].endswith("/1992/N0131.txt")
    assert by_id["n0132"]["type"] == "pdf"
    assert by_id["n0132"]["url"].endswith("/1992/N0132.pdf")
    assert by_id["n0133"]["type"] != "ps"
    assert by_id["n0133"]["type"] == "gz"
    assert by_id["n0133"]["filename"] == "n0133.ps.gz"
    assert by_id["n0134"]["type"] != "tar"
    assert by_id["n0134"]["type"] == "gz"
    assert by_id["n0134"]["filename"] == "n0134.tar.gz"


def test_inherited_headers_not_applied_across_column_arity_mismatch():
    html = """\
<html><body>
<a id="mailing2002-03">mailing2002-03</a>
<table>
<tr>
  <th>WG21 Number</th>
  <th>Title</th>
  <th>Author</th>
  <th>Document Date</th>
  <th>Subgroup</th>
</tr>
<tr>
  <td><a href="n1344.pdf">N1344</a></td>
  <td>Five Column Paper</td>
  <td>Herb Sutter</td>
  <td>2002-03-01</td>
  <td>Core</td>
</tr>
</table>

<a id="mailing2002-05">mailing2002-05</a>
<table>
<tr>
  <td><a href="n1357.pdf">N1357</a></td>
  <td>02-0015</td>
  <td>Four Column Headerless Paper</td>
  <td>Bjarne Stroustrup</td>
</tr>
</table>

<a id="mailing2002-07">mailing2002-07</a>
<table>
<tr>
  <th>J16 Number</th>
  <th>WG21 Number</th>
  <th>Title</th>
  <th>Author</th>
  <th>Document Date</th>
</tr>
<tr>
  <td>02-0020</td>
  <td><a href="n1360.pdf">N1360</a></td>
  <td>J16 First Five Column Paper</td>
  <td>Clark Nelson</td>
  <td>2002-07-01</td>
</tr>
</table>

<a id="mailing2002-09">mailing2002-09</a>
<table>
<tr>
  <td><a href="n1370.pdf">N1370</a></td>
  <td>02-0030</td>
  <td>Second Four Column Headerless Paper</td>
  <td>Andrew Koenig</td>
</tr>
</table>
</body></html>
"""
    mailings = parse_all_mailings(html, f"{BASE_URL}/2002/")
    assert set(mailings.keys()) == {"2002-03", "2002-05", "2002-07", "2002-09"}

    p_05 = mailings["2002-05"][0]
    assert p_05["paper_id"] == "n1357"
    assert p_05["title"] == "Four Column Headerless Paper"
    assert p_05["authors"] == ["Bjarne Stroustrup"]

    p_09 = mailings["2002-09"][0]
    assert p_09["paper_id"] == "n1370"
    assert p_09["title"] == "Second Four Column Headerless Paper"
    assert p_09["authors"] == ["Andrew Koenig"]


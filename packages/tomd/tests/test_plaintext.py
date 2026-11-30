#
# Copyright (c) 2026 Rob Beeston (rob@cppalliance.org)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""Tests for lib.pdf.plaintext: tables typed with spaces in a monospace font."""

from tomd.lib.pdf.plaintext import find_plaintext_tables
from tomd.lib.pdf.types import Block, Line, Span

_CW = 6.0      # character width
_H = 10.0      # line height


def _line(text, row, col=0, page=0, mono=True):
    x0, y0 = 50 + col * _CW, 100 + row * 12.0
    bbox = (x0, y0, x0 + len(text) * _CW, y0 + _H)
    return Line(spans=[Span(text=text, monospace=mono, bbox=bbox)], bbox=bbox, page_num=page)


def _block(texts, page=0, mono=True):
    lines = [_line(t, i, page=page, mono=mono) for i, t in enumerate(texts)]
    return Block(lines=lines, page_num=page)


def test_attendance_table_with_header_is_read():
    blk = _block(["Name                Affiliation       Stat   M",
                  "Koenig, Andrew      AT&T Bell Labs    A      V",
                  "Bruck, Dag          Dynasim AB        P      V",
                  "Spicer, John        Edison Design     A      A"])
    out = find_plaintext_tables([blk])
    assert len(out) == 1
    rows = out[0].text_rows()
    assert rows[0] == ["Name", "Affiliation", "Stat", "M"]
    assert rows[2] == ["Bruck, Dag", "Dynasim AB", "P", "V"]
    assert out[0].source == "plaintext"


def test_row_cut_into_pieces_on_one_baseline_is_one_row():
    lines = []
    for i, (a, b) in enumerate([("Group", "Liaison"), ("WG11", "Keld Simonsen"), ("WG14", "Tom Plum")]):
        lines += [_line(a, i, col=0), _line(b, i, col=20)]
    out = find_plaintext_tables([Block(lines=lines, page_num=0)])
    assert [r for r in out[0].text_rows()] == [["Group", "Liaison"], ["WG11", "Keld Simonsen"], ["WG14", "Tom Plum"]]


def test_label_value_block_is_not_a_table():
    blk = _block(["Doc No:        X3J16/96-0051",
                  "Date:          6 March 1996",
                  "Reply to:     Roland Hartinger"])
    assert find_plaintext_tables([blk]) == []


def test_code_with_aligned_comments_is_not_a_table():
    blk = _block(["int x = 0;          // the count",
                  "int y = f(x);       // the result",
                  "return x + y;       // done"])
    assert find_plaintext_tables([blk]) == []


def test_two_columns_without_a_header_row_are_not_a_table():
    blk = _block(["24.4.1 [lib.istream.iterator]     Move to 27.6.1",
                  "24.4.2 [lib.ostream.iterator]     Move to 27.6.2",
                  "24.4.3 [lib.istreambuf.iterator]  Move to 27.5"])
    assert find_plaintext_tables([blk]) == []


def test_proportional_text_is_ignored():
    blk = _block(["Name                Affiliation       Stat",
                  "Koenig, Andrew      AT&T Bell Labs    A",
                  "Bruck, Dag          Dynasim AB        P"], mono=False)
    assert find_plaintext_tables([blk]) == []


def test_wrapped_cell_joins_the_row_above():
    blk = _block(["Section        Changes",
                  "24.3.1         Move the iterator",
                  "               requirements here",
                  "24.3.2         Remove it"])
    rows = find_plaintext_tables([blk])[0].text_rows()
    assert rows == [["Section", "Changes"], ["24.3.1", "Move the iterator requirements here"], ["24.3.2", "Remove it"]]


def test_a_drawing_in_characters_is_not_a_table():
    blk = _block(["Lane 0          Lane 1          Lane 2",
                  "  op              op              op",
                  " /  \\            /  \\            /  \\",
                  "op  e8          op  e9          op  e10",
                  " |               |               |",
                  " ↓               ↓               ↓"])
    assert find_plaintext_tables([blk]) == []


def test_monospace_lines_in_a_typeset_paper_are_code_not_tables():
    table = _block(["Name                Affiliation       Stat",
                    "Koenig, Andrew      AT&T Bell Labs    A",
                    "Bruck, Dag          Dynasim AB        P"])
    prose = Block(lines=[_line("This page is typeset prose in a proportional font, " * 3, 10 + i, mono=False)
                         for i in range(6)], page_num=0)
    assert find_plaintext_tables([table, prose]) == []

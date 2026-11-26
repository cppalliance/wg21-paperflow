#
# Copyright (c) 2026 Rob Beeston (rob@cppalliance.org)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

r"""Tables typed as plain text: monospace lines whose columns are lined up with spaces.

  observation  in a monospace font every character has the same width, so a
               column boundary is a vertical stripe of blank character
               positions (2 or more wide) shared by consecutive lines;
  hypothesis   lines that share such a stripe are rows of a table, the stripes
               its column boundaries;
  validation   aligned layout is not a table: a block whose first column is
               "Label:" cells is a key/value block (title-page fields, an issue
               header), a block whose lines end like statements or carry
               comments is code, a block of symbols (/ \ | and box or arrow
               characters) is a drawing, and a block of only two columns must open with
               a header row that names its columns (words, no numbers or
               references), because two-column lists, address blocks and
               hanging indents line up the same way.

Older WG21 papers (the 1990s) were typed this way; tomd's other readers see no
table there. Only papers typed as plain text (mostly monospace) are read: in a
typeset paper, monospace text is a code listing, and its alignment is code. Measured on 50 keyed 1990s papers before use. A block is a table
candidate like any other ("plaintext").
"""

import dataclasses
import logging
import re
import statistics
from collections import defaultdict

from .runctx import current
from .types import Block, Line, TableCandidate

_log = logging.getLogger(__name__)

_MONO_SHARE = 0.8          # a monospace line: this share of its characters
_PLAIN_DOC = 0.8           # a paper typed as plain text: this share of its characters monospace
_MIN_GAP = 2               # a column boundary: a blank stripe this many characters wide
_MIN_LINES = 3             # rows (lines) a block needs
_LINE_GAP = 2.2            # consecutive lines: baseline gap at most this many line heights (one blank line)
_WRAP_GAP = 1.3            # a wrapped cell's next line sits at most this many line heights below
_SAME_ROW = 0.3            # pieces whose baselines differ by at most this share of a line height are one row
_SIDES = 0.6               # a stripe: this share of lines have text on both sides of it
_LABELS = 0.8              # a key/value block: this share of first-column cells end with ":"
_CODE = 0.3                # code: this share of lines end like a statement or carry a comment
_HEADER_WORDS = 4          # a header cell: at most this many words
_DRAWING = 0.3             # a drawing: this share of the filled cells hold no letter or digit
_CODE_END = re.compile(r"(;|\{|\}|\\)\s*$")       # a statement, a brace, a macro line continuation
_COMMENT = re.compile(r"//|/\*")
_NOT_HEADER = re.compile(r"[\d\[\]{}();=<>:]")
_BOX_CHARS = re.compile(r"[\u2500-\u257f\u2190-\u21ff]")   # box drawing, arrows
_RULE_LINE = re.compile(r"^[\s\-=_+|*]+$")


def _mono(line: Line) -> bool:
    chars = sum(len(s.text.strip()) for s in line.spans)
    mono = sum(len(s.text.strip()) for s in line.spans if s.monospace)
    return chars > 0 and mono >= _MONO_SHARE * chars


def _char_width(lines: list[Line]) -> float | None:
    ws = [(s.bbox[2] - s.bbox[0]) / len(s.text) for ln in lines for s in ln.spans
          if s.monospace and len(s.text) >= 5 and s.bbox[2] > s.bbox[0]]
    return statistics.median(ws) if ws else None


def _chars(line: Line, cw: float) -> list[tuple[int, str, object]]:
    """(character column, character, span) for every character of the line."""
    out = []
    for s in line.spans:
        start = int(round(s.bbox[0] / cw))
        out += [(start + i, ch, s) for i, ch in enumerate(s.text)]
    return out


def _occupied(chars) -> set[int]:
    return {c for c, ch, _ in chars if not ch.isspace()}


def _gap_width(occ: set[int], a: int, b: int) -> int:
    """Width of the line's own blank run around columns a..b."""
    lo, hi = a, b
    while lo - 1 >= min(occ) and lo - 1 not in occ:
        lo -= 1
    while hi + 1 <= max(occ) and hi + 1 not in occ:
        hi += 1
    return hi - lo + 1


def _stripes(occs: list[set[int]]) -> list[tuple[int, int]]:
    """Column boundaries (start, end): runs of character columns blank in every line, with
    text on both sides and a blank run at least _MIN_GAP wide in at least _SIDES of the lines
    (a long cell may leave one space in its own row)."""
    lo, hi = min(min(o) for o in occs), max(max(o) for o in occs)
    blank = [c for c in range(lo, hi + 1) if all(c not in o for o in occs)]
    runs: list[list[int]] = []
    for c in blank:
        if runs and c == runs[-1][-1] + 1:
            runs[-1].append(c)
        else:
            runs.append([c])
    out = []
    for r in runs:
        both = [o for o in occs if min(o) < r[0] and max(o) > r[-1]]
        wide = sum(1 for o in both if _gap_width(o, r[0], r[-1]) >= _MIN_GAP)
        if len(both) >= _SIDES * len(occs) and wide >= _SIDES * len(occs):
            out.append((r[0], r[-1]))
    return out


def _cell_line(chars, a: int, b: int, line: Line, cw: float) -> Line | None:
    """The part of the line between character columns a and b (exclusive) as a Line."""
    sel = [(c, ch, s) for c, ch, s in chars if a <= c < b]
    while sel and sel[0][1].isspace():
        sel.pop(0)
    while sel and sel[-1][1].isspace():
        sel.pop()
    if not sel:
        return None
    spans, cur = [], []
    for item in sel:
        if cur and item[2] is not cur[-1][2]:
            spans.append(cur)
            cur = []
        cur.append(item)
    spans.append(cur)
    out = []
    for part in spans:
        s = part[0][2]
        x0, x1 = part[0][0] * cw, (part[-1][0] + 1) * cw
        out.append(dataclasses.replace(s, text="".join(ch for _, ch, _ in part),
                                       bbox=(x0, s.bbox[1], x1, s.bbox[3])))
    return Line(spans=out, page_num=line.page_num,
                bbox=(out[0].bbox[0], line.bbox[1], out[-1].bbox[2], line.bbox[3]))


def _verdict(rows: list[list[str]], texts: list[str]) -> str | None:
    """Why this aligned block is not a table, or None when it is one."""
    firsts = [r[0] for r in rows if r[0]]
    if firsts and sum(f.endswith(":") for f in firsts) >= _LABELS * len(firsts):
        return "plain text, not a table: key/value block (Label: cells)"
    cells = [c for r in rows for c in r if c]
    if (any(_BOX_CHARS.search(c) for c in cells)
            or sum(not any(ch.isalnum() for ch in c) for c in cells) >= _DRAWING * len(cells)):
        return "plain text, not a table: a drawing in characters"
    if sum(bool(_CODE_END.search(t) or _COMMENT.search(t)) for t in texts) >= _CODE * len(texts):
        return "plain text, not a table: code"
    if len(rows[0]) == 2:
        head = rows[0]
        if not (all(head) and all(len(c.split()) <= _HEADER_WORDS and not _NOT_HEADER.search(c) for c in head)):
            return "plain text, not a table: two columns without a header row"
    return None


def _block_table(block: list[Line], cw: float, stripes: list[tuple[int, int]]) -> TableCandidate | None:
    bounds = [0] + [(a + b + 1) // 2 for a, b in stripes] + [10 ** 6]
    rows: list[list[list[Line]]] = []
    texts: list[str] = []
    height = statistics.median([ln.bbox[3] - ln.bbox[1] for ln in block]) or 1.0
    prev = None
    for ln in block:
        if _RULE_LINE.match(ln.text):
            continue                                   # a dashed underline under the header
        chars = _chars(ln, cw)
        cells = [_cell_line(chars, bounds[k], bounds[k + 1], ln, cw) for k in range(len(bounds) - 1)]
        near = prev is not None and ln.bbox[3] - prev.bbox[3] <= _WRAP_GAP * height
        prev = ln
        if rows and cells[0] is None and not near:
            break                                      # a lone line below a gap (a page number): the table ended
        if rows and cells[0] is None and any(cells):
            for k, c in enumerate(cells):              # a wrapped cell: the line continues the row above
                if c is not None:
                    rows[-1][k].append(c)
            continue
        rows.append([[c] if c is not None else [] for c in cells])
        texts.append(ln.text.strip())
    if len(rows) < 2:
        return None
    cand = TableCandidate("plaintext", rows)
    why = _verdict(cand.text_rows(), texts)
    lines = [c for r in rows for cell in r for c in cell]
    page = block[0].page_num
    box = (min(c.bbox[0] for c in lines), min(c.bbox[1] for c in lines),
           max(c.bbox[2] for c in lines), max(c.bbox[3] for c in lines))
    if why:
        current().record.exclude("plaintext", page, box, why, "words")
        return None
    cand.bboxes = {page: box}
    cand.flags = ["stripes=%d" % len(stripes)]
    return cand


def _rows_of(lines: list[Line], height: float) -> list[Line]:
    """Lines on one baseline joined left to right (a reader may cut a row into pieces)."""
    lines = sorted(lines, key=lambda ln: (ln.bbox[3], ln.bbox[0]))
    rows: list[list[Line]] = []
    for ln in lines:
        if rows and abs(ln.bbox[3] - rows[-1][0].bbox[3]) <= _SAME_ROW * height:
            rows[-1].append(ln)
        else:
            rows.append([ln])
    out = []
    for r in rows:
        r.sort(key=lambda ln: ln.bbox[0])
        out.append(Line(spans=[s for ln in r for s in ln.spans], page_num=r[0].page_num,
                        bbox=(r[0].bbox[0], min(ln.bbox[1] for ln in r), r[-1].bbox[2], max(ln.bbox[3] for ln in r))))
    return out


def _trimmed(lines: list[Line], occs: list[set[int]], stripes: list[tuple[int, int]]) -> list[Line]:
    """The block without leading or trailing lines that hold text in one column only
    (a heading or a page number above or below the rows)."""
    def cols(o):
        edges = [a for a, _ in stripes] + [10 ** 6]
        starts = [-1] + [b for _, b in stripes]
        return sum(1 for a, b in zip(starts, edges) if any(a < c < b for c in o))
    lo, hi = 0, len(lines)
    while lo < hi and cols(occs[lo]) <= 1:
        lo += 1
    while hi > lo and cols(occs[hi - 1]) <= 1:
        hi -= 1
    return lines[lo:hi]


def find_plaintext_tables(blocks: list[Block]) -> list[TableCandidate]:
    """Tables typed with spaces in monospace text, one candidate per block of lines."""
    by_page: dict[int, list[Line]] = defaultdict(list)
    total = mono = 0
    for b in blocks:
        for ln in b.lines:
            for s in ln.spans:
                n = len(s.text.strip())
                total += n
                mono += n if s.monospace else 0
            if ln.text.strip() and _mono(ln):
                by_page[ln.page_num].append(ln)
    # Only papers typed as plain text: in a typeset paper, monospace text is a code listing.
    if mono < _PLAIN_DOC * max(total, 1):
        return []
    out: list[TableCandidate] = []
    for page, lines in sorted(by_page.items()):
        cw = _char_width(lines)
        if not cw:
            continue
        height = statistics.median([ln.bbox[3] - ln.bbox[1] for ln in lines]) or 1.0
        lines = _rows_of(lines, height)
        occs = [_occupied(_chars(ln, cw)) for ln in lines]
        i = 0
        while i < len(lines):
            best, kept = None, 0
            for j in range(i + 1, len(lines) + 1):
                if j - i >= 2 and lines[j - 1].bbox[3] - lines[j - 2].bbox[3] > _LINE_GAP * height:
                    break
                if not all(occs[i:j]):
                    break
                st = _stripes(occs[i:j])
                if not st or len(st) < kept:
                    break                              # a line that closes a column is not a row
                if j - i >= _MIN_LINES:
                    best, kept = (j, st), max(kept, len(st))
            if best:
                j, st = best
                rows = _trimmed(lines[i:j], occs[i:j], st)
                cand = _block_table(rows, cw, st) if len(rows) >= _MIN_LINES else None
                if cand:
                    out.append(cand)
                i = j
            else:
                i += 1
    if out:
        _log.debug("%d plain-text table candidate(s)", len(out))
    return out

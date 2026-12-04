#
# Copyright (c) 2026 Sergio DuBois (sentientsergio@gmail.com)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#
# Official repository: https://github.com/cppalliance/wg21-paperflow
#

"""WG21 mailing page scraper: fetches paper lists from open-std.org."""

from __future__ import annotations

import datetime
import logging
import re
import urllib.parse
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from mailing import DEFAULT_USER_AGENT
from mailing.early_papers import EARLY_PAPER_DATES
from mailing.historical_meetings import resolve_historical_meeting

logger = logging.getLogger(__name__)

BASE_URL = "https://www.open-std.org/jtc1/sc22/wg21/docs/papers"

_MAILING_ANCHOR_RE = re.compile(r"^mailing(\d{4}-\d{2})$")
_MAILING_ID_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_DATED_ANCHOR_RE = re.compile(r"^(\d{4}-\d{2})(?:[- ](.+))?$")

_PAPER_LINK_PATTERN = re.compile(
    r"((?:p\d+r\d+|n\d+(?:r\d+)?|sd-?\d+))\.([a-z0-9]+)\Z", re.IGNORECASE
)
_PAPER_ID_TEXT_RE = re.compile(
    r"\b(p\d+r\d+|n\d+(?:r\d+)?|sd-?\d+)\b", re.IGNORECASE
)
_WG21_PREFIX_ID_RE = re.compile(
    r"WG21/(p\d+r\d+|n\d+(?:r\d+)?|sd-?\d+)", re.IGNORECASE
)
_SD_NO_HYPHEN_RE = re.compile(r"^sd(\d+)$", re.IGNORECASE)
_SHORT_DATE_RE = re.compile(r"^(\d{2})-(\d{2})-(\d{2})$")
_PAGE_YEAR_RE = re.compile(r"(?:^|/)((?:19|20)\d{2})(?:/|$)")
_SECTION_TAG_NAMES = r"(?:a|h[1-6]|div|section|p|span|table)"
_SECTION_ANCHOR_RE = re.compile(
    rf"""<{_SECTION_TAG_NAMES}\s+(?:[^>]*\s)?(?:name|id)\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))[^>]*>""",
    re.IGNORECASE,
)
_FIXED_WIDTH_REC_RE = re.compile(r"^\d{2}-\d{4}")
_LOOSE_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
# Soft hyphens, Unicode hyphens/dashes, the minus sign, and the replacement character all
# appear between date parts on the 2005-2010 pages.
_DATE_SEPARATOR_RE = re.compile(r"[\u00ad\u2010-\u2015\u2212\ufffd]")
# A few 2004-2010 rows have a <td> with no opening <tr> right after a </tr>.
_MISSING_TR_RE = re.compile(r"(?i)(</tr>\s*)(<td\b)")
_STANDING_DOC_ID_RE = re.compile(r"^sd-\d+$")
_COMMITTEE_ONLY_PATH = "/jtc1/sc22/wg21/prot/"
_X3J16_REVISION_RE = re.compile(r"X3J16/(\d{2}-\d{4}R\d+)", re.IGNORECASE)

# The 1996 page relists three 1995 papers as later X3J16 revisions under the
# same WG21 number. Giving the revisions their own IDs keeps each year's
# document addressable instead of overwriting the 1995 row.
REVISION_ID_OVERRIDES: dict[tuple[int, str], str] = {
    (1996, "95-0190R1"): "n0790r1",
    (1996, "95-0201R4"): "n0801r4",
    (1996, "95-0201R5"): "n0801r5",
    (1996, "95-0218R1"): "n0818r1",
}

# Document dates open-std lists in a form that cannot be normalized. Each value
# comes from the paper itself.
DOCUMENT_DATE_OVERRIDES: dict[str, str] = {
    # Listed as "2004-07-??"; the paper header reads "16 Jul 2004".
    "n1661": "2004-07-16",
    # Listed (and headed) as "2008-1-5", which is day-month order: the PDF was
    # created 2008-05-19 for the 2008-05 mailing.
    "n2638": "2008-05-01",
}

_FORMAT_PRIORITY: dict[str, int] = {
    "html": 0,
    "htm": 1,
    "pdf": 2,
    "txt": 3,
    "asc": 4,
    "ps": 5,
}

_DEFAULT_8COL_HEADERS: dict[str, int] = {
    "wg21": 0,
    "title": 1,
    "author": 2,
    "document_date": 3,
    "mailing_date": 4,
    "previous_version": 5,
    "subgroup": 6,
    "disposition": 7,
}

_DEFAULT_9COL_HEADERS: dict[str, int] = {
    "wg21": 0,
    "j16": 1,
    "title": 2,
    "author": 3,
    "document_date": 4,
    "mailing_date": 5,
    "previous_version": 6,
    "subgroup": 7,
    "disposition": 8,
}

_LEGACY_5COL_HEADERS: dict[str, int] = {
    "wg21": 0,
    "title": 1,
    "author": 2,
    "document_date": 3,
    "subgroup": 4,
}

_ERA4_5COL_HEADERS: dict[str, int] = {
    "j16": 0,
    "wg21": 1,
    "title": 2,
    "author": 3,
    "document_date": 4,
}

_ERA4_4COL_HEADERS: dict[str, int] = {
    "wg21": 0,
    "j16": 1,
    "title": 2,
    "author": 3,
}


def _canonicalize_paper_id(paper_id: str) -> str:
    """Normalize a WG21 paper ID to lowercase canonical form (e.g. SD1 -> sd-1)."""
    pid = paper_id.strip().lower()
    return _SD_NO_HYPHEN_RE.sub(r"sd-\1", pid)


def _collapse_ws(text: str) -> str:
    return " ".join(text.split())


def _normalize_authors(raw: str) -> list[str]:
    cleaned = _collapse_ws(raw)
    if not cleaned:
        return []
    return [
        a.strip() for a in re.split(r",|\band\b", cleaned) if a.strip()
    ]


def _normalize_date(raw: str) -> str | None:
    """Return ``raw`` as a real ``YYYY-MM-DD`` date, or ``None`` if it is not one.

    Accepts ``YY-MM-DD`` (1990s/2000s pages), single-digit month/day parts, and
    non-ASCII dash separators. Partial dates such as ``2005-05`` return ``None``.
    """
    date_str = _DATE_SEPARATOR_RE.sub("-", raw.strip())
    if not date_str:
        return None
    m = _SHORT_DATE_RE.match(date_str)
    if m:
        yy = int(m.group(1))
        century = 1900 if yy >= 90 else 2000
        parts = (century + yy, int(m.group(2)), int(m.group(3)))
    else:
        m = _LOOSE_DATE_RE.match(date_str)
        if not m:
            logger.info("Dropping unparseable document date %r", raw)
            return None
        parts = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    try:
        return datetime.date(*parts).isoformat()
    except ValueError:
        logger.info("Dropping invalid document date %r", raw)
        return None


def _infer_intent(title: str) -> str | None:
    """Derive intent from the paper title prefix, if present.

    The WG21 document editor enforces two title conventions:
    - ``"Info: ..."`` - informational paper -> ``"info"``
    - ``"Ask: ..."`` - paper requesting a poll/vote -> ``"ask"``

    Returns ``None`` when neither prefix is present; callers omit the
    ``intent`` key from the row in that case.
    """
    title_s = title.strip()
    if title_s.startswith("Info:"):
        return "info"
    if title_s.startswith("Ask:"):
        return "ask"
    return None


def _select_best_link(
    links: list[Tag],
    page_url: str,
    *,
    fallback_paper_id: str | None = None,
) -> tuple[str | None, str, str, str | None, list[dict]]:
    """Select the highest-priority same-origin paper link from ``links``.

    Format priority: ``.html`` > ``.htm`` > ``.pdf`` > ``.txt`` > ``.asc`` > ``.ps``.
    When ``fallback_paper_id`` is provided, links matching that canonical paper
    ID always take precedence over links to other paper IDs.
    Returns ``(url, filename, file_ext, paper_id, raw_links)``.
    """
    base_netloc = urllib.parse.urlparse(BASE_URL).netloc
    canonical_fallback = (
        _canonicalize_paper_id(fallback_paper_id) if fallback_paper_id else None
    )
    raw_links: list[dict] = []
    best_key: tuple[int, int] | None = None
    best: tuple[str, str, str, str] | None = None

    for link in links:
        href = (link.get("href") or "").strip()
        if not href:
            continue
        absolute = urllib.parse.urljoin(page_url, href)
        raw_links.append({"href": absolute, "text": _collapse_ws(link.text)})

        parsed = urllib.parse.urlparse(absolute)
        if parsed.scheme not in ("https", "http") or parsed.netloc != base_netloc:
            logger.warning("Skipping off-origin paper URL %s", absolute)
            continue
        if parsed.path.lower().startswith(_COMMITTEE_ONLY_PATH):
            logger.info("Skipping committee-only paper URL %s", absolute)
            continue

        path_name = Path(parsed.path).name
        m = _PAPER_LINK_PATTERN.search(path_name)
        if m:
            pid = _canonicalize_paper_id(m.group(1))
            ext = m.group(2).lower()
            filename = m.group(0).lower()
            id_rank = (
                0 if (canonical_fallback is not None and pid == canonical_fallback) else 2
            )
        elif canonical_fallback:
            ext = Path(path_name).suffix.lstrip(".").lower()
            if not ext:
                continue
            pid = canonical_fallback
            filename = path_name.lower()
            id_rank = 1
        else:
            continue

        priority = _FORMAT_PRIORITY.get(ext, 99)
        key = (id_rank, priority)
        if best_key is None or key < best_key:
            best_key = key
            best = (absolute, filename, ext, pid)

    if best is None:
        return None, "", "", None, raw_links
    return best[0], best[1], best[2], best[3], raw_links


def _build_paper_row(
    *,
    paper_id: str,
    url: str,
    filename: str,
    file_ext: str,
    title: str,
    authors: list[str],
    document_date: str | None = None,
    subgroup: str = "",
    previous_version: str = "",
    previous_version_url: str = "",
    disposition: str = "",
    raw_columns: list[str] | None = None,
    raw_links: list[dict] | None = None,
) -> dict:
    canonical_id = _canonicalize_paper_id(paper_id)
    document_date = DOCUMENT_DATE_OVERRIDES.get(canonical_id, document_date)
    row: dict = {
        "url": url,
        "filename": filename,
        "type": file_ext,
        "paper_id": canonical_id,
        "title": title,
        "authors": authors,
        "document_date": document_date,
        "subgroup": subgroup,
        "previous_version": previous_version,
        "previous_version_url": previous_version_url,
        "disposition": disposition,
        "raw_columns": raw_columns if raw_columns is not None else [],
        "raw_links": raw_links if raw_links is not None else [],
    }
    intent = _infer_intent(title)
    if intent is not None:
        row["intent"] = intent
    return row


# ---------------------------------------------------------------------------
# Header-driven table parsing (2001-2026)
# ---------------------------------------------------------------------------


def _header_cell_text(th: Tag) -> str:
    """Return text belonging directly to a <th>, ignoring nested <tr>/<th>/<td>."""
    parts: list[str] = []
    for child in th.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag) and child.name not in ("tr", "th", "td", "table"):
            parts.append(child.get_text())
    return _collapse_ws("".join(parts))


def _normalize_header_name(text: str) -> str | None:
    h = text.strip().lower()
    if h in ("wg21 number", "doc. no.", "doc no", "doc. no"):
        return "wg21"
    if h in ("j16 number", "pl22.16 number", "x3j16 number"):
        return "j16"
    if h == "title":
        return "title"
    if h in ("author", "authors"):
        return "author"
    if h in ("document date", "date"):
        return "document_date"
    if h == "mailing date":
        return "mailing_date"
    if h == "previous version" or ("previous" in h and "version" in h):
        return "previous_version"
    if h == "subgroup":
        return "subgroup"
    if h == "disposition":
        return "disposition"
    return None


def _has_multi_colspan(cell: Tag) -> bool:
    """Return True only when ``cell`` has a ``colspan`` integer > 1."""
    raw = cell.get("colspan")
    if raw is None:
        return False
    if isinstance(raw, list):
        raw = raw[0] if raw else ""
    try:
        return int(str(raw).strip()) > 1
    except ValueError:
        return False


def _parse_table_header_map(table: Tag) -> tuple[dict[str, int], int] | None:
    """Inspect <th> cells in ``table`` to build a canonical column-index map and arity."""
    for row in table.find_all("tr"):
        if row.find_parent("table") is not table:
            continue
        ths = row.find_all("th", recursive=False)
        if not ths or any(_has_multi_colspan(th) for th in ths):
            continue
        col_map: dict[str, int] = {}
        for idx, th in enumerate(ths):
            key = _normalize_header_name(_header_cell_text(th))
            if key and key not in col_map:
                col_map[key] = idx
        if "wg21" in col_map and "title" in col_map:
            return col_map, len(ths)
    return None


def _extract_colspan_label(table: Tag, mailing_id: str) -> str:
    """Extract a mailing phase label from a ``<th colspan="...">`` banner row."""
    for row in table.find_all("tr")[:4]:
        if row.find_parent("table") is not table:
            continue
        ths = row.find_all("th", recursive=False)
        for th in ths:
            if not _has_multi_colspan(th):
                continue
            text = _header_cell_text(th)
            label = _extract_label_from_text(text, mailing_id)
            if label:
                return label
    return ""


def _infer_headerless_col_map(cells: list[Tag]) -> dict[str, int]:
    """Infer column layout for a headerless table row."""
    ncols = len(cells)
    # J16-number-first rows (2000-2001) keep that layout even when padded with
    # extra filler cells, so detect them by where the paper link sits.
    if ncols >= 4:
        c0_has_link = cells[0].find("a", href=True) is not None
        c1_has_link = cells[1].find("a", href=True) is not None
        if not c0_has_link and c1_has_link:
            if ncols == 4:
                return {"j16": 0, "wg21": 1, "title": 2, "author": 3}
            return _ERA4_5COL_HEADERS
    if ncols >= 9:
        return _DEFAULT_9COL_HEADERS
    if ncols >= 8:
        return _DEFAULT_8COL_HEADERS
    if ncols == 5:
        return _LEGACY_5COL_HEADERS
    if ncols == 4:
        return _ERA4_4COL_HEADERS
    return _DEFAULT_8COL_HEADERS


def _extract_paper_metadata_from_row(
    cells: list[Tag],
    page_url: str,
    col_map: dict[str, int] | None = None,
) -> dict | None:
    """Extract paper metadata from a WG21 mailing table row."""
    if not cells:
        return None

    resolved_map = col_map if col_map is not None else _infer_headerless_col_map(cells)
    raw_columns = [_collapse_ws(cell.text) for cell in cells]

    def _cell(key: str) -> Tag | None:
        idx = resolved_map.get(key)
        if idx is None or idx >= len(cells):
            return None
        return cells[idx]

    def _cell_text(key: str) -> str:
        c = _cell(key)
        return _collapse_ws(c.text) if c is not None else ""

    wg21_cell = _cell("wg21")
    if wg21_cell is None:
        return None

    wg21_text = _collapse_ws(wg21_cell.text)
    fallback_m = _PAPER_ID_TEXT_RE.search(wg21_text)
    fallback_pid = fallback_m.group(1) if fallback_m else None

    matched_url, filename, file_ext, paper_id, raw_links = _select_best_link(
        wg21_cell.find_all("a", href=True),
        page_url,
        fallback_paper_id=fallback_pid,
    )

    if paper_id is None:
        if fallback_pid is None:
            return None
        paper_id = _canonicalize_paper_id(fallback_pid)
        matched_url = ""
        filename = ""
        file_ext = ""

    title = _cell_text("title")
    authors = _normalize_authors(_cell_text("author"))
    document_date = _normalize_date(_cell_text("document_date"))
    subgroup = _cell_text("subgroup")
    disposition = _cell_text("disposition")

    previous_version = ""
    previous_version_url = ""
    prev_cell = _cell("previous_version")
    if prev_cell is not None:
        prev_link = prev_cell.find("a", href=True)
        if prev_link:
            prev_text = _collapse_ws(prev_link.text)
            if prev_text:
                previous_version = prev_text.lower()
                previous_version_url = urllib.parse.urljoin(
                    page_url, prev_link.get("href", "")
                )

    return _build_paper_row(
        paper_id=paper_id,
        url=matched_url or "",
        filename=filename,
        file_ext=file_ext,
        title=title,
        authors=authors,
        document_date=document_date,
        subgroup=subgroup,
        previous_version=previous_version,
        previous_version_url=previous_version_url,
        disposition=disposition,
        raw_columns=raw_columns,
        raw_links=raw_links,
    )


def _paper_rank(paper: dict) -> tuple[int, int]:
    """Return comparison rank for deduplicating rows with the same paper_id."""
    has_url = bool(paper.get("url"))
    ext = (paper.get("type") or "").lower()
    return (0 if has_url else 1, _FORMAT_PRIORITY.get(ext, 99))


def _dedupe_papers(papers: list[dict]) -> list[dict]:
    index_by_id: dict[str, int] = {}
    unique: list[dict] = []
    for p in papers:
        pid = p["paper_id"]
        if pid not in index_by_id:
            index_by_id[pid] = len(unique)
            unique.append(p)
        else:
            existing_idx = index_by_id[pid]
            if _paper_rank(p) < _paper_rank(unique[existing_idx]):
                unique[existing_idx] = p
    return unique


def _expand_colspans(cells: list[Tag]) -> list[Tag]:
    """Pad each ``colspan=N`` cell with N-1 empty cells so indices match columns."""
    expanded: list[Tag] = []
    for cell in cells:
        expanded.append(cell)
        if _has_multi_colspan(cell):
            raw = cell.get("colspan")
            span = int(str(raw[0] if isinstance(raw, list) else raw).strip())
            expanded.extend(Tag(name="td") for _ in range(span - 1))
    return expanded


def _parse_table_rows(
    table: Tag,
    page_url: str,
    col_map: dict[str, int] | None = None,
    *,
    col_map_arity: int | None = None,
) -> tuple[list[dict], tuple[dict[str, int], int] | None]:
    """Extract paper dicts from a single mailing table.

    Returns ``(papers, detected_header)`` where ``detected_header`` is
    ``(col_map, arity)`` when the table has its own header row, else the
    inherited ``(col_map, arity)`` if provided.
    """
    detected = _parse_table_header_map(table)
    detected_map = detected[0] if detected is not None else None
    inherited_arity = (
        col_map_arity
        if col_map_arity is not None
        else (max(col_map.values()) + 1 if col_map else None)
    )

    paper_rows: list[dict] = []
    for row in table.find_all("tr"):
        if row.find_parent("table") is not table:
            continue
        cells = row.find_all(["td", "th"], recursive=False)
        # Mailing banners are a single spanning cell. Data rows can also carry
        # a spanning filler cell (e.g. N1330 in 2001), so keep those and expand
        # the span to preserve column positions.
        if len(cells) < 2:
            continue
        cells = _expand_colspans(cells)
        if all(cell.name == "th" for cell in cells):
            continue
        if any(cell.find("table") is not None for cell in cells):
            continue
        if detected_map is not None:
            row_map = detected_map
        elif col_map is not None and len(cells) == inherited_arity:
            row_map = col_map
        else:
            row_map = _infer_headerless_col_map(cells)
        paper = _extract_paper_metadata_from_row(cells, page_url, col_map=row_map)
        if paper:
            paper_rows.append(paper)
    resolved_header = (
        detected
        if detected is not None
        else ((col_map, inherited_arity) if col_map is not None and inherited_arity is not None else None)
    )
    return _dedupe_papers(paper_rows), resolved_header


# ---------------------------------------------------------------------------
# Era 2-3: <ul><li> parser (1992-1999)
# ---------------------------------------------------------------------------


def _parse_ul_li_section(section_html: str, page_url: str) -> list[dict]:
    """Parse ``<li>WG21/N#### [PS] [PDF]<br><b>Title</b><br><i>Author</i>`` items."""
    parts = re.split(r"(?i)<li\b[^>]*>", section_html)[1:]
    year_m = _PAGE_YEAR_RE.search(urllib.parse.urlparse(page_url).path)
    page_year = int(year_m.group(1)) if year_m else None
    papers: list[dict] = []
    for part in parts:
        # Trim trailing closing container tags so we don't absorb later content.
        end_m = re.search(r"(?i)</(?:ul|ol|body|html)\b", part)
        if end_m:
            part = part[: end_m.start()]
        frag = BeautifulSoup(part, "html.parser")

        b_tag = frag.find("b")
        title = _collapse_ws(b_tag.text) if b_tag else ""
        i_tag = frag.find("i")
        authors = _normalize_authors(i_tag.text) if i_tag else []

        full_text = frag.get_text(" ", strip=True)
        id_m = _WG21_PREFIX_ID_RE.search(full_text) or _PAPER_ID_TEXT_RE.search(full_text)
        fallback_pid = id_m.group(1) if id_m else None

        matched_url, filename, file_ext, paper_id, raw_links = _select_best_link(
            frag.find_all("a", href=True),
            page_url,
            fallback_paper_id=fallback_pid,
        )

        if paper_id is None:
            if fallback_pid is None:
                continue
            paper_id = _canonicalize_paper_id(fallback_pid)
            matched_url = ""
            filename = ""
            file_ext = ""

        rev_m = _X3J16_REVISION_RE.search(full_text)
        if rev_m and page_year is not None:
            paper_id = REVISION_ID_OVERRIDES.get((page_year, rev_m.group(1).upper()), paper_id)

        papers.append(
            _build_paper_row(
                paper_id=paper_id,
                url=matched_url or "",
                filename=filename,
                file_ext=file_ext,
                title=title,
                authors=authors,
                raw_columns=[full_text],
                raw_links=raw_links,
            )
        )
    return _dedupe_papers(papers)


# ---------------------------------------------------------------------------
# Era 3: 1995 key-value <pre> parser (Post-Monterey, Pre-Tokyo, Post-Tokyo)
# ---------------------------------------------------------------------------


def _parse_kv_pre_section(section_html: str, page_url: str) -> list[dict]:
    """Parse 1995 key-value ``<pre>`` blocks (``X3J16 Number :...``)."""
    blocks = re.split(r"(?i)(?=X3J16\s+Number\s*:)", section_html)
    papers: list[dict] = []
    for block in blocks:
        if "WG21 Number" not in block:
            continue
        wg21_line = ""
        title = ""
        authors: list[str] = []
        for raw_line in block.splitlines():
            m = re.match(r"^\s*([A-Za-z0-9 ]+?)\s*:(.*)$", raw_line)
            if not m:
                continue
            key = m.group(1).strip().lower()
            val_html = m.group(2).strip()
            if key == "wg21 number":
                wg21_line = val_html
            elif key == "title":
                title = _collapse_ws(BeautifulSoup(val_html, "html.parser").get_text())
            elif key == "author":
                authors = _normalize_authors(
                    BeautifulSoup(val_html, "html.parser").get_text()
                )
        if not wg21_line:
            continue
        line_soup = BeautifulSoup(wg21_line, "html.parser")
        id_m = _PAPER_ID_TEXT_RE.search(line_soup.get_text())
        fallback_pid = id_m.group(1) if id_m else None
        matched_url, filename, file_ext, paper_id, raw_links = _select_best_link(
            line_soup.find_all("a", href=True),
            page_url,
            fallback_paper_id=fallback_pid,
        )
        if paper_id is None:
            if fallback_pid is None:
                continue
            paper_id = _canonicalize_paper_id(fallback_pid)
            matched_url = ""
            filename = ""
            file_ext = ""

        papers.append(
            _build_paper_row(
                paper_id=paper_id,
                url=matched_url or "",
                filename=filename,
                file_ext=file_ext,
                title=title,
                authors=authors,
                raw_columns=[_collapse_ws(line_soup.get_text()), title],
                raw_links=raw_links,
            )
        )
    return _dedupe_papers(papers)


# ---------------------------------------------------------------------------
# Era 4: 2000-2001 fixed-width <pre> parser
# ---------------------------------------------------------------------------


def _parse_fixed_width_pre_section(section_html: str, page_url: str) -> list[dict]:
    """Parse 2000-2001 fixed-width ``<pre>`` blocks with wrapped titles/authors.

    Columns in plain text:
    - ``0..10``:  J16 number (``00-0045   ``)
    - ``10..18``: WG21 number (``N1268   ``, ``SD-1    ``)
    - ``18..60``: Title (may wrap onto indented continuation lines)
    - ``60..``:   Author (may wrap onto indented continuation lines)
    """
    records: list[dict] = []
    current: dict | None = None

    for raw_line in section_html.splitlines():
        line_soup = BeautifulSoup(raw_line, "html.parser")
        text = line_soup.get_text()
        if _FIXED_WIDTH_REC_RE.match(text):
            if current is not None:
                records.append(current)
            wg21_text = text[10:18].strip()
            title_part = text[18:60].strip()
            author_part = text[60:].strip()
            current = {
                "wg21_text": wg21_text,
                "title_parts": [title_part] if title_part else [],
                "author_parts": [author_part] if author_part else [],
                "links": line_soup.find_all("a", href=True),
                "raw_lines": [text.rstrip()],
            }
        elif current is not None and text.startswith(" " * 15) and text.strip():
            title_part = text[18:60].strip()
            author_part = text[60:].strip()
            if title_part:
                current["title_parts"].append(title_part)
            if author_part:
                current["author_parts"].append(author_part)
            current["raw_lines"].append(text.rstrip())

    if current is not None:
        records.append(current)

    papers: list[dict] = []
    for rec in records:
        id_m = _PAPER_ID_TEXT_RE.search(rec["wg21_text"])
        fallback_pid = id_m.group(1) if id_m else None
        matched_url, filename, file_ext, paper_id, raw_links = _select_best_link(
            rec["links"],
            page_url,
            fallback_paper_id=fallback_pid,
        )
        if paper_id is None:
            if fallback_pid is None:
                continue
            paper_id = _canonicalize_paper_id(fallback_pid)
            matched_url = ""
            filename = ""
            file_ext = ""

        title = _collapse_ws(" ".join(rec["title_parts"]))
        authors = _normalize_authors(" ".join(rec["author_parts"]))
        papers.append(
            _build_paper_row(
                paper_id=paper_id,
                url=matched_url or "",
                filename=filename,
                file_ext=file_ext,
                title=title,
                authors=authors,
                raw_columns=rec["raw_lines"],
                raw_links=raw_links,
            )
        )
    return _dedupe_papers(papers)


# ---------------------------------------------------------------------------
# Mailing label & section dispatch
# ---------------------------------------------------------------------------


def _extract_label_from_text(text: str, mailing_id: str) -> str:
    """Extract a human-readable phase label suffix from an anchor or banner text.

    Handles:
    - ``"mailing2026-04 post-Croydon"`` -> ``"post-Croydon"``
    - ``"mailing2006-02-pre-Berlin"`` -> ``"pre-Berlin"``
    - ``"2005-03-pre-Lillehammer"`` -> ``"pre-Lillehammer"``
    - ``"2013-03-pre-Bristol"`` -> ``"pre-Bristol"``
    - ``"2015-04 pre-Lenexa"`` -> ``"pre-Lenexa"``
    - ``"mailing2026-01"`` -> ``""``
    - ``"2004-07 mailing"`` -> ``""``
    """
    s = _collapse_ws(text)
    if not s:
        return ""
    if s.lower().startswith("mailing"):
        s = s[len("mailing") :].strip()
    if not s.startswith(mailing_id):
        return ""
    rest = s[len(mailing_id) :].lstrip(" -\t").strip()
    if rest.lower() == "mailing":
        return ""
    if rest.lower().endswith(" mailing"):
        rest = rest[: -len(" mailing")].strip()
    return rest


def _extract_mailing_label(
    anchor_text: str,
    mailing_id: str,
    *,
    tables: list[Tag] | None = None,
    default_label: str = "",
) -> str:
    label = _extract_label_from_text(anchor_text, mailing_id)
    if label:
        return label
    if tables:
        for table in tables:
            colspan_label = _extract_colspan_label(table, mailing_id)
            if colspan_label:
                return colspan_label
    return default_label


def _detect_page_year(html: str, page_url: str) -> int | None:
    m = _PAGE_YEAR_RE.search(page_url)
    if m:
        return int(m.group(1))
    m = re.search(r"<(?:title|h1)[^>]*>[^<]*\b((?:19|20)\d{2})\b", html, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _resolve_section_anchor(
    anchor_id: str, page_year: int | None
) -> tuple[str, str] | None:
    """Resolve an anchor name/id to ``(mailing_id, default_label)``."""
    m = _MAILING_ANCHOR_RE.match(anchor_id)
    if m:
        mailing_id = m.group(1)
        if _MAILING_ID_RE.match(mailing_id):
            return mailing_id, ""
    if page_year is not None:
        resolved = resolve_historical_meeting(page_year, anchor_id)
        if resolved is not None:
            return resolved
    m = _DATED_ANCHOR_RE.match(anchor_id)
    if m and _MAILING_ID_RE.match(m.group(1)):
        return m.group(1), (m.group(2) or "").strip()
    return None


def _extract_anchor_text(slice_html: str) -> str:
    """Extract the text inside the opening ``<tag ...>...</tag>`` of a section slice."""
    m = re.match(rf"(?is)<({_SECTION_TAG_NAMES})\b[^>]*>(.*?)</\1\s*>", slice_html)
    if not m:
        return ""
    tag_name = m.group(1).lower()
    inner = m.group(2)
    # Guard against table containers or unclosed <a> tags in 1995-1999 where
    # the first closing tag belongs to a paper link or encloses listings.
    if (
        tag_name == "table"
        or len(inner) > 200
        or "<li" in inner.lower()
        or "<table" in inner.lower()
    ):
        return ""
    return _collapse_ws(BeautifulSoup(inner, "html.parser").get_text())


def _year_qualify_standing_document(paper: dict, page_year: int | None) -> None:
    """Rename a standing document ``sd-N`` to ``sd-N-YYYY`` in place.

    Standing documents are reissued every year under the same number, so the
    bare number would make each year's copy overwrite the previous one. The year
    comes from the linked file's directory, falling back to the index page year.
    """
    pid = paper["paper_id"]
    if not _STANDING_DOC_ID_RE.match(pid):
        return
    m = _PAGE_YEAR_RE.search(urllib.parse.urlparse(paper["url"]).path) if paper["url"] else None
    year = m.group(1) if m else (str(page_year) if page_year is not None else None)
    if year is not None:
        paper["paper_id"] = f"{pid}-{year}"


def _group_early_papers(papers: list[dict], page_year: int) -> dict[str, list[dict]]:
    """Group a 1992-1994 page's papers into mailings by the month each is dated.

    Uses :data:`EARLY_PAPER_DATES`; a paper missing from it falls back to
    January of the page year, with a warning.
    """
    grouped: dict[str, list[dict]] = {}
    for paper in papers:
        _year_qualify_standing_document(paper, page_year)
        known = EARLY_PAPER_DATES.get(paper["paper_id"])
        if known is None:
            logger.warning(
                "No date for %s on the %s page; filing under %s-01",
                paper["paper_id"], page_year, page_year,
            )
            mailing_id = f"{page_year}-01"
        else:
            document_date, mailing_id = known
            if document_date:
                paper["document_date"] = document_date
        paper["mailing_date"] = mailing_id
        paper["mailing_label"] = ""
        grouped.setdefault(mailing_id, []).append(paper)
    return grouped


def parse_all_mailings(
    html: str,
    page_url: str,
) -> dict[str, list[dict]]:
    """Parse ALL mailings from a year index HTML page (1992-2026).

    Returns ``{"YYYY-MM": [...], ...}`` where every key strictly matches
    ``YYYY-MM``.
    """
    page_year = _detect_page_year(html, page_url)
    html = _MISSING_TR_RE.sub(r"\1<tr>\2", html)

    # Locate all recognized mailing anchors in document order.
    section_matches: list[tuple[int, str, str, str]] = []
    for m in _SECTION_ANCHOR_RE.finditer(html):
        anchor_id = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if not anchor_id:
            continue
        resolved = _resolve_section_anchor(anchor_id, page_year)
        if resolved is None:
            continue
        mailing_id, default_label = resolved
        section_matches.append((m.start(), anchor_id, mailing_id, default_label))

    # Era 2 (1992-1994): flat <ul><li> page with no mailing anchors.
    if not section_matches:
        if page_year is not None and re.search(r"(?i)<li\b", html):
            return _group_early_papers(_parse_ul_li_section(html, page_url), page_year)
        return {}

    result: dict[str, list[dict]] = {}
    inherited_headers: tuple[dict[str, int], int] | None = None

    for idx, (start, _anchor_id, mailing_id, default_label) in enumerate(section_matches):
        end = section_matches[idx + 1][0] if idx + 1 < len(section_matches) else len(html)
        slice_html = html[start:end]
        anchor_text = _extract_anchor_text(slice_html)

        papers: list[dict] = []
        mailing_label = default_label

        if re.search(r"(?i)<table\b", slice_html):
            soup = BeautifulSoup(slice_html, "html.parser")
            tables = soup.find_all("table")
            all_table_papers: list[dict] = []
            for table in tables:
                table_papers, resolved_headers = _parse_table_rows(
                    table,
                    page_url,
                    col_map=inherited_headers[0] if inherited_headers is not None else None,
                    col_map_arity=inherited_headers[1] if inherited_headers is not None else None,
                )
                if resolved_headers is not None:
                    inherited_headers = resolved_headers
                all_table_papers.extend(table_papers)
            papers = _dedupe_papers(all_table_papers)
            mailing_label = _extract_mailing_label(
                anchor_text,
                mailing_id,
                tables=tables,
                default_label=default_label,
            )
        elif re.search(r"(?i)<li\b", slice_html):
            papers = _parse_ul_li_section(slice_html, page_url)
        elif "X3J16 Number" in slice_html and "WG21 Number" in slice_html:
            papers = _parse_kv_pre_section(slice_html, page_url)
        else:
            papers = _parse_fixed_width_pre_section(slice_html, page_url)

        if papers and mailing_id not in result:
            for paper in papers:
                _year_qualify_standing_document(paper, page_year)
                paper["mailing_date"] = mailing_id
                paper["mailing_label"] = mailing_label
            result[mailing_id] = papers

    return result


def parse_papers_for_mailing(
    html: str,
    mailing_date: str,
    page_url: str,
) -> list[dict]:
    """Parse papers for a single mailing from a year index HTML page.

    Returns list of dicts with: paper_id, url, filename, type, title,
    authors, document_date, subgroup, previous_version,
    previous_version_url, disposition, mailing_label, raw_columns,
    raw_links, and optionally intent (``"info"`` or ``"ask"`` when
    the title carries the prefix).
    """
    all_mailings = parse_all_mailings(html, page_url)
    papers = all_mailings.get(mailing_date)
    if papers is None:
        logger.warning("Mailing %s not found on %s", mailing_date, page_url)
        return []
    return papers


_YEAR_LINK_RE = re.compile(r"(?:^|/)(\d{4})/?$")


def _fetch_year_page(year: str, *, timeout: float = 60.0) -> tuple[str, str]:
    """Fetch a year index page. Returns ``(html, page_url)``."""
    url = f"{BASE_URL}/{year}/"
    logger.info("Fetching year page %s from %s", year, url)
    response = httpx.get(
        url,
        timeout=timeout,
        headers={"User-Agent": DEFAULT_USER_AGENT},
    )
    response.raise_for_status()
    return _decode_page(response.content), url


def _decode_page(raw: bytes) -> str:
    """Decode a year page: UTF-8 when valid, else Windows-1252.

    The pages carry no charset header and most pre-2011 pages are Windows-1252,
    which httpx would otherwise decode as UTF-8 and garble.
    """
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def discover_years(*, timeout: float = 60.0) -> list[str]:
    """Fetch the root papers index and return all available year strings, sorted."""
    root_url = f"{BASE_URL}/"
    logger.info("Discovering years from %s", root_url)
    response = httpx.get(
        root_url,
        timeout=timeout,
        headers={"User-Agent": DEFAULT_USER_AGENT},
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    years: set[str] = set()
    for link in soup.find_all("a", href=True):
        m = _YEAR_LINK_RE.search(link["href"])
        if m:
            years.add(m.group(1))
    return sorted(years)


def fetch_all_mailings_for_year(
    year: str,
    *,
    timeout: float = 60.0,
) -> dict[str, list[dict]]:
    """Fetch all mailings for a year from open-std.org.

    One HTTP request. Returns ``{"2026-01": [...], "2026-02": [...], ...}``.
    """
    try:
        html, page_url = _fetch_year_page(year, timeout=timeout)
    except httpx.HTTPError:
        logger.exception("Failed to fetch year page for %s.", year)
        return {}

    return parse_all_mailings(html, page_url)


def fetch_papers_for_year(
    year: str,
    *,
    timeout: float = 60.0,
) -> list[dict]:
    """Fetch all paper metadata for a given year from open-std.org.

    Fetches the year index page once and merges all monthly mailings into a
    single flat list. Papers are de-duplicated by ``paper_id``; the last
    mailing in the year wins for a given paper ID (most recent revision).

    Returns an empty list if the year page cannot be fetched.
    """
    all_mailings = fetch_all_mailings_for_year(year, timeout=timeout)
    if not all_mailings:
        logger.warning("No mailings found on year page for %s.", year)
        return []
    # Merge monthly mailings; later months overwrite earlier ones for same paper_id.
    seen: dict[str, dict] = {}
    for _mailing_id, papers in sorted(all_mailings.items()):
        for paper in papers:
            pid = paper.get("paper_id", "")
            if pid:
                seen[pid] = paper
    return list(seen.values())


def fetch_paper_ids_for_year(year: str, *, timeout: float = 60.0) -> list[str]:
    """Fetch just the paper IDs for a year."""
    papers = fetch_papers_for_year(year, timeout=timeout)
    return [p["paper_id"] for p in papers]

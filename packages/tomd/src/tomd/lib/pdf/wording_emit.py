#
# Copyright (c) 2026 Luan Fonseca (luan@lincolnloop.com)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#
# Official repository: https://github.com/cppalliance/wg21-paperflow
#

"""Wording-section rendering for the PDF emitter.

A wording section renders in one of three shapes, fidelity first: a
wholesale fenced code block, a fenced code diff (a code fence carrying
inline ``<ins>`` / ``<del>`` markers), or prose. All three live here so
:mod:`emit` keeps to general block dispatch. The uniform-role boundary
shared with :mod:`lib.wording_cleanup` lives in
:mod:`lib.wording_policy`; the code-promotion knobs below are emit-only
because they need span-level structure the assembled Markdown has
already collapsed.

No Pandoc fenced div (``:::wording-add`` and friends) wraps the result:
the divs said nothing the shape and the inline tags do not, and they
were noise in the converted Markdown. Which shape a section takes, and
which inline tags survive, is unchanged.
"""

from __future__ import annotations

from tomd.lib.shared import DEFAULT_FENCE_LANG
from tomd.lib.wording_cleanup import strip_redundant_tags
from tomd.lib.wording_policy import UNIFORM_ROLE_THRESHOLD, implicit_role_for
from tomd.lib.pdf.cleanup import normalize_whitespace
from tomd.lib.pdf.code_format import normalize_code_line
from tomd.lib.pdf.code_grid import CodeGrid
from tomd.lib.pdf.types import Line, Span, Section
from tomd.writers.markdown.escape import (
    escape_leading_atx,
    escape_wording_angle_brackets,
)

# Monospace fraction at or above which a wording section reads as code.
_MONO_DOMINANT_THRESHOLD = 0.80

# A single bullet item like "* common_type_t<From, To> is To," can
# cross the monospace threshold by character count yet still read as a
# list item, not a code block. Multi-line is the structural signal
# that distinguishes a declaration from inline code in prose.
_CODE_PROMOTION_MIN_LINES = 2

# Largest plausible leading indent (in spaces) for a code line. WG21
# wording code nests shallowly; a larger glyph-derived indent always
# means the line's first glyph is a right-margin element (a section
# anchor like [simd.expos], a trailing `// exposition only` comment)
# that extraction split onto its own line, not real nesting. Such
# lines are pinned to column zero instead of indented across the page.
_MAX_CODE_DIFF_INDENT = 24

# Share of a wording section's lines that are code lines (``_is_code_line``) at or above which
# it reads as code, whatever its monospace share.
_CODE_LINE_SHARE = 0.8
_COMMENT_START = ("//", "/*")


def _is_code_line(line: Line) -> bool:
    """A line of code: all of its text monospace; a comment ("//", "/*"), in whatever font;
    or monospace code followed by a trailing comment set in a text font."""
    spans = [s for s in line.spans if s.text.strip()]
    if not spans:
        return False
    text = "".join(s.text for s in line.spans).strip()
    if text.startswith(_COMMENT_START):
        return True
    i = 0
    while i < len(spans) and spans[i].monospace:
        i += 1
    if i == len(spans):
        return True
    rest = "".join(s.text for s in spans[i:]).lstrip()
    return i > 0 and rest.startswith(("//", "/*"))


def _group_wording_spans(line: Line) -> list[tuple[str | None, list[Span]]]:
    """Partition a line's spans into ordered role / non-role segments.

    Each segment is ``(role, spans)``. A ``role`` of ``"ins"`` or
    ``"del"`` is a run of same-role spans, with whitespace between two
    spans of that role absorbed into the run; a ``None`` role is a
    buffer of whitespace or non-role spans sitting between role runs.
    The prose and code-diff line renderers share this partition and
    differ only in how they emit each segment.
    """
    segments: list[tuple[str | None, list[Span]]] = []
    group: list[Span] = []
    group_role: str | None = None
    ws_buf: list[Span] = []

    for span in line.spans:
        role = span.wording_role if span.text.strip() else None
        if role is None:
            ws_buf.append(span)
        elif role == group_role:
            group.extend(ws_buf)
            ws_buf.clear()
            group.append(span)
        else:
            if group:
                segments.append((group_role, group))
                group = []
            if ws_buf:
                segments.append((None, list(ws_buf)))
                ws_buf.clear()
            group_role, group = role, [span]

    if group:
        segments.append((group_role, group))
    if ws_buf:
        segments.append((None, list(ws_buf)))
    return segments


def _role_tag(
    role: str, spans: list[Span], *, normalize: bool = False,
    escape: bool = True,
) -> str:
    """Wrap a same-role run in its ``<ins>`` / ``<del>`` tag.

    Leading and trailing whitespace stay outside the tag so adjacent
    segments join cleanly. When ``normalize`` is true (the code paths),
    the inner text is run through :func:`normalize_code_line` so edited
    tokens get the same PDF kerning cleanup the surrounding role-less
    context already receives; the prose path keeps ``normalize=False``
    because its inner text is natural-language, not C++. When ``escape``
    is true (prose, an inline-HTML context) the inner text is HTML-escaped
    so a literal ``<`` / ``>`` renders; the fenced code-diff path passes
    ``escape=False`` because a code fence is already literal and escaping
    would surface raw entities.
    """
    text = "".join(s.text for s in spans)
    inner = text.strip()
    lead = text[:len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    if normalize:
        inner = normalize_code_line(inner)
    if escape:
        inner = escape_wording_angle_brackets(inner)
    return f"{lead}<{role}>{inner}</{role}>{trail}"


def _render_wording_line(line: Line) -> str:
    """Render a wording line, merging consecutive same-role spans.

    Whitespace-only spans between two same-role spans are absorbed into
    the group. ``ins`` / ``del`` runs become HTML tags; any other named
    role (e.g. ``context``) and bare whitespace render as prose, with
    monospace spans backticked. Stripping redundant tags (when the whole
    section is uniformly one role) is delegated to
    ``lib.wording_cleanup``, shared between the PDF and HTML emitters.
    """
    parts: list[str] = []
    for role, spans in _group_wording_spans(line):
        if role in ("ins", "del"):
            parts.append(_role_tag(role, spans))
        elif role is None:
            parts.extend(escape_wording_angle_brackets(s.text) for s in spans)
        else:
            parts.append(_backtick_mono_runs(spans))
    return "".join(parts)


def _backtick_mono_runs(spans) -> str:
    """Prose with each run of consecutive monospace spans in one pair of backticks
    (whitespace between two monospace spans stays inside the run)."""
    out: list[str] = []
    run: list[str] = []       # text of the current monospace run, with its inner whitespace
    pending = ""              # whitespace after the run, kept until we know whether code follows

    def close():
        if run:
            text = "".join(run)
            out.append(text[:len(text) - len(text.lstrip())] + f"`{text.strip()}`" + text[len(text.rstrip()):])
            run.clear()

    for s in spans:
        if s.monospace and s.text.strip():
            if run:
                run.append(pending)
            else:
                out.append(pending)
            pending = ""
            run.append(s.text)
        elif not s.text.strip():
            pending += s.text
        else:
            close()
            out.append(pending + escape_wording_angle_brackets(s.text))
            pending = ""
    close()
    out.append(pending)
    return "".join(out)


def _wording_glyph_stats(lines: list[Line]) -> tuple[int, int, dict[str, int]]:
    """Tally non-whitespace glyph chars in a wording section.

    Returns ``(total, monospace, role_counts)`` where ``role_counts``
    maps each non-``None`` ``wording_role`` to the number of glyph
    characters carrying it. Whitespace is excluded throughout: it
    drifts between spans during extraction and would skew both ratios.
    """
    total = 0
    mono = 0
    roles: dict[str, int] = {}
    for line in lines:
        for span in line.spans:
            stripped = span.text.strip()
            if not stripped:
                continue
            n = len(stripped)
            total += n
            if span.monospace:
                mono += n
            if span.wording_role:
                roles[span.wording_role] = roles.get(span.wording_role, 0) + n
    return total, mono, roles


def _render_wording_code_block(sec: Section, lang: str) -> str:
    """Render a uniform-role monospace wording section as fenced code.

    Preserves the per-line structure (unlike the prose path which
    collapses lines) and runs every emitted line through
    ``normalize_code_line``. Extend with :func:`is_diagram_block` if
    wording-colored diagrams ever appear in the corpus. Leading
    indentation is reconstructed from
    glyph x-positions via ``CodeGrid``, the same machinery the
    code-diff sibling (:func:`_render_wording_code_diff`) uses, with an
    implausibly deep indent (a right-margin element split onto its own
    line) pinned to column zero via ``_MAX_CODE_DIFF_INDENT``. The cap
    stays appropriate here because wording C++ nests shallowly.
    """
    grid = CodeGrid.for_code_section(sec)
    code_lines: list[str] = []
    has_content = False
    for line in sec.lines:
        text = "".join(span.text for span in line.spans).rstrip()
        if not text:
            # Preserve blank lines so a fenced wording listing keeps
            # the same paragraph rhythm the source PDF had: the plain
            # code path also keeps them (a fenced ``cpp`` block with a
            # blank middle line renders as two visual paragraphs of
            # code), and dropping them silently rewraps unrelated
            # declarations together.
            code_lines.append("")
            continue
        has_content = True
        indent = grid.indent(line, max_indent=_MAX_CODE_DIFF_INDENT)
        code_lines.append(" " * indent + normalize_code_line(text.lstrip()))
    if not has_content:
        return ""
    return f"```{lang}\n" + "\n".join(code_lines) + "\n```"


def _render_wording_code_diff_line(line: Line) -> str:
    """Render one wording line for a fenced code block: raw text + tags.

    Emitted verbatim into a ``cpp`` fence: non-role monospace runs are
    passed through :func:`normalize_code_line` to clean PDF kerning
    artifacts, and role runs (``ins`` / ``del``) keep their tags so the
    intra-block diff survives as literal markers of what changed. Nothing
    is HTML-escaped: inside a code fence ``<`` / ``>`` / ``&`` are already
    literal (the code stays copy-pasteable), and escaping them would
    surface raw entities. Rendering those ``<ins>`` / ``<del>`` markers as
    anything other than literal text is a separate wording concern.
    """
    def _emit(role: str | None, spans: list[Span]) -> str:
        if role in ("ins", "del"):
            return _role_tag(role, spans, normalize=True, escape=False)
        text = "".join(s.text for s in spans)
        return normalize_code_line(text)

    parts = [_emit(role, spans) for role, spans in _group_wording_spans(line)]
    return "".join(parts).rstrip()


def _render_wording_code_diff(sec: Section, lang: str) -> str:
    """Render a code-shaped wording section as a fenced code block.

    Used when the section is monospace-dominant and multi-line but is
    NOT a uniform single-role block: it carries an intra-block edit
    (mixed ins/del, or one struck/inserted token amid unchanged
    context), or its role coloring is too sparse to safely promote to
    the directional-fence path. The block is emitted as a real ``cpp``
    fence so the code stays copy-pasteable (raw ``<`` / ``>`` / ``&``,
    real newlines); the ``<ins>`` / ``<del>`` tags survive inside the
    fence as literal markers of what changed. Leading indentation is
    reconstructed from glyph x-positions, with an implausibly deep indent
    (a right-margin element split onto its own line) pinned to column
    zero via ``_MAX_CODE_DIFF_INDENT``.
    """
    grid = CodeGrid.for_code_section(sec)

    code_lines: list[str] = []
    for line in sec.lines:
        rendered = _render_wording_code_diff_line(line)
        if not rendered.strip():
            continue
        indent = grid.indent(line, max_indent=_MAX_CODE_DIFF_INDENT)
        code_lines.append(" " * indent + rendered.lstrip())
    if not code_lines:
        return ""
    return f"```{lang}\n" + "\n".join(code_lines) + "\n```"


def _render_wording_section(sec: Section) -> str:
    """Render a wording section as plain Markdown, no Pandoc fenced div.

    Three rendering shapes, fidelity first (never collapse code line
    structure, never drop a diff):

    1. **Wholesale code (fence).** Monospace-dominant, multi-line, and
       uniformly one role: emit a fenced ``cpp`` block, dropping the
       now-redundant inline tags.
    2. **Fenced code diff.** Monospace-dominant and multi-line but not
       uniform: a *partial* change. Emit a real ``cpp`` fence so the code
       stays copy-pasteable; the intra-block edit is carried by inline
       ``<ins>`` / ``<del>`` markers that survive inside the fence as
       literal text.
    3. **Prose (default).** Render each span faithfully, then let
       ``lib.wording_cleanup`` decide whether the inline tags are
       redundant with the section's own role.
    """
    div_class = sec.kind.value
    implicit_role = implicit_role_for(div_class)

    total, mono, roles = _wording_glyph_stats(sec.lines)
    # The wholesale-fence path (shape 1) drops the inline tags because the
    # whole block is one role, so it is gated on two clauses: the dominant
    # role must clear ``UNIFORM_ROLE_THRESHOLD`` (the share contract with
    # ``lib.wording_cleanup``), AND no chars of the OPPOSING diff role may
    # exist. The strict zero check prevents a small ``<del>`` inside an
    # otherwise-uniform ``<ins>`` block from being silently flattened into
    # the div role; when one is present the section falls through to
    # ``_render_wording_code_diff`` (shape 2), a neutral fence that keeps
    # every ``<ins>`` / ``<del>`` marker verbatim inside the code. Scoped to
    # the opposing role specifically (not "any other role"): a "context"
    # span (achromatic pre-existing text quoted for context, e.g. a stray
    # brace in an exposition-only label) is neither an insertion nor a
    # deletion, so a sliver of it does not carry the same do-not-lose
    # weight as an actual opposing edit and must not block the fence.
    opposing_role = "del" if implicit_role == "ins" else "ins"
    contrarian_chars = roles.get(opposing_role, 0)
    uniform_role = (
        implicit_role is not None
        and total > 0
        and contrarian_chars == 0
        and roles.get(implicit_role, 0) / total >= UNIFORM_ROLE_THRESHOLD
    )
    monospace_dominant = total > 0 and mono / total >= _MONO_DOMINANT_THRESHOLD

    nonblank = [ln for ln in sec.lines if any(s.text.strip() for s in ln.spans)]
    nonblank_lines = len(nonblank)
    # WG21 code examples set their comments in proportional italic: a section whose lines are
    # code lines is code even when the comments pull its monospace share under the threshold
    code_lines = sum(1 for ln in nonblank if _is_code_line(ln))
    code_shaped = nonblank_lines >= _CODE_PROMOTION_MIN_LINES and (
        monospace_dominant or code_lines >= _CODE_LINE_SHARE * nonblank_lines)

    if code_shaped and uniform_role:
        lang = sec.fence_lang or DEFAULT_FENCE_LANG
        code = _render_wording_code_block(sec, lang)
        if code:
            return code

    if code_shaped:
        lang = sec.fence_lang or DEFAULT_FENCE_LANG
        diff = _render_wording_code_diff(sec, lang)
        if diff:
            # Rendered as a neutral section: the surrounding context is
            # unchanged, so its tags are never redundant and stay literal.
            return diff

    rendered_lines = [_render_wording_line(line) for line in sec.lines]
    text = normalize_whitespace("\n".join(rendered_lines))
    inner = escape_leading_atx(
        " ".join(ln.strip() for ln in text.split("\n") if ln.strip()))
    return strip_redundant_tags(div_class, inner)

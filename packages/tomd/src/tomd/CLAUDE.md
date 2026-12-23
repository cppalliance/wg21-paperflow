# tomd - Agent Rules

## What This Is

tomd is a hybrid PDF-and-HTML-to-Markdown converter. It uses deterministic text extraction and multi-signal classification to produce Markdown, with optional LLM resolution for ambiguous sections. PDF conversion uses dual-path extraction with confidence scoring; HTML conversion uses DOM traversal with generator-specific metadata extraction.

Improving conversion quality with confidence? The golden QA workflow is `tomd score` / `bless` / `rebless` plus the structural gate; the fixture layout is in [`tests/fixtures/golden/README.md`](../../tests/fixtures/golden/README.md).

## Architecture

Pipeline execution order:

1. Per-page: dual extract (MuPDF + spatial) + edge items + link collection + hidden region scan + page 0 color extraction + line drawing collection
2. Close document
3. Slide-deck detection (early exit for landscape small-page presentations)
4. Standards-draft detection (early exit for documents >= 200 pages)
5. Hidden block stripping + readability check (early exit if garbage)
5a. Glyph placeholders: inject U+FFFD for sub-threshold raster glyphs (emoji) into both paths, skipping positions covered by a text-layer emoji codepoint
6. Header/footer detection and stripping (both paths)
7. Monospace propagation: spatial path's glyph-width classifications applied to MuPDF spans
8. Wording detection: HSV color analysis + drawing decoration correlation for ins/del markup
9. Text cleanup: NBSP, whitespace, dehyphenation, cross-page join (both paths)
10. Span normalization: snap bold/italic boundaries to word edges (both paths)
11. WG21 metadata extraction from page 0 blocks
12. Table detection from MuPDF block positions; exclude table regions from spatial
13. Dual-path comparison -> Sections (confident or uncertain per page)
14. Merge table sections into position
15. Structure: metadata extraction, heading/list/paragraph classification, position-based list detection, paragraph merging, code block detection, wording section detection, language label stripping, nesting validation
16. TOC stripping (exact-match fast path + fuzzy match against headings)
17. Emit markdown + optional `<pid>.prompts.json` (JSON array of self-contained LLM reconcile prompts)

## Multi-Signal Confidence (Critical)

Never classify based on a single signal. Every structural decision (heading, paragraph, list, code, table) must consider all available signals and produce a confidence level.

Available signals and their reliability:
- **Section numbering** (highest) - dotted decimal numbers give unambiguous depth
- **Font size** (high) - relative to the most common (body) size
- **Font weight/style** (medium) - bold/italic flags from font metadata
- **Known section names** (high for WG21) - `Abstract`, `References`, `Wording`, etc.
- **Line geometry** (medium) - length, indentation, vertical gaps
- **Dual-path agreement** (high) - MuPDF and spatial rules agree on boundaries

When signals agree, confidence is high. When they disagree, flag for LLM review. Never silently pick one signal over another - the disagreement is the data.

## Preserve All Metadata

Never discard information from the PDF during extraction. Text is the primary output, but font size, font name, font flags, coordinates, and page boundaries are preserved as annotations. Downstream phases use this metadata for confidence scoring and LLM prompt context.

Discard nothing. Use everything.

## Dual Extraction Path

Every PDF page is processed through two independent extraction paths:
1. **MuPDF path** - `page.get_text("dict")` for MuPDF's block/line/span grouping
2. **Spatial path** - `page.get_text("rawdict")` with four elif branches keyed on
   font-size-relative thresholds (named constants from `types.py`):
   - `dy > PARA_SPACING_RATIO * avg_fs` - flush block (paragraph break)
   - `dy > LINE_SPACING_RATIO * avg_fs` - flush line (new line, same block)
   - `dy > WORD_GAP_RATIO    * avg_fs` - flush line (large vertical gap)
   - `dx > WORD_GAP_RATIO    * avg_fs` - flush word + insert space span

Both produce the same intermediate format. Agreement = confident. Disagreement = uncertain. Never skip one path. The comparison is the confidence mechanism.

When paths disagree: MuPDF version goes in the output (it's more battle-tested). Both versions go in the LLM prompt for reconciliation. The prompt must require all data verbatim - the LLM fixes structure, never content.

## Image Extraction (Resource-Dictionary path)

PDFs and HTML papers with embedded raster images get those images extracted to `paperstore/<pid>-fig{page}-{n}.{ext}` as sidecar files. The markdown never carries image syntax (#408): the LLM consumer cannot use pixels. On the PDF path an IMAGE section renders as its caption text (`*Figure N: ...*`, same shape as sub-caption paragraphs) when `_caption_for` attributed one, and as nothing otherwise - the body copy of an attributed caption was already dropped, so the italic paragraph is what keeps the caption from being lost. On the HTML path `<img>` is dropped outright (block and inline); visible captions (`<figcaption>`, inline text) render via the normal DOM walk, and the `alt` attribute is dropped with the tag.

The PDF path is a fourth API surface independent of the MuPDF dict and spatial rawdict text-extraction paths. It runs per-page inside step 1 (while the document is open) via `page.get_images(full=True)` + `page.get_image_rects(xref)` + `doc.extract_image(xref)`. After step 1 walks every page, `finalize_extraction` dedupes by xref globally (a logo in an inherited resource dictionary collapses to one IMAGE at its first occurrence), picks the smallest `(y0, x0)` rect when a single xref renders multiple positions on its chosen page, and caps to `_MAX_IMAGES_PER_PAPER`. Alt text comes from a regex over spatial-path text blocks near each image's bbox: `^\s*(Figure|Fig\.?|Listing|Diagram|Image|Source code)\s+\d+\s*[:.\-–—]\s*(.+)$` searched `_CAPTION_SEARCH_RADIUS_BELOW_PT` below then `_CAPTION_SEARCH_RADIUS_ABOVE_PT` above. `Table N:` is intentionally absent from that regex - tables own their captions structurally via `SectionKind.TABLE`.

The HTML path is downloaded at mailing time, not convert time, so `convert` stays offline-pure. The mailing-side `fetch_html_images` walks `<img>` / `<figure><img>` and persists each via `backend.write_paper_image(pid, page=0, index=document_order, ...)` and a typed `<pid>.html-images.json` manifest. The tomd-side reader (`tomd/lib/html/images.py`) parses the manifest and applies the same 20-image cap; the result feeds sidecar persistence accounting and the truncation marker only - the renderer drops every `<img>` (#408).

Named constants live in `tomd/lib/pdf/images.py`: `_MAX_IMAGES_PER_PAPER` (20), `MIN_IMAGE_DIM_PT` (20, public because `lib/pdf/glyphs.py` shares it), `_CAPTION_SEARCH_RADIUS_BELOW_PT` (100), `_CAPTION_SEARCH_RADIUS_ABOVE_PT` (30), `_CAPTION_LABEL_RE`. The HTML side reuses `_MAX_IMAGES_PER_PAPER` for symmetry.

**Caption-band predicate invariant**: `pipeline._line_in_caption_band` uses the SAME y-only predicate as `images._caption_for` (line y0 inside `[im_y1, im_y1 + _CAPTION_SEARCH_RADIUS_BELOW_PT]`, no horizontal gate). This is a structural guarantee, not a coincidence - the **overall-caption section drop** (the `_CAPTION_LABEL_RE` path) and the alt-text attribution fire on exactly the same set of caption lines, so a caption can never end up both attributed as alt-text and retained in the body. A future refactor that wants horizontal multi-column safety must add the gate to BOTH helpers in the same commit; otherwise alt-text-vs-body-drop duplication reopens. The two constants are tied: `pipeline._FIGURE_CAPTION_BAND_BELOW_PT = images._CAPTION_SEARCH_RADIUS_BELOW_PT`.

The **sub-caption capture path** uses a wider predicate, `pipeline._line_in_caption_region`, that covers the cluster bbox UNION the caption band below (`[im_y0, im_y1 + radius]`). The widening is intentional and bounded to sub-captions: WG21 multi-sub-figure layouts (P3127R1 Figure 1) place one sub-caption between stacked sub-figures (inside the cluster bbox) and another below both, and the symmetric markdown is "both italic paragraphs below the image" rather than "(a) baked into the PNG, (b) italic below". Sub-captions are never alt-text'd by `_caption_for`, so the wider predicate does not reopen the alt-text-vs-body duplication invariant.

`MIN_IMAGE_DIM_PT` filters out font-replacement glyphs: PDF renderers embed inline emoji as tiny PNGs (8-18pt typically) when the font cannot represent the codepoint. Those glyphs are not figures - they have no caption, no standalone meaning, and their natural pixel resolution doesn't match their on-page size, so promoting them to IMAGE sections produces phantom figures at wrong y-positions and oversized renderings. The 20pt threshold is calibrated against corpus survey: the smallest genuine-figure bbox is 24x24, so the filter has comfortable margin. Trade-off: when the PDF text path (MuPDF dict) captured the emoji as a Unicode character, the emoji is preserved in body text and the filter is a strict improvement; when the emoji exists *only* as embedded raster (the corpus's N5007 editor's report has 107 such), the figure path drops it - the **glyph-placeholder pass** below then emits a `U+FFFD` placeholder at its position so the content is not lost silently.

**Glyph placeholders** (`lib/pdf/glyphs.py`, always on, PDF-only): every sub-`MIN_IMAGE_DIM_PT` raster the figure path drops is recorded by injecting U+FFFD (`UNKNOWN_GLYPH`) into the body-text stream at the glyph's reading-order position, rather than vanishing. Candidates are deduped **by on-page position, not by xref** (one visual glyph = one placeholder; an xref drawn at N distinct positions yields N placeholders). The pass does **not** identify which emoji it was - that is the forward-compatible recovery feature (`notes/emoji-glyph-utf8-recovery-plan.md`), which swaps the `glyph_to_char` seam for a Noto perceptual-hash match with U+FFFD as its fallback; the placement machinery is reused unchanged. A **coincidence filter** skips any rect whose centre lies within `_GLYPH_COINCIDENT_TOLERANCE_PT` of a text-layer emoji codepoint on the same page (Unicode `Emoji_Presentation` property plus VS16-qualified text-default emoji, read per-character from rawdict): the codepoint already carries the content, so a placeholder there would duplicate it. Placement picks the line whose y-range contains the glyph centre; when several lines share that y (multi-column layouts), the line whose **x-range covers** the centre wins so a right-column glyph attaches to the right column (tie-break: nearest y). The injected span carries the `GLYPH_FONT_SENTINEL` font name (`"tomd-glyph"`) and black colour so `mono.py`, `spans.py`, `structure.py` and `wording.py` treat it as inert; `inject_glyph_spans` mutates each path's blocks in place and recomputes the touched `Line`/`Block` bboxes. Injection runs after the readability gate and the font-count snapshot, before cleanup/structure, into **both** extraction paths (placement is page-level-similarity-neutral; `_block_words` strips U+FFFD so dual-path comparison is unaffected). After structure assigns section kinds, `drop_glyphs_in_code_and_tables` removes placeholders that attached to a line now classified CODE (a `�` in a fenced block reads as a syntax error) or folded into a TABLE (renders structurally) - membership-based, since a glyph belongs to exactly one line/section (no bbox-overlap straddle). `emit.py` appends a trailing `<!-- tomd:glyph-placeholders: placeholders=N skipped_coincident=M skipped_code_section=K -->` marker when the pass fired; `placeholders` is counted from the finished body (after duplicate-paragraph collapse) so it matches a grep, while the full pass breakdown (including `free_standing` fallbacks) is logged. `qa.py` suppresses U+FFFD mojibake-scoring when that marker is present (the placeholders are sanctioned, not decode failures); `check_content.py` strips U+FFFD in `_normalize` so coverage is neutral. The `Emoji_Presentation` table is vendored at `lib/pdf/emoji_data.py`, regenerated by `study/emoji-glyphs/generate_emoji_presentation.py` on Unicode version bumps.

**Vector figures** (paths and lines drawn with PDF operators - flowcharts, swim lanes, graph diagrams) are extracted under the opt-in `--extract-vector-images` flag via `lib/pdf/vector_images.py`. The pipeline enumerates `page.get_drawings()`, clusters spatially adjacent strokes via single-linkage union-find over a spatial-hash bucket grid, rejects clusters that look like decoration (too small, too text-overlapped, in the page edge band, ins/del-coloured), and rasterises survivors via `page.get_pixmap(clip=cluster_bbox, dpi=150)`. The result feeds the same `_PageImageCandidate` -> `finalize_extraction` -> `SectionKind.IMAGE` flow as the raster path; `_PageImageCandidate.source` discriminates `"raster"` vs `"vector"`. Vector IMAGE sections carry `Confidence.MEDIUM` (single-signal and uncertain), raster sections keep `Confidence.HIGH`.

Vector extraction is heuristic and surfaces its uncertainty per paper: when the path fired and at least one cluster was rejected or page was skipped, the emit step appends a trailing `<!-- tomd:vector-extraction-uncertain: pages_scanned=X candidates=Y kept=Z rejected=W reasons={...} pages_skipped=V -->` HTML comment. The marker is absent on HTML papers (vector is PDF-only) and on clean extractions (nothing honest to disclose). The reasons dict has a closed key set: `clusters_overflow, edge_band, text_overlap, too_few_items, too_small, wording_color`; adding a key is a versioned change. The companion `--vector-whiteout-text` flag is independent and defaults off; when set, text-line bboxes inside each cluster get painted white before PNG emission.

After extraction, `_filter_vector_images_against_structural` in `pipeline.py` drops vector IMAGE records that duplicate a TABLE or CODE section. The same-page check (vector bbox overlaps structural bbox by >= `_STRUCTURAL_OVERLAP_THRESHOLD` of image area) resolves per-column vector PNGs and code-block backgrounds. A cross-page extension handles tables that overflow to the top of the next page: when a vector's `y0 <= _NEAR_PAGE_TOP_PT` (75 pt), prior-page TABLE/CODE sections whose `y1 >= _CROSS_PAGE_STRUCTURAL_BOTTOM_MIN_PT` (650 pt) are also tested. The bottom guard is required because the overlap formula is not formally correct cross-page; the high-fraction result is only reliable when both the overflow fragment and the prior-page section start near y=0. Calibrated against P2583R2 (figs 6-1, 21-1, 21-2, 21-3) and P4007R0 (fig 24-1).

The heuristic is corpus-tuned against the WG21 corpus and explicitly opt-in for v2.0. `tests/fixtures/vector-corpus-acceptance-expectations.csv` pins the kept-count band for the three shipped synth fixtures (one diagram, one pure-noise, one table-cell rectangles); real-corpus acceptance is a manual reviewer step, not a committed gate. The promotion path to opt-out default is the layout-aware extractor described in `improvements.md` §4, or a maintainer-run fresh corpus re-survey against a 50%-expanded corpus.

**Body-text cleanup around extracted vectors** (`pipeline._filter_sections_inside_vector_images`, runs as the third vector post-pass): the section list is walked once with four behaviours, all keyed on a vector's UNEXTENDED `im.bbox`:

1. **CODE / TABLE wholly inside the vector** (Fix A). When a section's bbox is at least `_STRUCTURAL_INSIDE_VECTOR_THRESHOLD` (0.8) inside `im.bbox`, the whole section is dropped - the vector PNG already renders the same content. The check uses the unextended bbox, NOT the caption band; otherwise a real C++ listing immediately below a figure would be dropped in the figure-then-example pattern common in WG21 papers.
2. **Sub-caption sections** (`(a) ... / (b) ...` matching `_SUB_CAPTION_RE`). When such a PARAGRAPH, HEADING, or LIST section's first line sits in the caption region of some image (cluster bbox union band below, via `_line_in_caption_region`), the section is captured as `(letter, sec.text)` against the owning image and dropped from the body. LIST is included because the structure pass classifies `(a) text` lines as list items. Each vector's captures are sorted alphabetically and threaded into `ExtractedImage.sub_captions`; the pipeline then inserts one PARAGRAPH section per sub-caption immediately after the IMAGE section, with text `*<escaped>*` (`tomd.writers.markdown.escape.escape_italic_wrapper`). The IMAGE renderer emits the overall caption as an italic paragraph (or nothing when no caption was recognized, #408); sub-captions render as sibling italic paragraphs below it.
3. **Overall-caption sections** (`Figure N: ...` matching `_CAPTION_LABEL_RE`). PARAGRAPH or HEADING; when the first line is in the caption band, the whole section is dropped. The caption is already attached as `suggested_alt` via `_caption_for`, so dropping the body duplicate is the structural fix. HEADING is included because WG21 captions are sometimes bold or distinct-font and trip the heading heuristic.
4. **Other PARAGRAPH sections**: per-line filter against the UNEXTENDED `im.bbox` only (P4003R1 page 13 label-leakage case). Body lines that sit in the caption band but outside the unextended cluster bbox are KEPT - the band is reserved for the caption-shaped section drops above.

The caption-shaped drop is **predicate-equal to alt-text attribution** (`images._caption_for`): both use the y-only `_line_in_caption_band` predicate, so the body-drop fires on exactly the set of caption lines `_caption_for` would attribute. This is the invariant noted in the "Named constants" paragraph above; it is the only way to guarantee that no caption can end up duplicated as both alt-text and a leaked body paragraph.

**Out of scope:**

- **Scanned-page PDFs** whose body is one image per page trip the 20-image cap and produce image-free markdown. See `improvements.md` §4.
- **No vision LLM.** Alt text comes from the caption-proximity regex only.

**Stability commitment for `SectionKind.IMAGE`** (so the future Path 3 layout-aware integration doesn't break us first):

- **Committed-stable**: the existence of `SectionKind.IMAGE`, its participation in the y-sort that interleaves it with PARAGRAPH/HEADING/LIST, its `image_ref: ExtractedImage` payload, and its emit shape: the caption as an italic paragraph `*<caption>*` when the pipeline dropped the body copy (`caption_body_dropped`), nothing otherwise (#408 - never image syntax, and no caption doubles where the equality gate kept the body).
- **Swap point**: the source of `suggested_alt`. Today: caption-proximity regex over Path 1 text. Future: structural `caption` label from a layout model, with regex as fallback. Consumers must remain source-agnostic.
- **Swap point**: the contents of `ExtractedImage.bytes`. Today: raw embedded-raster bytes from `doc.extract_image`. Future: may include rasterised page regions for vector-diagram matches. Consumers must treat it as opaque image bytes plus `ext`.

`Section.text` and the per-path text fields (`mupdf_text`, `spatial_text`) are intentionally empty on IMAGE sections so `qa.compute_metrics` word counts aren't inflated by alt text. The canonical alt-text source is `image_ref.suggested_alt`, read by the emit step.

## Heading Rules

- Heading level is derived from section numbering depth: `2.1.3` = depth 3 = `####` (depth + 1 because `#` is reserved for the document title)
- Font size provides an independent heading level estimate by ranking sizes larger than body
- All signals are evaluated; confidence depends on agreement count
- Nesting must be validated: no heading may skip more than one level deeper than its predecessor
- When signals conflict, section number wins if present; font-size ranking wins otherwise at lower confidence
- Known unnumbered sections (`Abstract`, `Revision History`, `References`, `Acknowledgements`, `Motivation`, `Wording`, `Proposed Wording`, `Design Decisions`) are top-level (`##`)
- Title is the largest-font non-metadata text block before any numbered section, confirmed by color darkness when available (multi-signal). Category labels (short all-uppercase text like "WG21 PROPOSAL") are consumed, not treated as titles

## Honest Output

The tool must never silently produce bad Markdown.

- If a region is uncertain, emit the MuPDF version in the output marked with `<!-- tomd:uncertain:L{start}-L{end} -->`
- The companion prompts file is a JSON array; each element is a self-contained prompt that includes BOTH extraction versions, surrounding context, and the framing instructions
- LLM prompts must require verbatim data preservation - the LLM fixes structure, never content
- If no prompts file is needed (zero uncertain regions), don't write one.
- High-confidence output should look like a human wrote the Markdown - proper heading nesting, unwrapped paragraph lines, correct list formatting, blank lines between blocks

## Markdown Quality

The output Markdown must be clean and readable:
- Paragraphs are single unwrapped lines (no hard wraps from PDF line breaks)
- One blank line between all block elements (paragraphs, headings, lists, code blocks)
- Headings use ATX style (`##` not underlines)
- Unordered lists always use `-`, at every nesting depth, whatever the source
  marker was (a `BULLET_CHARS` glyph, a literal `*`, an em/en-dash). The single
  marker is `emit.LIST_BULLET`; nesting is carried by two-space indentation per
  level, never by switching the marker glyph. This matches the HTML renderer and
  the blessed ideals. Ordinal markers (`1.`, `b)`) are meaningful and are kept.
- No trailing whitespace on lines
- No redundant blank lines (max one between blocks)
- Dehyphenate broken words across lines (`imple-` + `mentation` -> `implementation`)
- Join paragraphs that span page breaks (no terminal punctuation + lowercase continuation = same paragraph)
- Hyperlinks become `[text](url)` - only http, https, mailto schemes
- WG21 metadata block becomes YAML front matter
- Collapse multiple spaces, replace non-breaking spaces, normalize whitespace

## Front Matter Strict Order (Contract)

Every markdown produced by `convert_paper` has its YAML front matter
emitted in this exact key order:

1. `title`
2. `document`
3. `date`
4. `intent`
5. `audience`
6. `reply-to`

This is an output contract. Callers, golden fixtures, diffs, and
downstream parsers may rely on it. Rules:

- Missing keys are skipped (no placeholders, no blank lines).
- Unknown keys (rare) appear after `audience` so `reply-to` is always last.
- The order is enforced by `_normalize_front_matter` in `api.py`,
  which parses once via `parse_front_matter`, sanitizes, applies
  mailing fallback, and re-emits via `format_front_matter`. Both
  functions live in `lib/metadata_yaml/format.py`, the single source of
  truth for ordering (`FRONT_MATTER_ORDER`), serialization, and parsing.
- The HTML converter and PDF emitter both call `format_front_matter`
  directly, so well-behaved sources are already canonical at emit
  time; the canonicalize pass exists to defend against papers whose
  embedded front matter (mpark/bikeshed) ships fields in arbitrary
  order, and against the metadata-fallback path that appends fields
  after the body.

If you change `FRONT_MATTER_ORDER`, update this section, the
`format_front_matter` and `convert_paper` docstrings, and the related
unit tests in `tests/test_emit.py`, `tests/test_paper_extract.py`, and
`tests/test_parse_front_matter.py` in the same commit.

## LLM Integration (v2)

Auto-resolution via `--llm` flag is deferred to v2. For v1, the tool produces a companion `<pid>.prompts.json` file: a JSON array where each element is a complete LLM prompt the operator can paste into any LLM verbatim. One element per uncertain region (plus one per flagged wording-detection issue).

## File Map

- `api.py` - Public API. `convert_paper` / `convert_paper_full` read a staged source path, dispatch by suffix to `lib.pdf.run_pipeline` / `lib.html.convert_html`, apply YAML front-matter fallback from the mailing row, run `_normalize_front_matter` to enforce strict canonical key order, strip TOC blocks, and return markdown (and optional prompts / image data). Persistence is the caller's job.
- `lib/metadata_yaml/format.py` - Single source of truth for YAML front matter: `FRONT_MATTER_ORDER`, `FRONT_MATTER_RE`, `format_front_matter`, `parse_front_matter`, `strip_front_matter`, and `sanitize_metadata`. `parse_front_matter` recognizes only the shapes `format_front_matter` emits (scalar `key: value` and indented `reply-to` lists).
- `lib/__init__.py` - Re-exports front-matter helpers from `lib/metadata_yaml/format.py` plus shared text utilities for PDF and HTML converters: `ascii_escape` (kept for external use, no longer called in pipeline), `strip_format_chars`, `normalize_date` (multi-format date parser: ISO, slash-separated, natural language, European; used by both PDF and HTML extractors), `parse_author_lines`, `ALLOWED_LINK_SCHEMES`, shared regex patterns (`EMAIL_RE`, `DATE_RE`, `DOC_NUM_RE`, `SECTION_NUM_PREFIX_RE`), and their reusable shape strings (`DOC_NUM_PATTERN`, `SECTION_NUM_PATTERN`) consumed by `lib/pdf/types.py` to build `DOC_FIELD_RE` and `SECTION_NUM_RE`.
- `lib/similarity.py` - Dual-algorithm string similarity (SequenceMatcher + Jaccard). Per-algorithm thresholds, 200-char circuit breaker. Format-agnostic.
- `lib/toc.py` - Table of Contents detection. Primary path: exact-match set lookup against known headings (O(1) per section). Fuzzy fallback (SequenceMatcher + Jaccard) only when heading count is below `_MAX_FUZZY_HEADINGS` (200). Fallback structural-hints path for headingless wording-only papers. Bridges small gaps. Format-agnostic.
- `lib/batch.py` - Shared parallel batch runner for QA and content-check batches. `run_parallel_batch` accepts a `paperstore.progress.ProgressCallback`; format helpers (`format_batch_progress_line`, `format_batch_finished`, `format_batch_timeout`) are consumed by `packages/cli` for stderr output.
- `lib/check_content.py` - Source-vs-markdown content-coverage check. Sibling to `lib/pdf/qa.py`. Reads both `<pid>.pdf|.html` (via PyMuPDF `page.get_text()` for PDFs, BeautifulSoup `.get_text()` with `strip_boilerplate` for HTML) and `<pid>.md` (mistune AST), strips front matter via shared `strip_front_matter`, normalizes both streams, then computes shingled-hash coverage and drift plus targeted `difflib.SequenceMatcher` regions inside low-coverage windows. The "markdown-only" rule applies to `lib/pdf/qa.py` only; this module reads both source and markdown by design. Batch entry point: `run_content_check_batch` returns `ContentCheckBatchResult`; `format_content_check_report` and `write_content_check_json_atomic` are CLI-adjacent format/persist helpers. Invoked via `paperflow convert --check-content` / `--check-content-json`. Algorithm walkthrough: `lib/check_content_arch.md`.
- `lib/pdf/types.py` - Defines `SkipReason` (`StrEnum`) alongside `Confidence`, `SectionKind`, and the block/section data model.
- `lib/pdf/pipeline.py` - Exports `run_pipeline()` and `PipelineResult`. The PDF entry point is `run_pipeline()`; it returns all intermediate data including skip status. Early exits use `PipelineResult.for_skip(SkipReason, ...)` for four kinds: empty PDF (`page_count == 0`), slide deck (`_is_slide_deck`), standards draft (`_is_standards_draft`, >= 200 pages), and unreadable text (`is_readable` fails). `_enforce_skip_contract` validates the skip invariants on every return. Includes monospace propagation, wording classification, page 0 color extraction via space-color proxy, and `_toc_structural_hints()` for headingless wording papers. Output is UTF-8 Unicode.
- `lib/pdf/wording.py` - Three-layer wording detection with two-pass deletion. Layer 1: block-level color contamination filter (non-green/red/blue chromatic color, or two distinct shades inside one wording band such as Pygments keyword green + number green = syntax-highlighted code, skip block). Layer 2: line-level majority filter (>50% of non-link characters must be green or red), plus partial-line pattern (green/red spans on otherwise-black line). Layer 3: green on qualifying line = ins; red + confirmed strikethrough drawing = del. Two-pass del: red spans without strikethrough are collected as `del_unconfirmed`; if >= 5 green ins spans exist in the document, unconfirmed deletions are promoted to del (handles mpark/wg21 color-only wording without strikethrough). Hyperlinks always excluded. The HSV-band rule is shared between the packed-int predicates (`is_green_ins`, `is_red_del`, `_is_wording_color`) and the float-tuple predicate (`is_wording_rgb`) via private helpers (`_in_green_band`, `_in_red_band`); `vector_images.py` consumes the float path against `pymupdf.Page.get_drawings()`'s color tuples.
- `lib/pdf/vector_images.py` - Vector-figure extraction via path-operator clustering. Enumerates `page.get_drawings()`, pre-filters ins/del-coloured drawings (via `is_wording_rgb`) and drawings wholly inside the page edge band, clusters survivors with single-linkage union-find over spatial-hash buckets, runs per-cluster filters (min dimension, min item count, max text-overlap, page-cluster cap), and rasterises survivors via `page.get_pixmap(clip=..., dpi=_RASTERISE_DPI)` with an optional line-granularity whiteout pass. Cluster identity is a hash-derived negative synthetic xref so `finalize_extraction`'s xref-keyed dedup works symmetrically with raster candidates. Surfaces per-paper accounting via `VectorUncertaintyStats` (closed reason key set: `clusters_overflow, edge_band, text_overlap, too_few_items, too_small, wording_color`) which `emit.py` formats as the trailing `tomd:vector-extraction-uncertain` HTML comment. Opt-in via the `extract_vector` kwarg on `run_pipeline`.
- `lib/pdf/glyphs.py` - Glyph-placeholder pass. `collect_glyph_candidates` (sub-`MIN_IMAGE_DIM_PT` raster rects, position-deduped), `collect_text_emoji_bboxes` (per-character emoji bboxes from rawdict, `Emoji_Presentation` + VS16), `filter_coincident` (drop rects covered by a text-layer emoji), `glyph_to_char` (the recovery swap seam, returns `UNKNOWN_GLYPH` today), `inject_glyph_spans` (in-place placement into a path's blocks, bbox recompute, free-standing fallback). Exports `UNKNOWN_GLYPH`, `GLYPH_FONT_SENTINEL`, `GlyphPassStats`, and the marker template. Always on, PDF-only.
- `lib/pdf/emoji_data.py` - Vendored Unicode `Emoji_Presentation` ranges (generated; do not edit). Regenerate via `study/emoji-glyphs/generate_emoji_presentation.py`.
- `lib/pdf/types.py` - Data classes (`Block`, `Span`, `Line`, `Section`, `PageEdgeItem`), enums (`Confidence`, `SectionKind`), named constants (all public, no underscore prefix), precompiled regex, `is_readable()`, `compute_bbox()`.
- `lib/pdf/extract.py` - Dual extraction: `extract_mupdf()` (dict API) and `extract_spatial()` (rawdict + four spatial threshold branches). Link collection and attachment. Calls `classify_monospace` during span construction.
- `lib/pdf/mono.py` - Triple-signal monospace detection. Font name decomposition (strip modifiers, split camelCase, strip trailing digits from tokens for fonts like LMTT10, check keywords), glyph width uniformity, glyph spacing uniformity.
- `lib/pdf/cleanup.py` - Header/footer detection (edge items per page), repeating strip, span whitespace (NBSP, multi-space on non-mono), dehyphenation, cross-page join, hidden region detection.
- `lib/pdf/spans.py` - Span normalization. Snaps bold/italic style boundaries to word edges. Monospace exempt.
- `lib/pdf/table_gate.py` - Opt-in outside table/not-table answers (prototype). `run_pipeline` returns one gate request per emitted table (`PipelineResult.gate_requests`: stable id plus page pieces); given `table_gate={id: bool}` it vetoes tables answered False before their text leaves the prose, and neither rebuilds nor marks a vetoed area. tomd makes no model calls: answering is the caller's job. No answers = unchanged output.
- `lib/pdf/judge.py` - Opt-in outside reading judge. Where two or more table readings of a region pass the checks and differ, `select_tables` lists a judge request (`PipelineResult.judge_requests`: stable id, page pieces, the distinct readings in a reader-blind order, today's pick); given `reading_judge={id: {pick, confidence}}` a high- or medium-confidence answer picks the reading to emit. The judge only chooses among tomd's own readings, never writes text. `prompt_text` and `render_crops` build what a resolver shows the model; `cli/reading_judge.py` is the resolver (`paperflow convert --judge-tables cache|live`). No answers = unchanged output.
- `lib/pdf/page_tables.py` - Opt-in tables read from page images by an outside model. `page_table_requests(doc)` lists one request per page (id = hash of the prompt version and the rendered page PNG); given `page_tables={id: {tables: [...]}}`, `model_tables` keeps only the page's own words from each model table (a token found as a page word, each used once, or inside the page text), joins pieces marked as continuing across consecutive pages when their column counts agree, adds a model table no selected table overlaps, and turns each group of overlapping tomd and model tables whose readings differ into a reading-judge request (`combine`, `group_request`; a reading may hold several tables split by a `=== next table ===` row). Only a confident judge answer for the model's reading swaps the group. Each token takes the page word nearest the table's area, anchored on words that occur once on the page. A paper tomd would skip (slide deck, standards draft) with answers emits only its tables (`pipeline._deck_tables`). `cli/page_tables.py` is the resolver (`paperflow convert --page-tables cache|live`). No answers = unchanged output.
- `lib/pdf/table.py` - Two-signal table detection. Signal 1: MuPDF block/line columnar layout (x-gap > 50). Signal 2: geometric column profile (x positions co-occurring in the same y-band across 2+ rows). Orphan absorption for wrapped cell first lines (same-page only). Merges orphan partial rows into the next row's first cell. Extracts as high-confidence TABLE sections, excludes table regions from spatial path.
- `lib/pdf/structure.py` - Dual-path comparison, metadata extraction, heading intelligence (multi-signal, `heading_confidence` public), position-based list detection (x-coordinates), paragraph merging, code block detection (including absorption of all-monospace UNCERTAIN sections to resolve code blocks split across page boundaries), content-based code rescue pass after wording classification (promotes PARAGRAPH sections with 3+ code-like lines to CODE/MEDIUM, skipping WORDING sections), language label detection, nesting validation, leaked mixed-kind TOC removal (`drop_leaked_toc_entries`, the post-structure companion to `toc.find_toc_indices` that removes the duplicate-TOC block #122 left behind; entries are a mix of empty headings and title-like `PARAGRAPH`/`LIST` sections, unified by the "recurs as a later heading" discriminator and gated on a heading anchor; shares `MIN_TOC_RUN`. Relaxed bridging (#122 pt5) coalesces a block fragmented by non-recurring **stragglers** (title-like paragraphs whose body heading drifted, once-only empty headings) by bridging them as in-span run members, gated by a recurrence-density floor, restricted to the **front region** (before `body_start`, the first real body paragraph), with a **forward-reference gate** on paragraph/list stragglers (removed only if the title recurs as a later heading; empty-heading stragglers exempt) and a **trailing rule** that keeps stragglers past the last entry. Safety is the conjunction of anchor + front-region + density + in-span/trailing + forward-reference, not any single gate).
- `lib/pdf/emit.py` - Markdown generation (headings, paragraphs, code blocks, tables, nested lists) with span-level formatting (inline code, bold, italic, links). Prompts file generation for uncertain regions. Plain CODE fences consult `code_format.is_diagram_block` and skip per-line normalization when any line signals a text-layer ASCII diagram (box-drawing glyphs, Unicode arrows, math symbols, pipe/slash art).
- `lib/pdf/code_format.py` - Per-line PDF kerning artifact cleanup for CODE sections (`normalize_code_line`). Diagram guard (`is_diagram_block`) disables normalization for whole blocks that contain ASCII diagrams embedded in the text layer.
- `lib/pdf/qa.py` - Markdown-based quality assurance scoring. `compute_metrics()` takes ONLY a Markdown string — no page count, no file format, no pipeline internals. All signals are derived from the text via mistune AST parsing: headings, code blocks, front-matter fields, uncertain region markers, unfenced code detection. Front-matter field counts use shared `parse_front_matter` and `FRONT_MATTER_ORDER` from `lib/metadata_yaml/format.py`. This constraint is intentional: it keeps scoring format-agnostic and prevents coupling to the converter. Do not add parameters that leak converter state into the scorer. Batch entry point: `run_qa_batch` returns `QABatchResult` (metrics, errors, timed_out; `errors` is canonical, `timed_out` is a typed subset view); `format_qa_report` accepts metrics and errors (like `format_content_check_report`); `write_qa_json_atomic` is a CLI-adjacent persist helper. Future: `paperflow convert --qa`.
- `lib/html/__init__.py` - Exports `convert_html()`. Six-step HTML pipeline: parse, detect generator, extract metadata, strip boilerplate, render DOM, assemble output.
- `lib/html/extract.py` - Generator detection (mpark, bikeshed, hand-written, hackmd, wg21, schultke, dascandy/fiets, unknown). Per-generator metadata extraction. `_FIELD_SYNONYMS` + `_match_field` provide a shared fuzzy label matcher reused across extractors. Boilerplate stripping per generator. Eight generator families supported. Schultke detected by `<code-block>` custom element presence; dascandy/fiets by meta generator tag.
- `lib/html/render.py` - Recursive DOM-to-Markdown traversal. Handles headings, paragraphs, lists, tables, code blocks, wording divs, blockquotes, and inline formatting. Custom element support: `<code-block>` (Schultke) rendered as fenced C++ code, `<example-block>/<note-block>/<bug-block>` as blockquotes, `<tt->` as inline code, `<h->/<f-serif>` as inline pass-through. dascandy/fiets `<code><div class="code">` pattern detected and rendered as fenced code.

## Header/Footer Stripping

Before dual extraction, scan all pages for repeating content at page edges.

- For each page, capture the top 3 and bottom 3 text items by y-coordinate
- Compare across pages: same text at same y on 50%+ of pages = repeating = strip
- Page numbers: same y, content is a bare number or "Page N" or "N of M" = strip
- Running doc numbers: same y, content matches document number pattern = strip
- Varying-text footer band: a running footer whose text changes per page (a running section title plus its page number, e.g. "Normative references 2") is not caught by the exact-text or all-page-number rules. When a bare page number recurs in the band on 50%+ of pages, the whole band is page chrome. Gated to the bottom margin (`y > page_height * EDGE_BAND_BOTTOM_FRACTION`) so the top-of-page section-heading band, whose bare section numbers also look like page numbers, is never stripped. Because the band is a varying-text heuristic, the strip is bounded so it never drops body content: it fires only inside small edge (footer) blocks (`_is_edge_block`), never tall body blocks, and only on whole short lines (`len(words) <= RUNNING_FOOTER_MAX_WORDS`), never individual spans, so a body line that shares the band's y survives either because it sits in a tall block or because it exceeds the word cap. Both constants live in `types.py`.
- Strip these items from page data before extraction runs. They are not content.

## Text Cleanup Rules

- **Dehyphenation**: line ends with `-`, next line starts lowercase in the same font class -> pull the next word up. Keep the hyphen when the document attests the compound (seen hyphenated mid-line, or both halves are standalone words, or the tail ends another compound), when the prefix is a known compound prefix (`self-`, `non-`, `well-`, `cross-`), an acronym or digit-led; glue when the glued word is attested or nothing else applies. Applies inside blocks (`cleanup_text`) and at block boundaries (`_merge_paragraphs`).
- **Cross-page join**: last block on page N has no terminal punctuation, first block on page N+1 starts lowercase -> same paragraph, join.
- **Link extraction**: collected during Phase 2 via `page.get_links()`, matched to text by bounding rect -> `[text](url)`. Only http/https/mailto.
- **Whitespace**: collapse runs, replace non-breaking spaces, strip trailing.
- **WG21 metadata**: Document Number / Date / Reply-to / Audience at top of page 1 -> YAML front matter.

## tomd-Specific Extensions

These extend general rules in the root CLAUDE.md with project-specific instances.

- `fitz.open()` must always be paired with `doc.close()` in a `finally` block. Never rely on garbage collection.
- Font metadata thresholds (what counts as "larger than body," "horizontal close," etc.) must be named constants, not magic numbers scattered in code.
- The four spatial threshold branches (PARA_SPACING, LINE_SPACING, WORD_GAP for dy, WORD_GAP for dx) are the foundation of `extract_spatial`. Changes to these constants affect everything downstream. Test thoroughly.
- Regex patterns for section numbers, known section names, list markers, and metadata fields must be precompiled at module level and defined in one place.
- Runtime dependencies are `paperstore`, `pymupdf`, `beautifulsoup4`, `mistune`, `ftfy`, and `jinja2`. Every runtime dependency must be declared in `pyproject.toml`.
- The `pymupdf` pin must stay consistent with any other package in the workspace that imports `fitz` (they share one resolved version in the workspace venv).

#
# Copyright (c) 2026 Vinnie Falco (vinnie.falco@gmail.com)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""Unit tests for WebResearcher and core types."""

from __future__ import annotations

import ipaddress
import json
import socket
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from pipeline.errors import BackendConfigError
from pipeline.session import (
    FetchResponse,
    SearchBackend,
    SearchResponse,
    SearchResult,
    WebResearcher,
    _MAX_FETCH_BYTES,
    _MAX_FETCH_REDIRECTS,
    _MAX_FETCH_RETRIES,
    _resolve_host,
)


@pytest.fixture(autouse=True)
def _stub_public_dns(monkeypatch):
    """Default DNS resolution to a public IP so unit tests stay offline."""
    async def _fake_resolve(hostname: str, port: int):
        _ = (hostname, port)
        return [ipaddress.IPv4Address("93.184.216.34")]

    monkeypatch.setattr("pipeline.session._resolve_host", _fake_resolve)


class FakeBackend(SearchBackend):
    """Test backend that returns canned results or raises."""

    name = "fake"

    _DEFAULT_RESULTS = [
        SearchResult(title="Fake", url="https://fake.com", snippet="A result")
    ]

    def __init__(self, *, results=_DEFAULT_RESULTS, status_code=200, error=None):
        self._results = results
        self._status_code = status_code
        self._error = error
        self.call_count = 0

    async def search(self, query, max_results):
        self.call_count += 1
        if self._error:
            raise self._error
        return SearchResponse(
            status_code=self._status_code,
            results=self._results[:max_results],
        )


def _stream_mock(
    *,
    status_code=200,
    headers=None,
    chunks=(),
    charset_encoding=None,
    raise_on_iter=False,
):
    """Mock for ``client.stream(...)`` returning the given byte chunks.

    Returns a MagicMock suitable for ``patch.object(client, "stream", ...)``.
    Calling it (sync) returns an async context manager whose ``__aenter__``
    resolves to a Response-shaped AsyncMock. The Response has
    ``aiter_bytes`` yielding the given chunks one at a time, so cap-related
    tests can verify that the body never lands in memory all at once.

    The async iterator is annotated with a ``called`` flag (set to True the
    first time it's iterated) so tests can assert body consumption was
    skipped on non-200 responses.
    """
    resp = AsyncMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.charset_encoding = charset_encoding

    iter_state = {"called": False}

    async def _iter():
        iter_state["called"] = True
        if raise_on_iter:
            raise httpx.HTTPError("boom")
        for c in chunks:
            yield c

    resp.aiter_bytes = _iter
    resp._iter_state = iter_state  # exposed for assertions

    stream_cm = AsyncMock()
    stream_cm.__aenter__.return_value = resp
    return MagicMock(return_value=stream_cm), resp


@pytest.mark.anyio
async def test_search_returns_search_response():
    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        response = await r.search("test query")
    assert isinstance(response, SearchResponse)
    assert response.status_code == 200
    assert len(response.results) == 1
    assert response.results[0].title == "Fake"
    assert backend.call_count == 1


@pytest.mark.anyio
async def test_search_non_200_logs_warning(caplog):
    backend = FakeBackend(status_code=429, results=[])
    async with WebResearcher(backend=backend) as r:
        response = await r.search("test")
    assert response.status_code == 429
    assert response.results == []
    assert "429" in caplog.text


@pytest.mark.anyio
async def test_fetch_returns_fetch_response():
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=[b"<html><body><p>Hello world</p></body></html>"],
        charset_encoding="utf-8",
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com", extract=False)
    assert isinstance(response, FetchResponse)
    assert response.status_code == 200
    assert "Hello world" in response.content


@pytest.mark.anyio
async def test_fetch_empty_url():
    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        response = await r.fetch("")
    assert response.status_code == 0
    assert response.content == "Error: Empty URL"


@pytest.mark.anyio
async def test_web_search_returns_json():
    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        result = await r.web_search("test")
    parsed = json.loads(result)
    assert isinstance(parsed, list)
    assert parsed[0]["title"] == "Fake"


@pytest.mark.anyio
async def test_web_search_empty_query():
    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        result = await r.web_search("")
    parsed = json.loads(result)
    assert "error" in parsed


@pytest.mark.anyio
async def test_closed_researcher_raises():
    backend = FakeBackend()
    r = WebResearcher(backend=backend)
    await r.close()
    with pytest.raises(RuntimeError, match="closed"):
        await r.search("test")
    with pytest.raises(RuntimeError, match="closed"):
        await r.fetch("https://example.com")


@pytest.mark.anyio
async def test_close_is_idempotent():
    backend = FakeBackend()
    r = WebResearcher(backend=backend)
    await r.close()
    await r.close()


@pytest.mark.anyio
async def test_owns_backend_closes_it():
    """When no backend is passed, the researcher owns and closes it."""
    with patch("pipeline.backends.get_default_backend") as mock_get:
        mock_backend = AsyncMock(spec=SearchBackend)
        mock_backend.name = "mock"
        mock_get.return_value = mock_backend
        r = WebResearcher()
        assert r._owns_backend is True
        await r.close()
        mock_backend.close.assert_awaited_once()


@pytest.mark.anyio
async def test_borrowed_backend_not_closed():
    """When a backend is passed in, the researcher does not close it."""
    backend = FakeBackend()
    r = WebResearcher(backend=backend)
    assert r._owns_backend is False
    await r.close()


def test_search_result_frozen():
    r = SearchResult(title="T", url="U", snippet="S")
    with pytest.raises(Exception):
        r.title = "X"


def test_search_response_frozen():
    r = SearchResponse(status_code=200, results=[])
    with pytest.raises(Exception):
        r.status_code = 500


def test_fetch_response_frozen():
    r = FetchResponse(status_code=200, content="hello")
    with pytest.raises(Exception):
        r.content = "bye"


def test_brave_missing_key_raises():
    from pipeline.backends.brave import BraveBackend
    with patch.dict("os.environ", {}, clear=True):
        with pytest.raises(BackendConfigError, match="BRAVE_API_KEY"):
            BraveBackend()


def test_brave_endpoint_defaults_to_brave():
    from pipeline.backends.brave import BraveBackend
    with patch.dict("os.environ", {"BRAVE_API_KEY": "k"}, clear=True):
        backend = BraveBackend()
    assert backend._endpoint == "https://api.search.brave.com/res/v1/web/search"


@pytest.mark.parametrize("base", [
    "https://pod.example.net/brave/api",
    "https://pod.example.net/brave/api/",
    "  https://pod.example.net/brave/api  ",
])
def test_brave_endpoint_honors_base_override(base):
    from pipeline.backends.brave import BraveBackend
    env = {"BRAVE_API_KEY": "k", "BRAVE_API_BASE": base}
    with patch.dict("os.environ", env, clear=True):
        backend = BraveBackend()
    assert backend._endpoint == "https://pod.example.net/brave/api/web/search"


@pytest.mark.parametrize("base", ["", "   "])
def test_brave_blank_base_falls_back_to_default(base):
    from pipeline.backends.brave import BraveBackend
    env = {"BRAVE_API_KEY": "k", "BRAVE_API_BASE": base}
    with patch.dict("os.environ", env, clear=True):
        backend = BraveBackend()
    assert backend._endpoint == "https://api.search.brave.com/res/v1/web/search"


@pytest.mark.parametrize("base", [
    "pod.example.net/brave/api",
    "ftp://pod.example.net/brave/api",
    "/brave/api",
])
def test_brave_base_without_http_scheme_raises(base):
    from pipeline.backends.brave import BraveBackend
    env = {"BRAVE_API_KEY": "k", "BRAVE_API_BASE": base}
    with patch.dict("os.environ", env, clear=True):
        with pytest.raises(BackendConfigError, match="BRAVE_API_BASE"):
            BraveBackend()


# ---------------------------------------------------------------------------
# Binary extractor registry
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_fetch_routes_to_registered_extractor():
    seen = {}

    def stub_extractor(content: bytes, max_length: int) -> str | None:
        seen["content"] = content
        seen["max_length"] = max_length
        return "extracted text"

    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf"},
        chunks=[b"%PDF-fake"],
    )

    backend = FakeBackend()
    async with WebResearcher(
        backend=backend,
        binary_extractors={"application/pdf": stub_extractor},
    ) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/paper.pdf")
    assert response.status_code == 200
    assert response.content == "extracted text"
    assert seen["content"] == b"%PDF-fake"
    assert seen["max_length"] > 0


@pytest.mark.anyio
async def test_fetch_extractor_none_returns_existing_error():
    def stub_extractor(content: bytes, max_length: int) -> str | None:
        return None

    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf"},
        chunks=[b"%PDF-bad"],
    )

    backend = FakeBackend()
    async with WebResearcher(
        backend=backend,
        binary_extractors={"application/pdf": stub_extractor},
    ) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/paper.pdf")
    assert response.status_code == 200
    assert response.content == "Error: Could not extract content from page"


@pytest.mark.anyio
async def test_fetch_unregistered_content_type_falls_through():
    # PDF bytes, no extractor registered. Bytes flow through trafilatura
    # which returns None on non-HTML, producing the existing error string.
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf"},
        chunks=[b"%PDF-1.4 raw bytes"],
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/paper.pdf")
    assert response.status_code == 200
    assert response.content == "Error: Could not extract content from page"


@pytest.mark.anyio
async def test_fetch_content_type_with_charset_param():
    # Header "application/pdf; charset=binary" still matches the
    # registry key "application/pdf".
    def stub_extractor(content: bytes, max_length: int) -> str | None:
        return "extracted"

    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf; charset=binary"},
        chunks=[b"%PDF"],
    )

    backend = FakeBackend()
    async with WebResearcher(
        backend=backend,
        binary_extractors={"application/pdf": stub_extractor},
    ) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/paper.pdf")
    assert response.content == "extracted"


@pytest.mark.anyio
async def test_fetch_truncates_extractor_output_at_max_length():
    def stub_extractor(content: bytes, max_length: int) -> str | None:
        return "A" * 5000

    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf"},
        chunks=[b"%PDF"],
    )

    backend = FakeBackend()
    async with WebResearcher(
        backend=backend,
        binary_extractors={"application/pdf": stub_extractor},
    ) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch(
                "https://example.com/paper.pdf", max_length=100,
            )
    assert response.content.endswith("[Content truncated]")
    assert len(response.content) <= 100 + len("\n\n[Content truncated]")


@pytest.mark.anyio
async def test_fetch_extract_false_on_binary_returns_empty():
    calls = []

    def stub_extractor(content: bytes, max_length: int) -> str | None:
        calls.append(1)
        return "should-not-be-called"

    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf"},
        chunks=[b"%PDF"],
    )

    backend = FakeBackend()
    async with WebResearcher(
        backend=backend,
        binary_extractors={"application/pdf": stub_extractor},
    ) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch(
                "https://example.com/paper.pdf", extract=False,
            )
    assert response.content == ""
    assert calls == []


@pytest.mark.anyio
async def test_fetch_html_path_unchanged():
    # Regression: HTML response, no extractors, extract=True still runs
    # trafilatura and returns extracted content. Build a page substantial
    # enough that trafilatura's minimum-length heuristics don't drop it.
    paragraphs = "".join(
        f"<p>The quick brown fox jumps over the lazy dog. "
        f"Paragraph number {i} of an article about web tooling and "
        f"content extraction. This sentence exists to give the "
        f"extractor a body of text to work with.</p>"
        for i in range(20)
    )
    html = (
        f"<!DOCTYPE html><html><head><title>Test Article</title></head>"
        f"<body><article><h1>Test Article Heading</h1>{paragraphs}"
        f"</article></body></html>"
    )
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=[html.encode("utf-8")],
        charset_encoding="utf-8",
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/article.html")
    assert response.status_code == 200
    assert "quick brown fox" in response.content


# ---------------------------------------------------------------------------
# Streaming / size cap
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_fetch_aborts_response_exceeding_cap():
    chunk = b"x" * (1024 * 1024)  # 1 MB chunks
    # _MAX_FETCH_BYTES // 1MB + 1 chunks => first chunk past the cap fires.
    chunks = [chunk] * (_MAX_FETCH_BYTES // len(chunk) + 1)

    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=chunks,
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/big")
    assert response.status_code == 200
    assert response.content.startswith("Error: Response exceeded")
    assert str(_MAX_FETCH_BYTES) in response.content


@pytest.mark.anyio
async def test_fetch_at_cap_boundary_succeeds():
    # Total bytes equal _MAX_FETCH_BYTES exactly: should NOT trip the cap
    # (the check is strict ``>``). Route through a stub extractor so we
    # don't pay the cost of running trafilatura on 25 MB of noise; we
    # only care that the extractor was reached, not what came out.
    seen = {}

    def stub_extractor(content: bytes, max_length: int) -> str | None:
        seen["size"] = len(content)
        return "ok"

    chunk = b"x" * (1024 * 1024)
    n = _MAX_FETCH_BYTES // len(chunk)
    chunks = [chunk] * n  # n * 1 MB == _MAX_FETCH_BYTES exactly
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf"},
        chunks=chunks,
    )

    backend = FakeBackend()
    async with WebResearcher(
        backend=backend,
        binary_extractors={"application/pdf": stub_extractor},
    ) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/atcap")
    assert seen.get("size") == _MAX_FETCH_BYTES
    assert response.content == "ok"


@pytest.mark.anyio
async def test_fetch_oversized_binary_does_not_call_extractor():
    calls = []

    def stub_extractor(content, max_length):
        calls.append(len(content))
        return "should-not-be-called"

    chunk = b"x" * (1024 * 1024)
    chunks = [chunk] * (_MAX_FETCH_BYTES // len(chunk) + 1)

    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf"},
        chunks=chunks,
    )

    backend = FakeBackend()
    async with WebResearcher(
        backend=backend,
        binary_extractors={"application/pdf": stub_extractor},
    ) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/big.pdf")
    assert response.content.startswith("Error: Response exceeded")
    assert calls == []


@pytest.mark.anyio
async def test_fetch_streams_multiple_chunks_into_body():
    seen = {}

    def stub_extractor(content: bytes, max_length: int) -> str | None:
        seen["content"] = content
        return "ok"

    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "application/pdf"},
        chunks=[b"a", b"b", b"c"],
    )

    backend = FakeBackend()
    async with WebResearcher(
        backend=backend,
        binary_extractors={"application/pdf": stub_extractor},
    ) as r:
        with patch.object(r._client, "stream", stream):
            await r.fetch("https://example.com/p.pdf")
    assert seen["content"] == b"abc"


@pytest.mark.anyio
async def test_fetch_streaming_preserves_html_charset():
    body = "<html><body><p>café</p></body></html>".encode("utf-8")
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html; charset=utf-8"},
        chunks=[body],
        charset_encoding="utf-8",
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch(
                "https://example.com/cafe", extract=False,
            )
    assert "café" in response.content


@pytest.mark.anyio
async def test_fetch_status_code_non_200_skips_body_consumption():
    stream, resp = _stream_mock(
        status_code=500,
        headers={"content-type": "text/html"},
        chunks=[b"ignored"],
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/err")
    assert response.status_code == 500
    assert response.content.startswith("Error: HTTP 500")
    assert resp._iter_state["called"] is False


@pytest.mark.anyio
async def test_fetch_http_error_during_stream_returns_error_response():
    failing_stream = MagicMock(side_effect=httpx.HTTPError("boom"))

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", failing_stream):
            response = await r.fetch("https://example.com/fail")
    assert response.status_code == 0
    assert response.content.startswith("Error: Failed to fetch URL")


@pytest.mark.anyio
async def test_fetch_terminal_http_failure_cached_within_run():
    stream, _resp = _stream_mock(
        status_code=404,
        headers={"content-type": "text/html"},
        chunks=[b"ignored"],
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            first = await r.fetch("https://example.com/gone")
            second = await r.fetch("https://example.com/gone")
    assert stream.call_count == 1
    assert first.status_code == 404
    assert first.content == "Error: HTTP 404 for https://example.com/gone"
    assert second.status_code == 404
    assert second.content.startswith("Error: HTTP 404")
    assert "already failed this run" in second.content


@pytest.mark.anyio
async def test_fetch_failure_cache_keyed_on_normalized_url():
    stream, _resp = _stream_mock(
        status_code=404,
        headers={"content-type": "text/html"},
        chunks=[b"ignored"],
    )
    base = "https://www.open-std.org/jtc1/sc22/wg21/docs/papers/2026/"

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            await r.fetch(base + "P4148R0.html")
            response = await r.fetch(base + "p4148r0.html")
    assert stream.call_count == 1
    assert "already failed this run" in response.content


@pytest.mark.anyio
async def test_fetched_urls_records_successes_even_when_extraction_fails():
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=[b"<html><body><p>Hello world</p></body></html>"],
        charset_encoding="utf-8",
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        assert r.fetched_urls == frozenset()
        with patch.object(r._client, "stream", stream):
            await r.fetch("https://example.com/article", extract=False)
            # extract=True on a page trafilatura can't handle still counts:
            # the 200 proves the URL exists and was visited.
            await r.fetch("https://example.com/unextractable")
        assert r.fetched_urls == frozenset(
            {"https://example.com/article", "https://example.com/unextractable"}
        )


@pytest.mark.anyio
async def test_fetched_urls_normalized_and_excludes_failures():
    base = "https://www.open-std.org/jtc1/sc22/wg21/docs/papers/2026/"
    ok_stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=[b"<html><body><p>Hello world</p></body></html>"],
        charset_encoding="utf-8",
    )
    fail_stream, _fail_resp = _stream_mock(
        status_code=404,
        headers={"content-type": "text/html"},
        chunks=[b"ignored"],
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", ok_stream):
            await r.fetch(base + "P4148R0.html", extract=False)
        with patch.object(r._client, "stream", fail_stream):
            await r.fetch("https://example.com/gone")
        assert r.fetched_urls == frozenset({base + "p4148r0.html"})


@pytest.mark.anyio
async def test_fetch_transport_error_not_cached():
    failing_stream = MagicMock(side_effect=httpx.HTTPError("boom"))

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", failing_stream):
            await r.fetch("https://example.com/flaky")
            response = await r.fetch("https://example.com/flaky")
    assert failing_stream.call_count == 2
    assert response.content.startswith("Error: Failed to fetch URL")


@pytest.mark.anyio
@pytest.mark.parametrize("status", [503, 429])
async def test_fetch_retryable_status_not_cached_after_retries(status):
    stream, _resp = _stream_mock(
        status_code=status,
        headers={"content-type": "text/html"},
        chunks=[b"ignored"],
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream), \
                patch("pipeline.session.asyncio.sleep", new=AsyncMock()):
            first = await r.fetch("https://example.com/flaky")
            second = await r.fetch("https://example.com/flaky")
    # Both fetches run the full in-call retry loop: a 5xx/429 can recover
    # later in the run, so exhausting retries must not poison the cache.
    assert stream.call_count == 2 * (_MAX_FETCH_RETRIES + 1)
    assert first.status_code == status
    assert second.content == (
        f"Error: HTTP {status} for https://example.com/flaky"
    )
    assert "already failed this run" not in second.content


@pytest.mark.anyio
@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("boom"),
        httpx.ReadError("cut"),
        httpx.TimeoutException("slow"),
    ],
)
async def test_fetch_transport_error_retries_then_not_cached(exc):
    failing_stream = MagicMock(side_effect=exc)

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", failing_stream), \
                patch("pipeline.session.asyncio.sleep", new=AsyncMock()):
            first = await r.fetch("https://example.com/flaky")
            second = await r.fetch("https://example.com/flaky")
    assert failing_stream.call_count == 2 * (_MAX_FETCH_RETRIES + 1)
    assert first.content.startswith("Error: Failed to fetch URL")
    assert "already failed this run" not in second.content


@pytest.mark.anyio
async def test_fetch_oversized_response_cached_within_run():
    chunk = b"x" * (1024 * 1024)
    chunks = [chunk] * (_MAX_FETCH_BYTES // len(chunk) + 1)
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=chunks,
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            first = await r.fetch("https://example.com/big")
            second = await r.fetch("https://example.com/big")
    assert stream.call_count == 1
    assert first.content.startswith("Error: Response exceeded")
    assert second.content.startswith("Error: Response exceeded")
    assert "already failed this run" in second.content


@pytest.mark.anyio
async def test_fetch_success_not_cached():
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=[b"<html><body><p>Hello world</p></body></html>"],
        charset_encoding="utf-8",
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            await r.fetch("https://example.com", extract=False)
            response = await r.fetch("https://example.com", extract=False)
    assert stream.call_count == 2
    assert "Hello world" in response.content


# ---------------------------------------------------------------------------
# SSRF protection and manual redirect validation
# ---------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.com/resource",
        "gopher://example.com:70/1",
        "javascript:alert(1)",
        "example.com/no-scheme",
        "http:///missing-host",
        "https://user:pass@example.com/secret",
    ],
)
async def test_fetch_blocks_disallowed_schemes_and_malformed_urls(bad_url):
    stream = MagicMock()
    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch(bad_url)
    assert response.status_code == 0
    assert response.content.startswith("Error: Blocked URL")
    assert stream.call_count == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1/admin",
        "http://127.0.0.2:8080/internal",
        "http://10.0.0.1/private",
        "http://172.16.0.1/private",
        "http://192.168.1.1/router",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
        "http://100.64.0.1/",
        "http://224.0.0.1/",
        "http://[::1]/admin",
        "http://[fe80::1]/link-local",
        "http://[fc00::1]/ula",
        "http://[fd12:3456::1]/ula",
        "http://[::ffff:127.0.0.1]/mapped-loopback",
        "http://[::ffff:169.254.169.254]/mapped-metadata",
        "http://[2002:7f00:0001::1]/sixtofour-loopback",
    ],
)
async def test_fetch_blocks_non_public_ip_literals(blocked_url):
    stream = MagicMock()
    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch(blocked_url)
    assert response.status_code == 0
    assert response.content.startswith("Error: Blocked fetch")
    assert stream.call_count == 0


@pytest.mark.anyio
async def test_fetch_blocks_hostname_when_any_resolved_ip_is_private(monkeypatch):
    async def _mixed_resolve(hostname: str, port: int):
        _ = (hostname, port)
        return [
            ipaddress.IPv4Address("93.184.216.34"),
            ipaddress.IPv4Address("10.0.0.5"),
        ]

    monkeypatch.setattr("pipeline.session._resolve_host", _mixed_resolve)
    stream = MagicMock()
    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://dual.example.com/page")
    assert response.status_code == 0
    assert "non-public IP 10.0.0.5" in response.content
    assert stream.call_count == 0


@pytest.mark.anyio
async def test_fetch_pins_resolved_ip_with_host_header_and_sni(monkeypatch):
    async def _public_v6(hostname: str, port: int):
        _ = (hostname, port)
        return [ipaddress.IPv6Address("2606:2800:220:1:248:1893:25c8:1946")]

    monkeypatch.setattr("pipeline.session._resolve_host", _public_v6)
    stream, _resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=[b"<html><body><p>Pinned</p></body></html>"],
        charset_encoding="utf-8",
    )

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch(
                "https://example.com:8443/papers?id=1", extract=False,
            )
    assert response.status_code == 200
    assert "Pinned" in response.content
    assert stream.call_count == 1
    args, kwargs = stream.call_args
    assert args == (
        "GET",
        "https://[2606:2800:220:1:248:1893:25c8:1946]:8443/papers?id=1",
    )
    assert kwargs["headers"]["Host"] == "example.com:8443"
    assert kwargs["extensions"] == {"sni_hostname": "example.com"}
    assert kwargs["follow_redirects"] is False


@pytest.mark.anyio
async def test_fetch_follows_validated_redirects_and_preserves_hop_sni(monkeypatch):
    resolved: list[str] = []

    async def _resolve(hostname: str, port: int):
        _ = port
        resolved.append(hostname)
        if hostname == "start.example.com":
            return [ipaddress.IPv4Address("93.184.216.34")]
        return [ipaddress.IPv4Address("1.1.1.1")]

    monkeypatch.setattr("pipeline.session._resolve_host", _resolve)

    hop1_cm = AsyncMock()
    hop1_resp = AsyncMock()
    hop1_resp.status_code = 302
    hop1_resp.headers = {"location": "/relative-next"}
    hop1_cm.__aenter__.return_value = hop1_resp

    hop2_cm = AsyncMock()
    hop2_resp = AsyncMock()
    hop2_resp.status_code = 301
    hop2_resp.headers = {"location": "https://final.example.org/doc"}
    hop2_cm.__aenter__.return_value = hop2_resp

    hop3_stream, _hop3_resp = _stream_mock(
        status_code=200,
        headers={"content-type": "text/html"},
        chunks=[b"<html><body><p>Arrived</p></body></html>"],
        charset_encoding="utf-8",
    )
    stream = MagicMock(side_effect=[hop1_cm, hop2_cm, hop3_stream.return_value])

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://start.example.com/old", extract=False)

    assert response.status_code == 200
    assert "Arrived" in response.content
    assert resolved == ["start.example.com", "start.example.com", "final.example.org"]
    assert stream.call_args_list[0].args == ("GET", "https://93.184.216.34/old")
    assert stream.call_args_list[1].args == ("GET", "https://93.184.216.34/relative-next")
    assert stream.call_args_list[2].args == ("GET", "https://1.1.1.1/doc")
    assert stream.call_args_list[2].kwargs["headers"]["Host"] == "final.example.org"
    assert stream.call_args_list[2].kwargs["extensions"] == {
        "sni_hostname": "final.example.org"
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    "redirect_location",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8080/internal",
        "file:///etc/passwd",
        "http://internal.local/secret",
    ],
)
async def test_fetch_blocks_redirect_to_ssrf_target(monkeypatch, redirect_location):
    async def _resolve(hostname: str, port: int):
        _ = port
        if hostname == "internal.local":
            return [ipaddress.IPv4Address("192.168.10.20")]
        return [ipaddress.IPv4Address("93.184.216.34")]

    monkeypatch.setattr("pipeline.session._resolve_host", _resolve)

    hop1_cm = AsyncMock()
    hop1_resp = AsyncMock()
    hop1_resp.status_code = 302
    hop1_resp.headers = {"location": redirect_location}
    hop1_cm.__aenter__.return_value = hop1_resp
    stream = MagicMock(return_value=hop1_cm)

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://public.example.com/bounce")

    assert response.status_code == 0
    assert response.content.startswith("Error: Blocked")
    assert stream.call_count == 1


@pytest.mark.anyio
async def test_fetch_enforces_max_redirect_limit():
    hop_cm = AsyncMock()
    hop_resp = AsyncMock()
    hop_resp.status_code = 302
    hop_resp.headers = {"location": "https://example.com/loop"}
    hop_cm.__aenter__.return_value = hop_resp
    stream = MagicMock(return_value=hop_cm)

    backend = FakeBackend()
    async with WebResearcher(backend=backend) as r:
        with patch.object(r._client, "stream", stream):
            response = await r.fetch("https://example.com/loop")

    assert response.status_code == 302
    assert "Too many redirects" in response.content
    assert stream.call_count == _MAX_FETCH_REDIRECTS + 1


@pytest.mark.anyio
async def test_resolve_host_parses_and_deduplicates_getaddrinfo(monkeypatch):
    fake_infos = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
        (
            socket.AF_INET6,
            socket.SOCK_STREAM,
            6,
            "",
            ("2606:2800:220:1:248:1893:25c8:1946%eth0", 443, 0, 0),
        ),
    ]
    fake_loop = MagicMock()
    fake_loop.getaddrinfo = AsyncMock(return_value=fake_infos)
    monkeypatch.setattr("pipeline.session.asyncio.get_running_loop", lambda: fake_loop)

    addrs = await _resolve_host("example.com", 443)
    assert addrs == [
        ipaddress.IPv4Address("93.184.216.34"),
        ipaddress.IPv6Address("2606:2800:220:1:248:1893:25c8:1946"),
    ]

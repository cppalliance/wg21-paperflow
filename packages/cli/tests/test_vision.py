#
# Copyright (c) 2026 Sean (sean@cppalliance.org)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""Tests for multi-provider vision config and OpenRouter transport. No test calls the network."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

import fitz
import httpx
import pytest

from cli import jobs
from cli.models import ConvertResult
from cli.page_tables import PageTablesClient, cache_key as pt_cache_key, make_page_tables
from cli.reading_judge import JudgeClient, cache_key as judge_cache_key, make_judge
from cli.vision import (
    DEFAULT_ANTHROPIC_MODEL,
    OPENROUTER_API_KEY_ENV,
    ask_openrouter,
    get_openrouter_api_key,
    resolve_vision_config,
    strip_json_fence,
)
from paperstore.testing import store  # noqa: F401  (pytest fixture)
from tomd.lib.pdf.page_tables import page_table_requests


def _pdf(tmp_path: Path, pages: int = 1) -> Path:
    doc = fitz.open()
    for i in range(pages):
        doc.new_page(width=612, height=792).insert_text((72, 100), f"page {i}")
    path = tmp_path / "sample.pdf"
    doc.save(str(path))
    return path


def _req(rid: str = "abc") -> dict:
    return {
        "id": rid,
        "pieces": [[0, [10.0, 10.0, 200.0, 100.0]]],
        "readings": [[["a", "b"]], [["a b", ""]]],
        "sources": ["grid", "rules"],
        "today": 0,
    }


def _mock_http_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_resolve_vision_config():
    assert resolve_vision_config("anthropic", None) == ("anthropic", DEFAULT_ANTHROPIC_MODEL)
    assert resolve_vision_config("anthropic", "claude-sonnet-4") == ("anthropic", "claude-sonnet-4")
    assert resolve_vision_config("openrouter", "google/gemini-2.5-pro") == (
        "openrouter",
        "google/gemini-2.5-pro",
    )
    with pytest.raises(ValueError, match="--vision-model is required"):
        resolve_vision_config("openrouter", None)
    with pytest.raises(ValueError, match="--vision-model is required"):
        resolve_vision_config("openrouter", "   ")
    with pytest.raises(ValueError, match="Unsupported vision provider"):
        resolve_vision_config("other", "m")


def test_get_openrouter_api_key(monkeypatch):
    monkeypatch.delenv(OPENROUTER_API_KEY_ENV, raising=False)
    with pytest.raises(RuntimeError, match=OPENROUTER_API_KEY_ENV):
        get_openrouter_api_key()
    monkeypatch.setenv(OPENROUTER_API_KEY_ENV, "sk-or-test-key")
    assert get_openrouter_api_key() == "sk-or-test-key"


def test_strip_json_fence():
    assert strip_json_fence('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_json_fence('{"a": 1}') == '{"a": 1}'


def test_ask_openrouter_payload_and_response():
    captured = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers["authorization"]
        captured["body"] = request.content
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"pick": "B", "confidence": "high", "why": "clear"}'},
                    }
                ]
            },
        )

    import json

    with _mock_http_client(_handler) as http:
        raw = ask_openrouter(
            [b"\x89PNGfake"],
            "prompt body",
            model="google/gemini-2.5-pro",
            schema={"type": "object", "properties": {"pick": {"type": "string"}}},
            schema_name="reading_judge",
            max_tokens=1024,
            api_key="sk-or-secret",
            http_client=http,
        )

    assert raw == '{"pick": "B", "confidence": "high", "why": "clear"}'
    assert captured["auth"] == "Bearer sk-or-secret"
    body = json.loads(captured["body"])
    assert body["model"] == "google/gemini-2.5-pro"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["name"] == "reading_judge"
    assert body["response_format"]["json_schema"]["strict"] is True
    expected_url = "data:image/png;base64," + base64.standard_b64encode(b"\x89PNGfake").decode("ascii")
    assert body["messages"][0]["content"][0]["image_url"]["url"] == expected_url
    assert body["messages"][0]["content"][1] == {"type": "text", "text": "prompt body"}


def test_ask_openrouter_retries_429_and_rejects_bad_finish_reason(monkeypatch):
    monkeypatch.setattr("cli.vision.time.sleep", lambda _s: None)
    calls = {"n": 0}

    def _retry_handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "rate limit"})
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": '{"tables": []}'}}]},
        )

    with _mock_http_client(_retry_handler) as http:
        raw = ask_openrouter(
            [b"png"],
            "text",
            model="google/gemini-2.5-pro",
            schema={"type": "object"},
            schema_name="page_tables",
            max_tokens=512,
            api_key="sk-or-test",
            http_client=http,
        )
    assert raw == '{"tables": []}' and calls["n"] == 2

    def _length_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]},
        )

    with _mock_http_client(_length_handler) as http:
        assert (
            ask_openrouter(
                [b"png"],
                "text",
                model="google/gemini-2.5-pro",
                schema={"type": "object"},
                schema_name="page_tables",
                max_tokens=512,
                api_key="sk-or-test",
                http_client=http,
            )
            is None
        )


def test_judge_and_page_tables_clients_with_openrouter():
    def _judge_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"pick": "B", "confidence": "high", "why": "rows"}'},
                    }
                ]
            },
        )

    with _mock_http_client(_judge_handler) as http:
        jc = JudgeClient(
            model="google/gemini-2.5-pro",
            provider="openrouter",
            api_key="sk-or-test",
            client=http,
        )
        assert jc.ask([b"png"], _req()) == {"pick": 1, "confidence": "high", "why": "rows"}

    def _pt_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": '```json\n{"tables": [{"rows": [["x", "y"]], '
                            '"continues_from_previous_page": false, '
                            '"continues_on_next_page": false}]}\n```'
                        },
                    }
                ]
            },
        )

    with _mock_http_client(_pt_handler) as http:
        ptc = PageTablesClient(
            model="anthropic/claude-sonnet-4",
            provider="openrouter",
            api_key="sk-or-test",
            client=http,
        )
        ans = ptc.ask(b"png")
        assert ans is not None and ans["tables"][0]["rows"] == [["x", "y"]]


def test_cache_mode_isolates_by_vision_model(tmp_path):
    pdf = _pdf(tmp_path, pages=1)
    with fitz.open(str(pdf)) as doc:
        page_id = page_table_requests(doc)[0]["id"]

    req = _req("r1")
    judge_cache = {
        judge_cache_key("google/gemini-2.5-pro", req): {"pick": 1, "confidence": "high", "why": "g"},
        judge_cache_key("anthropic/claude-sonnet-4", req): {"pick": 0, "confidence": "high", "why": "s"},
    }
    j_gemini = make_judge("cache", judge_cache, None, model="google/gemini-2.5-pro")
    j_sonnet = make_judge("cache", judge_cache, None, model="anthropic/claude-sonnet-4")
    assert j_gemini(pdf, [req])["r1"]["why"] == "g"
    assert j_sonnet(pdf, [req])["r1"]["why"] == "s"

    pt_cache = {
        pt_cache_key("google/gemini-2.5-pro", page_id): {"tables": [{"rows": [["g"]]}]},
        pt_cache_key("anthropic/claude-sonnet-4", page_id): {"tables": [{"rows": [["s"]]}]},
    }
    p_gemini = make_page_tables("cache", pt_cache, None, model="google/gemini-2.5-pro")
    p_sonnet = make_page_tables("cache", pt_cache, None, model="anthropic/claude-sonnet-4")
    assert p_gemini(pdf)[page_id]["tables"][0]["rows"] == [["g"]]
    assert p_sonnet(pdf)[page_id]["tables"][0]["rows"] == [["s"]]


def test_run_convert_threads_provider_and_model(store, tmp_path, monkeypatch):
    pid = "P1234R0"
    store.upsert_year("2026", [{"paper_id": pid, "title": "Sample"}])
    store.put_source(pid, b"%PDF-1.4 stub", suffix=".pdf")
    pdf = _pdf(tmp_path, pages=1)

    init_calls = {}

    def _fake_judge_client(*, model, provider):
        init_calls["judge"] = (model, provider)
        return JudgeClient(
            model=model,
            provider="openrouter",
            api_key="sk-or-test",
            client=_mock_http_client(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {"content": '{"pick": "A", "confidence": "high", "why": "ok"}'},
                            }
                        ]
                    },
                )
            ),
        )

    monkeypatch.setattr("cli.jobs.JudgeClient", _fake_judge_client)

    def _stub(_paper, judge=None, **_kw):
        assert judge is not None
        judge(pdf, [_req("r1")])
        return ConvertResult(paper_id=pid, markdown="# S\n", prompts=None, intent="", title="S", status="ok")

    monkeypatch.setattr("cli.jobs.convert_one_paper", _stub)
    asyncio.run(
        jobs.run_convert(
            [pid],
            store,
            force=True,
            concurrency=1,
            judge_tables="live",
            vision_provider="openrouter",
            vision_model="google/gemini-2.5-pro",
        )
    )
    assert init_calls["judge"] == ("google/gemini-2.5-pro", "openrouter")
    saved = store.read_intermediate(pid, "judge")
    assert "google/gemini-2.5-pro/r1" in saved

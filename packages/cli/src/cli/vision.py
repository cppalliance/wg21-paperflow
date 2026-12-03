#
# Copyright (c) 2026 Sean (sean@cppalliance.org)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""Shared vision-model provider config and OpenRouter transport.

Anthropic calls remain in ``cli.reading_judge`` and ``cli.page_tables`` using
the ``anthropic`` SDK. When ``provider="openrouter"`` is selected, both
clients delegate here, posting base64 PNGs and a strict JSON schema to
OpenRouter's OpenAI-compatible ``/chat/completions`` endpoint using ``httpx``.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import time

import httpx

logger = logging.getLogger(__name__)

PROVIDERS = ("anthropic", "openrouter")
DEFAULT_PROVIDER = "anthropic"
DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_API_KEY_ENV = "OPENROUTER_API_KEY"
OPENROUTER_TIMEOUT_SEC = 180.0
OPENROUTER_MAX_RETRIES = 4
OPENROUTER_RETRY_BASE_SEC = 1.0
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL)


def resolve_vision_config(provider: str, model: str | None) -> tuple[str, str]:
    """Validate and resolve ``(provider, model)`` for vision table passes.

    For ``anthropic``, ``model=None`` defaults to :data:`DEFAULT_ANTHROPIC_MODEL`.
    For ``openrouter``, ``model`` is required so the caller explicitly picks
    the OpenRouter model slug (e.g. ``google/gemini-2.5-pro``).
    """
    if provider not in PROVIDERS:
        raise ValueError(
            f"Unsupported vision provider {provider!r}; expected one of {', '.join(PROVIDERS)}."
        )
    if provider == "openrouter":
        if not model or not model.strip():
            raise ValueError(
                "--vision-model is required when --vision-provider is 'openrouter' "
                "(for example: --vision-model google/gemini-2.5-pro)."
            )
        return provider, model.strip()
    return provider, (model.strip() if model and model.strip() else DEFAULT_ANTHROPIC_MODEL)


def get_openrouter_api_key() -> str:
    """Read ``OPENROUTER_API_KEY`` from the environment. Never logs the value."""
    key = os.environ.get(OPENROUTER_API_KEY_ENV, "").strip()
    if not key:
        raise RuntimeError(
            f"OpenRouter vision mode requires {OPENROUTER_API_KEY_ENV} to be set in the environment."
        )
    return key


def strip_json_fence(text: str) -> str:
    """Strip an outer markdown ```json ... ``` fence if a model wrapped its JSON."""
    m = _FENCE_RE.match(text)
    return m.group(1) if m else text


def ask_openrouter(
    images: list[bytes],
    text: str,
    *,
    model: str,
    schema: dict,
    schema_name: str,
    max_tokens: int,
    api_key: str,
    base_url: str = OPENROUTER_BASE_URL,
    timeout: float = OPENROUTER_TIMEOUT_SEC,
    http_client: httpx.Client | None = None,
) -> str | None:
    """Send images + prompt to OpenRouter with a JSON schema; return raw text or None."""
    content: list[dict] = [
        {
            "type": "image_url",
            "image_url": {
                "url": "data:image/png;base64,"
                + base64.standard_b64encode(png).decode("ascii")
            },
        }
        for png in images
    ]
    content.append({"type": "text", "text": text})

    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": content}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": schema_name,
                "strict": True,
                "schema": schema,
            },
        },
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=timeout)
    try:
        for attempt in range(OPENROUTER_MAX_RETRIES + 1):
            try:
                resp = client.post(base_url, headers=headers, json=payload)
            except Exception as exc:  # network/timeout error: retry then fall back to None
                if attempt < OPENROUTER_MAX_RETRIES:
                    time.sleep(OPENROUTER_RETRY_BASE_SEC * (2**attempt))
                    continue
                logger.warning("openrouter (%s): request failed: %s", schema_name, type(exc).__name__)
                return None

            if resp.status_code in _RETRYABLE_STATUS_CODES and attempt < OPENROUTER_MAX_RETRIES:
                time.sleep(OPENROUTER_RETRY_BASE_SEC * (2**attempt))
                continue

            if resp.status_code != 200:
                logger.warning("openrouter (%s): HTTP %d", schema_name, resp.status_code)
                return None

            try:
                data = resp.json()
                choice = data["choices"][0]
            except (ValueError, KeyError, IndexError, TypeError):
                logger.warning("openrouter (%s): malformed response payload", schema_name)
                return None

            finish = choice.get("finish_reason")
            if finish not in (None, "stop"):
                logger.warning("openrouter (%s): stopped with finish_reason=%s", schema_name, finish)
                return None

            msg_content = (choice.get("message") or {}).get("content")
            if isinstance(msg_content, list):
                raw = "".join(
                    part.get("text", "")
                    for part in msg_content
                    if isinstance(part, dict) and part.get("type") == "text"
                )
            elif isinstance(msg_content, str):
                raw = msg_content
            else:
                return None
            return strip_json_fence(raw)
    finally:
        if owns_client:
            client.close()
    return None

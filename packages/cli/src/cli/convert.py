#
# Copyright (c) 2026 Vinnie Falco (vinnie.falco@gmail.com)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""CLI command module for 'paperflow convert'."""

from __future__ import annotations

import argparse
import asyncio
import sys

from cli.jobs import run_content_check, run_convert, _CONTENT_CHECK_TIMEOUT
from cli.progress import make_progress_handler
from cli.vision import DEFAULT_PROVIDER, resolve_vision_config
from paperstore.backend import StorageBackend
from paperstore.stages import STAGES


_CONTENT_CHECK_WORKERS = 1


def command(args: argparse.Namespace, backend: StorageBackend) -> int:
    if getattr(args, "check_content", False) or getattr(args, "check_content_json", None):
        return _check_content_command(args, backend)

    targets = args.targets
    force = getattr(args, "force", False)
    concurrency = getattr(args, "concurrency", None) or 4
    extract_vector = getattr(args, "extract_vector_images", False)
    whiteout_text = getattr(args, "vector_whiteout_text", False)
    judge_tables = getattr(args, "judge_tables", "off") or "off"
    page_tables = getattr(args, "page_tables", "off") or "off"
    vision_provider = getattr(args, "vision_provider", DEFAULT_PROVIDER) or DEFAULT_PROVIDER
    vision_model = getattr(args, "vision_model", None)

    if (
        judge_tables != "off"
        or page_tables != "off"
        or vision_provider != DEFAULT_PROVIDER
        or vision_model is not None
    ):
        try:
            resolve_vision_config(vision_provider, vision_model)
        except ValueError as exc:
            print(f"paperflow convert: {exc}", file=sys.stderr)
            return 1

    progress_ctx, on_progress = make_progress_handler("Convert")

    try:
        with progress_ctx:
            result = asyncio.run(
                run_convert(
                    targets, backend,
                    force=force,
                    concurrency=concurrency,
                    extract_vector=extract_vector,
                    whiteout_text=whiteout_text,
                    judge_tables=judge_tables,
                    page_tables=page_tables,
                    vision_provider=vision_provider,
                    vision_model=vision_model,
                    on_progress=on_progress,
                )
            )
    except (ValueError, RuntimeError) as exc:
        print(f"paperflow convert: {exc}", file=sys.stderr)
        return 1

    succeeded = result["succeeded"]
    failed = result["failed"]
    skipped = result["skipped"]

    for entry in failed:
        pid = entry["paper_id"]
        error = entry.get("error", "unknown error")
        backend.fail_paper(pid, stage=STAGES["convert"], error=error)
        print(f"{pid}: {error}", file=sys.stderr)

    total = len(succeeded) + len(failed)
    if total > 1:
        print(f"{len(succeeded)} succeeded, {len(failed)} failed, {len(skipped)} skipped")
    elif total == 1 and not failed:
        print(f"{succeeded[0]}: converted")
    elif total == 0:
        print("No papers need converting.")

    return 1 if failed else 0


def _check_content_command(
    args: argparse.Namespace, backend: StorageBackend,
) -> int:
    """Run the content-coverage check instead of converting.

    Short-circuits the convert pipeline. Reads each paper's staged
    source and converted markdown, scores coverage, and emits a ranked
    report.
    """
    result = run_content_check(
        args.targets,
        backend,
        json_path=args.check_content_json,
        workers=_CONTENT_CHECK_WORKERS,
        timeout=_CONTENT_CHECK_TIMEOUT,
    )

    for entry in result["skipped"]:
        print(
            f"Skipping {entry['paper_id']}: {entry['reason']}.",
            file=sys.stderr,
        )

    if not result["succeeded"]:
        print(
            "No papers available for content check. Run "
            "'paperflow convert' to produce markdown first.",
            file=sys.stderr,
        )
        return 1
    return 0

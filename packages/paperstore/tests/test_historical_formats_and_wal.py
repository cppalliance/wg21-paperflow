#
# Copyright (c) 2026 C++ Alliance
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""Tests for SQLite WAL mode, busy_timeout, and historical source suffixes."""

from __future__ import annotations

from pathlib import Path

from paperstore import SqliteBackend


def test_sqlite_backend_enables_wal_and_busy_timeout(tmp_path: Path):
    with SqliteBackend(tmp_path) as store:
        mode = store._conn.execute("PRAGMA journal_mode").fetchone()[0]
        timeout = store._conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert mode.lower() == "wal"
        assert timeout == 30000


def test_reconcile_discovers_txt_asc_ps_sources(tmp_path: Path):
    papers_dir = tmp_path / "paperstore"
    papers_dir.mkdir(parents=True)
    (papers_dir / "n0220r2.asc").write_bytes(b"ascii paper")
    (papers_dir / "n1315.txt").write_bytes(b"text paper")
    (papers_dir / "n0130.ps").write_bytes(b"%!PS-Adobe-3.0")

    with SqliteBackend(tmp_path) as store:
        counts = store.reconcile()
        assert counts["sources"] == 3
        assert store.get_source_path("N0220R2") == papers_dir / "n0220r2.asc"
        assert store.get_source_path("N1315") == papers_dir / "n1315.txt"
        assert store.get_source_path("N0130") == papers_dir / "n0130.ps"

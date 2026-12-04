#
# Copyright (c) 2026 Henry Wang (henryw910816@outlook.com)
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#

"""Unit tests for ``cli.__main__._validate_targets``."""

from __future__ import annotations

import pytest

from cli.__main__ import _validate_targets


def test_assay_accepts_paper_id():
    _validate_targets("assay", ["P4003R2"])


def test_mailing_accepts_1992_and_later():
    _validate_targets("mailing", ["1992"])
    _validate_targets("mailing", ["1996", "2004", "2011", "2026"])


def test_mailing_rejects_pre_1992():
    with pytest.raises(SystemExit):
        _validate_targets("mailing", ["1991"])

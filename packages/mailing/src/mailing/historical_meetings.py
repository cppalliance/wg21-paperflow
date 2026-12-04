#
# Copyright (c) 2026 C++ Alliance
#
# Distributed under the Boost Software License, Version 1.0. (See accompanying
# file LICENSE_1_0.txt or copy at http://www.boost.org/LICENSE_1_0.txt)
#
# Official repository: https://github.com/cppalliance/wg21-paperflow
#

"""Static mapping from 1995-2004 open-std.org named anchors to canonical YYYY-MM IDs.

The 1995-2004 year pages name each mailing after its meeting but give no date.
Each month here is the distribution ("Distrib" / "Mailing Date") month that the
year's SD-1 document list records for the papers in that section. The one
exception is 2000 post-Kona, whose papers are absent from every SD-1 on
open-std, so its month is unverified.
"""

from __future__ import annotations

import re

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_anchor(anchor: str) -> str:
    """Normalize an HTML anchor name/id for lookup in HISTORICAL_MEETINGS."""
    return _NON_ALNUM_RE.sub("_", anchor.strip().lower()).strip("_")


HISTORICAL_MEETINGS: dict[tuple[int, str], tuple[str, str]] = {
    # 1995: Austin (Mar), Monterey (Jul), Tokyo (Nov)
    (1995, "pre_austin"): ("1995-01", "pre-Austin"),
    (1995, "post_austin"): ("1995-03", "post-Austin"),
    (1995, "pre_monterey"): ("1995-05", "pre-Monterey"),
    (1995, "post_monterey"): ("1995-07", "post-Monterey"),
    (1995, "pre_tokyo"): ("1995-09", "pre-Tokyo"),
    (1995, "post_tokyo"): ("1995-12", "post-Tokyo"),
    # 1996: Santa Cruz (Mar), Stockholm (Jul), Hawaii (Nov)
    (1996, "pre_santacruz"): ("1996-01", "pre-Santa Cruz"),
    (1996, "post_santacruz"): ("1996-03", "post-Santa Cruz"),
    (1996, "pre_stockholm"): ("1996-05", "pre-Stockholm"),
    (1996, "post_stockholm"): ("1996-07", "post-Stockholm"),
    (1996, "pre_hawaii"): ("1996-09", "pre-Hawaii"),
    (1996, "post_hawaii"): ("1996-11", "post-Hawaii"),
    # 1997: Nashua (Mar), London (Jul), Morristown (Nov)
    (1997, "pre_nashua"): ("1997-01", "pre-Nashua"),
    (1997, "post_nashua"): ("1997-03", "post-Nashua"),
    (1997, "pre_london"): ("1997-06", "pre-London"),
    (1997, "post_london"): ("1997-08", "post-London"),
    (1997, "pre_morristown"): ("1997-10", "pre-Morristown"),
    (1997, "post_morristown"): ("1997-12", "post-Morristown"),
    # 1998: Sophia Antipolis (Mar), Santa Cruz (Oct)
    (1998, "pre_sophia_antipolis"): ("1998-02", "pre-Sophia Antipolis"),
    (1998, "post_sophia_antipolis"): ("1998-03", "post-Sophia Antipolis"),
    (1998, "pre_santa_cruz"): ("1998-08", "pre-Santa Cruz"),
    (1998, "post_santa_cruz"): ("1998-10", "post-Santa Cruz"),
    # 1999: Dublin (Apr), Kona (Oct)
    (1999, "pre_dublin"): ("1999-02", "pre-Dublin"),
    (1999, "post_dublin"): ("1999-05", "post-Dublin"),
    (1999, "pre_kona"): ("1999-09", "pre-Kona"),
    # 2000: Post-Kona (Jan), Tokyo (Apr), Toronto (Oct)
    (2000, "post_kona"): ("2000-01", "post-Kona"),
    (2000, "pre_tokyo"): ("2000-03", "pre-Tokyo"),
    (2000, "post_tokyo"): ("2000-05", "post-Tokyo"),
    (2000, "pre_toronto"): ("2000-09", "pre-Toronto"),
    (2000, "post_toronto"): ("2000-11", "post-Toronto"),
    # 2001: Copenhagen (Apr/May), Redmond (Oct)
    (2001, "pre_copenhagen"): ("2001-03", "pre-Copenhagen"),
    (2001, "post_copenhagen"): ("2001-05", "post-Copenhagen"),
    (2001, "pre_redmond"): ("2001-09", "pre-Redmond"),
    (2001, "post_redmond"): ("2001-11", "post-Redmond"),
    # 2002: Curacao (Apr), Santa Cruz (Oct)
    (2002, "pre_curacao"): ("2002-03", "pre-Curacao"),
    (2002, "post_curacao"): ("2002-05", "post-Curacao"),
    (2002, "pre_santa_cruz"): ("2002-09", "pre-Santa Cruz"),
    (2002, "post_santa_cruz"): ("2002-11", "post-Santa Cruz"),
    # 2003: Oxford (Apr), Kona (Oct)
    (2003, "pre_oxford"): ("2003-03", "pre-Oxford"),
    (2003, "post_oxford"): ("2003-04", "post-Oxford"),
    (2003, "pre_kona"): ("2003-09", "pre-Kona"),
    (2003, "post_kona"): ("2003-11", "post-Kona"),
    # 2004: Sydney (Mar), Jul mailing, Redmond (Oct)
    (2004, "pre_sydney"): ("2004-02", "pre-Sydney"),
    (2004, "post_sydney"): ("2004-04", "post-Sydney"),
    (2004, "mailing2004_07"): ("2004-07", ""),
    (2004, "2004_09_pre_redmond"): ("2004-09", "pre-Redmond"),
    (2004, "2004_11_post_redmond"): ("2004-11", "post-Redmond"),
}


def resolve_historical_meeting(year: int, anchor: str) -> tuple[str, str] | None:
    """Resolve a (year, anchor) pair to (YYYY-MM, mailing_label), or None."""
    return HISTORICAL_MEETINGS.get((year, normalize_anchor(anchor)))

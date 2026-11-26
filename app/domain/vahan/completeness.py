"""Is a VAHAN scrape CSV complete? - the gate before anything reaches the database.

A full scrape now spans several nights on the phone runner, and every partial
ingest would be a database round-trip set (and Neon transfer) spent on numbers
that are about to be superseded. So ingest writes only a CSV that covers every
(state, RTO, year) it is expected to: a row of data, or a resume marker that
says "read, and genuinely empty".

Works on the raw CSV text - markers included - because the typed parsers drop
markers, and a marker is exactly what proves an empty RTO was read. Pure: no
database, no files.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

from app.domain.vahan.monthly import ALL_RTOS, is_monthly_csv

#: (state_code, rto, year)
Pair = tuple[str, str, str]


def done_pairs(text: str) -> tuple[set[Pair], set[str]]:
    """Every (state, rto, year) present in the CSV, and the monthly breakdowns seen."""
    text = text.lstrip("﻿")
    monthly = is_monthly_csv(text)
    done: set[Pair] = set()
    breakdowns: set[str] = set()
    for row in csv.DictReader(io.StringIO(text)):
        state = (row.get("state_code") or "").strip()
        rto = (row.get("rto") or "").strip()
        if monthly:
            year = (row.get("month") or "").strip()[:4]
            breakdowns.add((row.get("breakdown") or "").strip())
        else:
            year = (row.get("period") or "").strip()
        if state and rto and year:
            done.add((state, rto, year))
    return done, breakdowns


def expected_pairs(
    refs: Iterable[tuple[str, str]],
    *,
    states: Iterable[str],
    years: Iterable[str],
    per_state: bool,
) -> set[Pair]:
    """What a complete scrape covers: each seed RTO (or one state-wide read) x year."""
    wanted = set(states)
    years = list(years)
    if per_state:  # the maker breakdown is read once per state
        return {(s, ALL_RTOS, y) for s in wanted for y in years}
    return {(s, rto, y) for s, rto in refs if s in wanted for y in years}


def missing_pairs(
    text: str,
    refs: Iterable[tuple[str, str]],
    *,
    states: Iterable[str] | None = None,
    years: Iterable[str] | None = None,
    per_state: bool | None = None,
) -> list[Pair]:
    """Expected pairs absent from the CSV, sorted. Empty list = complete.

    ``states`` / ``years`` default to those the CSV itself contains - which
    catches a missing RTO but not a missing whole state or year; pass them to
    catch those too. ``per_state`` (the maker breakdown: one read per state)
    defaults to what the rows say; pass it when the CSV may still be empty.
    """
    done, breakdowns = done_pairs(text)
    if per_state is None:
        per_state = breakdowns == {"maker"}
    states = list(states) if states is not None else sorted({s for s, _, _ in done})
    years = list(years) if years is not None else sorted({y for _, _, y in done})
    expected = expected_pairs(refs, states=states, years=years, per_state=per_state)
    return sorted(expected - done)

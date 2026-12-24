"""The gate between the phone's readings and the database."""

from __future__ import annotations

from pathlib import Path

from scripts.vahan_from_phone import doubtful_offices, read_offices, twin_offices

A, B = ("TN", "A - TN1"), ("TN", "B - TN2")


def _year(n: int) -> dict[tuple[str, str], int]:
    return {(f"2026-{m:02d}-01", "2WN"): n for m in range(1, 13)}


def test_a_jump_in_finished_months_is_caught() -> None:
    found = doubtful_offices(
        {A: _year(2000), B: _year(80)}, {A: _year(80), B: _year(78)}, "2026-11"
    )
    assert found == ["TN A - TN1: 800 before, 20,000 now"]


def test_a_collapse_is_caught_too() -> None:
    assert doubtful_offices({A: _year(0)}, {A: _year(80)}, "2026-11")


def test_late_papers_small_offices_and_open_months_are_fine() -> None:
    assert not doubtful_offices({A: _year(90)}, {A: _year(80)}, "2026-11")
    assert not doubtful_offices({A: _year(9)}, {A: _year(1)}, "2026-11")
    # Only the month still being filled differs.
    later = _year(80) | {("2026-11-01", "2WN"): 5000}
    assert not doubtful_offices({A: later}, {A: _year(80)}, "2026-11")
    assert not doubtful_offices({A: _year(500)}, {}, "2026-11")


def test_identical_offices_are_named() -> None:
    assert twin_offices({A: _year(50), B: _year(50)}) == ["TN A - TN1 = B - TN2"]
    assert twin_offices({A: _year(1), B: _year(1)}) == []


def test_a_yearly_file_is_not_compared(tmp_path: Path) -> None:
    f = tmp_path / "y.csv"
    f.write_text("state_code,rto,period,count\nTN,A,2026,5\n", encoding="utf-8")
    assert read_offices(f) == {}

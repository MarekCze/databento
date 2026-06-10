from datetime import date

import pytest

from databento_fetch.ranges import DateRange, merge_ranges, subtract_ranges


def dr(start: str, end: str) -> DateRange:
    return DateRange(date.fromisoformat(start), date.fromisoformat(end))


def test_range_rejects_inverted_and_empty():
    with pytest.raises(ValueError):
        dr("2026-03-09", "2026-03-02")
    with pytest.raises(ValueError):
        dr("2026-03-02", "2026-03-02")


def test_merge_overlapping_and_adjacent():
    merged = merge_ranges([dr("2026-03-05", "2026-03-10"), dr("2026-03-01", "2026-03-05")])
    assert merged == [dr("2026-03-01", "2026-03-10")]


def test_merge_disjoint_stays_disjoint():
    merged = merge_ranges([dr("2026-03-10", "2026-03-12"), dr("2026-03-01", "2026-03-05")])
    assert merged == [dr("2026-03-01", "2026-03-05"), dr("2026-03-10", "2026-03-12")]


def test_subtract_no_overlap():
    assert subtract_ranges([dr("2026-03-01", "2026-03-05")], [dr("2026-04-01", "2026-04-05")]) == [
        dr("2026-03-01", "2026-03-05")
    ]


def test_subtract_full_coverage():
    assert subtract_ranges([dr("2026-03-02", "2026-03-04")], [dr("2026-03-01", "2026-03-05")]) == []


def test_subtract_exact_match():
    assert subtract_ranges([dr("2026-03-01", "2026-03-05")], [dr("2026-03-01", "2026-03-05")]) == []


def test_subtract_left_and_right_partial():
    assert subtract_ranges([dr("2026-03-01", "2026-03-10")], [dr("2026-02-25", "2026-03-03")]) == [
        dr("2026-03-03", "2026-03-10")
    ]
    assert subtract_ranges([dr("2026-03-01", "2026-03-10")], [dr("2026-03-08", "2026-03-15")]) == [
        dr("2026-03-01", "2026-03-08")
    ]


def test_subtract_hole_in_middle_splits():
    assert subtract_ranges([dr("2026-03-01", "2026-03-10")], [dr("2026-03-04", "2026-03-06")]) == [
        dr("2026-03-01", "2026-03-04"),
        dr("2026-03-06", "2026-03-10"),
    ]


def test_subtract_multiple_acquired_pieces():
    requested = [dr("2026-03-01", "2026-03-31")]
    acquired = [
        dr("2026-03-01", "2026-03-05"),
        dr("2026-03-10", "2026-03-15"),
        dr("2026-03-12", "2026-03-20"),
    ]
    assert subtract_ranges(requested, acquired) == [
        dr("2026-03-05", "2026-03-10"),
        dr("2026-03-20", "2026-03-31"),
    ]


def test_subtract_multiple_requested():
    requested = [dr("2026-03-01", "2026-03-05"), dr("2026-04-01", "2026-04-05")]
    acquired = [dr("2026-03-01", "2026-03-05")]
    assert subtract_ranges(requested, acquired) == [dr("2026-04-01", "2026-04-05")]

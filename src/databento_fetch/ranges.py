"""Date-range arithmetic for idempotent acquisition.

Ranges are half-open [start, end) pairs of UTC dates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, order=True)
class DateRange:
    start: date
    end: date  # exclusive

    def __post_init__(self) -> None:
        if self.start >= self.end:
            raise ValueError(f"range start {self.start} must be before end {self.end}")

    def __str__(self) -> str:
        return f"[{self.start.isoformat()}, {self.end.isoformat()})"


def merge_ranges(ranges: list[DateRange]) -> list[DateRange]:
    """Merge overlapping or adjacent ranges into a sorted, disjoint list."""
    merged: list[DateRange] = []
    for r in sorted(ranges):
        if merged and r.start <= merged[-1].end:
            if r.end > merged[-1].end:
                merged[-1] = DateRange(merged[-1].start, r.end)
        else:
            merged.append(r)
    return merged


def subtract_ranges(requested: list[DateRange], acquired: list[DateRange]) -> list[DateRange]:
    """Return the parts of `requested` not covered by `acquired`."""
    covered = merge_ranges(acquired)
    remaining: list[DateRange] = []
    for r in requested:
        cursor = r.start
        for c in covered:
            if c.end <= cursor or c.start >= r.end:
                continue
            if c.start > cursor:
                remaining.append(DateRange(cursor, c.start))
            cursor = max(cursor, c.end)
            if cursor >= r.end:
                break
        if cursor < r.end:
            remaining.append(DateRange(cursor, r.end))
    return remaining

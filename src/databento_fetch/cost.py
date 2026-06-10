"""Cost preview and budget-cap enforcement.

The cap is non-overridable by design: if the estimate exceeds budget_cap_usd
the run aborts, and there is deliberately no flag to bypass it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from databento_fetch.config import FetchConfig
from databento_fetch.ranges import DateRange


class BudgetExceededError(Exception):
    """Estimated cost exceeds the configured budget cap."""


@dataclass(frozen=True)
class RangeCost:
    range: DateRange
    cost_usd: float
    billable_bytes: int


@dataclass(frozen=True)
class CostPreview:
    items: tuple[RangeCost, ...]

    @property
    def total_cost_usd(self) -> float:
        return sum(i.cost_usd for i in self.items)

    @property
    def total_bytes(self) -> int:
        return sum(i.billable_bytes for i in self.items)


def preview_cost(client: Any, config: FetchConfig, ranges: list[DateRange]) -> CostPreview:
    """Query the metadata API (free of charge) for cost and billable size per range."""
    items: list[RangeCost] = []
    for r in ranges:
        common = dict(
            dataset=config.dataset,
            symbols=config.symbol,
            schema=config.schema,
            stype_in=config.stype_in,
            start=r.start.isoformat(),
            end=r.end.isoformat(),
        )
        cost = float(client.metadata.get_cost(**common))
        size = int(client.metadata.get_billable_size(**common))
        items.append(RangeCost(range=r, cost_usd=cost, billable_bytes=size))
    return CostPreview(items=tuple(items))


def format_preview(preview: CostPreview, config: FetchConfig) -> str:
    lines = [
        f"Cost preview for {config.dataset} {config.schema} {config.symbol} "
        f"(stype_in={config.stype_in}):"
    ]
    for item in preview.items:
        gb = item.billable_bytes / 1e9
        lines.append(f"  {item.range}  ${item.cost_usd:,.2f}  {gb:,.3f} GB")
    total_gb = preview.total_bytes / 1e9
    lines.append(f"  TOTAL: ${preview.total_cost_usd:,.2f}  {total_gb:,.3f} GB")
    lines.append(f"  Budget cap: ${config.budget_cap_usd:,.2f}")
    return "\n".join(lines)


def enforce_cap(preview: CostPreview, budget_cap_usd: float) -> None:
    if preview.total_cost_usd > budget_cap_usd:
        raise BudgetExceededError(
            f"estimated cost ${preview.total_cost_usd:,.2f} exceeds budget cap "
            f"${budget_cap_usd:,.2f}; aborting (the cap cannot be overridden — "
            f"raise budget_cap_usd in fetch.toml if this spend is intended)"
        )


def confirmation_phrase(preview: CostPreview) -> str:
    return f"{preview.total_cost_usd:.2f}"


def confirm_cost(
    preview: CostPreview,
    *,
    yes: bool,
    input_fn: Callable[[str], str] = input,
) -> bool:
    """Interactive confirmation: the user must type the exact cost figure.

    `yes=True` skips the prompt; the budget cap is enforced separately and
    is never skipped.
    """
    if yes:
        return True
    expected = confirmation_phrase(preview)
    answer = input_fn(f"Type the total cost ({expected}) to proceed: ").strip()
    return answer == expected

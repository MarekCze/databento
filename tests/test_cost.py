from datetime import date
from pathlib import Path

import pytest

from databento_fetch.config import FetchConfig
from databento_fetch.cost import (
    BudgetExceededError,
    confirm_cost,
    confirmation_phrase,
    enforce_cap,
    format_preview,
    preview_cost,
)
from databento_fetch.ranges import DateRange


class FakeMetadata:
    """Fixed $10 / 5 GB per range; records every call's parameters."""

    def __init__(self, cost_per_range=10.0, bytes_per_range=5_000_000_000):
        self.cost_per_range = cost_per_range
        self.bytes_per_range = bytes_per_range
        self.calls = []

    def get_cost(self, **kwargs):
        self.calls.append(("get_cost", kwargs))
        return self.cost_per_range

    def get_billable_size(self, **kwargs):
        self.calls.append(("get_billable_size", kwargs))
        return self.bytes_per_range


class FakeClient:
    def __init__(self, metadata=None):
        self.metadata = metadata or FakeMetadata()


def make_config(cap=25.0, n_ranges=1):
    ranges = tuple(
        DateRange(date(2026, 3, 2 + 7 * i), date(2026, 3, 9 + 7 * i)) for i in range(n_ranges)
    )
    return FetchConfig(
        dataset="GLBX.MDP3",
        schema="mbo",
        symbol="ES.c.0",
        stype_in="continuous",
        output_root=Path("data"),
        budget_cap_usd=cap,
        ranges=ranges,
    )


def test_preview_totals_and_per_range_items():
    config = make_config(n_ranges=2)
    preview = preview_cost(FakeClient(), config, list(config.ranges))
    assert len(preview.items) == 2
    assert preview.total_cost_usd == 20.0
    assert preview.total_bytes == 10_000_000_000


def test_preview_queries_exact_request_parameters():
    config = make_config()
    client = FakeClient()
    preview_cost(client, config, list(config.ranges))
    for _name, kwargs in client.metadata.calls:
        assert kwargs == {
            "dataset": "GLBX.MDP3",
            "symbols": "ES.c.0",
            "schema": "mbo",
            "stype_in": "continuous",
            "start": "2026-03-02",
            "end": "2026-03-09",
        }


def test_enforce_cap_aborts_over_cap():
    config = make_config(cap=15.0, n_ranges=2)  # estimate $20 > $15 cap
    preview = preview_cost(FakeClient(), config, list(config.ranges))
    with pytest.raises(BudgetExceededError, match=r"\$20\.00 exceeds budget cap \$15\.00"):
        enforce_cap(preview, config.budget_cap_usd)


def test_enforce_cap_allows_exactly_at_cap():
    config = make_config(cap=10.0)
    preview = preview_cost(FakeClient(), config, list(config.ranges))
    enforce_cap(preview, config.budget_cap_usd)  # no raise


def test_confirm_requires_typing_the_exact_cost_figure():
    config = make_config()
    preview = preview_cost(FakeClient(), config, list(config.ranges))
    assert confirmation_phrase(preview) == "10.00"
    assert confirm_cost(preview, yes=False, input_fn=lambda _: "10.00") is True
    assert confirm_cost(preview, yes=False, input_fn=lambda _: " 10.00 ") is True
    assert confirm_cost(preview, yes=False, input_fn=lambda _: "yes") is False
    assert confirm_cost(preview, yes=False, input_fn=lambda _: "10") is False
    assert confirm_cost(preview, yes=False, input_fn=lambda _: "") is False


def test_yes_skips_prompt_but_not_the_cap():
    config = make_config(cap=5.0)  # estimate $10 > $5 cap
    preview = preview_cost(FakeClient(), config, list(config.ranges))

    def explode(_prompt):
        raise AssertionError("prompt must not be shown with yes=True")

    assert confirm_cost(preview, yes=True, input_fn=explode) is True
    # the cap is enforced independently of confirmation and cannot be bypassed
    with pytest.raises(BudgetExceededError):
        enforce_cap(preview, config.budget_cap_usd)


def test_format_preview_shows_per_range_breakdown_and_cap():
    config = make_config(n_ranges=2)
    preview = preview_cost(FakeClient(), config, list(config.ranges))
    text = format_preview(preview, config)
    assert "[2026-03-02, 2026-03-09)" in text
    assert "[2026-03-09, 2026-03-16)" in text
    assert "$10.00" in text
    assert "TOTAL: $20.00" in text
    assert "Budget cap: $25.00" in text

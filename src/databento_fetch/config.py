"""Load and validate fetch.toml."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from databento_fetch.ranges import DateRange

KNOWN_SCHEMAS = frozenset(
    {
        "mbo",
        "mbp-1",
        "mbp-10",
        "tbbo",
        "trades",
        "ohlcv-1s",
        "ohlcv-1m",
        "ohlcv-1h",
        "ohlcv-1d",
        "definition",
        "statistics",
        "imbalance",
        "status",
    }
)

KNOWN_STYPES_IN = frozenset({"continuous", "raw_symbol", "parent", "smart", "instrument_id"})

# Datasets are "<PUBLISHER>.<FEED>", e.g. GLBX.MDP3.
DATASET_PATTERN = re.compile(r"^[A-Z0-9]+\.[A-Z0-9]+$")


class ConfigError(ValueError):
    """Raised when fetch.toml is missing, malformed, or fails validation."""


@dataclass(frozen=True)
class FetchConfig:
    dataset: str
    schema: str
    symbol: str
    stype_in: str
    output_root: Path
    budget_cap_usd: float
    ranges: tuple[DateRange, ...]
    encoding: str = "dbn"
    compression: str = "zstd"
    split_duration: str = "day"

    @property
    def symbol_root(self) -> str:
        """Directory name for the symbol, e.g. 'ES' for 'ES.c.0'."""
        return self.symbol.split(".")[0]


def _parse_date(value: object, what: str) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ConfigError(f"{what} must be an ISO date (YYYY-MM-DD), got {value!r}")


def _parse_ranges(raw: object) -> tuple[DateRange, ...]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("config must define at least one [[ranges]] entry")
    ranges: list[DateRange] = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict) or "start" not in entry or "end" not in entry:
            raise ConfigError(f"ranges[{i}] must have 'start' and 'end' keys")
        start = _parse_date(entry["start"], f"ranges[{i}].start")
        end = _parse_date(entry["end"], f"ranges[{i}].end")
        try:
            ranges.append(DateRange(start, end))
        except ValueError as exc:
            raise ConfigError(f"ranges[{i}]: {exc}") from None
    return tuple(ranges)


def load_config(path: Path) -> FetchConfig:
    if not path.exists():
        raise ConfigError(
            f"config file not found: {path} (copy fetch.example.toml to fetch.toml to start)"
        )
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from None

    dataset = raw.get("dataset", "GLBX.MDP3")
    if not isinstance(dataset, str) or not DATASET_PATTERN.match(dataset):
        raise ConfigError(f"dataset must look like 'GLBX.MDP3', got {dataset!r}")

    schema = raw.get("schema", "mbo")
    if schema not in KNOWN_SCHEMAS:
        raise ConfigError(f"unknown schema {schema!r}; known: {', '.join(sorted(KNOWN_SCHEMAS))}")

    symbol = raw.get("symbol", "ES.c.0")
    if not isinstance(symbol, str) or not symbol:
        raise ConfigError(f"symbol must be a non-empty string, got {symbol!r}")

    stype_in = raw.get("stype_in", "continuous")
    if stype_in not in KNOWN_STYPES_IN:
        raise ConfigError(
            f"unknown stype_in {stype_in!r}; known: {', '.join(sorted(KNOWN_STYPES_IN))}"
        )

    if "budget_cap_usd" not in raw:
        raise ConfigError("budget_cap_usd is required (hard spend cap in USD)")
    cap = raw["budget_cap_usd"]
    if isinstance(cap, bool) or not isinstance(cap, int | float) or cap <= 0:
        raise ConfigError(f"budget_cap_usd must be a positive number, got {cap!r}")

    output_root = raw.get("output_root", "data")
    if not isinstance(output_root, str) or not output_root:
        raise ConfigError(f"output_root must be a non-empty path string, got {output_root!r}")

    return FetchConfig(
        dataset=dataset,
        schema=schema,
        symbol=symbol,
        stype_in=stype_in,
        output_root=Path(output_root),
        budget_cap_usd=float(cap),
        ranges=_parse_ranges(raw.get("ranges")),
    )

from datetime import date
from pathlib import Path

import pytest

from databento_fetch.config import ConfigError, load_config

VALID = """
dataset = "GLBX.MDP3"
schema = "mbo"
symbol = "ES.c.0"
stype_in = "continuous"
output_root = "data"
budget_cap_usd = 25.0

[[ranges]]
start = "2026-03-02"
end = "2026-03-09"
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "fetch.toml"
    p.write_text(text)
    return p


def test_valid_config(tmp_path):
    cfg = load_config(write(tmp_path, VALID))
    assert cfg.dataset == "GLBX.MDP3"
    assert cfg.schema == "mbo"
    assert cfg.symbol == "ES.c.0"
    assert cfg.symbol_root == "ES"
    assert cfg.stype_in == "continuous"
    assert cfg.output_root == Path("data")
    assert cfg.budget_cap_usd == 25.0
    assert cfg.encoding == "dbn"
    assert cfg.compression == "zstd"
    assert cfg.split_duration == "day"
    assert len(cfg.ranges) == 1
    assert cfg.ranges[0].start == date(2026, 3, 2)
    assert cfg.ranges[0].end == date(2026, 3, 9)


def test_defaults_applied(tmp_path):
    cfg = load_config(
        write(tmp_path, 'budget_cap_usd = 5\n[[ranges]]\nstart = "2026-01-01"\nend = "2026-01-02"')
    )
    assert cfg.dataset == "GLBX.MDP3"
    assert cfg.schema == "mbo"
    assert cfg.symbol == "ES.c.0"
    assert cfg.stype_in == "continuous"


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")


def test_invalid_toml(tmp_path):
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(write(tmp_path, "this is not toml ==="))


def test_missing_budget_cap(tmp_path):
    with pytest.raises(ConfigError, match="budget_cap_usd is required"):
        load_config(write(tmp_path, '[[ranges]]\nstart = "2026-01-01"\nend = "2026-01-02"'))


@pytest.mark.parametrize("cap", ["0", "-5", "true", '"ten"'])
def test_non_positive_or_non_numeric_cap(tmp_path, cap):
    text = f'budget_cap_usd = {cap}\n[[ranges]]\nstart = "2026-01-01"\nend = "2026-01-02"'
    with pytest.raises(ConfigError, match="budget_cap_usd"):
        load_config(write(tmp_path, text))


def test_unknown_schema(tmp_path):
    with pytest.raises(ConfigError, match="unknown schema"):
        load_config(write(tmp_path, VALID.replace('"mbo"', '"mbo-extreme"')))


def test_bad_dataset(tmp_path):
    with pytest.raises(ConfigError, match="dataset"):
        load_config(write(tmp_path, VALID.replace('"GLBX.MDP3"', '"glbx mdp3"')))


def test_unknown_stype(tmp_path):
    with pytest.raises(ConfigError, match="stype_in"):
        load_config(write(tmp_path, VALID.replace('"continuous"', '"telepathic"')))


def test_no_ranges(tmp_path):
    text = "\n".join(line for line in VALID.splitlines() if "2026" not in line and "[[" not in line)
    with pytest.raises(ConfigError, match="ranges"):
        load_config(write(tmp_path, text))


def test_bad_date(tmp_path):
    with pytest.raises(ConfigError, match="ISO date"):
        load_config(write(tmp_path, VALID.replace('"2026-03-02"', '"03/02/2026"')))


def test_inverted_range(tmp_path):
    bad = VALID.replace('start = "2026-03-02"', 'start = "2026-03-20"')
    with pytest.raises(ConfigError, match="before end"):
        load_config(write(tmp_path, bad))


def test_range_missing_end(tmp_path):
    text = 'budget_cap_usd = 5\n[[ranges]]\nstart = "2026-01-01"'
    with pytest.raises(ConfigError, match="'start' and 'end'"):
        load_config(write(tmp_path, text))

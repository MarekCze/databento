from datetime import date

from databento_fetch.layout import data_file_relpath, parse_batch_filename


def test_data_file_relpath_matches_consumer_contract():
    assert (
        data_file_relpath("GLBX.MDP3", "mbo", "ES", date(2026, 3, 2))
        == "GLBX.MDP3/mbo/ES/2026-03-02.mbo.dbn.zst"
    )


def test_parse_batch_data_filename():
    assert parse_batch_filename("glbx-mdp3-20260302.mbo.dbn.zst") == date(2026, 3, 2)
    assert parse_batch_filename("xnas-itch-20251231.trades.dbn.zst") == date(2025, 12, 31)


def test_parse_rejects_non_data_files():
    for name in (
        "metadata.json",
        "manifest.json",
        "symbology.json",
        "condition.json",
        "glbx-mdp3-20269999.mbo.dbn.zst",  # invalid date
        "glbx-mdp3-20260302.mbo.dbn",  # not zstd-compressed
    ):
        assert parse_batch_filename(name) is None

import hashlib
import json
from datetime import date

import pytest

from databento_fetch.manifest import STATE_DONE, STATE_SUBMITTED, Manifest, sha256_file
from databento_fetch.ranges import DateRange


@pytest.fixture
def manifest(tmp_path):
    return Manifest.load(tmp_path / "data" / "manifest.json")


def record_test_job(manifest, job_id="job-1", start="2026-03-02", end="2026-03-09", **overrides):
    kwargs = dict(
        dataset="GLBX.MDP3",
        schema="mbo",
        symbol="ES.c.0",
        stype_in="continuous",
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        cost_usd=12.34,
    )
    kwargs.update(overrides)
    manifest.record_job(job_id, **kwargs)


def record_test_file(manifest, rel_path="GLBX.MDP3/mbo/ES/2026-03-02.mbo.dbn.zst"):
    manifest.record_file(
        rel_path,
        dataset="GLBX.MDP3",
        schema="mbo",
        raw_symbol="ESH6",
        continuous_symbol="ES.c.0",
        day=date(2026, 3, 2),
        size=1024,
        sha256="ab" * 32,
        job_id="job-1",
        job_cost_usd=12.34,
    )


def test_load_missing_file_gives_empty_manifest(manifest):
    assert manifest.jobs == {}
    assert manifest.files == {}


def test_save_and_reload_round_trip(manifest):
    record_test_job(manifest)
    record_test_file(manifest)
    manifest.save()

    reloaded = Manifest.load(manifest.path)
    assert reloaded.jobs == manifest.jobs
    assert reloaded.files == manifest.files


def test_save_is_atomic_no_temp_left_behind(manifest):
    record_test_job(manifest)
    manifest.save()
    siblings = list(manifest.path.parent.iterdir())
    assert siblings == [manifest.path]
    # valid JSON on disk
    data = json.loads(manifest.path.read_text())
    assert "job-1" in data["jobs"]


def test_record_job_fields(manifest):
    record_test_job(manifest)
    job = manifest.jobs["job-1"]
    assert job["dataset"] == "GLBX.MDP3"
    assert job["schema"] == "mbo"
    assert job["symbol"] == "ES.c.0"
    assert job["stype_in"] == "continuous"
    assert job["start"] == "2026-03-02"
    assert job["end"] == "2026-03-09"
    assert job["state"] == STATE_SUBMITTED
    assert job["cost_usd"] == 12.34
    assert job["submitted_at"]


def test_state_transition_submitted_to_done(manifest):
    record_test_job(manifest)
    manifest.set_job_state("job-1", STATE_DONE)
    assert manifest.jobs["job-1"]["state"] == STATE_DONE
    assert manifest.jobs_in_state(STATE_SUBMITTED) == {}
    assert list(manifest.jobs_in_state(STATE_DONE)) == ["job-1"]


def test_set_state_unknown_job_raises(manifest):
    with pytest.raises(KeyError):
        manifest.set_job_state("nope", STATE_DONE)


def test_record_file_fields_and_has_file(manifest):
    rel = "GLBX.MDP3/mbo/ES/2026-03-02.mbo.dbn.zst"
    assert not manifest.has_file(rel)
    record_test_file(manifest, rel)
    assert manifest.has_file(rel)
    rec = manifest.files[rel]
    assert rec["raw_symbol"] == "ESH6"
    assert rec["continuous_symbol"] == "ES.c.0"
    assert rec["date"] == "2026-03-02"
    assert rec["size"] == 1024
    assert rec["sha256"] == "ab" * 32
    assert rec["job_id"] == "job-1"
    assert rec["job_cost_usd"] == 12.34
    assert rec["downloaded_at"]


def test_acquired_ranges_includes_submitted_and_done(manifest):
    record_test_job(manifest, "job-1", "2026-03-02", "2026-03-09")
    record_test_job(manifest, "job-2", "2026-03-09", "2026-03-16")
    manifest.set_job_state("job-2", STATE_DONE)
    ranges = manifest.acquired_ranges("GLBX.MDP3", "mbo", "ES.c.0")
    assert sorted(ranges) == [
        DateRange(date(2026, 3, 2), date(2026, 3, 9)),
        DateRange(date(2026, 3, 9), date(2026, 3, 16)),
    ]


def test_acquired_ranges_filters_by_dataset_schema_symbol(manifest):
    record_test_job(manifest, "job-1")
    record_test_job(manifest, "job-other-symbol", symbol="NQ.c.0")
    record_test_job(manifest, "job-other-schema", schema="trades")
    assert len(manifest.acquired_ranges("GLBX.MDP3", "mbo", "ES.c.0")) == 1
    assert len(manifest.acquired_ranges("GLBX.MDP3", "mbo", "NQ.c.0")) == 1
    assert manifest.acquired_ranges("XNAS.ITCH", "mbo", "ES.c.0") == []


def test_re_recording_job_is_idempotent(manifest):
    record_test_job(manifest)
    record_test_job(manifest)
    assert len(manifest.jobs) == 1


def test_sha256_file_matches_hashlib(tmp_path):
    p = tmp_path / "blob.bin"
    payload = b"databento" * 1000
    p.write_bytes(payload)
    assert sha256_file(p) == hashlib.sha256(payload).hexdigest()


def test_save_creates_parent_dirs(tmp_path):
    m = Manifest.load(tmp_path / "deep" / "nested" / "manifest.json")
    m.save()
    assert m.path.exists()

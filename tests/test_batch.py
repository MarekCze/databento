"""Batch logic tests with the Databento client fully faked — no real API calls."""

import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from databento_fetch.batch import (
    IntegrityError,
    JobExpiredError,
    download_job,
    poll_until_done,
    raw_symbol_for_date,
    submit_ranges,
)
from databento_fetch.config import FetchConfig
from databento_fetch.manifest import STATE_DONE, Manifest
from databento_fetch.ranges import DateRange

DAY1 = b"mbo-data-day-one"
DAY2 = b"mbo-data-day-two"


def sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


SYMBOLOGY = {
    "result": {
        "ES.c.0": [
            {"d0": "2026-03-02", "d1": "2026-03-04", "s": "ESH6"},
            {"d0": "2026-03-04", "d1": "2026-03-09", "s": "ESM6"},
        ]
    }
}


class FakeBatch:
    """Mimics the verified databento-python batch API surface."""

    def __init__(self, files: dict[str, bytes], corrupt: set[str] | None = None):
        self.files = files
        self.corrupt = corrupt or set()
        self.submitted = []
        self.downloaded = []
        self._job_states: dict[str, str] = {}

    def submit_job(self, **kwargs):
        job_id = f"job-{len(self.submitted) + 1}"
        self.submitted.append(kwargs)
        self._job_states[job_id] = "queued"
        return {"id": job_id, "state": "queued", "cost_usd": 9.5}

    def list_jobs(self, states=None):
        return [{"id": jid, "state": s} for jid, s in self._job_states.items()]

    def list_files(self, job_id):
        return [
            {
                "filename": name,
                "hash": f"sha256:{sha(payload)}",
                "size": len(payload),
                "urls": {"https": f"https://example.invalid/{name}"},
            }
            for name, payload in self.files.items()
        ]

    def download(self, job_id, output_dir, filename_to_download=None, keep_zip=False):
        target_dir = Path(output_dir) / job_id
        target_dir.mkdir(parents=True, exist_ok=True)
        payload = self.files[filename_to_download]
        if filename_to_download in self.corrupt:
            payload = b"corrupted!" + payload
        path = target_dir / filename_to_download
        path.write_bytes(payload)
        self.downloaded.append(filename_to_download)
        return [path]


class FakeClient:
    def __init__(self, batch):
        self.batch = batch


@pytest.fixture
def config(tmp_path):
    return FetchConfig(
        dataset="GLBX.MDP3",
        schema="mbo",
        symbol="ES.c.0",
        stype_in="continuous",
        output_root=tmp_path / "data",
        budget_cap_usd=25.0,
        ranges=(DateRange(date(2026, 3, 2), date(2026, 3, 9)),),
    )


@pytest.fixture
def manifest(config):
    return Manifest.load(config.output_root / "manifest.json")


def standard_files():
    return {
        "glbx-mdp3-20260302.mbo.dbn.zst": DAY1,
        "glbx-mdp3-20260303.mbo.dbn.zst": DAY2,
        "symbology.json": json.dumps(SYMBOLOGY).encode(),
        "metadata.json": b"{}",
    }


def submit_one(client, config, manifest):
    return submit_ranges(client, config, manifest, list(config.ranges), echo=lambda _: None)[0]


def test_submit_passes_exact_request_and_persists_job(config, manifest):
    client = FakeClient(FakeBatch({}))
    job_ids = submit_ranges(client, config, manifest, list(config.ranges), echo=lambda _: None)
    assert job_ids == ["job-1"]
    assert client.batch.submitted == [
        {
            "dataset": "GLBX.MDP3",
            "symbols": "ES.c.0",
            "schema": "mbo",
            "start": "2026-03-02",
            "end": "2026-03-09",
            "encoding": "dbn",
            "compression": "zstd",
            "split_duration": "day",
            "stype_in": "continuous",
        }
    ]
    # persisted to disk immediately (Ctrl-C safe)
    reloaded = Manifest.load(manifest.path)
    assert reloaded.jobs["job-1"]["state"] == "submitted"
    assert reloaded.jobs["job-1"]["cost_usd"] == 9.5


def test_download_places_files_verifies_and_updates_manifest(config, manifest):
    client = FakeClient(FakeBatch(standard_files()))
    job_id = submit_one(client, config, manifest)

    placed = download_job(client, config, manifest, job_id, echo=lambda _: None)
    assert placed == 2

    f1 = config.output_root / "GLBX.MDP3/mbo/ES/2026-03-02.mbo.dbn.zst"
    f2 = config.output_root / "GLBX.MDP3/mbo/ES/2026-03-03.mbo.dbn.zst"
    assert f1.read_bytes() == DAY1
    assert f2.read_bytes() == DAY2

    rec = manifest.files["GLBX.MDP3/mbo/ES/2026-03-02.mbo.dbn.zst"]
    assert rec["sha256"] == sha(DAY1)
    assert rec["size"] == len(DAY1)
    assert rec["raw_symbol"] == "ESH6"
    assert rec["continuous_symbol"] == "ES.c.0"
    assert rec["job_id"] == job_id
    assert rec["job_cost_usd"] == 9.5
    assert manifest.files["GLBX.MDP3/mbo/ES/2026-03-03.mbo.dbn.zst"]["raw_symbol"] == "ESH6"
    assert manifest.jobs[job_id]["state"] == STATE_DONE
    # staging dir cleaned up
    assert not (config.output_root / ".staging" / job_id).exists()


def test_download_is_resumable_and_skips_verified_files(config, manifest):
    client = FakeClient(FakeBatch(standard_files()))
    job_id = submit_one(client, config, manifest)
    download_job(client, config, manifest, job_id, echo=lambda _: None)

    before = list(client.batch.downloaded)
    placed = download_job(client, config, manifest, job_id, echo=lambda _: None)
    assert placed == 0
    # only the (best-effort) symbology re-fetch, never the data files
    new_downloads = client.batch.downloaded[len(before):]
    assert all(name == "symbology.json" for name in new_downloads)


def test_download_redownloads_tampered_file(config, manifest):
    client = FakeClient(FakeBatch(standard_files()))
    job_id = submit_one(client, config, manifest)
    download_job(client, config, manifest, job_id, echo=lambda _: None)

    target = config.output_root / "GLBX.MDP3/mbo/ES/2026-03-02.mbo.dbn.zst"
    target.write_bytes(b"tampered")
    manifest.set_job_state(job_id, "submitted")
    download_job(client, config, manifest, job_id, echo=lambda _: None)
    assert target.read_bytes() == DAY1


def test_download_hard_fails_on_hash_mismatch(config, manifest):
    files = standard_files()
    client = FakeClient(FakeBatch(files, corrupt={"glbx-mdp3-20260302.mbo.dbn.zst"}))
    job_id = submit_one(client, config, manifest)

    with pytest.raises(IntegrityError, match="sha256 mismatch"):
        download_job(client, config, manifest, job_id, echo=lambda _: None)
    # the corrupt staged file was removed and nothing was placed in the layout
    assert not (config.output_root / "GLBX.MDP3/mbo/ES/2026-03-02.mbo.dbn.zst").exists()
    assert "GLBX.MDP3/mbo/ES/2026-03-02.mbo.dbn.zst" not in manifest.files
    assert manifest.jobs[job_id]["state"] == "submitted"


def test_download_with_no_data_files_errors(config, manifest):
    client = FakeClient(FakeBatch({"metadata.json": b"{}"}))
    job_id = submit_one(client, config, manifest)
    with pytest.raises(RuntimeError, match="no recognizable data files"):
        download_job(client, config, manifest, job_id, echo=lambda _: None)


def test_poll_until_done_backs_off_and_finishes(config):
    batch = FakeBatch({})
    client = FakeClient(batch)
    batch._job_states["job-1"] = "queued"

    delays = []

    def fake_sleep(seconds):
        delays.append(seconds)
        if len(delays) == 1:
            batch._job_states["job-1"] = "processing"
        else:
            batch._job_states["job-1"] = "done"

    poll_until_done(client, {"job-1"}, echo=lambda _: None, sleep=fake_sleep)
    assert delays == [15.0, 30.0]


def test_poll_raises_on_expired_job(config):
    batch = FakeBatch({})
    batch._job_states["job-1"] = "expired"
    with pytest.raises(JobExpiredError, match="job-1 expired"):
        poll_until_done(FakeClient(batch), {"job-1"}, echo=lambda _: None, sleep=lambda _: None)


def test_raw_symbol_for_date_resolves_intervals():
    assert raw_symbol_for_date(SYMBOLOGY, "ES.c.0", date(2026, 3, 2)) == "ESH6"
    assert raw_symbol_for_date(SYMBOLOGY, "ES.c.0", date(2026, 3, 3)) == "ESH6"
    assert raw_symbol_for_date(SYMBOLOGY, "ES.c.0", date(2026, 3, 4)) == "ESM6"
    assert raw_symbol_for_date(SYMBOLOGY, "ES.c.0", date(2026, 3, 9)) is None
    assert raw_symbol_for_date(SYMBOLOGY, "NQ.c.0", date(2026, 3, 2)) is None
    assert raw_symbol_for_date(None, "ES.c.0", date(2026, 3, 2)) is None
    assert raw_symbol_for_date({"garbage": True}, "ES.c.0", date(2026, 3, 2)) is None

"""Batch job submission, polling, and download against the Databento Historical API.

Method names and response fields verified against databento-python 0.79.0:
  - batch.submit_job(dataset, symbols, schema, start, end, encoding, compression,
    split_duration, stype_in) -> dict
  - batch.list_jobs(states=...) -> list[dict] with "id" and "state"
    (states: queued, processing, done, expired)
  - batch.list_files(job_id) -> list[dict] with "filename", "hash" ("sha256:<hex>"),
    "size", "urls"
  - batch.download(job_id, output_dir, filename_to_download) -> list[Path],
    written to <output_dir>/<job_id>/; resumes partial downloads by size
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from tqdm import tqdm

from databento_fetch.config import FetchConfig
from databento_fetch.layout import SYMBOLOGY_FILENAME, data_file_relpath, parse_batch_filename
from databento_fetch.manifest import STATE_DONE, Manifest, sha256_file
from databento_fetch.ranges import DateRange

# All states the Databento batch API can report (client's JobState enum).
ALL_JOB_STATES = ("queued", "processing", "done", "expired")

POLL_INITIAL_SECONDS = 15.0
POLL_MAX_SECONDS = 300.0


class IntegrityError(Exception):
    """A downloaded file's hash did not match the hash reported by the batch API."""


class JobExpiredError(Exception):
    """A batch job expired before its files were downloaded."""


def submit_ranges(
    client: Any,
    config: FetchConfig,
    manifest: Manifest,
    ranges: list[DateRange],
    echo: Callable[[str], None] = print,
) -> list[str]:
    """Submit one batch job per range; persist each job id immediately."""
    job_ids: list[str] = []
    for r in ranges:
        job = client.batch.submit_job(
            dataset=config.dataset,
            symbols=config.symbol,
            schema=config.schema,
            start=r.start.isoformat(),
            end=r.end.isoformat(),
            encoding=config.encoding,
            compression=config.compression,
            split_duration=config.split_duration,
            stype_in=config.stype_in,
        )
        job_id = job.get("id")
        if not job_id:
            raise RuntimeError(f"batch API response is missing a job id: {job!r}")
        manifest.record_job(
            job_id,
            dataset=config.dataset,
            schema=config.schema,
            symbol=config.symbol,
            stype_in=config.stype_in,
            start=r.start,
            end=r.end,
            cost_usd=job.get("cost_usd"),
        )
        manifest.save()
        echo(f"submitted job {job_id} for {r}")
        job_ids.append(job_id)
    return job_ids


def remote_job_states(client: Any, job_ids: set[str]) -> dict[str, str]:
    """Map our job ids to their current Databento state."""
    states: dict[str, str] = {}
    for job in client.batch.list_jobs(states=ALL_JOB_STATES):
        job_id = job.get("id")
        if job_id in job_ids:
            states[job_id] = job.get("state", "unknown")
    return states


def poll_until_done(
    client: Any,
    job_ids: set[str],
    echo: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Poll with exponential backoff until every job is done; fail on expiry."""
    pending = set(job_ids)
    delay = POLL_INITIAL_SECONDS
    while pending:
        states = remote_job_states(client, pending)
        for job_id in sorted(pending):
            state = states.get(job_id, "unknown")
            echo(f"job {job_id}: {state}")
            if state == "done":
                pending.discard(job_id)
            elif state == "expired":
                raise JobExpiredError(
                    f"job {job_id} expired before download; re-run `fetch submit` "
                    f"after removing it from the manifest if the data is still needed"
                )
        if pending:
            echo(f"waiting {delay:.0f}s before next poll...")
            sleep(delay)
            delay = min(delay * 2, POLL_MAX_SECONDS)


def _load_symbology(
    client: Any, job_id: str, staging_dir: Path, filenames: set[str]
) -> dict[str, Any] | None:
    if SYMBOLOGY_FILENAME not in filenames:
        return None
    try:
        client.batch.download(
            job_id=job_id,
            output_dir=staging_dir,
            filename_to_download=SYMBOLOGY_FILENAME,
        )
        return json.loads((staging_dir / job_id / SYMBOLOGY_FILENAME).read_text())
    except Exception:
        # Symbology is best-effort metadata; the data files are the deliverable.
        return None


def raw_symbol_for_date(
    symbology: dict[str, Any] | None, continuous_symbol: str, day: date
) -> str | None:
    """Resolve the raw contract symbol for a date from a batch job's symbology.json.

    ASSUMPTION (format not verifiable from docs this session): symbology.json
    follows the symbology.resolve response shape — {"result": {"<symbol>":
    [{"d0": ..., "d1": ..., "s": ...}, ...]}} with [d0, d1) date intervals.
    Returns None when the mapping can't be resolved; the manifest then records
    raw_symbol as null rather than guessing.
    """
    if not symbology:
        return None
    result = symbology.get("result", symbology)
    entries = result.get(continuous_symbol)
    if not isinstance(entries, list):
        return None
    for entry in entries:
        try:
            d0 = date.fromisoformat(entry["d0"])
            d1 = date.fromisoformat(entry["d1"])
            if d0 <= day < d1:
                return str(entry["s"])
        except (KeyError, TypeError, ValueError):
            continue
    return None


def _verify_remote_hash(path: Path, remote_hash: str, echo: Callable[[str], None]) -> str:
    """Hash the file; hard-fail on mismatch with the batch API's reported hash."""
    digest = sha256_file(path)
    algo, _, expected = remote_hash.partition(":")
    if algo == "sha256":
        if digest != expected:
            path.unlink(missing_ok=True)
            raise IntegrityError(
                f"{path.name}: sha256 mismatch (expected {expected}, got {digest}); "
                f"the partial download was removed — re-run `fetch download`"
            )
    else:
        echo(f"warning: {path.name}: unsupported hash algorithm {algo!r}; recorded our own sha256")
    return digest


def download_job(
    client: Any,
    config: FetchConfig,
    manifest: Manifest,
    job_id: str,
    echo: Callable[[str], None] = print,
) -> int:
    """Download a completed job's data files into the layout; returns files placed.

    Resumable: files already recorded in the manifest and intact on disk are
    skipped; the manifest is saved after every file.
    """
    job = manifest.jobs[job_id]
    file_infos = client.batch.list_files(job_id)
    filenames = {f["filename"] for f in file_infos}
    staging_root = config.output_root / ".staging"

    data_files = []
    for info in file_infos:
        day = parse_batch_filename(info["filename"])
        if day is not None:
            data_files.append((day, info))
    if not data_files:
        raise RuntimeError(f"job {job_id} has no recognizable data files: {sorted(filenames)}")

    symbology = _load_symbology(client, job_id, staging_root, filenames)

    placed = 0
    progress = tqdm(
        sorted(data_files, key=lambda pair: pair[0]),
        unit="file",
        desc=f"job {job_id}",
    )
    for day, info in progress:
        rel_path = data_file_relpath(config.dataset, config.schema, config.symbol_root, day)
        target = config.output_root / rel_path

        if (
            manifest.has_file(rel_path)
            and target.exists()
            and sha256_file(target) == manifest.files[rel_path]["sha256"]
        ):
            echo(f"skip {rel_path} (already downloaded, hash verified)")
            continue

        echo(f"downloading {info['filename']} -> {rel_path}")
        client.batch.download(
            job_id=job_id,
            output_dir=staging_root,
            filename_to_download=info["filename"],
        )
        staged = staging_root / job_id / info["filename"]
        digest = _verify_remote_hash(staged, str(info.get("hash", "")), echo)

        target.parent.mkdir(parents=True, exist_ok=True)
        size = staged.stat().st_size
        shutil.move(staged, target)
        manifest.record_file(
            rel_path,
            dataset=config.dataset,
            schema=config.schema,
            raw_symbol=raw_symbol_for_date(symbology, config.symbol, day),
            continuous_symbol=config.symbol,
            day=day,
            size=size,
            sha256=digest,
            job_id=job_id,
            job_cost_usd=job.get("cost_usd"),
        )
        manifest.save()
        placed += 1

    manifest.set_job_state(job_id, STATE_DONE)
    manifest.save()
    shutil.rmtree(staging_root / job_id, ignore_errors=True)
    return placed

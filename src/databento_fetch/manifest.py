"""Manifest: the source of truth for idempotency.

Stored at <output_root>/manifest.json and always updated atomically
(write temp file, then rename).
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from databento_fetch.ranges import DateRange

# Local job states (distinct from Databento's queued/processing/done/expired).
STATE_SUBMITTED = "submitted"
STATE_DONE = "done"

_HASH_CHUNK_SIZE = 8 * 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Manifest:
    def __init__(self, path: Path, data: dict[str, Any] | None = None) -> None:
        self.path = path
        self._data: dict[str, Any] = data or {"version": 1, "jobs": {}, "files": {}}

    @classmethod
    def load(cls, path: Path) -> Manifest:
        if not path.exists():
            return cls(path)
        data = json.loads(path.read_text())
        data.setdefault("jobs", {})
        data.setdefault("files", {})
        return cls(path, data)

    def save(self) -> None:
        """Atomic write: temp file in the same directory, then rename."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, self.path)

    @property
    def jobs(self) -> dict[str, dict[str, Any]]:
        return self._data["jobs"]

    @property
    def files(self) -> dict[str, dict[str, Any]]:
        return self._data["files"]

    def record_job(
        self,
        job_id: str,
        *,
        dataset: str,
        schema: str,
        symbol: str,
        stype_in: str,
        start: date,
        end: date,
        cost_usd: float | None,
    ) -> None:
        self.jobs[job_id] = {
            "dataset": dataset,
            "schema": schema,
            "symbol": symbol,
            "stype_in": stype_in,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "state": STATE_SUBMITTED,
            "cost_usd": cost_usd,
            "submitted_at": utc_now_iso(),
        }

    def set_job_state(self, job_id: str, state: str) -> None:
        if job_id not in self.jobs:
            raise KeyError(f"unknown job id: {job_id}")
        self.jobs[job_id]["state"] = state

    def jobs_in_state(self, state: str) -> dict[str, dict[str, Any]]:
        return {jid: j for jid, j in self.jobs.items() if j["state"] == state}

    def record_file(
        self,
        rel_path: str,
        *,
        dataset: str,
        schema: str,
        raw_symbol: str | None,
        continuous_symbol: str,
        day: date,
        size: int,
        sha256: str,
        job_id: str,
        job_cost_usd: float | None,
    ) -> None:
        self.files[rel_path] = {
            "dataset": dataset,
            "schema": schema,
            "raw_symbol": raw_symbol,
            "continuous_symbol": continuous_symbol,
            "date": day.isoformat(),
            "size": size,
            "sha256": sha256,
            "job_id": job_id,
            "downloaded_at": utc_now_iso(),
            "job_cost_usd": job_cost_usd,
        }

    def has_file(self, rel_path: str) -> bool:
        return rel_path in self.files

    def acquired_ranges(self, dataset: str, schema: str, symbol: str) -> list[DateRange]:
        """Ranges already covered by a submitted or done job for this dataset/schema/symbol.

        Submitted jobs count as acquired so re-running never re-buys data.
        """
        ranges: list[DateRange] = []
        for job in self.jobs.values():
            if (
                job["dataset"] == dataset
                and job["schema"] == schema
                and job["symbol"] == symbol
                and job["state"] in (STATE_SUBMITTED, STATE_DONE)
            ):
                ranges.append(
                    DateRange(date.fromisoformat(job["start"]), date.fromisoformat(job["end"]))
                )
        return ranges

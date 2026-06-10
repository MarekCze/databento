Project: databento
What this is
A minimal Python CLI tool that downloads historical CME futures market data from Databento's Historical API via batch download jobs, with hard cost controls. Its only consumer is a separate C# backtesting project that reads the resulting .dbn.zst files from disk — so this tool's job ends at "correct files, in the agreed layout, with integrity verified."
This is deliberately a small tool. Resist scope growth: no data analysis, no decoding beyond verification, no live data, no dashboards.
Why batch, not streaming
We need full market-by-order (MBO) data — the most granular and largest schema. Databento's timeseries.get_range streaming endpoint is for small ad-hoc pulls; multi-day MBO belongs on the batch download path: submit a job, Databento prepares files (split by day), then download them. The official Python client (databento on PyPI) wraps both.
Fixed decisions

Python 3.11+, dependencies: databento, click (CLI), httpx or the client's built-in download support, tqdm for progress. Use uv for dependency management (pyproject.toml). Keep the dependency list short.
Auth: API key read ONLY from the DATABENTO_API_KEY environment variable. Never accept it as a CLI flag, never write it to disk, never log it. Fail with a clear message if unset.
Dataset/schema/symbol defaults (all overridable via config):

dataset: GLBX.MDP3
schema: mbo
symbol: ES.c.0 with stype_in="continuous" (calendar-roll front month; this is Databento's continuous symbology — verify exact stype string against their symbology docs)
encoding: dbn, compression: zstd, split_duration="day"


Config file (fetch.toml in repo root): symbol, schema, dataset, list of date ranges to acquire, output root, budget cap in USD. Date ranges are explicit [start, end) pairs in UTC — the tool never invents ranges.

Cost controls (the most important requirement)
This API bills real money per byte. The tool must make accidental overspend impossible:

Every acquisition begins with a cost preview using the metadata API (metadata.get_cost, plus get_billable_size for the byte count) for the exact dataset/schema/symbols/range about to be requested.
The preview is printed (USD, GB, per-range breakdown) and compared against the configured budget_cap_usd. If estimated cost exceeds the cap, abort — no override flag.
Below the cap, the tool requires interactive confirmation (type the cost figure to proceed) unless --yes is passed. --yes still enforces the cap.
A cost subcommand performs the preview standalone with no side effects. This is also the default behavior of running the tool bare.
Already-downloaded ranges (per the manifest, below) are excluded from new job submission — re-running never re-buys data.

Output layout (contract with the C# consumer — do not change unilaterally)
<output_root>/
  GLBX.MDP3/
    mbo/
      ES/
        2026-03-02.mbo.dbn.zst
        2026-03-03.mbo.dbn.zst
        ...
  manifest.json
manifest.json records, per file: dataset, schema, raw symbol + continuous symbol, date, byte size, sha256, Databento batch job ID, download timestamp, and the cost the parent job reported. The manifest is the source of truth for idempotency and is updated atomically (write temp + rename).
Commands

fetch cost — preview cost/size for all unacquired ranges in config. No side effects.
fetch submit — cost preview + confirmation, then submit batch job(s). Persist job IDs to the manifest (state: submitted).
fetch status — list our jobs and their states via the batch API.
fetch download — download all completed jobs' files into the layout above, verify hashes (Databento's batch API provides file hashes — verify against them, and record our own sha256), update manifest (state: done). Resumable: skips files already present with matching hash.
fetch verify — re-hash everything on disk against the manifest.
fetch all — submit + poll until ready + download, for unattended runs.

Behavior requirements

Idempotent and resumable at every step; safe to Ctrl-C anywhere.
Polling uses exponential backoff (batch jobs can take a while for large ranges); respect any rate-limit signals from the API.
Clear, plain-text logging to stdout; no log files.
Errors from the Databento client must surface their message (auth failure, entitlement, malformed range) — never swallow into a generic failure.
Unit-test the pure parts (config parsing, manifest logic, range-deduplication, layout pathing) with the Databento client faked. Do not write tests that hit the real API.

Reference documentation (consult before implementing; verify exact method names and parameters against these rather than memory)

Requesting large/dynamic symbol sets: https://databento.com/docs/examples/basics-historical/requesting
Programmatic batch downloads (the core example to follow): https://databento.com/docs/examples/basics-historical/programmatic-batch-download
Continuous contract symbology: https://databento.com/docs/examples/symbology/continuous
MBO schema reference: https://databento.com/docs/schemas-and-data-formats/mbo
Historical API reference (metadata: get_cost / get_billable_size; batch: submit_job / list_jobs / download): https://databento.com/docs/api-reference-historical
Python client: https://pypi.org/project/databento/

If a documented detail can't be verified from these pages during the session, isolate the assumption behind a named constant/function and flag it in the PR description.
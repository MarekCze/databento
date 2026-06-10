# databento-fetch

A minimal CLI that downloads historical CME futures market data (MBO schema) from
Databento's Historical API via batch download jobs, with hard cost controls. Its
output is `.dbn.zst` files in a fixed on-disk layout consumed by a separate C#
backtesting project. See [CLAUDE.md](CLAUDE.md) for the full spec.

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp fetch.example.toml fetch.toml   # then edit ranges and budget cap
export DATABENTO_API_KEY=db-...    # the ONLY way the key is accepted
```

The API key is read exclusively from the `DATABENTO_API_KEY` environment
variable. It is never accepted as a flag, never written to disk, and never
logged. The tool fails with a clear message if it is unset.

`fetch.toml` is gitignored; `fetch.example.toml` documents every field. Date
ranges are explicit half-open `[start, end)` pairs of UTC dates — the tool
never invents ranges.

## What this will cost (read this first)

Databento bills real money per byte downloaded. This tool is built so that
accidental overspend is impossible:

1. **Every acquisition starts with a cost preview.** Before anything is
   submitted, the tool queries the metadata API (`metadata.get_cost` and
   `metadata.get_billable_size` — these calls are free) for the exact
   dataset/schema/symbol/range about to be requested, and prints a per-range
   breakdown in USD and GB.
2. **The budget cap is a hard stop.** If the estimated total exceeds
   `budget_cap_usd` in `fetch.toml`, the run aborts. There is deliberately no
   override flag — to spend more, you must edit the config.
3. **Below the cap, you must type the cost figure.** `fetch submit` prompts you
   to type the exact estimated total (e.g. `12.34`) before submitting.
   `--yes` skips the prompt for unattended runs, but the cap is still enforced.
4. **Re-running never re-buys data.** Ranges already covered by a submitted or
   completed job (per `manifest.json`) are excluded from new submissions.

## Commands

Running `fetch` bare is the same as `fetch cost`: a preview with no side effects.

```sh
uv run fetch cost       # preview cost/size for all unacquired ranges (no side effects)
uv run fetch submit     # preview + confirmation, then submit batch job(s)
uv run fetch status     # list our jobs: local manifest state + remote batch API state
uv run fetch download   # download completed jobs into the layout, verify hashes
uv run fetch verify     # re-hash everything on disk against the manifest
uv run fetch all --yes  # submit + poll until ready + download (unattended)
```

A typical run:

```sh
uv run fetch cost                # check the price tag
uv run fetch submit              # type the cost figure to confirm
uv run fetch status              # batch jobs take a while for large ranges
uv run fetch download            # once jobs are done
uv run fetch verify              # belt and braces
```

Every step is idempotent and resumable — safe to Ctrl-C anywhere. The manifest
is written atomically after every mutation, downloads resume per file, and
files already on disk with a matching hash are skipped.

## Output layout

This is a contract with the C# consumer — do not change unilaterally:

```
<output_root>/
  GLBX.MDP3/
    mbo/
      ES/
        2026-03-02.mbo.dbn.zst
        2026-03-03.mbo.dbn.zst
  manifest.json
```

`manifest.json` records, per file: dataset, schema, raw + continuous symbol,
date, byte size, sha256, Databento batch job ID, download timestamp, and the
cost the parent job reported. Downloaded files are verified against the hash
the batch API reports (hard failure on mismatch), and our own sha256 is
recorded for `fetch verify`.

## Development

```sh
uv run pytest        # unit tests; the Databento client is faked, no API calls
uv run ruff check .  # lint
```

Tests never hit the real API. For a live integration smoke test, set
`DATABENTO_API_KEY` and run `uv run fetch cost` against your real
`fetch.toml` — it only calls the free metadata endpoints and has no side
effects, so it is safe to run any time.

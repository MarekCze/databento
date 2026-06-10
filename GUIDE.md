# GUIDE: downloading data for a futures symbol and date range

This walks through one concrete task end to end: acquiring market-by-order
(MBO) data for a futures symbol over a date range you choose, landing as
`.dbn.zst` files on disk. For the project rationale see [README.md](README.md);
for the spec see [CLAUDE.md](CLAUDE.md).

Throughout the example we'll download **NQ (E-mini Nasdaq-100), front month,
for the week of 2026-03-02**. Substitute your own symbol and dates.

## 1. One-time setup

You need Python 3.11+, [uv](https://docs.astral.sh/uv/), and a Databento
account with access to the `GLBX.MDP3` (CME) dataset.

```sh
git clone https://github.com/MarekCze/databento.git
cd databento
uv sync
```

Export your API key. This is the **only** way the tool accepts it — there is
no flag, it is never written to disk, and it is never logged:

```sh
export DATABENTO_API_KEY=db-your-key-here
```

## 2. Configure the symbol and date range

Copy the example config and edit it (`fetch.toml` is gitignored, so your local
settings never end up in the repo):

```sh
cp fetch.example.toml fetch.toml
```

Then set your symbol, range(s), and budget:

```toml
dataset = "GLBX.MDP3"      # CME Globex
schema = "mbo"             # market-by-order (full order book)
symbol = "NQ.c.0"          # <-- your symbol (see below)
stype_in = "continuous"
output_root = "data"

# Hard spend cap in USD. If the estimate exceeds this, the tool refuses
# to submit — there is no override flag.
budget_cap_usd = 50.0

# One or more half-open [start, end) date ranges, UTC.
# This example covers Mon 2026-03-02 through Fri 2026-03-06 inclusive
# (the end date itself is NOT downloaded).
[[ranges]]
start = "2026-03-02"
end = "2026-03-07"
```

### Choosing the symbol

With `stype_in = "continuous"`, symbols use Databento's continuous-contract
notation `<ROOT>.c.<N>`:

- `ES.c.0` — E-mini S&P 500, calendar-roll front month
- `NQ.c.0` — E-mini Nasdaq-100, front month
- `CL.c.0` — Crude oil, front month
- `ES.c.1` — second month, and so on

The tool resolves which raw contract (e.g. `NQH6`) backed each day and records
it in the manifest. You can also set `stype_in = "raw_symbol"` and use an
explicit contract like `NQH6` directly.

### Choosing the dates

Ranges are explicit `[start, end)` pairs — the end date is exclusive, so a
single trading day is `start = "2026-03-02"`, `end = "2026-03-03"`. You can
list several `[[ranges]]` blocks; days already acquired are automatically
skipped, so overlapping a previous run never re-buys data.

A note on scale: MBO is the largest schema Databento offers. A single liquid
contract can run to several GB per day. Always check the cost preview before
committing.

## 3. Preview the cost (free, no side effects)

```sh
uv run fetch cost
```

This queries Databento's metadata API (free of charge) for the exact
dataset/schema/symbol/ranges in your config and prints something like:

```
Cost preview for GLBX.MDP3 mbo NQ.c.0 (stype_in=continuous):
  [2026-03-02, 2026-03-07)  $23.40  11.2 GB
  TOTAL: $23.40  11.2 GB
  Budget cap: $50.00
```

Nothing is purchased at this step. If the total exceeds `budget_cap_usd`,
`submit` will refuse to run until you either shrink the range or consciously
raise the cap in `fetch.toml`.

## 4. Submit the batch job

```sh
uv run fetch submit
```

You'll see the same preview, then be asked to type the exact total
(e.g. `23.40`) to confirm. **This is the step that spends money.** On
confirmation, one batch job per range is submitted and its job ID is recorded
in `data/manifest.json` with state `submitted`.

For unattended use, `uv run fetch submit --yes` skips the typed confirmation —
the budget cap is still enforced.

## 5. Wait for Databento to prepare the files

Batch jobs take time (minutes to hours for large MBO ranges). Check progress:

```sh
uv run fetch status
```

```
GLBX-2026...-ABC123  [2026-03-02, 2026-03-07)  local=submitted  remote=processing
```

You're waiting for `remote=done`.

## 6. Download

```sh
uv run fetch download
```

For every completed job this downloads the day-split files, verifies each one
against the sha256 the batch API reports (a mismatch is a hard failure — the
bad file is discarded for re-download), and places them in the layout:

```
data/
  GLBX.MDP3/
    mbo/
      NQ/
        2026-03-02.mbo.dbn.zst
        2026-03-03.mbo.dbn.zst
        2026-03-04.mbo.dbn.zst
        2026-03-05.mbo.dbn.zst
        2026-03-06.mbo.dbn.zst
  manifest.json
```

Interrupted? Just run `fetch download` again — files already on disk with a
matching hash are skipped and partial downloads resume.

### Or do steps 4–6 in one shot

```sh
uv run fetch all --yes
```

Submits, polls with exponential backoff until the jobs are ready, then
downloads. Intended for unattended runs; the budget cap still applies.

## 7. Verify (optional, any time)

```sh
uv run fetch verify
```

Re-hashes every file on disk against `manifest.json` and reports
`ok` / `MISSING` / `MISMATCH` per file.

## Adding more data later

Edit `fetch.toml` — add new `[[ranges]]` blocks or change the symbol — and
repeat from step 3. The manifest tracks what you already have **per
dataset/schema/symbol**, so:

- re-running with the same config does nothing (and costs nothing);
- extending a range only buys the missing days;
- a new symbol (e.g. switching `NQ.c.0` → `CL.c.0`) is treated as a separate
  acquisition with its own files under `data/GLBX.MDP3/mbo/CL/`.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `DATABENTO_API_KEY is not set` | Export the key in the current shell (step 1). |
| `config file not found: fetch.toml` | Copy `fetch.example.toml` to `fetch.toml` (step 2), or pass `--config path/to/file.toml`. |
| `estimated cost $X exceeds budget cap $Y` | Working as intended. Shrink the range or raise `budget_cap_usd` deliberately. |
| `confirmation did not match the cost figure` | Type the total exactly as shown, e.g. `23.40`. |
| `job ... not ready (state=processing)` | Databento is still preparing the job; re-run `fetch download` later or use `fetch status` to watch. |
| `job ... expired` | Batch jobs expire after a retention window. The data was still billed; contact Databento support, or remove the job from `data/manifest.json` and re-submit. |
| `sha256 mismatch` during download | The corrupt file was deleted automatically; re-run `fetch download`. |
| Auth/entitlement errors from the API | The underlying Databento error message is printed verbatim — check your key and dataset entitlements in the Databento portal. |

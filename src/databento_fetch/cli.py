"""fetch: CLI entry point.

Running bare (no subcommand) performs a cost preview only — no side effects.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

from databento_fetch.batch import (
    download_job,
    poll_until_done,
    remote_job_states,
    submit_ranges,
)
from databento_fetch.config import ConfigError, FetchConfig, load_config
from databento_fetch.cost import (
    BudgetExceededError,
    CostPreview,
    confirm_cost,
    enforce_cap,
    format_preview,
    preview_cost,
)
from databento_fetch.layout import MANIFEST_FILENAME
from databento_fetch.manifest import STATE_SUBMITTED, Manifest, sha256_file
from databento_fetch.ranges import DateRange, subtract_ranges


def make_client() -> Any:
    """Build the Databento client. The key comes only from DATABENTO_API_KEY.

    The key must never be printed, logged, persisted, or accepted as a flag.
    """
    key = os.environ.get("DATABENTO_API_KEY")
    if not key or key.isspace():
        raise click.ClickException(
            "DATABENTO_API_KEY is not set. Export your Databento API key:\n"
            "  export DATABENTO_API_KEY=...\n"
            "The key is read only from this environment variable."
        )
    import databento

    return databento.Historical(key)


def handle_errors(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Surface the underlying error message (auth, entitlement, malformed range)
    without a traceback, and never swallow it into a generic failure."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except click.ClickException:
            raise
        except (ConfigError, BudgetExceededError) as exc:
            raise click.ClickException(str(exc)) from exc
        except Exception as exc:
            raise click.ClickException(f"{type(exc).__name__}: {exc}") from exc

    return wrapper


def _load(ctx: click.Context) -> FetchConfig:
    return load_config(ctx.obj["config_path"])


def _manifest(config: FetchConfig) -> Manifest:
    return Manifest.load(config.output_root / MANIFEST_FILENAME)


def _unacquired_ranges(config: FetchConfig, manifest: Manifest) -> list[DateRange]:
    acquired = manifest.acquired_ranges(config.dataset, config.schema, config.symbol)
    return subtract_ranges(list(config.ranges), acquired)


def _preview_unacquired(
    client: Any, config: FetchConfig, manifest: Manifest
) -> tuple[list[DateRange], CostPreview | None]:
    ranges = _unacquired_ranges(config, manifest)
    if not ranges:
        click.echo("All configured ranges are already acquired (per the manifest). Nothing to do.")
        return [], None
    preview = preview_cost(client, config, ranges)
    click.echo(format_preview(preview, config))
    return ranges, preview


@click.group(invoke_without_command=True)
@click.option(
    "--config",
    "config_path",
    type=click.Path(path_type=Path),
    default=Path("fetch.toml"),
    show_default=True,
    help="Path to the fetch.toml config file.",
)
@click.pass_context
def main(ctx: click.Context, config_path: Path) -> None:
    """Download historical Databento data via batch jobs, with hard cost controls."""
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config_path
    if ctx.invoked_subcommand is None:
        ctx.invoke(cost)


@main.command()
@click.pass_context
@handle_errors
def cost(ctx: click.Context) -> None:
    """Preview cost/size for all unacquired ranges. No side effects."""
    config = _load(ctx)
    _preview_unacquired(make_client(), config, _manifest(config))


def _submit_with_confirmation(
    client: Any, config: FetchConfig, manifest: Manifest, yes: bool
) -> list[str]:
    ranges, preview = _preview_unacquired(client, config, manifest)
    if preview is None:
        return []
    enforce_cap(preview, config.budget_cap_usd)
    if not confirm_cost(preview, yes=yes):
        raise click.ClickException("confirmation did not match the cost figure; aborting")
    return submit_ranges(client, config, manifest, ranges, echo=click.echo)


@main.command()
@click.option("--yes", is_flag=True, help="Skip interactive confirmation (cap still enforced).")
@click.pass_context
@handle_errors
def submit(ctx: click.Context, yes: bool) -> None:
    """Cost preview + confirmation, then submit batch job(s)."""
    config = _load(ctx)
    job_ids = _submit_with_confirmation(make_client(), config, _manifest(config), yes)
    if job_ids:
        click.echo(f"submitted {len(job_ids)} job(s); run `fetch status` to track them")


@main.command()
@click.pass_context
@handle_errors
def status(ctx: click.Context) -> None:
    """List our batch jobs and their states."""
    config = _load(ctx)
    manifest = _manifest(config)
    if not manifest.jobs:
        click.echo("no jobs in the manifest yet; run `fetch submit` first")
        return
    states = remote_job_states(make_client(), set(manifest.jobs))
    for job_id, job in sorted(manifest.jobs.items()):
        remote = states.get(job_id, "unknown (not listed by the batch API)")
        click.echo(
            f"{job_id}  [{job['start']}, {job['end']})  "
            f"local={job['state']}  remote={remote}"
        )


def _download_ready_jobs(client: Any, config: FetchConfig, manifest: Manifest) -> None:
    pending = manifest.jobs_in_state(STATE_SUBMITTED)
    if not pending:
        click.echo("no submitted jobs awaiting download")
        return
    states = remote_job_states(client, set(pending))
    for job_id in sorted(pending):
        state = states.get(job_id, "unknown")
        if state != "done":
            click.echo(f"job {job_id}: not ready (state={state}); skipping")
            continue
        placed = download_job(client, config, manifest, job_id, echo=click.echo)
        click.echo(f"job {job_id}: complete ({placed} new file(s))")


@main.command()
@click.pass_context
@handle_errors
def download(ctx: click.Context) -> None:
    """Download completed jobs' files into the layout, verify hashes, update manifest."""
    config = _load(ctx)
    _download_ready_jobs(make_client(), config, _manifest(config))


@main.command()
@click.pass_context
@handle_errors
def verify(ctx: click.Context) -> None:
    """Re-hash everything on disk against the manifest."""
    config = _load(ctx)
    manifest = _manifest(config)
    if not manifest.files:
        click.echo("manifest has no files to verify")
        return
    problems = 0
    for rel_path, record in sorted(manifest.files.items()):
        path = config.output_root / rel_path
        if not path.exists():
            click.echo(f"MISSING   {rel_path}")
            problems += 1
        elif sha256_file(path) != record["sha256"]:
            click.echo(f"MISMATCH  {rel_path}")
            problems += 1
        else:
            click.echo(f"ok        {rel_path}")
    if problems:
        raise click.ClickException(f"{problems} file(s) failed verification")
    click.echo(f"all {len(manifest.files)} file(s) verified")


@main.command(name="all")
@click.option("--yes", is_flag=True, help="Skip interactive confirmation (cap still enforced).")
@click.pass_context
@handle_errors
def run_all(ctx: click.Context, yes: bool) -> None:
    """Submit + poll until ready + download, for unattended runs."""
    config = _load(ctx)
    manifest = _manifest(config)
    client = make_client()
    _submit_with_confirmation(client, config, manifest, yes)
    pending = set(manifest.jobs_in_state(STATE_SUBMITTED))
    if not pending:
        click.echo("nothing to download")
        return
    poll_until_done(client, pending, echo=click.echo)
    _download_ready_jobs(client, config, manifest)


if __name__ == "__main__":
    main()

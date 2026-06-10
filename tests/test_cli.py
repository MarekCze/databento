"""CLI tests with the Databento client faked at the make_client seam."""

import json

import pytest
from click.testing import CliRunner

from databento_fetch import cli

CONFIG = """
dataset = "GLBX.MDP3"
schema = "mbo"
symbol = "ES.c.0"
stype_in = "continuous"
output_root = "{output_root}"
budget_cap_usd = {cap}

[[ranges]]
start = "2026-03-02"
end = "2026-03-09"
"""


class FakeMetadata:
    def get_cost(self, **kwargs):
        return 10.0

    def get_billable_size(self, **kwargs):
        return 5_000_000_000


class FakeBatch:
    def __init__(self):
        self.submitted = []

    def submit_job(self, **kwargs):
        self.submitted.append(kwargs)
        return {"id": f"job-{len(self.submitted)}", "state": "queued", "cost_usd": 10.0}

    def list_jobs(self, states=None):
        return [{"id": f"job-{i + 1}", "state": "processing"} for i in range(len(self.submitted))]


class FakeClient:
    def __init__(self):
        self.metadata = FakeMetadata()
        self.batch = FakeBatch()


@pytest.fixture
def fake_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(cli, "make_client", lambda: client)
    return client


@pytest.fixture
def project(tmp_path):
    (tmp_path / "fetch.toml").write_text(CONFIG.format(output_root=tmp_path / "data", cap=25.0))
    return tmp_path


def run(project, *args, **kwargs):
    return CliRunner().invoke(
        cli.main, ["--config", str(project / "fetch.toml"), *args], **kwargs
    )


def test_missing_api_key_message(monkeypatch, project):
    monkeypatch.delenv("DATABENTO_API_KEY", raising=False)
    result = run(project, "cost")
    assert result.exit_code != 0
    assert "DATABENTO_API_KEY is not set" in result.output


def test_bare_invocation_defaults_to_cost_preview(fake_client, project):
    result = run(project)
    assert result.exit_code == 0, result.output
    assert "TOTAL: $10.00" in result.output
    # no side effects: nothing submitted, no manifest created
    assert fake_client.batch.submitted == []
    assert not (project / "data").exists()


def test_submit_over_cap_aborts_without_submitting(fake_client, tmp_path):
    (tmp_path / "fetch.toml").write_text(CONFIG.format(output_root=tmp_path / "data", cap=5.0))
    result = run(tmp_path, "submit", "--yes")
    assert result.exit_code != 0
    assert "exceeds budget cap" in result.output
    assert fake_client.batch.submitted == []


def test_submit_requires_typed_cost_figure(fake_client, project):
    rejected = run(project, "submit", input="nope\n")
    assert rejected.exit_code != 0
    assert fake_client.batch.submitted == []

    accepted = run(project, "submit", input="10.00\n")
    assert accepted.exit_code == 0, accepted.output
    assert len(fake_client.batch.submitted) == 1


def test_submit_yes_skips_prompt_and_is_idempotent(fake_client, project):
    first = run(project, "submit", "--yes")
    assert first.exit_code == 0, first.output
    assert len(fake_client.batch.submitted) == 1

    manifest = json.loads((project / "data" / "manifest.json").read_text())
    assert manifest["jobs"]["job-1"]["state"] == "submitted"

    # re-running never re-buys: the range is covered by the submitted job
    second = run(project, "submit", "--yes")
    assert second.exit_code == 0, second.output
    assert "already acquired" in second.output
    assert len(fake_client.batch.submitted) == 1


def test_status_lists_local_and_remote_state(fake_client, project):
    run(project, "submit", "--yes")
    result = run(project, "status")
    assert result.exit_code == 0, result.output
    assert "job-1" in result.output
    assert "local=submitted" in result.output
    assert "remote=processing" in result.output


def test_download_skips_jobs_not_ready(fake_client, project):
    run(project, "submit", "--yes")
    result = run(project, "download")
    assert result.exit_code == 0, result.output
    assert "not ready (state=processing)" in result.output


def test_verify_empty_manifest(fake_client, project):
    result = run(project, "verify")
    assert result.exit_code == 0, result.output
    assert "no files to verify" in result.output

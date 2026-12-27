import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/scripts/google-worker-refresh.sh"
sys.path.insert(0, str(ROOT / ".github/scripts"))

import google_worker_changed as changed  # noqa: E402


def test_closure_follows_the_worker_entry_point():
    files = changed.closure(ROOT)
    for expected in (
        "src/servers/google_worker.py",
        "src/servers/google_cloud_cli/policy.py",
        "src/servers/google_cloud_cli/tools.py",
        "src/servers/bigquery/main.py",
        "src/servers/firestore/main.py",
        "src/utils/google/util.py",
    ):
        assert expected in files
    assert "src/servers/slack/main.py" not in files
    assert "src/servers/remote.py" not in files


@pytest.mark.parametrize(
    "files,expected",
    [
        (["src/servers/google_cloud_cli/policy.py"], True),
        (["src/utils/google/util.py"], True),
        (["requirements.txt"], True),
        (["Dockerfile"], True),
        (["README.md", "src/servers/slack/main.py"], False),
        (["tests/servers/google_worker/test_cloud_cli.py"], False),
        ([], False),
    ],
)
def test_needs_refresh(files, expected):
    assert changed.needs_refresh(files, ROOT) is expected


@pytest.mark.parametrize("name,ref", [("stage", "main"), ("production", "production")])
def test_deploy_workflows_refresh_the_worker_after_deploying(name, ref):
    workflow = yaml.safe_load((ROOT / f".github/workflows/{name}.yml").read_text())
    job = workflow["jobs"]["refresh_google_worker"]
    assert job["needs"] == "deploy_cloud_function"
    assert job["env"] == {"DEPLOY_WORKFLOW": f"{name}.yml", "WORKER_REF": ref}
    assert job["permissions"] == {"actions": "read", "contents": "read"}
    steps = {step["name"]: step for step in job["steps"]}
    assert steps["Checkout Repo"]["with"]["fetch-depth"] == 0
    refresh = steps["Refresh the worker's pfMCP container"]
    assert refresh["if"] == "steps.changed.outputs.refresh == 'true'"
    assert refresh["env"]["GH_TOKEN"] == "${{ secrets.GOOGLE_WORKER_DISPATCH_TOKEN }}"


def _stub_gh(tmp_path: Path, script: str) -> dict:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text("#!/usr/bin/env bash\n" + script)
    gh.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


def test_dispatch_fails_clearly_without_a_token(tmp_path):
    env = _stub_gh(tmp_path, 'echo called >> "$0.log"\n')
    env.pop("GH_TOKEN", None)
    result = subprocess.run(
        ["bash", str(SCRIPT), "dispatch"],
        env={**env, "WORKER_REF": "main"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "GOOGLE_WORKER_DISPATCH_TOKEN" in result.stdout
    assert not (tmp_path / "bin/gh.log").exists()


IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@e", "-c", "commit.gpgsign=false")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *IDENTITY, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    clone = tmp_path / "repo"
    subprocess.run(
        ["git", "clone", "-q", "--shared", str(ROOT), str(clone)], check=True
    )
    # Use this checkout's scripts, which may not be committed yet.
    for name in ("google_worker_changed.py", "google-worker-refresh.sh"):
        (clone / ".github/scripts" / name).write_text(
            (ROOT / ".github/scripts" / name).read_text()
        )
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "--allow-empty", "-m", "scripts")
    return clone


def _decide(repo: Path, tmp_path: Path, base: str, event="push") -> str:
    env = _stub_gh(tmp_path, f"echo '{base}'\n")
    output = tmp_path / "out"
    output.write_text("")
    subprocess.run(
        ["bash", ".github/scripts/google-worker-refresh.sh", "decide"],
        cwd=repo,
        env={
            **env,
            "GITHUB_EVENT_NAME": event,
            "GITHUB_REPOSITORY": "peakflo/pfMCP",
            "GITHUB_REF_NAME": "main",
            "DEPLOY_WORKFLOW": "stage.yml",
            "GITHUB_OUTPUT": str(output),
        },
        check=True,
        capture_output=True,
    )
    return output.read_text().strip()


def _commit(repo: Path, path: str) -> str:
    target = repo / path
    target.write_text(target.read_text() + "\n# change\n")
    _git(repo, "commit", "-qam", path)
    return _git(repo, "rev-parse", "HEAD")


def test_decide_skips_changes_the_worker_does_not_load(repo, tmp_path):
    base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "src/servers/slack/main.py")
    assert _decide(repo, tmp_path, base) == "refresh=false"


def test_decide_refreshes_after_worker_code_changes(repo, tmp_path):
    base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "src/servers/google_cloud_cli/policy.py")
    _commit(repo, "src/servers/slack/main.py")
    assert _decide(repo, tmp_path, base) == "refresh=true"


def test_decide_refreshes_without_a_known_base_or_on_manual_runs(repo, tmp_path):
    assert _decide(repo, tmp_path, "") == "refresh=true"
    assert _decide(repo, tmp_path, "0" * 40) == "refresh=true"
    head = _git(repo, "rev-parse", "HEAD")
    assert _decide(repo, tmp_path, head, event="workflow_dispatch") == "refresh=true"

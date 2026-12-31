import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ".github/scripts/publish-secret-versions.sh"
NANGO = "pf-mcp-nango-secret-key"
BROKER = "pf-mcp-credential-broker-secret"


@pytest.mark.parametrize(
    "name,project,prefix",
    [("stage", "absolute-test-project", "INT"), ("production", "workflo-prod", "PROD")],
)
def test_publish_step(name, project, prefix):
    workflow = yaml.safe_load((ROOT / f".github/workflows/{name}.yml").read_text())
    # PyYAML's YAML 1.1 loader treats an unquoted `on` key as True.
    triggers = workflow.get("on", workflow.get(True))
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert inputs["publish_secrets"]["type"] == "boolean"
    assert inputs["publish_secrets"]["default"] is False
    assert inputs["publish_secret_keys"]["type"] == "string"
    assert inputs["publish_secret_keys"]["default"] == "all"
    steps = workflow["jobs"]["deploy_cloud_function"]["steps"]
    (step,) = [s for s in steps if s.get("run") == f"bash {SCRIPT}"]
    deploy = next(s for s in steps if "gcloud run deploy" in s.get("run", ""))
    assert steps.index(step) < steps.index(deploy)
    guard = "github.event_name == 'workflow_dispatch' && inputs.publish_secrets == true"
    if name == "production":
        guard += " && !inputs.validate_only"
    assert step["if"] == guard
    assert step["env"] == {
        "GCP_PROJECT": project,
        "PUBLISH_SECRET_KEYS": "${{ inputs.publish_secret_keys }}",
        "NANGO_SECRET_KEY": "${{ secrets." + prefix + "_NANGO_SECRET_KEY }}",
        "PF_MCP_CREDENTIAL_BROKER_SECRET": "${{ secrets."
        + prefix
        + "_PF_MCP_CREDENTIAL_BROKER_SECRET }}",
    }


@pytest.mark.parametrize(
    "selector,nango,broker,gcloud_status,expected,status",
    [
        ("all", "first\n$fixture%", "second 'fixture'", 0, [NANGO, BROKER], 0),
        ("all", "", "", 0, [], 0),
        ("all", "", "fixture", 0, [BROKER], 0),
        (NANGO, "one", "two", 0, [NANGO], 0),
        (BROKER, "one", "two", 0, [BROKER], 0),
        (f"{BROKER},{NANGO}", "one", "two", 0, [NANGO, BROKER], 0),
        (f"{NANGO},unknown", "one", "two", 0, [], 1),
        ("all", "one", "two", 42, [NANGO], 42),
    ],
)
def test_publish_versions(
    tmp_path, selector, nango, broker, gcloud_status, expected, status
):
    mock = tmp_path / "gcloud"
    mock.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" >> argv\ncat > "$4"\nexit "$MOCK_STATUS"\n'
    )
    mock.chmod(0o755)
    result = subprocess.run(
        ["bash", "-x", ROOT / SCRIPT],
        cwd=tmp_path,
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "GCP_PROJECT": "test-project",
            "PUBLISH_SECRET_KEYS": selector,
            "NANGO_SECRET_KEY": nango,
            "PF_MCP_CREDENTIAL_BROKER_SECRET": broker,
            "MOCK_STATUS": str(gcloud_status),
        },
        capture_output=True,
    )
    assert result.returncode == status
    for value in (nango, broker):
        if value:
            assert value.encode() not in result.stdout + result.stderr
    argv = tmp_path / "argv"
    if not expected:
        assert not argv.exists()
        return
    calls = []
    for key in expected:
        assert (tmp_path / key).read_bytes() == (
            nango if key == NANGO else broker
        ).encode()
        calls.extend(
            [
                "secrets",
                "versions",
                "add",
                key,
                "--project=test-project",
                "--data-file=-",
            ]
        )
    assert argv.read_text().splitlines() == calls

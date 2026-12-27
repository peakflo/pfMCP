"""Google Cloud CLI tools on the private worker, with a fake Google server."""

import json
import shlex
from unittest.mock import MagicMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from src.servers.google_cloud_cli.policy import (
    PolicyError,
    bq_command,
    gcloud_command,
)
from src.servers.google_worker import create_app

PROJECT = "demo-stage"


def words(command: str) -> list[str]:
    return shlex.split(command)


@pytest.mark.parametrize(
    "command",
    [
        "gcloud run services list",
        "gcloud run revisions describe api-00042-abc --region=us-central1",
        "gcloud sql instances list",
        "gcloud container clusters describe main --region=us-central1",
        "gcloud compute instances list --filter='status=RUNNING'",
        "gcloud tasks queues describe default --location=us-central1",
        "gcloud scheduler jobs list --location=us-central1",
        "gcloud pubsub subscriptions describe orders",
        "gcloud functions logs read ocr --limit=20",
        f"gcloud projects get-iam-policy {PROJECT}",
        "gcloud monitoring dashboards list",
        "gcloud secrets versions list api-key",
        "gcloud storage ls gs://bucket",
        "gcloud run jobs executions list --job=nightly",
    ],
)
def test_read_commands_are_allowed_and_pinned(command):
    result = words(gcloud_command(command, PROJECT, write=False))
    assert result[: len(words(command))] == words(command)
    assert result[-1] == f"--project={PROJECT}"
    assert "--format=json" in result


@pytest.mark.parametrize(
    "command,reason",
    [
        ("gcloud run services delete api", "read-only"),
        ("gcloud run services delete list", "changes resources"),
        ("gcloud tasks queues pause list", "changes resources"),
        ("gcloud projects add-iam-policy-binding list", "connected project"),
        ("gcloud secrets versions access latest --secret=x", "not allowed"),
        ("gcloud container clusters get-credentials main", "not allowed"),
        ("gcloud compute ssh vm-1", "not allowed"),
        ("gcloud sql connect main", "not allowed"),
        ("gcloud logging tail", "not allowed"),
        ("gcloud auth print-access-token", "not allowed"),
        ("gcloud config list", "not allowed"),
        ("gcloud iam service-accounts list", "not allowed"),
        ("gcloud beta run services list", "alpha, beta"),
        ("gcloud run services list --project=demo-prod", "set by the connection"),
        (
            "gcloud run services list --impersonate-service-account=a@b",
            "set by the connection",
        ),
        ("gcloud run services list --account=a@b", "set by the connection"),
        ("gcloud projects describe demo-prod", "connected project"),
        (
            "gcloud pubsub topics describe projects/demo-prod/topics/orders",
            "connected project",
        ),
        (
            "gcloud logging read 'logName=\"projects/demo-prod/logs/x\"'",
            "connected project",
        ),
        ("gcloud organizations list", "not allowed"),
        ("gcloud iam roles list --organization=123", "set by the connection"),
        ("gcloud run services list | head", "Pipes"),
        ("gcloud run services list; gcloud run services delete api", "Pipes"),
        ("gcloud run services list && echo x", "Pipes"),
        ("gcloud run services list > out.txt", "Pipes"),
        ("gcloud run services list\ngcloud auth list", "single line"),
        ("gcloud run services list 'unbalanced", "quotes"),
        ("bq ls", "start with `gcloud`"),
        ("gcloud kms keys list --keyring=k", "not offered"),
        ("", "single string"),
    ],
)
def test_unsafe_read_commands_are_refused(command, reason):
    with pytest.raises(PolicyError, match=reason):
        gcloud_command(command, PROJECT, write=False)


def test_logging_reads_get_a_default_and_capped_limit():
    assert "--limit=100" in words(
        gcloud_command("gcloud logging read 'severity>=ERROR'", PROJECT, write=False)
    )
    assert "--limit=1000" in words(
        gcloud_command(
            "gcloud logging read 'severity>=ERROR' --limit=50000", PROJECT, write=False
        )
    )
    with pytest.raises(PolicyError, match="--limit=N"):
        gcloud_command("gcloud logging read x --limit", PROJECT, write=False)


def test_quoted_filter_with_shell_characters_is_one_argument():
    command = "gcloud logging read 'textPayload:\"a|b; c\"' --limit=5"
    result = words(gcloud_command(command, PROJECT, write=False))
    assert result[3] == 'textPayload:"a|b; c"'


def test_custom_format_is_kept():
    result = words(
        gcloud_command(
            "gcloud run services list --format='value(name)'", PROJECT, write=False
        )
    )
    assert "--format=value(name)" in result
    assert "--format=json" not in result


def test_write_tool_allows_changes_but_keeps_hard_blocks():
    result = words(
        gcloud_command(
            "gcloud run services update-traffic api --to-latest --region=us-central1",
            PROJECT,
            write=True,
        )
    )
    assert result[-1] == f"--project={PROJECT}"
    for command in (
        "gcloud secrets versions access latest --secret=x",
        "gcloud auth print-access-token",
        "gcloud run deploy api --project=demo-prod",
        "gcloud alpha run deploy api",
    ):
        with pytest.raises(PolicyError):
            gcloud_command(command, PROJECT, write=True)


@pytest.mark.parametrize(
    "command",
    [
        "bq ls",
        "bq show dataset.table",
        "bq head --max_rows=10 dataset.table",
        "bq query --dry_run --use_legacy_sql=false 'SELECT 1'",
        "bq --location=US ls",
    ],
)
def test_bq_reads_are_allowed_and_pinned(command):
    result = words(bq_command(command, PROJECT))
    assert result[:2] == ["bq", f"--project_id={PROJECT}"]


@pytest.mark.parametrize(
    "command,reason",
    [
        ("bq query 'SELECT 1'", "--dry_run"),
        ("bq query --dry_run=false 'SELECT 1'", "--dry_run"),
        ("bq query --dry_run --nodry_run 'SELECT 1'", "--dry_run"),
        ("bq rm -f dataset.table", "read-only"),
        ("bq mk dataset", "read-only"),
        ("bq shell", "read-only"),
        ("bq head --max_rows=5000 dataset.table", "at most 100"),
        ("bq --project_id=demo-prod ls", "set by the connection"),
        ("bq --service_account=a@b ls", "set by the connection"),
        ("bq ls | wc", "Pipes"),
    ],
)
def test_bq_unsafe_commands_are_refused(command, reason):
    with pytest.raises(PolicyError, match=reason):
        bq_command(command, PROJECT)


def test_bq_head_gets_a_default_row_limit():
    assert "--max_rows=20" in words(bq_command("bq head dataset.table", PROJECT))


def google_reply(status=200, body=None, content_type="application/json"):
    response = MagicMock()
    response.status_code = status
    response.headers = {"Content-Type": content_type}
    raw = body if isinstance(body, str) else json.dumps(body or {})
    response.iter_content.return_value = [raw.encode()]
    response.__enter__.return_value = response
    return response


def command_result(stdout="[]", stderr="", exit_code="0", echo=""):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "content": [{"type": "text", "text": echo or "ok"}],
            "structuredContent": {
                "response": {"stdout": stdout, "stderr": stderr, "exitCode": exit_code}
            },
            "isError": False,
        },
    }


async def call(tool, arguments, token="temporary-token"):
    async with TestClient(TestServer(create_app())) as client:
        response = await client.post(
            "/tool",
            json={
                "service": "google-cloud-cli",
                "tool": tool,
                "projectId": PROJECT,
                "arguments": arguments,
            },
            headers={"Authorization": "Bearer " + token},
        )
        return response.status, await response.json()


async def test_read_calls_google_with_the_worker_token_and_pinned_command():
    with patch("src.servers.google_cloud_cli.tools.requests.post") as post:
        post.return_value = google_reply(
            body=command_result(stdout='[{"token":"temporary-token"}]')
        )
        status, body = await call(
            "gcloud_read", {"command": "gcloud run services list"}
        )
    assert status == 200
    assert body["isError"] is False
    assert "temporary-token" not in json.dumps(body)
    output = json.loads(body["content"][0]["text"])
    assert output["exitCode"] == "0"
    kwargs = post.call_args.kwargs
    assert post.call_args.args[0] == "https://cloudcli.googleapis.com/mcp"
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"]["Authorization"] == "Bearer temporary-token"
    params = kwargs["json"]["params"]
    assert params["name"] == "run_gcloud_command"
    assert params["arguments"]["project"] == f"projects/{PROJECT}"
    assert words(params["arguments"]["command"])[-1] == f"--project={PROJECT}"
    assert "inputFiles" not in params["arguments"]


async def test_failed_command_returns_stderr_so_the_agent_can_correct_it():
    with patch("src.servers.google_cloud_cli.tools.requests.post") as post:
        post.return_value = google_reply(
            body=command_result(stdout="", stderr="ERROR: unknown flag", exit_code="2")
        )
        status, body = await call(
            "gcloud_read", {"command": "gcloud run services list"}
        )
    assert status == 200
    output = json.loads(body["content"][0]["text"])
    assert output == {"exitCode": "2", "stdout": "", "stderr": "ERROR: unknown flag"}


async def test_policy_refusal_never_calls_google_and_explains_why():
    with patch("src.servers.google_cloud_cli.tools.requests.post") as post:
        status, body = await call(
            "gcloud_read", {"command": "gcloud run services delete api"}
        )
    post.assert_not_called()
    assert status == 200
    output = json.loads(body["content"][0]["text"])
    assert output["rejected"] is True
    assert "gcloud_run" in output["reason"]


async def test_extra_arguments_such_as_input_files_are_rejected():
    with patch("src.servers.google_cloud_cli.tools.requests.post") as post:
        status, _ = await call(
            "gcloud_read",
            {"command": "gcloud run services list", "inputFiles": [{"path": "a"}]},
        )
    post.assert_not_called()
    assert status == 400


async def test_event_stream_reply_is_supported():
    with patch("src.servers.google_cloud_cli.tools.requests.post") as post:
        post.return_value = google_reply(
            body="event: message\ndata: " + json.dumps(command_result(stdout="[1]")),
            content_type="text/event-stream",
        )
        status, body = await call("bq_read", {"command": "bq ls"})
    assert status == 200
    assert json.loads(body["content"][0]["text"])["stdout"] == "[1]"
    assert post.call_args.kwargs["json"]["params"]["name"] == "run_bq_command"


@pytest.mark.parametrize(
    "reply",
    [
        google_reply(status=500, body={}),
        google_reply(status=302, body={}),
        google_reply(body={"jsonrpc": "2.0", "id": 1, "error": {"code": -1}}),
        google_reply(
            body={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "content": [{"type": "text", "text": "API disabled"}],
                    "isError": True,
                },
            }
        ),
        google_reply(body="x" * (4 * 1024 * 1024 + 1)),
    ],
)
async def test_google_failures_return_the_generic_error(reply):
    with patch("src.servers.google_cloud_cli.tools.requests.post") as post:
        post.return_value = reply
        status, body = await call(
            "gcloud_read", {"command": "gcloud run services list"}
        )
    assert status == 400
    assert "temporary-token" not in json.dumps(body)


async def test_unknown_tool_is_rejected():
    status, _ = await call(
        "run_gcloud_command", {"command": "gcloud run services list"}
    )
    assert status == 400


async def test_catalog_lists_read_tools_as_read_only():
    status, body = await call("__workflo_tools", {})
    assert status == 200
    tools = {tool["name"]: tool for tool in body["tools"]}
    assert set(tools) == {"gcloud_read", "bq_read", "gcloud_run"}
    assert tools["gcloud_read"]["annotations"]["readOnlyHint"] is True
    assert tools["bq_read"]["annotations"]["readOnlyHint"] is True
    assert tools["gcloud_run"]["annotations"]["destructiveHint"] is True


@pytest.mark.parametrize(
    "reply,expected",
    [
        (google_reply(body=command_result(stdout=PROJECT)), {"verified": True}),
        (
            google_reply(status=403, body={}),
            {"verified": False, "reason": "permission_denied"},
        ),
        (
            google_reply(
                body=command_result(
                    stdout="", stderr="PERMISSION_DENIED", exit_code="1"
                )
            ),
            {"verified": False, "reason": "permission_denied"},
        ),
    ],
)
async def test_check_is_a_bounded_read(reply, expected):
    with patch("src.servers.google_cloud_cli.tools.requests.post") as post:
        post.return_value = reply
        status, body = await call("__workflo_check", {})
    assert status == 200
    assert body == expected
    command = post.call_args.kwargs["json"]["params"]["arguments"]["command"]
    assert words(command)[:3] == ["gcloud", "projects", "describe"]


async def test_check_rejects_arguments():
    status, _ = await call("__workflo_check", {"command": "gcloud run deploy x"})
    assert status == 400


def test_package_is_never_registered_on_the_public_router():
    from pathlib import Path

    assert not (Path("src/servers/google_cloud_cli") / "main.py").exists()


@pytest.mark.parametrize(
    "command",
    [
        "gcloud projects delete demo-prod",
        "gcloud projects add-iam-policy-binding demo-prod --member=user:a@b.c "
        "--role=roles/owner",
        "gcloud projects set-iam-policy demo-prod policy.json",
        "gcloud pubsub topics publish projects/demo-prod/topics/t --message=x",
        "gcloud run services update api --vpc-connector="
        "projects/demo-prod/locations/us-central1/connectors/c",
        "gcloud organizations add-iam-policy-binding 123 --member=user:a@b.c",
        "gcloud resource-manager folders create --display-name=x",
        "gcloud iam roles create r --organization=123",
        "gcloud iam roles create r --folder=456",
    ],
)
def test_write_tool_cannot_target_another_project_or_the_organization(command):
    with pytest.raises(PolicyError):
        gcloud_command(command, PROJECT, write=True)


def test_write_tool_allows_the_connected_project_by_name():
    result = words(
        gcloud_command(
            f"gcloud projects add-iam-policy-binding {PROJECT} "
            "--member=user:a@b.c --role=roles/viewer",
            PROJECT,
            write=True,
        )
    )
    assert result[3] == PROJECT
    assert (
        words(
            gcloud_command(
                f"gcloud pubsub topics describe projects/{PROJECT}/topics/t",
                PROJECT,
                write=False,
            )
        )[4]
        == f"projects/{PROJECT}/topics/t"
    )


@pytest.mark.parametrize(
    "command",
    [
        "bq ls demo-prod:dataset",
        "bq show demo-prod:dataset.table",
        "bq head --max_rows=5 demo-prod:dataset.table",
        "bq show example.com:demo-prod:dataset",
    ],
)
def test_bq_cannot_read_another_project(command):
    with pytest.raises(PolicyError, match="connected project"):
        bq_command(command, PROJECT)


@pytest.mark.parametrize(
    "command",
    [f"bq ls {PROJECT}:dataset", f"bq show {PROJECT}:dataset.table", "bq show ds.t"],
)
def test_bq_accepts_the_connected_project_prefix(command):
    assert words(bq_command(command, PROJECT))[1] == f"--project_id={PROJECT}"

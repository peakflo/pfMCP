"""Google Cloud CLI tools for the private Google worker.

Loopback only. This package has no main.py, so the public router never
registers it. The parent worker supplies a short-lived access token for the
customer's service account and fixes the project.
"""

import json

import requests
from mcp.types import Tool, ToolAnnotations

from src.servers.google_cloud_cli.policy import bq_command, gcloud_command
from src.servers.google_cloud_cli.storage import (
    GoogleAccessDenied,
    enabled as storage_enabled,
    tool_definition as gcs_definition,
)

CLOUDCLI_URL = "https://cloudcli.googleapis.com/mcp"
PROTOCOL_VERSION = "2025-06-18"
# The parent worker waits 55 seconds for this sidecar.
TIMEOUT_SECONDS = 50
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_STREAM_CHARS = 200_000

READ_TOOLS = ("gcloud_read", "bq_read", "gcs_read_object")
WRITE_TOOLS = ("gcloud_run",)

_command = {
    "type": "string",
    "description": "The full command line as one string.",
}


def tool_definitions() -> list[Tool]:
    tools = _all_tool_definitions()
    if storage_enabled():
        return tools
    return [tool for tool in tools if tool.name != "gcs_read_object"]


def _all_tool_definitions() -> list[Tool]:
    return [
        Tool(
            name="gcloud_read",
            description=(
                "Run a read-only gcloud command in the connected Google Cloud "
                "project: list, describe, read, ls or get-iam-policy, for "
                "example `gcloud run services list` or `gcloud logging read "
                '"severity>=ERROR" --limit=50`. Write flags as --flag=value. '
                "The connection sets --project; output is JSON unless you pass "
                "--format. Pipes and chaining are not supported."
            ),
            inputSchema={
                "type": "object",
                "properties": {"command": _command},
                "required": ["command"],
                "additionalProperties": False,
            },
            annotations=ToolAnnotations(
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=False,
            ),
        ),
        Tool(
            name="bq_read",
            description=(
                "Run a read-only bq command in the connected project: ls, show, "
                "head (at most 100 rows) or query --dry_run. Write flags as "
                "--flag=value and pass --location for regional datasets."
            ),
            inputSchema={
                "type": "object",
                "properties": {"command": _command},
                "required": ["command"],
                "additionalProperties": False,
            },
            annotations=ToolAnnotations(
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=False,
            ),
        ),
        gcs_definition(),
        Tool(
            name="gcloud_run",
            description=(
                "Run a gcloud command that can create, change or delete "
                "resources in the connected project. Use gcloud_read for "
                "reads. Pass --async for long operations. Credential, SSH and "
                "configuration commands are not allowed."
            ),
            inputSchema={
                "type": "object",
                "properties": {"command": _command},
                "required": ["command"],
                "additionalProperties": False,
            },
            annotations=ToolAnnotations(
                readOnlyHint=False,
                destructiveHint=True,
                idempotentHint=False,
                openWorldHint=False,
            ),
        ),
    ]


def build_call(tool: str, arguments: dict, project: str) -> tuple[str, dict]:
    """Return the Google tool name and arguments. Raises PolicyError."""
    command = arguments.get("command")
    if set(arguments) - {"command"}:
        raise ValueError("Unexpected arguments")
    if tool == "gcloud_read":
        return "run_gcloud_command", {
            "project": f"projects/{project}",
            "command": gcloud_command(command, project, write=False),
        }
    if tool == "gcloud_run":
        return "run_gcloud_command", {
            "project": f"projects/{project}",
            "command": gcloud_command(command, project, write=True),
        }
    if tool == "bq_read":
        return "run_bq_command", {
            "project": f"projects/{project}",
            "command": bq_command(command, project),
        }
    raise ValueError("Unknown tool")


def _read_body(response: requests.Response) -> str:
    chunks = []
    size = 0
    for chunk in response.iter_content(65536):
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise ValueError("Google response too large")
        chunks.append(chunk)
    return b"".join(chunks).decode("utf-8")


def _json_rpc_message(body: str, content_type: str) -> dict:
    if content_type.startswith("text/event-stream"):
        data = [
            line[5:].strip() for line in body.splitlines() if line.startswith("data:")
        ]
        if not data:
            raise ValueError("Empty event stream")
        return json.loads(data[-1])
    return json.loads(body)


def _clip(value: object) -> object:
    if isinstance(value, str) and len(value) > MAX_STREAM_CHARS:
        return value[:MAX_STREAM_CHARS] + "\n[output truncated]"
    return value


def call_cloudcli(token: str, name: str, arguments: dict) -> dict:
    """Call Google's Cloud CLI MCP server. Returns stdout, stderr, exitCode."""
    response = requests.post(
        CLOUDCLI_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        allow_redirects=False,
        timeout=TIMEOUT_SECONDS,
        stream=True,
    )
    with response:
        if response.status_code in (401, 403):
            raise GoogleAccessDenied()
        if response.status_code != 200:
            raise ValueError(f"Cloud CLI MCP returned HTTP {response.status_code}")
        message = _json_rpc_message(
            _read_body(response), response.headers.get("Content-Type", "")
        )
    if "error" in message or not isinstance(message.get("result"), dict):
        raise ValueError("Cloud CLI MCP returned an error")
    result = message["result"]
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and isinstance(structured.get("response"), dict):
        output = structured["response"]
    else:
        content = result.get("content") or []
        text = (
            content[0].get("text") if content and isinstance(content[0], dict) else None
        )
        if not isinstance(text, str):
            raise ValueError("Cloud CLI MCP returned no output")
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("response"), dict):
            output = parsed["response"]
        elif result.get("isError"):
            # A Google tool error without a command result, for example a
            # disabled API or a missing mcp.tools.call permission.
            raise ValueError("Cloud CLI MCP rejected the call")
        else:
            output = {"stdout": text, "stderr": "", "exitCode": "0"}
    return {
        "exitCode": str(output.get("exitCode", "0")),
        "stdout": _clip(output.get("stdout", "")),
        "stderr": _clip(output.get("stderr", "")),
    }


def check_access(token: str, project: str) -> bool:
    """A bounded read that proves the account can run commands here."""
    try:
        output = call_cloudcli(
            token,
            "run_gcloud_command",
            {
                "project": f"projects/{project}",
                "command": gcloud_command(
                    f"gcloud projects describe {project} --format='value(projectId)'",
                    project,
                    write=False,
                ),
            },
        )
    except GoogleAccessDenied:
        return False
    if output["exitCode"] == "0":
        return True
    if "PERMISSION_DENIED" in output["stderr"] or "403" in output["stderr"]:
        return False
    raise ValueError("Cloud CLI check failed")

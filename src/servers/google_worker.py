"""Local tool adapter for the dedicated Google Cloud worker.

Run as a loopback-only sidecar. Never register this app in the public MCP
router. The parent checks the signed job, issues the target access token and
fixes the project and tool. The adapter has no user credential lookup.
"""

from contextlib import closing
import asyncio
import json
import os
import re
import sys

import requests
from aiohttp import web
from google.api_core.exceptions import PermissionDenied
from google.cloud import firestore
from google.oauth2.credentials import Credentials
from mcp.types import CallToolRequest, CallToolRequestParams, ListToolsRequest

from src.servers.bigquery.main import _execute, create_server as bigquery_server
from src.servers.google_cloud_cli import tools as cloud_cli
from src.servers.google_cloud_cli import storage as cloud_storage
from src.servers.google_cloud_cli.policy import PolicyError
from src.servers.firestore.main import create_server


async def catalog(server) -> web.Response:
    listing = await server.dispatch(ListToolsRequest(method="tools/list"))
    return web.json_response(
        {
            "tools": [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in listing.tools
            ]
        }
    )


def access_denied() -> web.Response:
    # A completed probe can return a negative verdict. An HTTP failure,
    # including a 403 from the worker itself, is never a probe verdict.
    return web.json_response({"verified": False, "reason": "permission_denied"})


def bigquery_access_denied(error: ValueError) -> bool:
    # The existing BigQuery client chains the original HTTPError. Quota
    # failures can also be 403, so require Google's specific access reason.
    cause = error.__cause__
    if not isinstance(cause, requests.HTTPError):
        return False
    response = cause.response
    if response is None or response.status_code != 403:
        return False
    return any(
        item.get("reason") == "accessDenied"
        for item in response.json()["error"]["errors"]
    )


async def execute(request: web.Request) -> web.Response:
    """Run one existing tool with credentials scoped to this call."""
    authorization = request.headers.get("Authorization", "")
    if not re.fullmatch(r"Bearer [A-Za-z0-9._~+/=-]+", authorization):
        raise web.HTTPUnauthorized()
    token = authorization.removeprefix("Bearer ")
    try:
        job = await request.json()
        project = job["projectId"]
        tool = job["tool"]
        args = job["arguments"]
        if not isinstance(args, dict) or not re.fullmatch(
            r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project
        ):
            raise ValueError()
        # Internal operations use the same authenticated loopback transport.
        # Never advertise these as customer tools or accept a probe destination.
        if tool in ("__workflo_tools", "__workflo_check") and args:
            raise ValueError()
        if job["service"] == "google-bigquery":
            if tool == "__workflo_tools":
                return await catalog(bigquery_server("worker"))
            if tool == "__workflo_check":
                try:
                    await asyncio.to_thread(
                        _execute,
                        token,
                        "list_datasets",
                        {"project_id": project, "max_results": 1},
                        {project},
                    )
                except ValueError as error:
                    if bigquery_access_denied(error):
                        return access_denied()
                    raise
                return web.json_response({"verified": True})
            # Preserve the existing dry run, reference checks and billing cap.
            result = await asyncio.to_thread(_execute, token, tool, args, {project})
            text = json.dumps(result)
        elif job["service"] == "google-cloud-cli":
            if tool == "__workflo_tools":
                return web.json_response(
                    {
                        "tools": [
                            item.model_dump(
                                mode="json", by_alias=True, exclude_none=True
                            )
                            for item in cloud_cli.tool_definitions()
                        ]
                    }
                )
            if tool == "__workflo_check":
                verified = await asyncio.to_thread(
                    cloud_cli.check_access, token, project
                )
                return (
                    web.json_response({"verified": True})
                    if verified
                    else access_denied()
                )
            if tool == "gcs_read_object" and not cloud_storage.enabled():
                # Off unless the operator of this process turns it on.
                raise ValueError()
            if tool == "gcs_read_object":
                # Content may be a file (PDF, image), so it is not forced
                # into one text part like the command tools below.
                try:
                    content = await asyncio.to_thread(
                        cloud_storage.read_object, token, args
                    )
                except (
                    cloud_storage.GoogleHttpError,
                    requests.RequestException,
                ) as error:
                    # Show Google's own reason. It holds no token: the
                    # helper redacts it. Log one line without arguments.
                    if isinstance(error, cloud_storage.GoogleHttpError):
                        status, reason, text = error.status, error.reason, error.text()
                        detail = error.message
                    else:
                        status, reason = 0, type(error).__name__
                        text = f"Google request failed: {reason}"
                        detail = ""
                    line = (
                        f"gcs_read_object google_error status={status} "
                        f"reason={reason} message={detail}"
                    ).replace(token, "[REDACTED]")
                    print(" ".join(line.split()), file=sys.stderr, flush=True)
                    content = [{"type": "text", "text": json.dumps({"error": text})}]
                except cloud_storage.UnexpectedReply:
                    content = [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {"error": cloud_storage.UNEXPECTED_REPLY_MESSAGE}
                            ),
                        }
                    ]
                except cloud_storage.StorageRefused as error:
                    content = [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {"rejected": True, "reason": str(error)}
                            ),
                        }
                    ]
                return web.json_response(
                    {
                        "isError": False,
                        "content": [
                            (
                                {
                                    **item,
                                    "text": item["text"].replace(token, "[REDACTED]"),
                                }
                                if item["type"] == "text"
                                else item
                            )
                            for item in content
                        ],
                    }
                )
            try:
                name, google_args = cloud_cli.build_call(tool, args, project)
            except PolicyError as error:
                # Our own rule refused the command. The reason contains no
                # credential and helps the agent correct the command.
                text = json.dumps({"rejected": True, "reason": str(error)})
            else:
                result = await asyncio.to_thread(
                    cloud_cli.call_cloudcli, token, name, google_args
                )
                text = json.dumps(result)
        elif job["service"] == "google-firestore":
            if (
                os.getenv("FIRESTORE_EMULATOR_HOST")
                or args.get("database", "(default)") != "(default)"
            ):
                raise ValueError()
            with closing(
                firestore.Client(project=project, credentials=Credentials(token=token))
            ) as client:
                server = create_server("worker", worker_client=client)
                if tool == "__workflo_tools":
                    return await catalog(server)
                if tool == "__workflo_check":
                    try:
                        await asyncio.to_thread(
                            lambda: next(
                                client.collections(retry=None, timeout=10), None
                            )
                        )
                    except PermissionDenied:
                        return access_denied()
                    return web.json_response({"verified": True})
                reply = await server.dispatch(
                    CallToolRequest(
                        params=CallToolRequestParams(name=tool, arguments=args)
                    )
                )
                if reply.is_error or not reply.content:
                    raise ValueError()
                text = reply.content[0].text
        else:
            raise ValueError()
    except Exception:
        # Client exceptions can contain the original request or response.
        return web.json_response(
            {
                "error": "Check the Google tool arguments and target account permissions."
            },
            status=400,
        )
    return web.json_response(
        {
            "isError": False,
            "content": [{"type": "text", "text": text.replace(token, "[REDACTED]")}],
        }
    )


def create_app() -> web.Application:
    """Only the parent worker can reach this loopback listener."""
    app = web.Application(client_max_size=2 * 1024 * 1024)
    app.router.add_post("/tool", execute)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="127.0.0.1", port=8091, access_log=None)

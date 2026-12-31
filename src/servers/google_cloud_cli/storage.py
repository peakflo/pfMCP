"""Read one Cloud Storage object through Google's Cloud Storage MCP server.

Loopback only, like the rest of this package. The parent worker supplies a
short-lived access token. The token decides what the caller can read: Google
checks IAM (`storage.objects.get`) on every call. This module does not know
which buckets a caller may use. A caller that needs an allowlist must check it
before it sends the job.
"""

import base64
import binascii
import json
import os
import re

import requests
from mcp.types import Tool, ToolAnnotations

STORAGE_MCP_URL = "https://storage.googleapis.com/storage/mcp"
PROTOCOL_VERSION = "2025-06-18"
# The parent worker waits 55 seconds for this sidecar.
TIMEOUT_SECONDS = 50
# Google refuses an object over 8 MiB with an OutOfRange error.
MAX_OBJECT_BYTES = 8 * 1024 * 1024
# Base64 grows the object by 4/3. Leave room for the JSON-RPC envelope.
MAX_RESPONSE_BYTES = (MAX_OBJECT_BYTES * 4 // 3) + 64 * 1024
MAX_TEXT_CHARS = 200_000
MAX_ERROR_CHARS = 300

READ_TOOLS = ("gcs_read_object",)
# The tool is off unless the operator of this process turns it on. A deployment
# that enables it should put its own bucket checks before the job.
ENABLED_ENV = "GCS_READ_OBJECT_ENABLED"


def enabled() -> bool:
    return os.environ.get(ENABLED_ENV, "").strip().lower() == "true"


_BUCKET = re.compile(r"[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]")
_GENERATION = re.compile(r"[1-9][0-9]{0,24}")
# Control characters, backslash and the characters that act as wildcards or
# URL syntax. A name with one of them is refused, not rewritten.
_BAD_OBJECT_CHARS = re.compile(r"[\x00-\x1f\x7f\\?#*\[\]]")
_BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})|%(?:2[eEfF]|5[cC]|25|3[fF]|23)")


class UnexpectedReply(ValueError):
    """Google's reply does not have the shape this tool expects."""


class StorageRefused(ValueError):
    """The request breaks a rule of this tool. The message is safe to show."""


def tool_definition() -> Tool:
    return Tool(
        name="gcs_read_object",
        description=(
            "Read one object from Cloud Storage, for example a PDF, an image "
            "or a text file. Give the bucket and the exact object name. "
            "Wildcards, '..' and empty names are refused. The object must be "
            "8 MiB or smaller. Text comes back as text. A PDF or an image "
            "comes back as file content with its media type."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "bucket": {"type": "string", "description": "Bucket name."},
                "object": {
                    "type": "string",
                    "description": "Exact object name, without gs:// or bucket.",
                },
                "generation": {
                    "type": "string",
                    "description": "Optional. Read this generation of the object.",
                },
            },
            "required": ["bucket", "object"],
            "additionalProperties": False,
        },
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        ),
    )


def validate(arguments: dict) -> dict:
    """Return clean arguments or raise StorageRefused."""
    if set(arguments) - {"bucket", "object", "generation"}:
        raise StorageRefused("Unexpected arguments")
    bucket = arguments.get("bucket")
    name = arguments.get("object")
    generation = arguments.get("generation")
    if (
        not isinstance(bucket, str)
        or not _BUCKET.fullmatch(bucket)
        or ".." in bucket
        or re.fullmatch(r"\d+\.\d+\.\d+\.\d+", bucket)
    ):
        raise StorageRefused("Invalid bucket name")
    if not isinstance(name, str) or not name:
        raise StorageRefused("The object name is empty")
    if (
        len(name.encode("utf-8")) > 1024
        or _BAD_OBJECT_CHARS.search(name)
        or _BAD_ESCAPE.search(name)
        or any(part in ("", ".", "..") for part in name.split("/"))
    ):
        raise StorageRefused(
            "Invalid object name. Wildcards, '..', empty path parts, control "
            "characters, backslashes, ? and # are not allowed."
        )
    if generation is not None and (
        not isinstance(generation, str) or not _GENERATION.fullmatch(generation)
    ):
        raise StorageRefused("The generation must be a number")
    return {"bucket": bucket, "object": name, "generation": generation}


def _read_body(response: requests.Response) -> str:
    chunks = []
    size = 0
    for chunk in response.iter_content(65536):
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise ValueError("Google response too large")
        chunks.append(chunk)
    return b"".join(chunks).decode("utf-8")


def _message(body: str, content_type: str) -> dict:
    if content_type.startswith("text/event-stream"):
        data = [
            line[5:].strip() for line in body.splitlines() if line.startswith("data:")
        ]
        if not data:
            raise ValueError("Empty event stream")
        return json.loads(data[-1])
    return json.loads(body)


def _blob_too_large(value: str) -> bool:
    return len(value) > MAX_OBJECT_BYTES * 4 // 3 + 4


def _clean(item: object) -> dict:
    """Keep only the fields a model client needs. Drop anything else."""
    if not isinstance(item, dict):
        raise UnexpectedReply("Storage MCP returned unexpected content")
    kind = item.get("type")
    if kind == "text" and isinstance(item.get("text"), str):
        text = item["text"]
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS] + "\n[output truncated]"
        return {"type": "text", "text": text}
    if kind == "image" and isinstance(item.get("data"), str):
        if _blob_too_large(item["data"]):
            raise ValueError("Storage MCP returned too much data")
        return {
            "type": "image",
            "data": item["data"],
            "mimeType": str(item.get("mimeType") or "application/octet-stream"),
        }
    resource = item.get("resource")
    if kind == "resource" and isinstance(resource, dict):
        if not isinstance(resource.get("mimeType"), str) or not resource["mimeType"]:
            raise UnexpectedReply("Storage MCP returned a resource without mimeType")
        clean = {
            "uri": str(resource.get("uri") or ""),
            "mimeType": resource["mimeType"],
        }
        if isinstance(resource.get("blob"), str):
            if _blob_too_large(resource["blob"]):
                raise ValueError("Storage MCP returned too much data")
            try:
                base64.b64decode(resource["blob"], validate=True)
            except (binascii.Error, ValueError) as error:
                raise UnexpectedReply("Storage MCP returned a bad blob") from error
            clean["blob"] = resource["blob"]
        elif isinstance(resource.get("text"), str):
            clean["text"] = resource["text"][:MAX_TEXT_CHARS]
        else:
            raise UnexpectedReply("Storage MCP returned unexpected content")
        return {"type": "resource", "resource": clean}
    raise UnexpectedReply("Storage MCP returned unexpected content")


def _tool_error(text: str) -> dict:
    lowered = text.lower()
    if "past the valid range" in lowered or "out of range" in lowered:
        reason = "The object is larger than 8 MiB. This tool cannot read it."
    else:
        reason = text[:MAX_ERROR_CHARS]
    return {"type": "text", "text": json.dumps({"error": reason})}


UNEXPECTED_REPLY_MESSAGE = (
    "Google's Cloud Storage MCP server returned a reply in an unexpected "
    "format. Expected a resource with a base64 blob and a mimeType, an image, "
    "or text. Report this problem to the operator of this server."
)


MAX_ERROR_BODY_BYTES = 4096


class GoogleHttpError(Exception):
    """Google answered with an HTTP error. Fields are safe to show."""

    def __init__(self, status: int = 0, reason: str = "", message: str = ""):
        super().__init__(f"Google HTTP {status}")
        self.status = status
        self.reason = reason
        self.message = message

    def text(self) -> str:
        head = f"Google HTTP {self.status}"
        if self.reason:
            head += f" {self.reason}"
        return f"{head}: {self.message}" if self.message else head


class GoogleAccessDenied(GoogleHttpError):
    """Google rejected the credential or the caller lacks MCP access (401/403)."""


def _error_fields(response: requests.Response, token: str) -> tuple[str, str]:
    """Read at most 4 KB of an error body. Return (reason, message)."""
    raw = b""
    try:
        for chunk in response.iter_content(1024):
            raw += chunk
            if len(raw) >= MAX_ERROR_BODY_BYTES:
                break
        message = json.loads(raw[:MAX_ERROR_BODY_BYTES].decode("utf-8", "replace"))
    except (ValueError, requests.RequestException):
        return "", ""
    error = message.get("error") if isinstance(message, dict) else None
    if not isinstance(error, dict):
        return "", ""
    reason = error.get("status")
    text = error.get("message")
    reason = reason if isinstance(reason, str) else ""
    text = text if isinstance(text, str) else ""
    if token:
        text = text.replace(token, "[REDACTED]")
    return reason[:60], text.replace("\n", " ")[:MAX_ERROR_CHARS]


def read_object(token: str, arguments: dict) -> list[dict]:
    """Return MCP content items for one object. Raises StorageRefused."""
    clean = validate(arguments)
    google_args = {"bucketName": clean["bucket"], "objectName": clean["object"]}
    if clean["generation"]:
        google_args["generation"] = clean["generation"]
    response = requests.post(
        STORAGE_MCP_URL,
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
            "params": {"name": "read_object", "arguments": google_args},
        },
        allow_redirects=False,
        timeout=TIMEOUT_SECONDS,
        stream=True,
    )
    with response:
        if response.status_code != 200:
            reason, text = _error_fields(response, token)
            error = (
                GoogleAccessDenied
                if response.status_code in (401, 403)
                else GoogleHttpError
            )
            raise error(response.status_code, reason, text)
        message = _message(
            _read_body(response), response.headers.get("Content-Type", "")
        )
    result = message.get("result")
    if "error" in message or not isinstance(result, dict):
        raise UnexpectedReply("Storage MCP returned an error")
    content = result.get("content")
    if not isinstance(content, list) or not content:
        raise UnexpectedReply("Storage MCP returned no output")
    if result.get("isError"):
        first = content[0] if isinstance(content[0], dict) else {}
        return [_tool_error(str(first.get("text") or ""))]
    return [_clean(item) for item in content[:4]]

"""gcs_read_object on the private worker, with a fake Google Storage MCP server."""

import base64
import json
from unittest.mock import MagicMock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from src.servers.google_cloud_cli import storage
from src.servers.google_worker import create_app


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("GCS_READ_OBJECT_ENABLED", "true")


PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
URI = "gs://invoices/2025/a b.pdf#1750392438057004"


def google_reply(status=200, body=None, content_type="application/json"):
    response = MagicMock()
    response.status_code = status
    response.headers = {"Content-Type": content_type}
    raw = body if isinstance(body, str) else json.dumps(body or {})
    response.iter_content.return_value = [raw.encode()]
    response.__enter__.return_value = response
    return response


def rpc(content, is_error=False):
    result = {"content": content}
    if is_error:
        result["isError"] = True
    return {"jsonrpc": "2.0", "id": 1, "result": result}


def pdf_blob(raw=PDF, mime="application/pdf"):
    return {
        "type": "resource",
        "resource": {
            "uri": URI,
            "mimeType": mime,
            "blob": base64.b64encode(raw).decode(),
        },
    }


async def call(arguments, token="temporary-token"):
    async with TestClient(TestServer(create_app())) as client:
        response = await client.post(
            "/tool",
            json={
                "service": "google-cloud-cli",
                "tool": "gcs_read_object",
                "projectId": "demo-stage",
                "arguments": arguments,
            },
            headers={"Authorization": "Bearer " + token},
        )
        return response.status, await response.json()


ARGS = {"bucket": "invoices", "object": "2025/a b.pdf"}


async def test_pdf_comes_back_as_a_resource_with_its_media_type():
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(body=rpc([pdf_blob()]))
        status, body = await call({**ARGS, "generation": "1750392438057004"})
    assert status == 200
    assert body["isError"] is False
    resource = body["content"][0]["resource"]
    assert resource["mimeType"] == "application/pdf"
    assert base64.b64decode(resource["blob"]) == PDF
    kwargs = post.call_args.kwargs
    assert post.call_args.args[0] == "https://storage.googleapis.com/storage/mcp"
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"]["Authorization"] == "Bearer temporary-token"
    assert kwargs["json"]["params"] == {
        "name": "read_object",
        "arguments": {
            "bucketName": "invoices",
            "objectName": "2025/a b.pdf",
            "generation": "1750392438057004",
        },
    }


async def test_generation_is_left_out_when_not_given():
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(body=rpc([pdf_blob()]))
        await call(ARGS)
    assert "generation" not in post.call_args.kwargs["json"]["params"]["arguments"]


async def test_text_is_returned_as_text_and_the_token_is_redacted():
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(
            body=rpc([{"type": "text", "text": "hello temporary-token"}])
        )
        status, body = await call({"bucket": "invoices", "object": "a.txt"})
    assert status == 200
    assert body["content"] == [{"type": "text", "text": "hello [REDACTED]"}]


async def test_image_content_is_kept():
    image = {"type": "image", "data": "aGk=", "mimeType": "image/png"}
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(body=rpc([image]))
        _, body = await call({"bucket": "invoices", "object": "a.png"})
    assert body["content"] == [image]


async def test_event_stream_reply_is_supported():
    stream = "event: message\ndata: " + json.dumps(rpc([pdf_blob()])) + "\n\n"
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(body=stream, content_type="text/event-stream")
        _, body = await call(ARGS)
    assert body["content"][0]["resource"]["mimeType"] == "application/pdf"


async def test_object_over_the_google_limit_gives_a_clear_error():
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(
            body=rpc(
                [
                    {
                        "type": "text",
                        "text": "Operation was attempted past the valid range.",
                    }
                ],
                is_error=True,
            )
        )
        status, body = await call(ARGS)
    assert status == 200
    assert body["isError"] is False
    assert json.loads(body["content"][0]["text"]) == {
        "error": "The object is larger than 8 MiB. This tool cannot read it."
    }


async def test_missing_object_message_is_returned_to_the_agent():
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(
            body=rpc(
                [{"type": "text", "text": "No such object: invoices/x.pdf"}],
                is_error=True,
            )
        )
        _, body = await call(ARGS)
    assert json.loads(body["content"][0]["text"]) == {
        "error": "No such object: invoices/x.pdf"
    }


async def test_blob_over_the_size_cap_is_refused_not_forwarded():
    huge = "A" * (storage.MAX_OBJECT_BYTES * 4 // 3 + 100)
    item = {
        "type": "resource",
        "resource": {"uri": URI, "mimeType": "application/pdf", "blob": huge},
    }
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(body=rpc([item]))
        status, body = await call(ARGS)
    assert status == 400
    assert "blob" not in json.dumps(body)


async def test_oversized_google_response_is_refused():
    response = google_reply()
    response.iter_content.return_value = [b"x" * 65536] * (
        storage.MAX_RESPONSE_BYTES // 65536 + 2
    )
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = response
        status, _ = await call(ARGS)
    assert status == 400


@pytest.mark.parametrize("code", [401, 403, 500])
async def test_google_http_failures_return_the_generic_error(code):
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(status=code, body={})
        status, body = await call(ARGS)
    assert status == 400
    assert "Check the Google tool arguments" in body["error"]


async def test_unknown_content_type_from_google_gives_a_clear_error():
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(body=rpc([{"type": "audio", "data": "aGk="}]))
        status, body = await call(ARGS)
    assert status == 200
    assert "unexpected format" in json.loads(body["content"][0]["text"])["error"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"bucket": "invoices", "object": ""},
        {"bucket": "invoices", "object": "dir/*.pdf"},
        {"bucket": "invoices", "object": "dir/**"},
        {"bucket": "invoices", "object": "a/../b.pdf"},
        {"bucket": "invoices", "object": "../b.pdf"},
        {"bucket": "invoices", "object": "a//b.pdf"},
        {"bucket": "invoices", "object": "/a.pdf"},
        {"bucket": "invoices", "object": "a?b.pdf"},
        {"bucket": "invoices", "object": "a#b.pdf"},
        {"bucket": "invoices", "object": "a\\b.pdf"},
        {"bucket": "invoices", "object": "a\nb.pdf"},
        {"bucket": "invoices", "object": "a%2e%2e/b.pdf"},
        {"bucket": "invoices", "object": "x" * 1025},
        {"bucket": "invoices", "object": None},
        {"bucket": "", "object": "a.pdf"},
        {"bucket": "*", "object": "a.pdf"},
        {"bucket": "Invoices", "object": "a.pdf"},
        {"bucket": "a..b", "object": "a.pdf"},
        {"bucket": "1.2.3.4", "object": "a.pdf"},
        {"bucket": "invoices/other", "object": "a.pdf"},
        {"bucket": "gs://invoices", "object": "a.pdf"},
        {"object": "a.pdf"},
        {"bucket": "invoices", "object": "a.pdf", "generation": "latest"},
        {"bucket": "invoices", "object": "a.pdf", "generation": "0"},
        {"bucket": "invoices", "object": "a.pdf", "generation": 5},
        {"bucket": "invoices", "object": "a.pdf", "readLimit": "10"},
        {"bucket": "invoices", "object": "a.pdf", "project": "other"},
    ],
)
async def test_bad_names_and_arguments_are_refused_before_google(arguments):
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        status, body = await call(arguments)
    post.assert_not_called()
    assert status == 200
    output = json.loads(body["content"][0]["text"])
    assert output["rejected"] is True
    assert output["reason"]


def test_valid_names_pass():
    clean = storage.validate(
        {"bucket": "hitl_input_ap_prod", "object": "in/2025/Bill (1).pdf"}
    )
    assert clean == {
        "bucket": "hitl_input_ap_prod",
        "object": "in/2025/Bill (1).pdf",
        "generation": None,
    }


def test_the_tool_is_a_read_tool():
    from src.servers.google_cloud_cli import tools

    assert "gcs_read_object" in tools.READ_TOOLS
    assert "gcs_read_object" not in tools.WRITE_TOOLS


async def test_tool_is_off_by_default_and_calls_are_refused(monkeypatch):
    monkeypatch.delenv("GCS_READ_OBJECT_ENABLED", raising=False)
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        status, body = await call(ARGS)
    post.assert_not_called()
    assert status == 400
    assert "content" not in body


@pytest.mark.parametrize(
    "content",
    [
        # A resource without a mimeType
        [{"type": "resource", "resource": {"uri": URI, "blob": "aGk="}}],
        # A blob that is not base64
        [
            {
                "type": "resource",
                "resource": {"uri": URI, "mimeType": "application/pdf", "blob": "%%%"},
            }
        ],
        # A resource with neither blob nor text
        [{"type": "resource", "resource": {"uri": URI, "mimeType": "x/y"}}],
        # Content that is not a list of objects
        ["text"],
        # An image without data
        [{"type": "image", "mimeType": "image/png"}],
    ],
)
async def test_unexpected_reply_shape_gives_a_clear_error(content):
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(body=rpc(content))
        status, body = await call(ARGS)
    assert status == 200
    output = json.loads(body["content"][0]["text"])
    assert "unexpected format" in output["error"]
    assert "blob" in output["error"] and "mimeType" in output["error"]


@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "2.0", "id": 1, "result": "nope"},
        {"jsonrpc": "2.0", "id": 1, "result": {"content": "nope"}},
        {"jsonrpc": "2.0", "id": 1, "result": {"content": []}},
        {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "x"}},
    ],
)
async def test_unexpected_envelope_gives_a_clear_error(message):
    with patch("src.servers.google_cloud_cli.storage.requests.post") as post:
        post.return_value = google_reply(body=message)
        status, body = await call(ARGS)
    assert status == 200
    assert "unexpected format" in json.loads(body["content"][0]["text"])["error"]

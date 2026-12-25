"""Local worker integration tests with fake Google responses."""

import json
from unittest.mock import Mock, patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

from src.servers.google_worker import create_app


async def call(service, tool, arguments, token="temporary-token"):
    async with TestClient(TestServer(create_app())) as client:
        response = await client.post(
            "/tool",
            json={
                "service": service,
                "tool": tool,
                "projectId": "demo-stage",
                "arguments": arguments,
            },
            headers={"Authorization": "Bearer " + token},
        )
        await response.read()
        return response


async def test_firestore_uses_injected_identity_and_original_tool(monkeypatch):
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    with patch("src.servers.google_worker.firestore.Client") as client, patch(
        "src.servers.firestore.main.get_credentials"
    ) as oauth:
        doc = client.return_value.document.return_value.get.return_value
        doc.exists = True
        doc.id = "42"
        doc.to_dict.return_value = {"name": "sample"}
        response = await call(
            "google-firestore", "get_document", {"document_path": "orders/42"}
        )
        assert response.status == 200
        assert json.loads((await response.json())["content"][0]["text"]) == {
            "name": "sample",
            "_id": "42",
        }
        assert client.call_args.kwargs["project"] == "demo-stage"
        assert client.call_args.kwargs["credentials"].token == "temporary-token"
        oauth.assert_not_called()


async def test_bigquery_preserves_project_boundary_and_never_returns_credentials():
    with patch("src.servers.bigquery.main.requests.request") as request:
        denied = await call(
            "google-bigquery", "list_datasets", {"project_id": "demo-prod"}
        )
        assert denied.status == 400
        request.assert_not_called()
        request.return_value = Mock()
        request.return_value.json.return_value = {
            "datasets": [],
            "echo": "temporary-token",
        }
        response = await call(
            "google-bigquery", "list_datasets", {"project_id": "demo-stage"}
        )
        assert response.status == 200
        assert "temporary-token" not in await response.text()
        assert request.call_args.kwargs["allow_redirects"] is False
        assert (
            request.call_args.kwargs["headers"]["Authorization"]
            == "Bearer temporary-token"
        )


@pytest.mark.parametrize(
    "service,tool,arguments,token,status",
    [
        ("other", "get_document", {}, "test", 400),
        ("google-firestore", "get_document", {"database": "other"}, "test", 400),
        ("google-firestore", "get_document", {}, "", 401),
    ],
)
async def test_invalid_requests(service, tool, arguments, token, status):
    assert (await call(service, tool, arguments, token)).status == status


@pytest.mark.parametrize(
    "service,expected",
    [("google-firestore", "get_document"), ("google-bigquery", "run_query")],
)
async def test_discovery_uses_real_schemas_without_nango(service, expected):
    with patch("src.servers.firestore.main.get_credentials") as oauth, patch(
        "src.servers.bigquery.main.create_auth_client"
    ) as client:
        response = await call(service, "__workflo_tools", {})
        assert response.status == 200
        tools = (await response.json())["tools"]
        tool = next(t for t in tools if t["name"] == expected)
        assert tool["inputSchema"]["type"] == "object"
        assert not any(t["name"].startswith("__") for t in tools)
        oauth.assert_not_called()
        client.assert_not_called()


async def test_check_reads_only_selected_project_and_returns_no_data(monkeypatch):
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    with patch("src.servers.google_worker.firestore.Client") as client, patch(
        "src.servers.google_worker._execute"
    ) as run:
        response = await call("google-firestore", "__workflo_check", {})
        client.return_value.collections.assert_called_once_with(page_size=1)
        assert await response.json() == {"verified": True}
        response = await call("google-bigquery", "__workflo_check", {})
        run.assert_called_once_with(
            "temporary-token",
            "list_datasets",
            {"project_id": "demo-stage", "max_results": 1},
            {"demo-stage"},
        )
        assert await response.json() == {"verified": True}
        run.side_effect = ValueError("temporary-token")
        denied = await call("google-bigquery", "__workflo_check", {})
        assert denied.status == 400
        assert "temporary-token" not in await denied.text()

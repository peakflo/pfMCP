"""Exercise Firestore policy, schema validation and error flags via MCP dispatch."""

import hashlib
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from google.api_core import exceptions
from mcp import types

from src.servers.firestore import main

KEY = "synthetic-test-key"
PATH = "tenants/one/users/ada"
VERSION = datetime(2026, 1, 1, tzinfo=timezone.utc)
CREATE = {
    "collection_path": "tenants/one/users",
    "document_id": "ada",
    "document_data": {"profile": {"city": "Oslo", "language": "en"}},
}
UPDATE = {
    "document_path": PATH,
    "document_data": {"profile.city": "Rome"},
    "expected_update_time": VERSION.isoformat(),
}
READS = {"query_collection", "list_collections", "get_document"}


def grant(monkeypatch, path=PATH, **permissions):
    policy = {
        "connection_id": "writer",
        "project_id": "demo-test",
        "api_key_sha256": hashlib.sha256(KEY.encode()).hexdigest(),
        "documents": {path: permissions},
    }
    monkeypatch.setenv("FIRESTORE_WRITE_POLICY", json.dumps(policy))


async def names(server):
    result = await server.dispatch(types.ListToolsRequest(method="tools/list"))
    return {tool.name for tool in result.tools}


async def call(server, name, arguments):
    return await server.dispatch(
        types.CallToolRequest(
            method="tools/call",
            params=types.CallToolRequestParams(name=name, arguments=arguments),
        )
    )


@pytest.fixture
def server(monkeypatch):
    monkeypatch.delenv("FIRESTORE_WRITE_POLICY", raising=False)
    return main.create_server("writer", KEY)


@pytest.fixture
def factory(monkeypatch):
    client = Mock()
    ref = client.document.return_value
    ref.path = PATH
    ref.id = "ada"
    snapshot = ref.get.return_value
    snapshot.id = ref.id
    snapshot.exists = True
    snapshot.update_time = VERSION
    snapshot.to_dict.side_effect = lambda: CREATE["document_data"].copy()
    factory = AsyncMock(return_value=client)
    monkeypatch.setattr(main, "create_firestore_client", factory)
    return factory


@pytest.mark.parametrize("policy", [None, "bad json", '{"enabled":true}'])
async def test_read_only_by_default(server, factory, monkeypatch, policy):
    if policy:
        monkeypatch.setenv("FIRESTORE_WRITE_POLICY", policy)
    assert await names(server) == READS
    for name, args in [
        ("create_document", CREATE),
        ("update_document", UPDATE),
        ("delete_document", {}),
        ("list_collections", {"use_emulator": True}),
        ("get_document", {"document_path": PATH, "database": "other"}),
    ]:
        assert (await call(server, name, args)).is_error
    factory.assert_not_awaited()


async def test_cached_tools_and_other_sessions_cannot_write(
    server, factory, monkeypatch
):
    grant(monkeypatch, allow_create=True)
    assert await names(server) == READS | {"create_document"}
    for user, key in [("reader", KEY), ("writer", "other"), ("writer", None)]:
        other = main.create_server(user, key)
        assert (await call(other, "create_document", CREATE)).is_error
        assert await names(other) == READS
    grant(monkeypatch, update_fields=["profile.city"])
    assert (await call(server, "create_document", CREATE)).is_error
    assert await names(server) == READS | {"update_document"}
    monkeypatch.delenv("FIRESTORE_WRITE_POLICY")
    assert (await call(server, "update_document", UPDATE)).is_error
    factory.assert_not_awaited()


@pytest.mark.parametrize(
    "change",
    [
        {"document_id": None},
        {"document_id": "a/b/c"},
        {"document_id": ""},
        {"document_id": "other"},
        {"collection_path": "tenants/two/users"},
        {"database": "other"},
        {"use_emulator": True},
        {"document_data": {}},
        {"merge": False},
        {"project_id": "other"},
    ],
)
async def test_create_requires_exact_target(server, factory, monkeypatch, change):
    grant(monkeypatch, allow_create=True)
    args = {**CREATE, **change}
    if args["document_id"] is None:
        del args["document_id"]
    assert (await call(server, "create_document", args)).is_error
    factory.assert_not_awaited()


async def test_create_and_duplicate(server, factory, monkeypatch, caplog):
    grant(monkeypatch, allow_create=True)
    ref = factory.return_value.document.return_value
    assert not (await call(server, "create_document", CREATE)).is_error
    ref.create.assert_called_once_with(CREATE["document_data"])
    ref.create.side_effect = exceptions.AlreadyExists("private data")
    result = await call(server, "create_document", CREATE)
    assert result.is_error and result.content[0].text == "ALREADY_EXISTS"
    ref.get.assert_not_called()
    ref.set.assert_not_called()
    factory.return_value.collection.assert_not_called()
    assert "private data" not in caplog.text and "Oslo" not in caplog.text


@pytest.mark.parametrize(
    "change",
    [
        {"document_data": value}
        for value in [
            {},
            {"profile": {}},
            {"profile": {"city": "Rome"}},
            {"profile.city": []},
            {"profile.city": None},
            {"profile.city": {"_type": "reference", "_value": PATH}},
            {"profile.city": "Rome", "other": True},
            {"profile.language": "it"},
            {"profile..city": "Rome"},
            {"profile.`city`": "Rome"},
        ]
    ]
    + [{"expected_update_time": ""}, {"document_path": "users/other"}, {"merge": True}],
)
async def test_reject_unsafe_updates_before_access(
    server, factory, monkeypatch, change
):
    grant(monkeypatch, update_fields=["profile.city"])
    assert (await call(server, "update_document", {**UPDATE, **change})).is_error
    factory.assert_not_awaited()


@pytest.mark.parametrize(
    "old",
    [
        {},
        {"profile": "value"},
        {"profile": {}},
        *[{"profile": {"city": value}} for value in [None, 1, False, {}, []]],
    ],
)
async def test_require_existing_scalar_of_same_type(server, factory, monkeypatch, old):
    grant(monkeypatch, update_fields=["profile.city"])
    ref = factory.return_value.document.return_value
    ref.get.return_value.to_dict.side_effect = lambda: old
    result = await call(server, "update_document", UPDATE)
    assert result.is_error and result.content[0].text == "INVALID_ARGUMENT"
    ref.update.assert_not_called()


async def test_update_uses_version_from_read(server, factory, monkeypatch):
    grant(monkeypatch, update_fields=["profile.city"])
    client = factory.return_value
    read = await call(
        server, "get_document", {"document_path": PATH, "include_version": True}
    )
    data = json.loads(read.content[0].text)
    assert data["document"]["profile"]["language"] == "en"
    assert data["update_time"] == UPDATE["expected_update_time"]
    assert not (await call(server, "update_document", UPDATE)).is_error
    client.write_option.assert_called_once_with(last_update_time=VERSION)
    client.document.return_value.update.assert_called_once_with(
        {"profile.city": "Rome"}, option=client.write_option.return_value
    )


async def test_missing_stale_and_concurrent_update(server, factory, monkeypatch):
    grant(monkeypatch, update_fields=["profile.city"])
    ref = factory.return_value.document.return_value
    ref.get.return_value.exists = False
    result = await call(server, "update_document", UPDATE)
    assert result.is_error and result.content[0].text == "NOT_FOUND"
    ref.get.return_value.exists = True
    result = await call(
        server, "update_document", {**UPDATE, "expected_update_time": "stale"}
    )
    assert result.is_error and result.content[0].text == "FAILED_PRECONDITION"
    ref.update.assert_not_called()
    ref.update.side_effect = exceptions.FailedPrecondition("concurrent write")
    result = await call(server, "update_document", UPDATE)
    assert result.is_error and result.content[0].text == "FAILED_PRECONDITION"
    ref.update.assert_called_once()
    ref.set.assert_not_called()


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"projectId": "wrong"},
        {"projectId": "demo-test", "databaseId": "named"},
        {"projectId": "demo-test", "project_id": "wrong"},
    ],
)
async def test_no_project_fallback(server, monkeypatch, metadata):
    grant(monkeypatch, allow_create=True)
    monkeypatch.setattr(main, "get_credentials", AsyncMock())
    auth = Mock()
    auth.get_user_credentials.return_value = {"metadata": metadata}
    monkeypatch.setattr("src.auth.factory.create_auth_client", lambda **kwargs: auth)
    client = Mock()
    monkeypatch.setattr(main.firestore, "Client", client)
    result = await call(server, "create_document", CREATE)
    assert result.is_error and result.content[0].text == "PERMISSION_DENIED"
    client.assert_not_called()


async def test_read_tools_without_policy(server, factory):
    client = factory.return_value
    client.collections.return_value = [Mock(id="users")]
    client.collection.return_value.limit.return_value.stream.return_value = []
    for name, args, expected in [
        ("list_collections", {}, ["users"]),
        ("query_collection", {"collection_path": "users"}, []),
        (
            "get_document",
            {"document_path": PATH},
            {**CREATE["document_data"], "_id": "ada"},
        ),
    ]:
        result = await call(server, name, args)
        assert not result.is_error
        assert json.loads(result.content[0].text) == expected


async def test_unknown_write_failure_is_private(server, factory, monkeypatch, caplog):
    grant(monkeypatch, allow_create=True)
    factory.return_value.document.return_value.create.side_effect = RuntimeError(
        "private"
    )
    result = await call(server, "create_document", CREATE)
    assert result.is_error and result.content[0].text == "WRITE_FAILED"
    assert "private" not in caplog.text


async def test_emulator(server, monkeypatch):
    """Optional end-to-end test. Never connect to a configured cloud project."""
    import asyncio
    import os
    import re
    from uuid import uuid4

    from google.auth.credentials import AnonymousCredentials

    host = os.getenv("FIRESTORE_EMULATOR_HOST", "")
    if not re.fullmatch(r"127\.0\.0\.1:[0-9]+", host):
        pytest.skip("Requires a loopback Firestore emulator")

    # Use a unique collection and anonymous credentials, including in the handler.
    path = f"tests/{uuid4().hex}/users/ada"
    monkeypatch.setattr(
        main, "get_credentials", AsyncMock(return_value=AnonymousCredentials())
    )
    auth = Mock()
    auth.get_user_credentials.return_value = {"metadata": {"projectId": "demo-test"}}
    monkeypatch.setattr("src.auth.factory.create_auth_client", lambda **kwargs: auth)
    grant(monkeypatch, path=path, allow_create=True, update_fields=["profile.city"])
    create = {**CREATE, "collection_path": path.rsplit("/", 1)[0]}
    update = {**UPDATE, "document_path": path}

    async def read():
        result = await call(
            server, "get_document", {"document_path": path, "include_version": True}
        )
        assert not result.is_error
        return json.loads(result.content[0].text)

    result = await call(server, "update_document", update)
    assert result.is_error and result.content[0].text == "NOT_FOUND"
    results = await asyncio.gather(
        *(call(server, "create_document", create) for _ in range(2))
    )
    assert [r.content[0].text for r in results if r.is_error] == ["ALREADY_EXISTS"]
    before = await read()
    assert before["document"] == {**CREATE["document_data"], "_id": "ada"}
    update["expected_update_time"] = before["update_time"]
    assert not (await call(server, "update_document", update)).is_error
    after = await read()
    assert after["document"] == {
        "_id": "ada",
        "profile": {"city": "Rome", "language": "en"},
    }
    assert after["update_time"] != before["update_time"]
    stale = await call(server, "update_document", update)
    assert stale.is_error and stale.content[0].text == "FAILED_PRECONDITION"
    duplicate = await call(server, "create_document", create)
    assert duplicate.is_error and duplicate.content[0].text == "ALREADY_EXISTS"
    assert await read() == after

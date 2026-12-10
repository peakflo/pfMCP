import asyncio
import hashlib
import logging
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import requests

from src.auth import credential_errors
from src.auth.clients.NangoAuthClient import NangoAuthClient

SECRET = "SENTINEL_NANGO_SECRET_DO_NOT_LOG"
BEARER = "SENTINEL_BEARER_DO_NOT_LOG"
CLIENT_MODULE = "src.auth.clients.NangoAuthClient"


@pytest.fixture
def client(caplog):
    caplog.set_level(logging.DEBUG, logger="nango-auth-client")
    client = NangoAuthClient(secret_key=BEARER, host="https://nango.test")
    client._MAX_RETRIES = 1
    yield client
    credential_errors.clear_failure()


def invoke(client, operation, response=None, error=None):
    mock_args = {"return_value": response, "side_effect": error}
    if operation == "async_read":
        with patch(f"{CLIENT_MODULE}.httpx.AsyncClient") as http:
            http.return_value.__aenter__.return_value.get = AsyncMock(**mock_args)
            return asyncio.run(client.async_get_user_credentials("bigquery", "id"))
    method = "put" if operation == "save" else "get"
    with patch(f"{CLIENT_MODULE}.requests.{method}", **mock_args):
        if operation == "save":
            return client.save_user_credentials("bigquery", "id", {"token": SECRET})
        if operation == "config":
            with pytest.raises(ValueError) as raised:
                client.get_oauth_config("bigquery")
            if error:
                assert raised.value is error
            return
        return client.get_user_credentials("bigquery", "id")


@pytest.mark.parametrize(
    "operation,status",
    [
        ("read", 400),
        ("async_read", 400),
        ("read", 503),
        ("async_read", 503),
        ("config", 403),
        ("save", 403),
    ],
)
def test_http_error_logs_safe_metadata_only(client, caplog, operation, status):
    response = httpx.Response(
        status,
        json={
            "error": {"code": "invalid_credentials", "type": SECRET},
            "credentials": {"access_token": SECRET, "refresh_token": SECRET},
            "message": f"Bearer {BEARER}",
        },
        headers={"X-Request-Id": SECRET, "Authorization": f"Bearer {BEARER}"},
    )
    if operation != "async_read":
        sync_response = requests.Response()
        sync_response.status_code = status
        sync_response._content = response.content
        sync_response.headers.update(response.headers)
        response = sync_response
    assert invoke(client, operation, response=response) is None
    if status == 400 and operation == "read":
        assert credential_errors.last_failure() == (
            "bigquery",
            credential_errors.EXPIRED,
        )
    assert f"status={status}" in caplog.text
    assert "code=invalid_credentials" in caplog.text
    fingerprint = hashlib.sha256(SECRET.encode()).hexdigest()[:16]
    assert f"request_id_sha256={fingerprint}" in caplog.text
    assert SECRET not in caplog.text and BEARER not in caplog.text


@pytest.mark.parametrize(
    "body", [SECRET, f'["{SECRET}"]', "[" * 2000], ids=["text", "array", "deep"]
)
def test_unrecognized_body_logs_status_only(client, caplog, body):
    assert invoke(client, "read", response=httpx.Response(400, text=body)) is None
    assert "status=400" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    "operation,error_type",
    [
        ("read", requests.ConnectionError),
        ("async_read", httpx.ConnectError),
        ("read", ValueError),
        ("async_read", ValueError),
        ("config", ValueError),
        ("save", ValueError),
    ],
)
def test_exception_message_is_not_logged(client, caplog, operation, error_type):
    assert (
        invoke(client, operation, error=error_type(f"{SECRET}: Bearer {BEARER}"))
        is None
    )
    assert error_type.__name__ in caplog.text
    assert SECRET not in caplog.text and BEARER not in caplog.text

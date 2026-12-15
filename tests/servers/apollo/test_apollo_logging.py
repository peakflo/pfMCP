"""Offline tests: the Apollo server never logs the user's API key.

The key comes from the user's Nango connection. No network: the auth client
and the HTTP layer are replaced with fixed answers.
"""

import logging
from unittest.mock import MagicMock, patch

import mcp.types as types
import pytest

from src.servers.apollo import main as apollo_main

# Test values only. None of them is a real credential.
FAKE_KEY = "apollo_FAKE_KEY_5c1d9e7b3a2f4e6d8c0b1a29384756"
CONNECTION_ID = "conn-test-0001"
PERSON_EMAIL = "jane.doe@customer.example"

TOOL_CALLS = [
    ("enrich_person", {"email": PERSON_EMAIL}),
    (
        "create_contact",
        {"first_name": "Jane", "last_name": "Doe", "email": PERSON_EMAIL},
    ),
    ("list_account_stages", {}),
    ("people_search", {"q_keywords": PERSON_EMAIL}),
    (
        "create_task",
        {
            "user_id": "u1",
            "contact_ids": ["c1"],
            "priority": "high",
            "due_at": "2026-12-31T00:00:00Z",
            "type": "call",
            "status": "scheduled",
            "note": f"Call {PERSON_EMAIL}",
        },
    ),
]


def _auth_client():
    client = MagicMock()
    client.get_user_credentials.return_value = {"apiKey": FAKE_KEY}
    return client


def _response():
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"ok": True}
    response.text = '{"ok": true}'
    return response


def _logged(caplog):
    return "\n".join(record.getMessage() for record in caplog.records)


@pytest.fixture(autouse=True)
def _capture(caplog):
    caplog.set_level(logging.DEBUG)


async def test_credentials_are_not_logged(caplog):
    with patch.object(apollo_main, "create_auth_client", return_value=_auth_client()):
        api_key = await apollo_main.get_apollo_credentials(CONNECTION_ID)

    assert api_key == FAKE_KEY
    assert FAKE_KEY not in _logged(caplog)


@pytest.mark.parametrize("tool, arguments", TOOL_CALLS)
async def test_tool_call_sends_the_key_but_does_not_log_it(caplog, tool, arguments):
    server = apollo_main.create_server(CONNECTION_ID)
    handler = server._request_handlers["tools/call"].handler
    params = types.CallToolRequestParams(name=tool, arguments=arguments)

    with patch.object(
        apollo_main, "create_auth_client", return_value=_auth_client()
    ), patch.object(
        apollo_main.requests, "post", return_value=_response()
    ) as post, patch.object(
        apollo_main.requests, "get", return_value=_response()
    ) as get, patch.object(
        apollo_main.requests, "patch", return_value=_response()
    ), patch.object(
        apollo_main.requests, "put", return_value=_response()
    ):
        result = await handler(None, params)

    assert result.is_error is False, result.content

    calls = post.call_args_list + get.call_args_list
    # The request still carries the key.
    assert any(call.kwargs["headers"]["x-api-key"] == FAKE_KEY for call in calls)

    logged = _logged(caplog)
    assert FAKE_KEY not in logged
    assert "x-api-key" not in logged
    # The request body (personal data) is not logged either.
    assert "Data: " not in logged

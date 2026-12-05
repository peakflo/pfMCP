"""Offline tests for list_events time ranges, including past events."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from mcp import types

from src.servers.gcalendar import main as gcal


@pytest.fixture
def api():
    service = MagicMock()
    service.events.return_value.list.return_value.execute.return_value = {
        "items": [
            {
                "id": "evt1",
                "summary": "Past standup",
                "start": {"dateTime": "2026-11-03T09:00:00+07:00"},
                "end": {"dateTime": "2026-11-03T09:30:00+07:00"},
            }
        ]
    }
    with patch.object(gcal, "create_calendar_service", AsyncMock(return_value=service)):
        yield service


async def call(arguments):
    return await gcal.create_server("test", "key").dispatch(
        types.CallToolRequest(
            method="tools/call",
            params=types.CallToolRequestParams(name="list_events", arguments=arguments),
        )
    )


def list_kwargs(api):
    return api.events.return_value.list.call_args.kwargs


async def test_schema_exposes_range_inputs():
    result = await gcal.create_server("test").dispatch(
        types.ListToolsRequest(method="tools/list")
    )
    tool = next(t for t in result.tools if t.name == "list_events")
    props = tool.input_schema["properties"]
    assert {"start_date", "end_date", "timezone", "days"} <= set(props)


async def test_past_date_range_is_sent_to_google(api):
    result = await call(
        {
            "start_date": "2026-11-01",
            "end_date": "2026-11-05",
            "timezone": "Asia/Bangkok",
        }
    )
    assert not result.is_error
    kwargs = list_kwargs(api)
    # Bounds are sent in UTC; Bangkok midnight is 17:00 UTC the day before.
    assert kwargs["timeMin"] == "2026-10-31T17:00:00+00:00"
    # A date-only end_date includes the whole day.
    assert kwargs["timeMax"] == "2026-11-05T17:00:00+00:00"
    assert kwargs["singleEvents"] is True
    text = result.content[0].text
    assert "Found 1 events between" in text
    assert "Past standup" in text


async def test_only_start_date_uses_days(api):
    await call({"start_date": "2026-10-01 08:30", "days": 3})
    kwargs = list_kwargs(api)
    assert kwargs["timeMin"] == "2026-10-01T08:30:00+00:00"
    assert kwargs["timeMax"] == "2026-10-04T08:30:00+00:00"


async def test_only_end_date_looks_back(api):
    await call({"end_date": "2026-11-30T18:00:00Z", "days": 30})
    kwargs = list_kwargs(api)
    assert kwargs["timeMin"] == "2026-10-31T18:00:00+00:00"
    assert kwargs["timeMax"] == "2026-11-30T18:00:00+00:00"


async def test_default_still_looks_ahead_from_now(api):
    result = await call({})
    kwargs = list_kwargs(api)
    start = datetime.fromisoformat(kwargs["timeMin"])
    end = datetime.fromisoformat(kwargs["timeMax"])
    assert abs((start - datetime.now(timezone.utc)).total_seconds()) < 60
    assert (end - start).days == 7
    assert "in the next 7 days" in result.content[0].text


@pytest.mark.parametrize(
    "value, expected_utc",
    [
        # Rejected by datetime.fromisoformat on Python 3.10 (production).
        ("2026-11-01T09:00:00+0700", "2026-11-01T02:00:00+00:00"),
        ("2026-11-01T09:00:00.5Z", "2026-11-01T09:00:00.500000+00:00"),
        ("2026-11-01T09:00:00z", "2026-11-01T09:00:00+00:00"),
        ("2026-11-01t09:00-05:30", "2026-11-01T14:30:00+00:00"),
        ("2026-11-01T09:00:00.1234567+07:00", "2026-11-01T02:00:00.123456+00:00"),
    ],
)
async def test_iso_variants_parse_on_every_python(api, value, expected_utc):
    await call({"start_date": value, "days": 1})
    assert list_kwargs(api)["timeMin"] == expected_utc


async def test_historical_lmt_offset_is_sent_as_utc(api):
    # Asia/Bangkok in 1900 used LMT +06:42:04; RFC 3339 has no seconds in offsets.
    await call({"start_date": "1900-01-01", "timezone": "Asia/Bangkok", "days": 1})
    kwargs = list_kwargs(api)
    assert kwargs["timeMin"] == "1899-12-31T17:17:56+00:00"
    assert kwargs["timeMax"] == "1900-01-01T17:17:56+00:00"


@pytest.mark.parametrize("tz", ["+07:75", "+24:00", "+99:99", "-12:60"])
def test_out_of_range_offsets_are_rejected(tz):
    with pytest.raises(ValueError, match="Invalid timezone"):
        gcal._validate_timezone(tz)


@pytest.mark.parametrize(
    "arguments",
    [
        {"start_date": "2026-11-05", "end_date": "2026-11-01"},
        {"start_date": "01/11/2026"},
        {"start_date": "2026-13-01"},
        {"start_date": "2026-11-01T25:00"},
        {"start_date": "2026-11-01T09:00+07:75"},
        {"start_date": "2026-11-01", "timezone": "Mars/Base"},
        {"start_date": "2026-11-01", "timezone": "+07:75"},
        {"days": 0},
    ],
)
async def test_invalid_inputs_do_not_call_google(api, arguments):
    result = await call(arguments)
    assert result.content[0].text.startswith("Error executing tool list_events")
    api.events.return_value.list.assert_not_called()

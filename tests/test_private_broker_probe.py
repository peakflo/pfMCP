import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "private_broker_probe.py"


def load_probe():
    spec = importlib.util.spec_from_file_location("probe", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_wrong_runtime_stops_before_resolving():
    probe = load_probe()
    with patch.object(
        probe, "runtime_email", new_callable=AsyncMock, return_value="other@example.com"
    ), patch.object(
        probe.PeakfloCredentialBrokerClient,
        "resolve_system_of_record_credentials",
        new_callable=AsyncMock,
    ) as resolve:
        with pytest.raises(ValueError):
            await probe.run("resolve", "expected@example.com", "fixture", "xero")
    resolve.assert_not_called()


@pytest.mark.asyncio
async def test_success_reports_no_credentials():
    probe = load_probe()
    with patch.object(
        probe,
        "runtime_email",
        new_callable=AsyncMock,
        return_value="expected@example.com",
    ), patch.object(
        probe.PeakfloCredentialBrokerClient,
        "resolve_system_of_record_credentials",
        new_callable=AsyncMock,
        return_value={
            "sourceSystem": "xero",
            "accessToken": "sensitive-fixture",
            "providerTenantId": "fixture-provider",
        },
    ), patch.dict(
        "os.environ", {"PEAKFLO_CREDENTIAL_BROKER_URL": "https://broker.run.app"}
    ):
        result = await probe.run("resolve", "expected@example.com", "fixture", "xero")
    assert result == {"case": "resolve", "passed": True}
    assert "sensitive-fixture" not in str(result)

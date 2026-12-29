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
    with (
        patch.object(
            probe,
            "runtime_email",
            new_callable=AsyncMock,
            return_value="other@example.com",
        ),
        patch.object(
            probe.PeakfloCredentialBrokerClient,
            "resolve_system_of_record_credentials",
            new_callable=AsyncMock,
        ) as resolve,
    ):
        with pytest.raises(ValueError):
            await probe.run("resolve", "expected@example.com", "fixture", "xero")
    resolve.assert_not_called()


@pytest.mark.asyncio
async def test_success_reports_no_credentials():
    probe = load_probe()
    with (
        patch.object(
            probe,
            "runtime_email",
            new_callable=AsyncMock,
            return_value="expected@example.com",
        ),
        patch.object(
            probe.PeakfloCredentialBrokerClient,
            "resolve_system_of_record_credentials",
            new_callable=AsyncMock,
            return_value={
                "sourceSystem": "xero",
                "accessToken": "sensitive-fixture",
                "providerTenantId": "fixture-provider",
            },
        ),
        patch.dict(
            "os.environ", {"PEAKFLO_CREDENTIAL_BROKER_URL": "https://broker.run.app"}
        ),
    ):
        result = await probe.run("resolve", "expected@example.com", "fixture", "xero")
    assert result == {"case": "resolve", "passed": True}
    assert "sensitive-fixture" not in str(result)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,status",
    [
        ("anonymous", 403),
        ("unrelated", 403),
        ("wrong-audience", 401),
        ("unknown-path", 404),
    ],
)
async def test_denial_modes_do_not_dump_bodies(mode, status):
    import httpx

    probe = load_probe()
    response = httpx.Response(status, text="sensitive-denial-fixture")
    with (
        patch.object(
            probe,
            "runtime_email",
            new_callable=AsyncMock,
            return_value="expected@example.com",
        ),
        patch.object(
            probe, "_fetch_identity_token", return_value="sensitive-token-fixture"
        ) as token,
        patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock, return_value=response
        ) as post,
        patch.dict(
            "os.environ", {"PEAKFLO_CREDENTIAL_BROKER_URL": "https://broker.run.app"}
        ),
    ):
        result = await probe.run(mode, "expected@example.com", None, None)
    assert result == {"case": mode, "status": status, "passed": True}
    if mode == "anonymous":
        token.assert_not_called()
        assert post.call_args.kwargs["headers"] == {}
    else:
        token.assert_called_once_with(
            "https://wrong-audience.run.app"
            if mode == "wrong-audience"
            else "https://broker.run.app"
        )
        assert (
            post.call_args.kwargs["headers"]["X-Serverless-Authorization"]
            == "Bearer sensitive-token-fixture"
        )
    assert "sensitive" not in str(result)


def test_main_suppresses_exception_details(capsys):
    probe = load_probe()
    with (
        patch(
            "sys.argv",
            [
                "probe",
                "--mode",
                "resolve",
                "--expected-identity",
                "expected@example.com",
            ],
        ),
        patch.object(
            probe,
            "run",
            new_callable=AsyncMock,
            side_effect=RuntimeError("sensitive-fixture-body"),
        ),
        pytest.raises(SystemExit) as result,
    ):
        probe.main()
    assert result.value.code == 1
    output = capsys.readouterr()
    assert "sensitive" not in output.out + output.err
    assert "probe_failed" in output.out

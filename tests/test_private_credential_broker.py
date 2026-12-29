from unittest.mock import AsyncMock, patch

import httpx
import pytest

from servers.peakflo.credential_broker import PeakfloCredentialBrokerClient

BROKER_URL = "https://ap-credential-broker-123.us-central1.run.app"


@pytest.mark.asyncio
async def test_uses_private_service_origin_and_token(monkeypatch):
    monkeypatch.setenv("PEAKFLO_CREDENTIAL_BROKER_URL", BROKER_URL)
    monkeypatch.setenv("PEAKFLO_API_BASE_URL", "https://api.example.com/v1")
    response = httpx.Response(200, json={"credentials": {}})
    with (
        patch(
            "servers.peakflo.credential_broker._fetch_identity_token",
            return_value="id-token",
        ) as token,
        patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock, return_value=response
        ) as post,
    ):
        result = (
            await PeakfloCredentialBrokerClient().resolve_system_of_record_credentials(
                "tenant", "netsuite", "pfmcp:execute_suiteql"
            )
        )

    token.assert_called_once_with(BROKER_URL)
    post.assert_awaited_once_with(
        BROKER_URL + "/internal/credentials/system-of-record/resolve",
        json={
            "tenantId": "tenant",
            "sourceSystem": "netsuite",
            "purpose": "pfmcp:execute_suiteql",
        },
        headers={
            "Authorization": "Bearer id-token",
            "X-Serverless-Authorization": "Bearer id-token",
        },
        timeout=10.0,
    )
    assert result == {"credentials": {}}


def test_missing_private_url_never_uses_public_api(monkeypatch):
    monkeypatch.delenv("PEAKFLO_CREDENTIAL_BROKER_URL", raising=False)
    monkeypatch.setenv("PEAKFLO_API_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("PF_MCP_CREDENTIAL_BROKER_SECRET", "legacy")
    with pytest.raises(ValueError, match="PEAKFLO_CREDENTIAL_BROKER_URL"):
        PeakfloCredentialBrokerClient()


@pytest.mark.parametrize(
    "url", ["https://api.example.com", BROKER_URL + "/v1", "http://broker.run.app"]
)
def test_broker_requires_a_cloud_run_https_origin(monkeypatch, url):
    monkeypatch.setenv("PEAKFLO_CREDENTIAL_BROKER_URL", url)
    with pytest.raises(ValueError, match="Cloud Run"):
        PeakfloCredentialBrokerClient()


@pytest.mark.asyncio
async def test_failure_has_no_public_fallback_or_response_body(monkeypatch):
    monkeypatch.setenv("PEAKFLO_CREDENTIAL_BROKER_URL", BROKER_URL)
    response = httpx.Response(401, text="credential-material")
    with (
        patch(
            "servers.peakflo.credential_broker._fetch_identity_token",
            return_value="id-token",
        ),
        patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock, return_value=response
        ) as post,
        pytest.raises(ValueError, match=r"^Peakflo credential broker returned 401$"),
    ):
        await PeakfloCredentialBrokerClient().resolve_system_of_record_credentials(
            "tenant", "netsuite"
        )
    post.assert_awaited_once()

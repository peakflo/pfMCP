import asyncio
import logging
import os
from typing import Any, Dict

import httpx
from google.auth.compute_engine import IDTokenCredentials
from google.auth.transport.requests import Request

logger = logging.getLogger("peakflo-credential-broker")


def _fetch_identity_token(audience: str) -> str:
    request = Request()
    credentials = IDTokenCredentials(
        request, audience, use_metadata_identity_endpoint=True
    )
    credentials.refresh(request)
    return credentials.token


class PeakfloCredentialBrokerClient:
    """Resolve provider credentials through the existing AP API Gateway."""

    def __init__(self):
        base = os.environ.get("PEAKFLO_API_BASE_URL", "").rstrip("/")
        if not base:
            raise ValueError("PEAKFLO_API_BASE_URL is required")
        if base not in ("https://stage-api.peakflo.co/v1", "https://api.peakflo.co/v1"):
            raise ValueError("PEAKFLO_API_BASE_URL must be a trusted AP gateway base")
        self.audience = base.removesuffix("/v1")

    async def resolve_system_of_record_credentials(
        self,
        tenant_id: str,
        source_system: str,
        purpose: str = "workflow",
    ) -> Dict[str, Any]:
        url = f"{self.audience}/internal/credentials/system-of-record/resolve"
        token = await asyncio.to_thread(_fetch_identity_token, self.audience)
        payload = {
            "tenantId": tenant_id,
            "sourceSystem": source_system,
            "purpose": purpose,
        }

        async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
            response = await client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
                timeout=10.0,
            )

        if not response.is_success:
            logger.warning(
                "[PeakfloCredentialBrokerClient] credential resolution failed",
                extra={
                    "status_code": response.status_code,
                    "tenant_id": tenant_id,
                    "source_system": source_system,
                },
            )
            raise ValueError(
                f"Peakflo credential broker returned {response.status_code}"
            )

        return response.json()

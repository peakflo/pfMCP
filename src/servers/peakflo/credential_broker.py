import asyncio
import logging
import os
from typing import Any, Dict
from urllib.parse import urlsplit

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
    """Resolve provider credentials over the private Cloud Run service."""

    def __init__(self):
        origin = os.environ.get("PEAKFLO_CREDENTIAL_BROKER_URL", "").rstrip("/")
        if not origin:
            raise ValueError("PEAKFLO_CREDENTIAL_BROKER_URL is required")

        parsed = urlsplit(origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not parsed.hostname.endswith(".run.app")
            or origin != f"https://{parsed.hostname}"
        ):
            raise ValueError(
                "PEAKFLO_CREDENTIAL_BROKER_URL must be a Cloud Run HTTPS origin"
            )

        self.audience = origin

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
                # Cloud Run consumes the serverless header; preserve the signed token
                # in Authorization for the broker's independent subject check.
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Serverless-Authorization": f"Bearer {token}",
                },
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

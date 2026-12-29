"""Run only in an approved staging workload job. Never print tokens or bodies."""

import argparse
import asyncio
import json
import os

import httpx

from servers.peakflo.credential_broker import (
    PeakfloCredentialBrokerClient,
    _fetch_identity_token,
)


async def runtime_email():
    async with httpx.AsyncClient(trust_env=False) as client:
        response = await client.get(
            "http://metadata.google.internal/computeMetadata/v1/instance/"
            "service-accounts/default/email",
            headers={"Metadata-Flavor": "Google"},
            timeout=5,
        )
        response.raise_for_status()
        return response.text.strip()


async def run(mode, expected_identity, tenant, source):
    if await runtime_email() != expected_identity:
        raise ValueError("Unexpected workload identity")
    broker = PeakfloCredentialBrokerClient()
    if mode == "resolve":
        if not tenant or source not in ("xero", "netsuite"):
            raise ValueError("An authorized fixture is required")
        result = await broker.resolve_system_of_record_credentials(
            tenant, source, "private-staging-validation"
        )
        valid = result.get("sourceSystem") == source
        if source == "xero":
            valid = (
                valid
                and bool(result.get("accessToken"))
                and bool(result.get("providerTenantId"))
            )
        else:
            valid = valid and bool(result.get("credentials"))
        # Result remains in this process only. No tool output or response dump.
        return {"case": mode, "passed": bool(valid)}

    if mode not in ("anonymous", "unrelated", "wrong-audience", "unknown-path"):
        raise ValueError("Unknown validation case")
    headers = {}
    if mode != "anonymous":
        audience = (
            "https://wrong-audience.run.app"
            if mode == "wrong-audience"
            else broker.audience
        )
        token = await asyncio.to_thread(_fetch_identity_token, audience)
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Serverless-Authorization": f"Bearer {token}",
        }
    path = (
        "/unknown-probe-path"
        if mode == "unknown-path"
        else "/internal/credentials/system-of-record/resolve"
    )
    # Invalid body makes an unexpected admission fail without reading a fixture.
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        response = await client.post(
            broker.audience + path, headers=headers, json={}, timeout=15
        )
    expected = {404} if mode == "unknown-path" else {401, 403}
    return {
        "case": mode,
        "status": response.status_code,
        "passed": response.status_code in expected,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=["resolve", "anonymous", "unrelated", "wrong-audience", "unknown-path"],
        required=True,
    )
    parser.add_argument("--expected-identity", required=True)
    parser.add_argument("--source", choices=["netsuite", "xero"])
    args = parser.parse_args()
    try:
        result = asyncio.run(
            run(
                args.mode,
                args.expected_identity,
                os.environ.get("BROKER_FIXTURE_TENANT"),
                args.source,
            )
        )
    except Exception:
        # SDK/provider exceptions can contain credentials or returned bodies.
        result = {"case": args.mode, "passed": False, "reason": "probe_failed"}
    print(json.dumps(result))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()

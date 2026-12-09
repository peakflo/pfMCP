"""Network-free tests for the SAP Business One Service Layer server.

httpx runs on a ``MockTransport`` that records every request, so the tests see
the exact Nango proxy URL, headers and OData query without touching the network.
"""

import importlib.util
import json
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import httpx
import pytest
from mcp.types import CallToolRequest, CallToolRequestParams, ListToolsRequest

# The directory name has hyphens, so load main.py the way remote.py does.
_MAIN = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "servers"
    / "sap-business-one"
    / "main.py"
)
_spec = importlib.util.spec_from_file_location("sap_business_one_main", _MAIN)
main = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(main)

from src.auth.constants import SERVICE_NAME_MAP  # noqa: E402


class FakeNango:
    """Answers proxy calls from a queue and records each request."""

    def __init__(self, *answers):
        self.answers: List[httpx.Response] = list(answers)
        self.requests: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answers.pop(0)


@pytest.fixture(autouse=True)
def nango_env(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "nango")
    monkeypatch.setenv("NANGO_SECRET_KEY", "nango-secret")
    monkeypatch.setenv("NANGO_HOST", "https://nango.example/")


async def call(name: str, arguments: Dict[str, Any], *answers):
    fake = FakeNango(*answers)
    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(fake), **kwargs)

    server = main.create_server("conn-1")
    request = CallToolRequest(
        method="tools/call",
        params=CallToolRequestParams(name=name, arguments=arguments),
    )
    with mock.patch.object(main.httpx, "AsyncClient", side_effect=client):
        result = await server.dispatch(request)
    return result, fake.requests


def body(result) -> Any:
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def query(request: httpx.Request) -> Dict[str, str]:
    return dict(request.url.params)


def test_service_maps_to_built_in_nango_provider():
    assert SERVICE_NAME_MAP["sap-business-one"]["nango_service_name"] == (
        "sap-business-one"
    )
    assert main.SERVICE_NAME == "sap-business-one"
    assert main.NANGO_PROVIDER_CONFIG_KEY == "sap-business-one"


@pytest.mark.asyncio
async def test_tools_are_listed():
    result = await main.create_server("conn-1").dispatch(
        ListToolsRequest(method="tools/list")
    )
    assert {tool.name for tool in result.tools} == {
        "list_business_partners",
        "get_business_partner",
        "list_documents",
        "get_document",
        "query_entities",
        "get_entity",
    }


@pytest.mark.asyncio
async def test_requests_go_through_the_nango_proxy_with_the_connection():
    result, requests = await call(
        "get_business_partner",
        {"card_code": "V001"},
        httpx.Response(200, json={"CardCode": "V001", "CardName": "Acme"}),
    )
    assert body(result) == {"CardCode": "V001", "CardName": "Acme"}
    (request,) = requests
    assert request.method == "GET"
    assert str(request.url).startswith(
        "https://nango.example/proxy/BusinessPartners('V001')"
    )
    assert request.headers["authorization"] == "Bearer nango-secret"
    assert request.headers["provider-config-key"] == "sap-business-one"
    assert request.headers["connection-id"] == "conn-1"


@pytest.mark.asyncio
async def test_list_documents_builds_filters_and_pages():
    result, requests = await call(
        "list_documents",
        {
            "document_type": "ap_invoice",
            "card_code": "V'01",
            "status": "open",
            "from_date": "2026-01-01",
            "to_date": "2026-03-31",
            "num_at_card": "INV-9",
            "top": 2,
            "skip": 4,
        },
        httpx.Response(
            200,
            json={
                "value": [{"DocEntry": 9}, {"DocEntry": 8}],
                "odata.nextLink": "PurchaseInvoices?$top=2&$skip=6",
            },
        ),
    )
    assert body(result) == {
        "value": [{"DocEntry": 9}, {"DocEntry": 8}],
        "has_more": True,
        "next_skip": 6,
    }
    (request,) = requests
    assert request.url.path == "/proxy/PurchaseInvoices"
    params = query(request)
    assert params["$top"] == "2"
    assert params["$skip"] == "4"
    assert params["$orderby"] == "DocEntry desc"
    assert params["$select"] == main.DOCUMENT_SUMMARY_FIELDS
    assert params["$filter"] == (
        "(CardCode eq 'V''01') and (DocumentStatus eq 'bost_Open') and "
        "(DocDate ge '2026-01-01') and (DocDate le '2026-03-31') and "
        "(NumAtCard eq 'INV-9')"
    )
    assert request.headers["nango-proxy-prefer"] == "odata.maxpagesize=2"


@pytest.mark.asyncio
async def test_last_page_reports_no_more_with_v2_shape():
    result, _ = await call(
        "list_business_partners",
        {"card_type": "supplier", "search": "acme"},
        httpx.Response(200, json={"@odata.context": "x", "value": []}),
    )
    assert body(result) == {"value": [], "has_more": False, "next_skip": None}


@pytest.mark.asyncio
async def test_business_partner_search_filter():
    _, requests = await call(
        "list_business_partners",
        {"card_type": "customer", "search": "O'Neil"},
        httpx.Response(200, json={"value": []}),
    )
    assert query(requests[0])["$filter"] == (
        "(CardType eq 'cCustomer') and "
        "(contains(CardCode,'O''Neil') or contains(CardName,'O''Neil'))"
    )


@pytest.mark.asyncio
async def test_get_document_reads_by_doc_entry():
    _, requests = await call(
        "get_document",
        {"document_type": "sales_order", "doc_entry": 12, "select": ["DocNum"]},
        httpx.Response(200, json={"DocNum": 100}),
    )
    assert requests[0].url.path == "/proxy/Orders(12)"
    assert query(requests[0]) == {"$select": "DocNum"}


@pytest.mark.asyncio
async def test_generic_entity_tools_quote_string_keys():
    _, requests = await call(
        "get_entity",
        {"entity": "Items", "key": "A'1"},
        httpx.Response(200, json={"ItemCode": "A'1"}),
    )
    assert str(requests[0].url) == "https://nango.example/proxy/Items('A''1')"

    _, requests = await call(
        "query_entities",
        {"entity": "ChartOfAccounts", "filter": "ActiveAccount eq 'tYES'"},
        httpx.Response(200, json={"value": []}),
    )
    assert requests[0].url.path == "/proxy/ChartOfAccounts"
    assert query(requests[0])["$filter"] == "(ActiveAccount eq 'tYES')"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,arguments",
    [
        ("query_entities", {"entity": "../Logout"}),
        ("query_entities", {"entity": "Items?$expand=x"}),
        ("get_entity", {"entity": "Items/Cancel", "key": 1}),
        ("query_entities", {"entity": "Items", "select": ["ItemCode,1"]}),
        ("query_entities", {"entity": "Items", "top": 101}),
        ("list_documents", {"document_type": "journal"}),
        ("list_documents", {"document_type": "ap_invoice", "from_date": "1/2/26"}),
        ("get_document", {"document_type": "ap_invoice", "doc_entry": True}),
    ],
)
async def test_invalid_arguments_make_no_request(name, arguments):
    result, requests = await call(name, arguments)
    assert result.is_error
    assert requests == []


@pytest.mark.asyncio
async def test_service_layer_errors_are_readable():
    result, _ = await call(
        "get_document",
        {"document_type": "ap_invoice", "doc_entry": 5},
        httpx.Response(
            404,
            json={
                "error": {
                    "code": -2028,
                    "message": {"lang": "en-us", "value": "No matching records found"},
                }
            },
        ),
    )
    assert result.is_error
    assert "No matching records found (code -2028)" in result.content[0].text


@pytest.mark.asyncio
async def test_rejected_login_asks_to_reconnect():
    result, _ = await call(
        "list_business_partners",
        {},
        httpx.Response(
            401, json={"error": {"code": 301, "message": "Invalid session"}}
        ),
    )
    assert result.is_error
    assert "Reconnect the integration" in result.content[0].text


@pytest.mark.asyncio
async def test_requires_nango_environment(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "local")
    result, requests = await call("list_business_partners", {})
    assert result.is_error
    assert "ENVIRONMENT=nango" in result.content[0].text
    assert requests == []

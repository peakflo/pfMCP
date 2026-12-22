"""SAP Business One Service Layer MCP server (read-only).

Every call goes through the Nango proxy on the built-in ``sap-business-one``
provider. That provider uses TWO_STEP auth: Nango posts the company database,
username and password to ``https://<Service Layer URL>/Login``, keeps the
``B1SESSION`` cookie, renews it before it expires and adds it to each proxied
request. This server never sees the SAP username, password or session cookie.

The Service Layer URL in the connection already contains the base path (for
example ``my-server.com:50000/b1s/v1``), so proxy paths are entity sets such as
``BusinessPartners`` or ``Invoices(12)``.
"""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

project_root = os.path.abspath(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
)
sys.path.insert(0, project_root)
sys.path.insert(0, os.path.join(project_root, "src"))

import logging

import httpx
from mcp.server.models import InitializationOptions
from mcp.types import TextContent, Tool

from src.auth.constants import SERVICE_NAME_MAP
from src.utils.tool_annotations import tool_annotations
from src.utils.mcp_compat import NotificationOptions, Server

SERVICE_NAME = Path(__file__).parent.name
NANGO_PROVIDER_CONFIG_KEY = SERVICE_NAME_MAP[SERVICE_NAME]["nango_service_name"]

REQUEST_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100

# Entity set and property names are OData identifiers. Anything else (paths,
# query strings, function calls) is refused so a tool cannot reach other
# Service Layer endpoints.
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Marketing documents share one shape (DocEntry, DocNum, CardCode, DocDate,
# DocumentLines, ...). The tool takes a friendly name for each entity set.
DOCUMENT_TYPES: Dict[str, str] = {
    "ar_invoice": "Invoices",
    "ar_credit_note": "CreditNotes",
    "ar_down_payment": "DownPayments",
    "sales_order": "Orders",
    "sales_quotation": "Quotations",
    "delivery": "DeliveryNotes",
    "ap_invoice": "PurchaseInvoices",
    "ap_credit_note": "PurchaseCreditNotes",
    "ap_down_payment": "PurchaseDownPayments",
    "purchase_order": "PurchaseOrders",
    "purchase_request": "PurchaseRequests",
    "goods_receipt_po": "PurchaseDeliveryNotes",
}

BUSINESS_PARTNER_TYPES = {
    "customer": "cCustomer",
    "supplier": "cSupplier",
    "lead": "cLid",
}

DOCUMENT_SUMMARY_FIELDS = (
    "DocEntry,DocNum,DocType,DocDate,DocDueDate,CardCode,CardName,NumAtCard,"
    "DocTotal,DocCurrency,VatSum,PaidToDate,DocumentStatus,Cancelled,Comments"
)
BUSINESS_PARTNER_SUMMARY_FIELDS = (
    "CardCode,CardName,CardType,GroupCode,Currency,FederalTaxID,EmailAddress,"
    "Phone1,CurrentAccountBalance,Valid,Frozen"
)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(SERVICE_NAME)


class SapBusinessOneError(ValueError):
    """A Service Layer or Nango error with a readable message."""


def _error_message(response: httpx.Response) -> str:
    """Read the Service Layer error text (v1 and v2 shapes) or Nango's."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:500]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, dict):
            message = message.get("value")
        code = error.get("code")
        if message:
            return f"{message} (code {code})" if code is not None else str(message)
    if isinstance(error, str):
        return error
    if isinstance(body, dict) and body.get("message"):
        return str(body["message"])
    return response.text[:500]


async def sap_request(
    connection_id: str,
    path: str,
    params: Optional[Dict[str, Any]] = None,
    page_size: Optional[int] = None,
) -> Dict[str, Any]:
    """GET a Service Layer path through the Nango proxy."""
    secret = os.environ.get("NANGO_SECRET_KEY")
    if not secret:
        raise SapBusinessOneError(
            "NANGO_SECRET_KEY is required for SAP Business One requests"
        )
    if not connection_id:
        raise SapBusinessOneError("A Nango connection ID is required")

    headers = {
        "Authorization": f"Bearer {secret}",
        "Provider-Config-Key": NANGO_PROVIDER_CONFIG_KEY,
        "Connection-Id": connection_id,
        "Accept": "application/json",
    }
    if page_size is not None:
        # Service Layer returns 20 rows per page unless asked otherwise.
        headers["Nango-Proxy-Prefer"] = f"odata.maxpagesize={page_size}"

    host = os.environ.get("NANGO_HOST", "https://api.nango.dev").rstrip("/")
    url = f"{host}/proxy/{path}"

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        response = await client.get(url, headers=headers, params=params)

    if response.status_code == 401:
        raise SapBusinessOneError(
            "SAP Business One rejected the login. Reconnect the integration "
            f"with a valid username and password: {_error_message(response)}"
        )
    if response.status_code == 404:
        raise SapBusinessOneError(
            f"SAP Business One record not found: {_error_message(response)}"
        )
    if response.status_code >= 400:
        raise SapBusinessOneError(
            f"SAP Business One error {response.status_code}: "
            f"{_error_message(response)}"
        )
    if not response.content:
        return {}
    return response.json()


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.match(value):
        raise ValueError(f"{field} must be an OData name such as 'BusinessPartners'")
    return value


def _select(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",") if part.strip()]
    if not isinstance(value, list) or not value:
        raise ValueError("select must be a list of field names")
    return ",".join(_identifier(field, "select") for field in value)


def _page_size(arguments: Dict[str, Any]) -> int:
    top = arguments.get("top", DEFAULT_PAGE_SIZE)
    if (
        isinstance(top, bool)
        or not isinstance(top, int)
        or not 1 <= top <= MAX_PAGE_SIZE
    ):
        raise ValueError(f"top must be an integer between 1 and {MAX_PAGE_SIZE}")
    return top


def _skip(arguments: Dict[str, Any]) -> int:
    skip = arguments.get("skip", 0)
    if isinstance(skip, bool) or not isinstance(skip, int) or skip < 0:
        raise ValueError("skip must be a non-negative integer")
    return skip


def _optional_text(arguments: Dict[str, Any], field: str) -> Optional[str]:
    value = arguments.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _quote(value: str) -> str:
    """Quote a string for an OData literal."""
    return "'" + value.replace("'", "''") + "'"


def _key(value: Any) -> str:
    """Format an entity key: integers bare, strings quoted."""
    if isinstance(value, bool):
        raise ValueError("key must be an integer or a string")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return _quote(value.strip())
    raise ValueError("key must be an integer or a non-empty string")


def _date(arguments: Dict[str, Any], field: str) -> Optional[str]:
    value = _optional_text(arguments, field)
    if value is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"{field} must be a date in YYYY-MM-DD format")
    return value


def _next_skip(result: Dict[str, Any]) -> Optional[int]:
    """Read $skip from the v1 or v2 next link, if there is another page."""
    link = result.get("odata.nextLink") or result.get("@odata.nextLink")
    if not link:
        return None
    values = parse_qs(urlparse(link).query).get("$skip")
    try:
        return int(values[0]) if values else None
    except ValueError:
        return None


def _page(result: Dict[str, Any]) -> Dict[str, Any]:
    next_skip = _next_skip(result)
    return {
        "value": result.get("value", []),
        "has_more": next_skip is not None,
        "next_skip": next_skip,
    }


async def _list(
    connection_id: str,
    entity: str,
    arguments: Dict[str, Any],
    filters: List[str],
    default_select: Optional[str] = None,
    default_orderby: Optional[str] = None,
) -> Dict[str, Any]:
    top = _page_size(arguments)
    params: Dict[str, Any] = {"$top": top, "$skip": _skip(arguments)}
    select = _select(arguments.get("select")) or default_select
    if select:
        params["$select"] = select
    if filters:
        params["$filter"] = " and ".join(f"({item})" for item in filters)
    orderby = _optional_text(arguments, "orderby") or default_orderby
    if orderby:
        params["$orderby"] = orderby
    result = await sap_request(connection_id, entity, params=params, page_size=top)
    return _page(result)


TOOLS: List[Tool] = [
    Tool(
        annotations=tool_annotations("read_only"),
        name="list_business_partners",
        description=(
            "List SAP Business One business partners (customers, suppliers or "
            "leads), optionally searching by code or name"
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "card_type": {
                    "type": "string",
                    "enum": sorted(BUSINESS_PARTNER_TYPES),
                    "description": "Only partners of this type",
                },
                "search": {
                    "type": "string",
                    "description": "Text that the CardCode or CardName contains",
                },
                "select": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Fields to return (default: a summary set)",
                },
                "top": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
                "skip": {"type": "integer", "minimum": 0},
            },
        },
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="get_business_partner",
        description="Read one business partner by CardCode, with addresses and contacts",
        inputSchema={
            "type": "object",
            "properties": {
                "card_code": {"type": "string", "description": "Business partner code"},
                "select": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["card_code"],
        },
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="list_documents",
        description=(
            "List marketing documents such as A/P invoices, A/R invoices, sales "
            "or purchase orders, newest first, with optional filters"
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "document_type": {
                    "type": "string",
                    "enum": sorted(DOCUMENT_TYPES),
                },
                "card_code": {"type": "string", "description": "Business partner code"},
                "status": {
                    "type": "string",
                    "enum": ["open", "closed"],
                    "description": "Document status",
                },
                "from_date": {
                    "type": "string",
                    "description": "DocDate from (YYYY-MM-DD)",
                },
                "to_date": {"type": "string", "description": "DocDate to (YYYY-MM-DD)"},
                "num_at_card": {
                    "type": "string",
                    "description": "Business partner reference number (e.g. the vendor invoice number)",
                },
                "select": {"type": "array", "items": {"type": "string"}},
                "top": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
                "skip": {"type": "integer", "minimum": 0},
            },
            "required": ["document_type"],
        },
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="get_document",
        description="Read one marketing document by DocEntry, including its lines",
        inputSchema={
            "type": "object",
            "properties": {
                "document_type": {
                    "type": "string",
                    "enum": sorted(DOCUMENT_TYPES),
                },
                "doc_entry": {"type": "integer", "minimum": 1},
                "select": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["document_type", "doc_entry"],
        },
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="query_entities",
        description=(
            "Read any Service Layer entity set (for example Items, "
            "ChartOfAccounts, JournalEntries, VendorPayments, IncomingPayments) "
            "with OData $select, $filter and $orderby. Read-only."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "entity": {
                    "type": "string",
                    "description": "Entity set name, e.g. 'Items'",
                },
                "filter": {
                    "type": "string",
                    "description": "OData $filter, e.g. \"ItemCode eq 'A001'\"",
                },
                "select": {"type": "array", "items": {"type": "string"}},
                "orderby": {"type": "string", "description": "OData $orderby"},
                "top": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE},
                "skip": {"type": "integer", "minimum": 0},
            },
            "required": ["entity"],
        },
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="get_entity",
        description="Read one record of any Service Layer entity set by its key. Read-only.",
        inputSchema={
            "type": "object",
            "properties": {
                "entity": {
                    "type": "string",
                    "description": "Entity set name, e.g. 'Items'",
                },
                "key": {
                    "type": ["string", "integer"],
                    "description": "Record key: a number (e.g. DocEntry) or a code (e.g. ItemCode)",
                },
                "select": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["entity", "key"],
        },
    ),
]


def _document_entity(arguments: Dict[str, Any]) -> str:
    document_type = arguments.get("document_type")
    if document_type not in DOCUMENT_TYPES:
        raise ValueError(
            "document_type must be one of " + ", ".join(sorted(DOCUMENT_TYPES))
        )
    return DOCUMENT_TYPES[document_type]


async def _call_tool(
    connection_id: str, name: str, arguments: Dict[str, Any]
) -> Dict[str, Any]:
    if name == "list_business_partners":
        filters = []
        card_type = arguments.get("card_type")
        if card_type is not None:
            if card_type not in BUSINESS_PARTNER_TYPES:
                raise ValueError("card_type must be customer, supplier or lead")
            filters.append(f"CardType eq '{BUSINESS_PARTNER_TYPES[card_type]}'")
        search = _optional_text(arguments, "search")
        if search is not None:
            literal = _quote(search)
            filters.append(
                f"contains(CardCode,{literal}) or contains(CardName,{literal})"
            )
        return await _list(
            connection_id,
            "BusinessPartners",
            arguments,
            filters,
            default_select=BUSINESS_PARTNER_SUMMARY_FIELDS,
            default_orderby="CardCode",
        )

    if name == "get_business_partner":
        card_code = _optional_text(arguments, "card_code")
        if card_code is None:
            raise ValueError("card_code is required")
        params = {}
        select = _select(arguments.get("select"))
        if select:
            params["$select"] = select
        return await sap_request(
            connection_id, f"BusinessPartners({_quote(card_code)})", params=params
        )

    if name == "list_documents":
        entity = _document_entity(arguments)
        filters = []
        card_code = _optional_text(arguments, "card_code")
        if card_code is not None:
            filters.append(f"CardCode eq {_quote(card_code)}")
        status = arguments.get("status")
        if status is not None:
            if status not in ("open", "closed"):
                raise ValueError("status must be open or closed")
            filters.append(
                "DocumentStatus eq 'bost_Open'"
                if status == "open"
                else "DocumentStatus eq 'bost_Close'"
            )
        from_date = _date(arguments, "from_date")
        if from_date:
            filters.append(f"DocDate ge '{from_date}'")
        to_date = _date(arguments, "to_date")
        if to_date:
            filters.append(f"DocDate le '{to_date}'")
        num_at_card = _optional_text(arguments, "num_at_card")
        if num_at_card is not None:
            filters.append(f"NumAtCard eq {_quote(num_at_card)}")
        return await _list(
            connection_id,
            entity,
            arguments,
            filters,
            default_select=DOCUMENT_SUMMARY_FIELDS,
            default_orderby="DocEntry desc",
        )

    if name == "get_document":
        entity = _document_entity(arguments)
        doc_entry = arguments.get("doc_entry")
        if (
            isinstance(doc_entry, bool)
            or not isinstance(doc_entry, int)
            or doc_entry < 1
        ):
            raise ValueError("doc_entry must be a positive integer")
        params = {}
        select = _select(arguments.get("select"))
        if select:
            params["$select"] = select
        return await sap_request(connection_id, f"{entity}({doc_entry})", params=params)

    if name == "query_entities":
        entity = _identifier(arguments.get("entity"), "entity")
        filters = []
        odata_filter = _optional_text(arguments, "filter")
        if odata_filter is not None:
            filters.append(odata_filter)
        return await _list(connection_id, entity, arguments, filters)

    if name == "get_entity":
        entity = _identifier(arguments.get("entity"), "entity")
        params = {}
        select = _select(arguments.get("select"))
        if select:
            params["$select"] = select
        return await sap_request(
            connection_id, f"{entity}({_key(arguments.get('key'))})", params=params
        )

    raise ValueError(f"Unknown tool: {name}")


def create_server(user_id, api_key=None):
    """Create a server for one Nango connection (the session user ID)."""
    server = Server("sap-business-one-server")
    server.user_id = user_id

    @server.list_tools()
    async def handle_list_tools() -> list[Tool]:
        return TOOLS

    @server.call_tool()
    async def handle_call_tool(name: str, arguments: dict | None) -> list[TextContent]:
        logger.info(f"User {server.user_id} calling tool: {name}")
        if os.environ.get("ENVIRONMENT", "local").lower() != "nango":
            raise ValueError(
                "SAP Business One is available only with Nango auth "
                "(ENVIRONMENT=nango)"
            )
        result = await _call_tool(server.user_id, name, arguments or {})
        return [TextContent(type="text", text=json.dumps(result, default=str))]

    return server


server = create_server


def get_initialization_options(server_instance: Server) -> InitializationOptions:
    return InitializationOptions(
        server_name="sap-business-one-server",
        server_version="1.0.0",
        capabilities=server_instance.get_capabilities(
            notification_options=NotificationOptions(),
            experimental_capabilities={},
        ),
    )


if __name__ == "__main__":
    print("SAP Business One connects through Nango (built-in sap-business-one")
    print("provider). Run it with the pfMCP server framework and ENVIRONMENT=nango.")

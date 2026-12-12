"""Offline coverage of every provider, including conditional composite tools."""

from pathlib import Path

import pytest
from mcp import types

from src.servers import remote
from src.servers.peakflo import main as peakflo
from src.utils.tool_annotations import tool_annotations

HINTS = {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
PROVIDERS = sorted(p.parent.name for p in Path("src/servers").glob("*/main.py"))


def assert_annotations(tool):
    annotations = tool.get("annotations")
    assert annotations is not None, tool["name"]
    assert HINTS <= annotations.keys(), tool["name"]
    assert all(type(annotations[key]) is bool for key in HINTS), tool["name"]
    assert not (annotations["readOnlyHint"] and annotations["destructiveHint"]), tool[
        "name"
    ]


@pytest.fixture(scope="module")
def factories():
    remote.discover_servers()
    # Discovery logs import failures and skips them. Never let that silently
    # reduce annotation coverage when a provider dependency is missing.
    assert set(remote.servers) == set(PROVIDERS)
    return dict(remote.servers)


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_every_provider_declares_all_hints(factories, provider, monkeypatch):
    async def no_credentials(*args, **kwargs):
        raise ValueError("Offline annotation discovery")

    # Only Peakflo listing normally attempts tenant credential resolution.
    module = factories[provider]["create_server"].__globals__
    if provider == "peakflo":
        monkeypatch.setitem(module, "get_peakflo_credentials", no_credentials)
    server = factories[provider]["create_server"]("annotations-offline")
    result = await server.dispatch(types.ListToolsRequest(method="tools/list"))
    tools = result.model_dump(by_alias=True, exclude_unset=True)["tools"]
    assert tools, provider
    for tool in tools:
        assert_annotations(tool)
        assert tool["annotations"]["openWorldHint"] == (
            provider != "simple-tools-server"
        )


@pytest.mark.parametrize(
    "provider,name,read_only,destructive",
    [
        ("sap-business-one", "list_business_partners", True, False),
        ("sap-business-one", "get_business_partner", True, False),
        ("sap-business-one", "list_documents", True, False),
        ("sap-business-one", "get_document", True, False),
        ("sap-business-one", "query_entities", True, False),
        ("sap-business-one", "get_entity", True, False),
        ("stripe", "create_invoice", False, True),
        ("stripe", "create_price", False, True),
        ("stripe", "create_customer", False, True),
        ("firecrawl", "scrape_url", False, True),
        ("firecrawl", "batch_scrape", False, True),
        ("firecrawl", "crawl_website", False, True),
        ("firecrawl", "extract_data", False, True),
        ("firecrawl", "search", False, True),
        ("gmail", "get_attachment", False, True),
        ("excel", "add_row", False, True),
        ("posthog", "capture_event", False, True),
        ("posthog", "capture_group_event", False, True),
        ("apify", "build_actor", False, True),
        ("reducto", "split_document", False, False),
        ("reducto", "parse_document", False, False),
        ("reducto", "extract_data", False, False),
        ("apollo", "enrich_person", False, False),
        ("xero", "get_attachment", False, True),
        ("xero", "get_invoice_pdf", False, True),
        ("salesforce", "create_record", False, True),
        ("stripe", "create_product", False, False),
        ("stripe", "create_payment_method", False, False),
        ("apollo", "enrich_organization", True, False),
        ("firecrawl", "map_website", True, False),
        ("airtable", "list_bases", True, False),
        ("airtable", "create_records", False, False),
        ("airtable", "delete_records", False, True),
        ("bigquery", "run_query", False, True),
        ("gdrive", "update_file", False, True),
        ("gdrive", "upload_file", False, False),
        ("firestore", "create_document", False, True),
        ("dropbox", "upload_file", False, True),
        ("onedrive", "get_file_sharing_link", False, False),
        ("excel", "add_formula", False, True),
        ("excel", "find_or_create_row", False, True),
        ("gmeet", "add_attendees", False, True),
        ("zoom", "add_attendees", False, True),
        ("mailchimp", "add_update_subscriber", False, True),
        ("sendgrid", "add_contact", False, True),
        ("mailchimp", "add_subscriber_tags", False, False),
        ("snowflake", "execute_query", False, True),
        ("snowflake", "create_table", False, False),
        ("stripe", "create_subscription", False, True),
        ("stripe", "confirm_payment_intent", False, True),
        ("xero", "create_payment", False, True),
        ("xero", "create_contact", False, True),
        ("xero", "create_item", False, True),
        ("xero", "add_payroll_timesheet_line", False, True),
        ("xero", "upload_attachment", False, True),
        ("xero", "add_attachment", False, True),
        ("netsuite", "execute_suiteql", True, False),
        ("gmail", "send_email", False, True),
        ("docusign", "send_envelope", False, True),
        ("gmaps", "address_to_coordinates", True, False),
        ("hunter_io", "email_finder", True, False),
        ("simple-tools-server", "store-data", False, True),
    ],
)
async def test_classification(factories, provider, name, read_only, destructive):
    server = factories[provider]["create_server"]("annotations-offline")
    result = await server.dispatch(types.ListToolsRequest(method="tools/list"))
    tool = next(tool for tool in result.tools if tool.name == name)
    hints = tool.annotations.model_dump(by_alias=True, exclude_unset=True)
    assert hints["readOnlyHint"] is read_only
    assert hints["destructiveHint"] is destructive
    assert hints["idempotentHint"] is read_only


@pytest.mark.parametrize("source_system", sorted(peakflo.SOURCE_SYSTEM_INTEGRATIONS))
async def test_peakflo_conditional_tools_preserve_annotations(
    source_system, monkeypatch
):
    async def credentials(*args, **kwargs):
        return "offline-token"

    async def source(*args, **kwargs):
        return source_system

    monkeypatch.setattr(peakflo, "get_peakflo_credentials", credentials)
    monkeypatch.setattr(peakflo, "_resolve_source_system", source)
    result = await peakflo.create_server("annotations-offline").dispatch(
        types.ListToolsRequest(method="tools/list")
    )
    integration = peakflo.SOURCE_SYSTEM_INTEGRATIONS[source_system]
    original = (
        await integration["module"]
        .create_server("offline")
        .dispatch(types.ListToolsRequest(method="tools/list"))
    )
    by_name = {tool.name: tool for tool in result.tools}
    for tool in original.tools:
        copied = by_name[integration["prefix"] + tool.name]
        assert copied.annotations == tool.annotations
    for tool in result.model_dump(by_alias=True, exclude_unset=True)["tools"]:
        assert_annotations(tool)


@pytest.mark.parametrize("effect", ["read_only", "additive", "destructive"])
def test_helper_explicit_hints_and_fresh_objects(effect):
    first = tool_annotations(effect)
    assert HINTS == first.model_dump(by_alias=True, exclude_unset=True).keys()
    first.read_only_hint = not first.read_only_hint
    assert tool_annotations(effect).read_only_hint == (effect == "read_only")


def test_helper_retry_and_local_overrides():
    annotations = tool_annotations("destructive", idempotent=True, open_world=False)
    assert annotations.idempotent_hint is True
    assert annotations.open_world_hint is False
    with pytest.raises(ValueError, match="Unknown tool effect"):
        tool_annotations("typo")

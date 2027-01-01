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
        ("ahrefs", "domain_rating", False, False),
        ("ahrefs", "backlinks_stats", False, False),
        ("ahrefs", "outlinks_stats", False, False),
        ("ahrefs", "metrics", False, False),
        ("ahrefs", "metrics_by_country", False, False),
        ("ahrefs", "pages_by_traffic", False, False),
        ("ahrefs", "domain_rating_history", False, False),
        ("ahrefs", "url_rating_history", False, False),
        ("ahrefs", "refdomains_history", False, False),
        ("ahrefs", "pages_history", False, False),
        ("ahrefs", "metrics_history", False, False),
        ("ahrefs", "keywords_history", False, False),
        ("ahrefs", "total_search_volume_history", False, False),
        ("ahrefs", "backlinks", False, False),
        ("ahrefs", "broken_backlinks", False, False),
        ("ahrefs", "refdomains", False, False),
        ("ahrefs", "anchors", False, False),
        ("ahrefs", "organic_keywords", False, False),
        ("ahrefs", "organic_competitors", False, False),
        ("ahrefs", "top_pages", False, False),
        ("ahrefs", "paid_pages", False, False),
        ("ahrefs", "best_by_external_links", False, False),
        ("ahrefs", "best_by_internal_links", False, False),
        ("ahrefs", "linked_domains", False, False),
        ("ahrefs", "outgoing_external_anchors", False, False),
        ("ahrefs", "outgoing_internal_anchors", False, False),
        ("ahrefs", "keywords_overview", False, False),
        ("ahrefs", "volume_history", False, False),
        ("ahrefs", "volume_by_country", False, False),
        ("ahrefs", "matching_terms", False, False),
        ("ahrefs", "related_terms", False, False),
        ("ahrefs", "search_suggestions", False, False),
        ("gmaps", "coordinates_to_address", False, False),
        ("gmaps", "search_places", False, False),
        ("gmaps", "get_place_details", False, False),
        ("gmaps", "get_place_reviews", False, False),
        ("gmaps", "get_distance_matrix", False, False),
        ("gmaps", "get_elevation", False, False),
        ("gmaps", "get_directions", False, False),
        ("perplexity", "search", False, False),
        ("perplexity", "chat", False, False),
        ("serpapi", "serpapi_search", False, False),
        ("x", "search_recent_tweet", False, False),
        ("x", "get_user_profile", False, False),
        ("x", "get_user_posts", False, False),
        ("x", "get_user_home_timeline", False, False),
        ("x", "get_user_mentions", False, False),
        ("x", "get_tweet_by_id", False, False),
        ("hunter_io", "domain_search", False, False),
        ("hunter_io", "email_verifier", False, False),
        ("hunter_io", "email_enrichment", False, False),
        ("hunter_io", "company_enrichment", False, False),
        ("twilio", "lookup_phone_number", False, False),
        ("youtube", "list_channel_videos", False, False),
        ("youtube", "search_videos", False, False),
        ("ga4", "run_report", False, False),
        ("ga4", "get_realtime_report", False, False),
        ("posthog", "check_feature_flag", False, False),
        ("posthog", "get_feature_flag_payload", False, False),
        ("posthog", "get_all_flags", False, False),
        ("posthog", "get_trend_insights", False, False),
        ("gdrive", "read_file", False, False),
        ("gdrive", "export_file", False, False),
        ("gdrive", "extract_file_text", False, False),
        ("firestore", "query_collection", True, False),
        ("firestore", "get_document", True, False),
        ("firestore", "list_collections", True, False),
        ("gsc", "inspect_url", False, False),
        ("gsc", "query_search_analytics", False, False),
        ("lemlist", "export_unsubscribes", False, False),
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
        ("apollo", "enrich_organization", False, False),
        ("firecrawl", "map_website", False, False),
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
        ("gmaps", "address_to_coordinates", False, False),
        ("hunter_io", "email_finder", False, False),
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


def test_private_worker_annotations():
    from src.servers.google_cloud_cli.tools import _all_tool_definitions

    tools = _all_tool_definitions()
    assert len(tools) == 4
    for tool in tools:
        wire = tool.model_dump(by_alias=True, exclude_unset=True)
        assert_annotations(wire)
        assert wire["annotations"]["openWorldHint"] is True

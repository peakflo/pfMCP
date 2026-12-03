"""Every pfMCP tool carries MCP annotations that say whether it is destructive.

The registry in ``src/utils/tool_annotations.json`` classifies each tool as
``read``, ``write`` (additive) or ``destructive``. These tests list the tools of
every discovered server, the same way ``tools/list`` does, and check that:

* every tool has annotations with an explicit ``readOnlyHint`` and
  ``destructiveHint``, so a new tool fails here until it is classified;
* the registry has no entry for a tool that no longer exists;
* tools whose name says they change or remove data are never marked read-only
  or additive;
* tool-provided annotations (gdrive) are kept, and the Peakflo server's
  prefixed Xero/NetSuite tools keep the annotations of the provider tool.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys

import pytest
from mcp import types

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
for path in (os.path.join(ROOT, "src", "servers"), os.path.join(ROOT, "src")):
    if path not in sys.path:
        sys.path.insert(0, path)

from src.servers import remote  # noqa: E402
from src.utils.tool_annotations import (  # noqa: E402
    annotations_for,
    apply_tool_annotations,
    is_destructive,
    load_registry,
    registry_key,
)

# A tool whose name starts with one of these verbs changes or removes data that
# already exists. The registry must not mark such a tool as read or write.
DESTRUCTIVE_VERBS = {
    "archive",
    "cancel",
    "clear",
    "delete",
    "edit",
    "merge",
    "move",
    "remove",
    "rename",
    "update",
}


def _list_tools(server: object) -> list[types.Tool]:
    result = asyncio.run(server.dispatch(types.ListToolsRequest(method="tools/list")))
    return result.tools


@pytest.fixture(scope="module")
def listed_tools() -> dict[str, list[types.Tool]]:
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        remote.servers.clear()
        remote.discover_servers()
        listed = {}
        for name, entry in sorted(remote.servers.items()):
            server = entry["create_server"]("annotation-test-user")
            listed[name] = (server.name, _list_tools(server))
    finally:
        logging.disable(previous)
    assert "peakflo" in listed, "peakflo server failed to load"
    assert len(listed) >= 70, sorted(listed)
    return listed


def test_every_tool_declares_whether_it_is_destructive(listed_tools):
    unannotated = []
    for name, (_, tools) in listed_tools.items():
        for tool in tools:
            annotations = tool.annotations
            if (
                annotations is None
                or annotations.read_only_hint is None
                or (
                    not annotations.read_only_hint
                    and annotations.destructive_hint is None
                )
            ):
                unannotated.append(f"{name}.{tool.name}")
    assert (
        not unannotated
    ), "Classify these tools in src/utils/tool_annotations.json: " + ", ".join(
        unannotated
    )


def test_registry_lists_only_existing_tools(listed_tools):
    listed = {
        registry_key(server_name): {tool.name for tool in tools}
        for server_name, tools in listed_tools.values()
    }
    stale = [
        f"{server}.{tool}"
        for server, tools in load_registry().items()
        for tool in tools
        if tool not in listed.get(server, set())
    ]
    assert not stale, f"Registry entries without a tool: {', '.join(stale)}"


def test_tools_named_as_changes_are_destructive(listed_tools):
    wrong = []
    for name, (_, tools) in listed_tools.items():
        for tool in tools:
            verbs = re.split(r"[_-]", tool.name.lower())
            if verbs[0] in DESTRUCTIVE_VERBS and not is_destructive(tool):
                wrong.append(f"{name}.{tool.name}")
    assert not wrong, f"Mark these tools destructive: {', '.join(wrong)}"


def test_examples_of_each_class(listed_tools):
    by_name = {
        f"{name}.{tool.name}": tool
        for name, (_, tools) in listed_tools.items()
        for tool in tools
    }
    read = by_name["xero.list_invoices"].annotations
    assert read.read_only_hint is True and read.idempotent_hint is True

    for additive in ("peakflo.create_invoice", "slack.send_message"):
        annotations = by_name[additive].annotations
        assert annotations.read_only_hint is False
        assert annotations.destructive_hint is False

    for destructive in (
        "peakflo.update_invoice",
        "peakflo.delete_rule",
        "xero.create_payment",
        "bigquery.run_query",
        "gsheets.clear-values",
    ):
        assert is_destructive(by_name[destructive]), destructive


def test_tool_provided_annotations_are_kept(listed_tools):
    _, tools = listed_tools["gdrive"]
    by_name = {tool.name: tool for tool in tools}
    assert by_name["update_file"].annotations.destructive_hint is True
    assert by_name["upload_file"].annotations.destructive_hint is False
    assert by_name["search"].annotations.read_only_hint is True


def test_peakflo_source_system_tools_keep_provider_annotations():
    from servers.peakflo import main as peakflo_main

    for source_system in peakflo_main.SOURCE_SYSTEM_INTEGRATIONS:
        tools = asyncio.run(
            peakflo_main._get_prefixed_source_system_tools(source_system)
        )
        assert tools
        for tool in tools:
            assert tool.annotations is not None, tool.name
            assert tool.annotations.read_only_hint is not None, tool.name


def test_unclassified_tool_is_left_for_the_client_default(caplog):
    tool = types.Tool(name="brand_new_tool", input_schema={"type": "object"})
    with caplog.at_level(logging.WARNING):
        apply_tool_annotations("xero-server", [tool])
    assert tool.annotations is None
    assert is_destructive(tool)
    assert "brand_new_tool" in caplog.text


def test_annotations_wire_format():
    dumped = annotations_for("destructive", open_world=True).model_dump(
        by_alias=True, exclude_none=True
    )
    assert dumped == {
        "readOnlyHint": False,
        "destructiveHint": True,
        "openWorldHint": True,
    }

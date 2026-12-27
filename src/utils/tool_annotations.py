"""MCP tool annotations (``readOnlyHint`` / ``destructiveHint``) for every pfMCP tool.

Clients such as the workflow builder use these hints to show which tools change
data and to let a user switch destructive tools off. The MCP specification
defaults ``destructiveHint`` to ``true`` for any tool without ``readOnlyHint``,
so a tool with no annotations is treated as destructive by a compliant client.

Each tool belongs to one class, listed per server in ``tool_annotations.json``:

``read``
    Reads data only. ``readOnlyHint=true``, ``idempotentHint=true``.
``write``
    Additive change only: creates a record, adds an attachment, comment, row or
    member, or sends a new message. Nothing that already exists is changed.
    ``readOnlyHint=false``, ``destructiveHint=false``.
``destructive``
    Changes or removes something that already exists (update, overwrite, delete,
    archive, cancel, move, merge, status change, approve) or moves money
    (records or confirms a payment). Arbitrary SQL that may modify data is
    destructive too. ``readOnlyHint=false``, ``destructiveHint=true``.

A tool that declares its own ``annotations`` (for example in ``gdrive``) keeps
them; the registry only fills tools that declare none. A tool missing from the
registry is left without annotations, which a client treats as destructive, and
``tests/utils/test_tool_annotations.py`` fails until it is classified.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal

from mcp import types

logger = logging.getLogger(__name__)

ToolClass = Literal["read", "write", "destructive"]
TOOL_CLASSES: tuple[ToolClass, ...] = ("read", "write", "destructive")
REGISTRY_PATH = Path(__file__).with_name("tool_annotations.json")

# Servers whose tools act only inside pfMCP, not on an external system.
CLOSED_WORLD_SERVERS = frozenset({"simple-tools-server"})


@lru_cache(maxsize=1)
def load_registry() -> dict[str, dict[str, ToolClass]]:
    """Return ``{server: {tool: class}}`` from ``tool_annotations.json``."""
    raw = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    registry: dict[str, dict[str, ToolClass]] = {}
    for server, groups in raw.items():
        tools: dict[str, ToolClass] = {}
        for tool_class, names in groups.items():
            if tool_class not in TOOL_CLASSES:
                raise ValueError(
                    f"{REGISTRY_PATH.name}: unknown class {tool_class!r} for {server}"
                )
            for name in names:
                if name in tools:
                    raise ValueError(
                        f"{REGISTRY_PATH.name}: {server}.{name} is listed twice"
                    )
                tools[name] = tool_class
        registry[server] = tools
    return registry


def registry_key(server_name: str) -> str:
    """Map an MCP server name (``"xero-server"``) to its registry key (``"xero"``)."""
    registry = load_registry()
    if server_name in registry:
        return server_name
    return server_name.removesuffix("-server")


def annotations_for(
    tool_class: ToolClass, *, open_world: bool
) -> types.ToolAnnotations:
    if tool_class == "read":
        return types.ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=open_world,
        )
    return types.ToolAnnotations(
        read_only_hint=False,
        destructive_hint=tool_class == "destructive",
        open_world_hint=open_world,
    )


def apply_tool_annotations(server_name: str, tools: list[types.Tool]) -> None:
    """Set registry annotations on tools of ``server_name`` that declare none."""
    key = registry_key(server_name)
    classes = load_registry().get(key, {})
    open_world = key not in CLOSED_WORLD_SERVERS
    missing: list[str] = []
    for tool in tools:
        if tool.annotations is not None:
            continue
        tool_class = classes.get(tool.name)
        if tool_class is None:
            missing.append(tool.name)
            continue
        tool.annotations = annotations_for(tool_class, open_world=open_world)
    if missing:
        logger.warning(
            "%s: %d tool(s) have no annotations and will be treated as destructive "
            "by clients; classify them in %s: %s",
            server_name,
            len(missing),
            REGISTRY_PATH.name,
            ", ".join(missing),
        )


def is_destructive(tool: types.Tool) -> bool:
    """Whether a client following the MCP defaults treats ``tool`` as destructive."""
    annotations = tool.annotations
    if annotations is None:
        return True
    if annotations.read_only_hint:
        return False
    return annotations.destructive_hint is not False

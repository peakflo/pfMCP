"""Explicit MCP tool effects, declared beside each provider's tool schema.

Classify the whole supported input space: a tool that can overwrite existing
state is destructive even when its usual/default operation is additive. These
are client-facing hints, not authorization or a substitute for input validation.
"""

from typing import Literal

from mcp.types import ToolAnnotations

ToolEffect = Literal["read_only", "additive", "destructive"]


def tool_annotations(
    effect: ToolEffect,
    *,
    idempotent: bool | None = None,
    open_world: bool = True,
) -> ToolAnnotations:
    """Return a fresh SDK annotation object with all four hints explicit.

    Reads are idempotent. Writes conservatively make no retry guarantee unless
    the provider explicitly opts in: an HTTP verb alone does not prove it.
    External API tools are open-world; purely local tools must opt out.
    """
    if effect not in ("read_only", "additive", "destructive"):
        raise ValueError(f"Unknown tool effect: {effect!r}")
    read_only = effect == "read_only"
    return ToolAnnotations(
        readOnlyHint=read_only,
        destructiveHint=effect == "destructive",
        idempotentHint=read_only if idempotent is None else idempotent,
        openWorldHint=open_world,
    )

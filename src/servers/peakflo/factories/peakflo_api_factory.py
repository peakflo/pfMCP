from typing import List
from mcp.types import Tool

from servers.peakflo.tools.peakflo_api import (
    vendor_tools,
    customer_tools,
    invoice_tools,
    purchase_order_tools,
    bill_tools,
    utility_tools,
    configuration_tools,
)


class PeakfloApiToolFactory:

    @staticmethod
    def get_all_tools() -> List[Tool]:
        return [
            *vendor_tools,
            *customer_tools,
            *invoice_tools,
            *purchase_order_tools,
            *bill_tools,
            *utility_tools,
            *configuration_tools,
        ]

    @staticmethod
    def build_tool(tool_schema: dict) -> Tool:
        """
        Builds a tool from a tool schema.
        TODO: Use this function to build tools from the tool schemas when extend to more than Peakflo API tools
        TODO: Add more granular control over input and output schemas
        """
        return Tool(
            annotations=tool_schema["annotations"],
            name=tool_schema.get("name"),
            description=tool_schema.get("description"),
            inputSchema=tool_schema.get("inputSchema"),
            outputSchema=tool_schema.get("outputSchema"),
        )

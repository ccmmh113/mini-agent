"""Progressive disclosure tool for revealing real tool schemas on demand."""

from __future__ import annotations

import json
from typing import Any

from .base import Tool, ToolResult


def _tool_mode(name: str) -> str:
    if name == "task":
        return "delegating"
    if name in {
        "glob",
        "grep",
        "read_file",
        "recall_notes",
        "bash_output",
        "bash_kill",
        "get_skill",
    }:
        return "read_only"
    return "mutating"


class GetToolSchemaTool(Tool):
    """Reveal the full callable schema for a real tool by name."""

    def __init__(self, tools: dict[str, Tool], context: Any):
        self._tools = tools
        self._context = context

    @property
    def name(self) -> str:
        return "get_tool_schema"

    @property
    def description(self) -> str:
        directory_lines = []
        for name in sorted(self._tools):
            tool = self._tools[name]
            directory_lines.append(f"- {name}: {tool.description} [{_tool_mode(name)}]")
        directory = "\n".join(directory_lines) if directory_lines else "- (no real tools available)"
        return (
            "Reveal the full input schema for one real tool by exact name before using it. "
            "Undisclosed tools cannot be called directly.\n\nAvailable tools:\n"
            f"{directory}"
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "tool_name": {
                    "type": "string",
                    "description": "Exact tool name to disclose.",
                }
            },
            "required": ["tool_name"],
            "additionalProperties": False,
        }

    async def execute(self, tool_name: str) -> ToolResult:
        if tool_name == self.name:
            return ToolResult(success=False, content="", error="Cannot disclose the schema tool itself.")

        tool = self._tools.get(tool_name)
        if tool is None:
            return ToolResult(success=False, content="", error=f"Unknown tool: {tool_name}")

        disclosed = getattr(self._context, "disclosed_tool_names", set())
        order = getattr(self._context, "disclosure_order", [])
        disclosed.add(tool_name)
        order[:] = [name for name in order if name != tool_name]
        order.append(tool_name)

        schema_json = json.dumps(tool.parameters, indent=2, ensure_ascii=False)
        content = (
            f"Tool: {tool.name}\n"
            f"Description: {tool.description}\n"
            f"Mode: {_tool_mode(tool.name)}\n"
            "Parameters:\n"
            f"{schema_json}\n\n"
            "This tool is now disclosed for the current session."
        )
        return ToolResult(success=True, content=content, metadata={"disclosed_tool": tool.name})

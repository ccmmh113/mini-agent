"""Agent runtime renderer built from terminal UI components."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mini_agent.schema import TokenCost
from mini_agent.tools.base import ToolResult
from mini_agent.ui.components import Panel, status_badge
from mini_agent.ui.terminal import safe_print
from mini_agent.ui.theme import AnsiColors, Theme, get_theme

_A = AnsiColors


class AgentRenderer:
    """Render agent runtime events to a terminal."""

    def __init__(self, theme: Theme | None = None):
        self.theme = theme or get_theme()

    @property
    def _colors(self):
        return self.theme.colors

    @property
    def _icons(self):
        return self.theme.icons

    def log_file(self, path: Path) -> None:
        colors = self._colors
        icons = self._icons
        assert colors is not None and icons is not None
        safe_print(f"{colors.muted}{icons.log} Log file: {path}{_A.RESET}")

    def incomplete_messages_cleaned(self, count: int) -> None:
        colors = self._colors
        assert colors is not None
        safe_print(f"{colors.muted}   Cleaned up {count} incomplete message(s){_A.RESET}")

    def summary_triggered(self, estimated_tokens: int, api_total_tokens: int, token_limit: int) -> None:
        colors = self._colors
        icons = self._icons
        assert colors is not None and icons is not None
        safe_print(
            f"\n{colors.warning}{icons.stats} Token usage - Local estimate: {estimated_tokens}, "
            f"API reported: {api_total_tokens}, Limit: {token_limit}{_A.RESET}"
        )
        safe_print(f"{colors.warning}{icons.compact} L5 Auto-Compact: summarizing full historical context...{_A.RESET}")

    def summary_insufficient_messages(self) -> None:
        safe_print(status_badge("L5 Auto-Compact skipped: no compressible historical context", "warning", self.theme))

    def summary_round_success(self, round_num: int) -> None:
        safe_print(status_badge(f"Summary for round {round_num} generated successfully", "success", self.theme))

    def summary_round_failed(self, round_num: int, error: Exception) -> None:
        safe_print(status_badge(f"Summary generation failed for round {round_num}: {error}", "error", self.theme))

    def summary_completed(
        self,
        estimated_tokens: int,
        new_tokens: int,
        user_count: int,
        summary_count: int,
    ) -> None:
        colors = self._colors
        assert colors is not None
        safe_print(status_badge(f"Summary completed, local tokens: {estimated_tokens} -> {new_tokens}", "success", self.theme))
        safe_print(f"{colors.muted}  Structure: system + {user_count} user messages + {summary_count} summaries{_A.RESET}")
        safe_print(f"{colors.muted}  Note: API token count will update on next LLM call{_A.RESET}")

    def step_header(self, step: int, max_steps: int) -> None:
        colors = self._colors
        icons = self._icons
        assert colors is not None and icons is not None
        Panel("", style="muted", width=58, theme=self.theme).add_line(
            f"{colors.bold}{colors.primary}{icons.step} Step {step}/{max_steps}{_A.RESET}"
        ).print()

    def llm_error(self, message: str, retry_exhausted: bool = False) -> None:
        label = "Retry failed:" if retry_exhausted else "Error:"
        safe_print(f"\n{status_badge(label, 'error', self.theme)} {message}")

    def token_usage(
        self,
        *,
        step: int | None = None,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        cached_tokens: int = 0,
        cache_write_tokens: int = 0,
        cost: TokenCost | None = None,
    ) -> None:
        colors = self._colors
        assert colors is not None
        label = f"Step {step} tokens" if step is not None else "Tokens"
        safe_print(
            f"{colors.muted}   {label}: prompt={prompt_tokens}, completion={completion_tokens}, total={total_tokens}"
            + (f", cached={cached_tokens}" if cached_tokens or cache_write_tokens else "")
            + (f", cache_write={cache_write_tokens}" if cache_write_tokens else "")
            + f"{_A.RESET}"
        )
        if cost is not None:
            safe_print(
                f"{colors.muted}   Cost estimate: input={cost.input_cost:.6f}, "
                f"output={cost.output_cost:.6f}, cache_read={cost.cache_read_cost:.6f}, "
                f"cache_write={cost.cache_write_cost:.6f}, total={cost.total_cost:.6f} "
                f"{cost.currency}{_A.RESET}"
            )

    def thinking(self, text: str) -> None:
        colors = self._colors
        icons = self._icons
        assert colors is not None and icons is not None
        safe_print(f"\n{colors.bold}{colors.magenta}{icons.thinking} Thinking:{_A.RESET}")
        safe_print(f"{colors.muted}{text}{_A.RESET}")

    def assistant_thought(self, text: str) -> None:
        """Render assistant's thinking process (alias for thinking method)."""
        self.thinking(text)

    def assistant_response(self, text: str) -> None:
        colors = self._colors
        icons = self._icons
        assert colors is not None and icons is not None
        safe_print(f"\n{colors.bold}{colors.info}{icons.assistant} Assistant:{_A.RESET}")
        safe_print(text)

    def step_completed(self, step: int, step_elapsed: float, total_elapsed: float) -> None:
        colors = self._colors
        icons = self._icons
        assert colors is not None and icons is not None
        safe_print(f"\n{colors.muted}{icons.time} Step {step} completed in {step_elapsed:.2f}s (total: {total_elapsed:.2f}s){_A.RESET}")

    def cancellation(self, message: str) -> None:
        safe_print(f"\n{status_badge(message, 'warning', self.theme)}")

    def tool_call(
        self,
        function_name: str,
        arguments: dict[str, Any],
        *,
        tool_call_id: str | None = None,
        step: int | None = None,
    ) -> None:
        colors = self._colors
        icons = self._icons
        assert colors is not None and icons is not None
        safe_print(f"\n{colors.warning}{icons.tool} Tool Call:{_A.RESET} {colors.bold}{colors.cyan}{function_name}{_A.RESET}")
        details = []
        if step is not None:
            details.append(f"Step {step}")
        if tool_call_id:
            details.append(f"id={tool_call_id}")
        if details:
            safe_print(f"{colors.muted}   {' | '.join(details)}{_A.RESET}")
        safe_print(f"{colors.muted}   Arguments:{_A.RESET}")

        truncated_args: dict[str, Any] = {}
        for key, value in arguments.items():
            value_str = str(value)
            truncated_args[key] = value_str[:200] + "..." if len(value_str) > 200 else value

        args_json = json.dumps(truncated_args, indent=2, ensure_ascii=False)
        for line in args_json.split("\n"):
            safe_print(f"   {colors.muted}{line}{_A.RESET}")

    def tool_result(
        self,
        result: ToolResult,
        *,
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        duration_ms: int | None = None,
        metadata: dict[str, Any] | None = None,
        policy_outcome: Any | None = None,
    ) -> None:
        colors = self._colors
        assert colors is not None
        detail_parts = []
        if tool_name:
            detail_parts.append(tool_name)
        if tool_call_id:
            detail_parts.append(f"id={tool_call_id}")
        if duration_ms is not None:
            detail_parts.append(f"{duration_ms}ms")
        if policy_outcome:
            detail_parts.append(f"policy={policy_outcome}")
        elif metadata and metadata.get("policy_outcome"):
            detail_parts.append(f"policy={metadata['policy_outcome']}")

        if result.success:
            result_text = result.content
            if len(result_text) > 300:
                result_text = result_text[:300] + f"{colors.muted}...{_A.RESET}"
            safe_print(f"{status_badge('Result:', 'success', self.theme)} {result_text}")
        else:
            safe_print(f"{status_badge('Error:', 'error', self.theme)} {colors.red}{result.error}{_A.RESET}")
        if detail_parts:
            safe_print(f"{colors.muted}   {' | '.join(detail_parts)}{_A.RESET}")
        affected_paths = metadata.get("affected_paths") if metadata else None
        if isinstance(affected_paths, list) and affected_paths:
            shown = ", ".join(str(path) for path in affected_paths[:5])
            if len(affected_paths) > 5:
                shown += f", +{len(affected_paths) - 5}"
            safe_print(f"{colors.muted}   affected_paths: {shown}{_A.RESET}")

    def max_steps_reached(self, message: str) -> None:
        safe_print(f"\n{status_badge(message, 'warning', self.theme)}")

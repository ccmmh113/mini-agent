"""File operation tools."""

import fnmatch
import re
from pathlib import Path
from typing import Any

import tiktoken

from .base import Tool, ToolResult


def truncate_text_by_tokens(
    text: str,
    max_tokens: int,
) -> str:
    """Truncate text by token count if it exceeds the limit.

    When text exceeds the specified token limit, performs intelligent truncation
    by keeping the front and back parts while truncating the middle.

    Args:
        text: Text to be truncated
        max_tokens: Maximum token limit

    Returns:
        str: Truncated text if it exceeds the limit, otherwise the original text.

    Example:
        >>> text = "very long text..." * 10000
        >>> truncated = truncate_text_by_tokens(text, 64000)
        >>> print(truncated)
    """
    encoding = tiktoken.get_encoding("cl100k_base")
    token_count = len(encoding.encode(text))

    # Return original text if under limit
    if token_count <= max_tokens:
        return text

    # Calculate token/character ratio for approximation
    char_count = len(text)
    ratio = token_count / char_count

    # Keep head and tail mode: allocate half space for each (with 5% safety margin)
    chars_per_half = int((max_tokens / 2) / ratio * 0.95)

    # Truncate front part: find nearest newline
    head_part = text[:chars_per_half]
    last_newline_head = head_part.rfind("\n")
    if last_newline_head > 0:
        head_part = head_part[:last_newline_head]

    # Truncate back part: find nearest newline
    tail_part = text[-chars_per_half:]
    first_newline_tail = tail_part.find("\n")
    if first_newline_tail > 0:
        tail_part = tail_part[first_newline_tail + 1 :]

    # Combine result
    truncation_note = f"\n\n... [Content truncated: {token_count} tokens -> ~{max_tokens} tokens limit] ...\n\n"
    return head_part + truncation_note + tail_part


def resolve_workspace_path(path: str, workspace_dir: Path) -> Path:
    """Resolve a user path and ensure it stays inside the workspace."""
    base_dir = workspace_dir.resolve(strict=False)
    file_path = Path(path)
    if not file_path.is_absolute():
        file_path = base_dir / file_path

    resolved_path = file_path.resolve(strict=False)
    try:
        resolved_path.relative_to(base_dir)
    except ValueError as exc:
        raise ValueError(f"Path is outside workspace: {path}") from exc

    return resolved_path


class ReadTool(Tool):
    """Read file content."""

    def __init__(self, workspace_dir: str = "."):
        """Initialize ReadTool with workspace directory.

        Args:
            workspace_dir: Base directory for resolving relative paths
        """
        self.workspace_dir = Path(workspace_dir).absolute()

    @property
    def name(self) -> str:
        return "read_file"

    @property
    def description(self) -> str:
        return (
            "Read file contents from the filesystem. Output always includes line numbers "
            "in format 'LINE_NUMBER|LINE_CONTENT' (1-indexed). Supports reading partial content "
            "by specifying line offset and limit for large files. "
            "You can call this tool multiple times in parallel to read different files simultaneously."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute or relative path to the file",
                },
                "offset": {
                    "type": "integer",
                    "description": "Starting line number (1-indexed). Use for large files to read from specific line",
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of lines to read. Use with offset for large files to read in chunks",
                },
            },
            "required": ["path"],
        }

    async def execute(self, path: str, offset: int | None = None, limit: int | None = None) -> ToolResult:
        """Execute read file."""
        try:
            file_path = resolve_workspace_path(path, self.workspace_dir)

            if not file_path.exists():
                return ToolResult(
                    success=False,
                    content="",
                    error=f"File not found: {path}",
                )

            # Read file content with line numbers
            with open(file_path, encoding="utf-8") as f:
                lines = f.readlines()

            # Apply offset and limit
            start = (offset - 1) if offset else 0
            end = (start + limit) if limit else len(lines)
            if start < 0:
                start = 0
            if end > len(lines):
                end = len(lines)

            selected_lines = lines[start:end]

            # Format with line numbers (1-indexed)
            numbered_lines = []
            for i, line in enumerate(selected_lines, start=start + 1):
                # Remove trailing newline for formatting
                line_content = line.rstrip("\n")
                numbered_lines.append(f"{i:6d}|{line_content}")

            content = "\n".join(numbered_lines)

            # Apply token truncation if needed
            max_tokens = 32000
            content = truncate_text_by_tokens(content, max_tokens)

            return ToolResult(success=True, content=content)
        except Exception as e:
            return ToolResult(success=False, content="", error=str(e))


class GlobTool(Tool):
    """Find files by glob pattern."""

    def __init__(self, workspace_dir: str = "."):
        self.workspace_dir = Path(workspace_dir).absolute()

    @property
    def name(self) -> str:
        return "glob"

    @property
    def description(self) -> str:
        return (
            "Find workspace files by glob pattern before reading them. Use this first to discover "
            "relevant paths, then call read_file on the specific files you need. This is read-only "
            "and can be called in parallel with other search/read tools."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Glob pattern to match files, for example '**/*.py' or 'mini_agent/**/*.py'",
                },
                "path": {
                    "type": "string",
                    "description": "Optional workspace-relative directory to search from. Defaults to '.'.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of matching files to return. Defaults to 100, max 500.",
                },
            },
            "required": ["pattern"],
        }

    async def execute(self, pattern: str, path: str = ".", limit: int = 100) -> ToolResult:
        """Execute glob file search."""
        try:
            root = resolve_workspace_path(path, self.workspace_dir)
            workspace = self.workspace_dir.resolve(strict=False)
            limit = max(1, min(int(limit), 500))

            if not root.exists():
                return ToolResult(success=False, content="", error=f"Search path not found: {path}")
            if not root.is_dir():
                return ToolResult(success=False, content="", error=f"Search path is not a directory: {path}")

            matches: list[str] = []
            truncated = False
            for candidate in sorted(root.glob(pattern)):
                if not candidate.is_file():
                    continue
                resolved = candidate.resolve(strict=False)
                try:
                    rel_path = resolved.relative_to(workspace)
                except ValueError:
                    continue
                matches.append(rel_path.as_posix())
                if len(matches) >= limit:
                    truncated = True
                    break

            content = "\n".join(matches) if matches else "No files matched."
            if truncated:
                content += f"\n... [truncated to {limit} matches]"
            return ToolResult(
                success=True,
                content=content,
                metadata={"match_count": len(matches), "truncated": truncated},
            )
        except Exception as e:
            return ToolResult(success=False, content="", error=str(e))


class GrepTool(Tool):
    """Search file contents by regular expression."""

    def __init__(self, workspace_dir: str = "."):
        self.workspace_dir = Path(workspace_dir).absolute()

    @property
    def name(self) -> str:
        return "grep"

    @property
    def description(self) -> str:
        return (
            "Search workspace file contents with a regular expression before reading files. Use this "
            "to locate symbols, text, and relevant lines, then call read_file for surrounding context. "
            "Results are formatted as 'path:line:content'. This is read-only and can run in parallel."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Python regular expression to search for.",
                },
                "path": {
                    "type": "string",
                    "description": "Optional workspace-relative directory or file to search. Defaults to '.'.",
                },
                "include": {
                    "type": "string",
                    "description": "Optional glob pattern for files to include, for example '**/*.py'. Defaults to all files.",
                },
                "exclude": {
                    "type": "string",
                    "description": "Optional glob pattern for files to exclude.",
                },
                "case_sensitive": {
                    "type": "boolean",
                    "description": "Whether matching is case-sensitive. Defaults to true.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of matches to return. Defaults to 100, max 500.",
                },
            },
            "required": ["pattern"],
        }

    async def execute(
        self,
        pattern: str,
        path: str = ".",
        include: str = "**/*",
        exclude: str | None = None,
        case_sensitive: bool = True,
        limit: int = 100,
    ) -> ToolResult:
        """Execute regex content search."""
        try:
            flags = 0 if case_sensitive else re.IGNORECASE
            try:
                regex = re.compile(pattern, flags)
            except re.error as exc:
                return ToolResult(success=False, content="", error=f"Invalid regex: {exc}")

            root = resolve_workspace_path(path, self.workspace_dir)
            workspace = self.workspace_dir.resolve(strict=False)
            limit = max(1, min(int(limit), 500))

            if not root.exists():
                return ToolResult(success=False, content="", error=f"Search path not found: {path}")

            candidates = [root] if root.is_file() else sorted(root.glob(include))
            matches: list[str] = []
            scanned_files = 0
            truncated = False

            for candidate in candidates:
                if not candidate.is_file():
                    continue
                resolved = candidate.resolve(strict=False)
                try:
                    rel_path = resolved.relative_to(workspace).as_posix()
                except ValueError:
                    continue
                if exclude and fnmatch.fnmatch(rel_path, exclude):
                    continue

                scanned_files += 1
                try:
                    with open(resolved, encoding="utf-8") as file:
                        for line_number, line in enumerate(file, start=1):
                            line_content = line.rstrip("\n")
                            if regex.search(line_content):
                                matches.append(f"{rel_path}:{line_number}:{line_content}")
                                if len(matches) >= limit:
                                    truncated = True
                                    break
                except UnicodeDecodeError:
                    continue
                if truncated:
                    break

            content = "\n".join(matches) if matches else "No matches found."
            if truncated:
                content += f"\n... [truncated to {limit} matches]"
            content = truncate_text_by_tokens(content, 32000)
            return ToolResult(
                success=True,
                content=content,
                metadata={
                    "match_count": len(matches),
                    "scanned_files": scanned_files,
                    "truncated": truncated,
                },
            )
        except Exception as e:
            return ToolResult(success=False, content="", error=str(e))


class WriteTool(Tool):
    """Write content to a file."""

    def __init__(self, workspace_dir: str = "."):
        """Initialize WriteTool with workspace directory.

        Args:
            workspace_dir: Base directory for resolving relative paths
        """
        self.workspace_dir = Path(workspace_dir).absolute()

    @property
    def name(self) -> str:
        return "write_file"

    @property
    def description(self) -> str:
        return (
            "Write content to a file. Will overwrite existing files completely. "
            "For existing files, you should read the file first using read_file. "
            "Prefer editing existing files over creating new ones unless explicitly needed."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute or relative path to the file",
                },
                "content": {
                    "type": "string",
                    "description": "Complete content to write (will replace existing content)",
                },
            },
            "required": ["path", "content"],
        }

    async def execute(self, path: str, content: str) -> ToolResult:
        """Execute write file."""
        try:
            file_path = resolve_workspace_path(path, self.workspace_dir)

            # Create parent directories if they don't exist
            file_path.parent.mkdir(parents=True, exist_ok=True)

            file_path.write_text(content, encoding="utf-8")
            return ToolResult(success=True, content=f"Successfully wrote to {file_path}")
        except Exception as e:
            return ToolResult(success=False, content="", error=str(e))


class EditTool(Tool):
    """Edit file by replacing text."""

    def __init__(self, workspace_dir: str = "."):
        """Initialize EditTool with workspace directory.

        Args:
            workspace_dir: Base directory for resolving relative paths
        """
        self.workspace_dir = Path(workspace_dir).absolute()

    @property
    def name(self) -> str:
        return "edit_file"

    @property
    def description(self) -> str:
        return (
            "Perform exact string replacement in a file. The old_str must match exactly "
            "and appear uniquely in the file, otherwise the operation will fail. "
            "You must read the file first before editing. Preserve exact indentation from the source."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute or relative path to the file",
                },
                "old_str": {
                    "type": "string",
                    "description": "Exact string to find and replace (must be unique in file)",
                },
                "new_str": {
                    "type": "string",
                    "description": "Replacement string (use for refactoring, renaming, etc.)",
                },
            },
            "required": ["path", "old_str", "new_str"],
        }

    async def execute(self, path: str, old_str: str, new_str: str) -> ToolResult:
        """Execute edit file."""
        try:
            file_path = resolve_workspace_path(path, self.workspace_dir)

            if not file_path.exists():
                return ToolResult(
                    success=False,
                    content="",
                    error=f"File not found: {path}",
                )

            content = file_path.read_text(encoding="utf-8")

            if old_str == "":
                return ToolResult(
                    success=False,
                    content="",
                    error="old_str must not be empty",
                )

            match_count = content.count(old_str)
            if match_count != 1:
                return ToolResult(
                    success=False,
                    content="",
                    error=f"Text must appear exactly once in file; found {match_count} matches",
                )

            new_content = content.replace(old_str, new_str)
            file_path.write_text(new_content, encoding="utf-8")

            return ToolResult(success=True, content=f"Successfully edited {file_path}")
        except Exception as e:
            return ToolResult(success=False, content="", error=str(e))

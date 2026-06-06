"""Test cases for tools."""

import asyncio
import tempfile
from pathlib import Path

import pytest

from mini_agent.tools import BashTool, EditTool, GlobTool, GrepTool, ReadTool, WriteTool


@pytest.mark.asyncio
async def test_read_tool():
    """Test read file tool."""
    print("\n=== Testing ReadTool ===")

    with tempfile.TemporaryDirectory() as workspace:
        file_path = Path(workspace) / "test.txt"
        file_path.write_text("Hello, World!", encoding="utf-8")

        tool = ReadTool(workspace_dir=workspace)
        result = await tool.execute(path="test.txt")

        assert result.success, f"Read failed: {result.error}"
        # ReadTool now returns content with line numbers in format: "LINE_NUMBER|LINE_CONTENT"
        assert "Hello, World!" in result.content, f"Content mismatch: {result.content}"
        assert "|Hello, World!" in result.content, f"Expected line number format: {result.content}"
        print("✅ ReadTool test passed")


@pytest.mark.asyncio
async def test_write_tool():
    """Test write file tool."""
    print("\n=== Testing WriteTool ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        file_path = Path(tmpdir) / "test.txt"

        tool = WriteTool(workspace_dir=tmpdir)
        result = await tool.execute(path="test.txt", content="Test content")

        assert result.success, f"Write failed: {result.error}"
        assert file_path.exists(), "File was not created"
        assert file_path.read_text() == "Test content", "Content mismatch"
        print("✅ WriteTool test passed")


@pytest.mark.asyncio
async def test_edit_tool():
    """Test edit file tool."""
    print("\n=== Testing EditTool ===")

    with tempfile.TemporaryDirectory() as workspace:
        file_path = Path(workspace) / "test.txt"
        file_path.write_text("Hello, World!", encoding="utf-8")

        tool = EditTool(workspace_dir=workspace)
        result = await tool.execute(
            path="test.txt", old_str="World", new_str="Agent"
        )

        assert result.success, f"Edit failed: {result.error}"
        content = file_path.read_text(encoding="utf-8")
        assert content == "Hello, Agent!", f"Content mismatch: {content}"
        print("✅ EditTool test passed")


@pytest.mark.asyncio
async def test_edit_tool_requires_unique_match():
    """EditTool should only replace one exact match."""
    with tempfile.TemporaryDirectory() as workspace:
        file_path = Path(workspace) / "test.txt"
        file_path.write_text("same\nsame\n", encoding="utf-8")

        tool = EditTool(workspace_dir=workspace)
        result = await tool.execute(path="test.txt", old_str="same", new_str="changed")

        assert not result.success
        assert "exactly once" in (result.error or "")
        assert file_path.read_text(encoding="utf-8") == "same\nsame\n"


@pytest.mark.asyncio
async def test_file_tools_reject_paths_outside_workspace():
    """File tools should not access paths outside their configured workspace."""
    with tempfile.TemporaryDirectory() as workspace:
        with tempfile.TemporaryDirectory() as outside_dir:
            outside_path = Path(outside_dir) / "outside.txt"
            outside_path.write_text("outside", encoding="utf-8")

            read_result = await ReadTool(workspace_dir=workspace).execute(path=str(outside_path))
            write_result = await WriteTool(workspace_dir=workspace).execute(path=str(outside_path), content="changed")
            edit_result = await EditTool(workspace_dir=workspace).execute(
                path=str(outside_path),
                old_str="outside",
                new_str="changed",
            )

            assert not read_result.success
            assert not write_result.success
            assert not edit_result.success
            assert "outside workspace" in (read_result.error or "")
            assert outside_path.read_text(encoding="utf-8") == "outside"


@pytest.mark.asyncio
async def test_glob_tool_finds_matching_files_inside_workspace():
    """GlobTool should return workspace-relative file paths for matching files."""
    with tempfile.TemporaryDirectory() as workspace:
        root = Path(workspace)
        (root / "src").mkdir()
        (root / "src" / "agent.py").write_text("print('agent')", encoding="utf-8")
        (root / "src" / "tool.txt").write_text("text", encoding="utf-8")
        (root / "README.md").write_text("# title", encoding="utf-8")

        result = await GlobTool(workspace_dir=workspace).execute(pattern="**/*.py")

        assert result.success, result.error
        assert "src/agent.py" in result.content
        assert "tool.txt" not in result.content
        assert result.metadata["match_count"] == 1


@pytest.mark.asyncio
async def test_glob_tool_rejects_search_root_outside_workspace():
    """GlobTool should not search outside the configured workspace."""
    with tempfile.TemporaryDirectory() as workspace:
        with tempfile.TemporaryDirectory() as outside:
            result = await GlobTool(workspace_dir=workspace).execute(pattern="*.py", path=outside)

            assert not result.success
            assert "outside workspace" in (result.error or "")


@pytest.mark.asyncio
async def test_grep_tool_finds_regex_matches_with_line_numbers():
    """GrepTool should search file contents and include path plus line number."""
    with tempfile.TemporaryDirectory() as workspace:
        root = Path(workspace)
        (root / "src").mkdir()
        (root / "src" / "agent.py").write_text(
            "class Agent:\n    pass\nclass AgentRunner:\n    pass\n",
            encoding="utf-8",
        )
        (root / "src" / "notes.txt").write_text("Agent notes\n", encoding="utf-8")

        result = await GrepTool(workspace_dir=workspace).execute(pattern=r"class Agent", include="**/*.py")

        assert result.success, result.error
        assert "src/agent.py:1:class Agent:" in result.content
        assert "src/agent.py:3:class AgentRunner:" in result.content
        assert "notes.txt" not in result.content
        assert result.metadata["match_count"] == 2


@pytest.mark.asyncio
async def test_grep_tool_reports_invalid_regex():
    """GrepTool should return a tool error for invalid regular expressions."""
    with tempfile.TemporaryDirectory() as workspace:
        result = await GrepTool(workspace_dir=workspace).execute(pattern="[")

        assert not result.success
        assert "Invalid regex" in (result.error or "")


@pytest.mark.asyncio
async def test_bash_tool():
    """Test bash command tool."""
    print("\n=== Testing BashTool ===")

    tool = BashTool()

    # Test successful command
    result = await tool.execute(command="echo 'Hello from bash'")
    assert result.success, f"Bash failed: {result.error}"
    assert "Hello from bash" in result.content, f"Output mismatch: {result.content}"
    print("✅ BashTool test passed")

    # Test failed command
    result = await tool.execute(command="exit 1")
    assert not result.success, "Command should have failed"
    print("✅ BashTool error handling test passed")


async def main():
    """Run all tool tests."""
    print("=" * 80)
    print("Running Tool Tests")
    print("=" * 80)

    await test_read_tool()
    await test_write_tool()
    await test_edit_tool()
    await test_bash_tool()

    print("\n" + "=" * 80)
    print("All tool tests passed! ✅")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())

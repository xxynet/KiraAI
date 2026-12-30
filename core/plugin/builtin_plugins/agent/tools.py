from __future__ import annotations

from typing import TYPE_CHECKING

from core.utils.tool_utils import BaseTool

if TYPE_CHECKING:
    from .main import AgentPlugin


class AgentTool(BaseTool):
    def __init__(self, plugin: AgentPlugin) -> None:
        super().__init__(ctx=plugin.ctx)
        self.plugin = plugin


class ReadFileTool(AgentTool):
    name = "read_file"
    description = "Read a plain text file (txt, html, py, etc..), an image file (jpg, png, gif, etc..) or an audio file (mp3, wav, etc..) in allowed read paths. Images follow the configured image processing mode: returned as raw image data attached to this result in native multimodal mode, or as a text description in VLM description mode. Audio files are transcribed to text via speech recognition."
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "File path relative to the current workspace, or an absolute/explicit data path within allowed roots",
            },
            "offset": {
                "type": "integer",
                "description": "Which line to start reading, defaults to 1. Ignored for image and audio files.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum lines to read, defaults to 200. Ignored for image and audio files.",
            },
        },
        "required": ["path"],
    }

    async def execute(self, event, **kwargs):
        return await self.plugin.read_file(event, **kwargs)


class WriteFileTool(AgentTool):
    name = "write_file"
    description = "Write content to a plain text file in allowed write paths. Creates the file if it doesn't exist, overwrites if it does."
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "File path relative to the current workspace, or an absolute/explicit data path within allowed roots",
            },
            "content": {
                "type": "string",
                "description": "Content to write to the file",
            },
        },
        "required": ["path", "content"],
    }

    async def execute(self, event, **kwargs):
        return await self.plugin.write_file(event, **kwargs)


class EditFileTool(AgentTool):
    name = "edit_file"
    description = "Edit a plain text file by replacing exact text. The oldText must match exactly (including whitespace). Better use this tool when you only want to modify or add a part of content to a file instead of using `write_file` to re-write the entire file"
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "File path relative to the current workspace, or an absolute/explicit data path within allowed roots",
            },
            "old_text": {
                "type": "string",
                "description": "Exact text to find and replace (must match exactly, including whitespace)",
            },
            "new_text": {
                "type": "string",
                "description": "New text to replace the old text with",
            },
        },
        "required": ["path", "old_text", "new_text"],
    }

    async def execute(self, event, **kwargs):
        return await self.plugin.edit_file(event, **kwargs)


class ListFilesTool(AgentTool):
    name = "list_files"
    description = "List files in a specified directory within allowed read paths"
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Directory path relative to the current workspace, or an absolute/explicit data path within allowed roots",
            },
            "offset": {
                "type": "integer",
                "description": "Which index to start displaying file or folder name, defaults to 1",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum file count to display, defaults to 20",
            },
        },
        "required": ["path"],
    }

    async def execute(self, event, **kwargs):
        return await self.plugin.list_files(event, **kwargs)


class GrepTool(AgentTool):
    name = "grep"
    description = (
        "Fast content search powered by ripgrep (with pure-Python fallback). "
        "Prefer this over reading files then searching manually. "
        "Supports regex patterns, glob filtering, context lines, and multiple output modes."
    )
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "The regex pattern to search for in file contents. Uses Python re syntax (ripgrep when available).",
            },
            "path": {
                "type": "string",
                "description": "File or directory to search, relative to the current workspace or within allowed roots.",
            },
            "output_mode": {
                "type": "string",
                "enum": ["files_with_matches", "content", "count"],
                "description": "Output format. 'files_with_matches' (default) returns file paths only. 'content' returns matching lines with line numbers. 'count' returns match counts per file.",
            },
            "context": {
                "type": "integer",
                "description": "Number of lines of context before and after each match. Only applies in 'content' mode. Defaults to 0.",
            },
            "case_insensitive": {
                "type": "boolean",
                "description": "If true, perform case-insensitive matching. Defaults to false.",
            },
            "glob": {
                "type": "string",
                "description": "Glob pattern to filter which files to search (e.g. '*.py', '**/*.ts'). Searches all files if omitted.",
            },
            "multiline": {
                "type": "boolean",
                "description": "If true, '.' in the pattern matches newlines and patterns can span multiple lines. Defaults to false.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of result lines to return. Defaults to 200. Use 0 for unlimited.",
            },
        },
        "required": ["pattern", "path"],
    }

    async def execute(self, event, **kwargs):
        return await self.plugin.grep(event, **kwargs)


class SearchFilesTool(AgentTool):
    name = "search_files"
    description = (
        "Fast file search by glob pattern. Returns matching file paths sorted by modification time (most recent first). "
        "Use this to find files by name or extension, e.g. '**/*.py' or 'src/**/*.ts'. "
        "For searching file contents, use the grep tool instead."
    )
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "Glob pattern to match files. Examples: '**/*.py', 'src/**/*.ts', '*.json'. Use '**' to match any depth.",
            },
            "path": {
                "type": "string",
                "description": "Directory to search, relative to the current workspace or within allowed roots. Defaults to the workspace.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of file paths to return. Defaults to 100.",
            },
        },
        "required": ["pattern"],
    }

    async def execute(self, event, **kwargs):
        return await self.plugin.search_files(event, **kwargs)


class ExecTool(AgentTool):
    name = "exec"
    description = "Execute a shell command. Proactively narrow its output to the current goal and retrieve only enough information to make the needed judgment. Prefer the command's own filtering, quantity, range, or summary capabilities; avoid dumping complete logs, large files, recursive directory listings, or other irrelevant content. Expand the scope gradually only when the available information is insufficient. DO NOT execute any harmful commands."
    parameters = {
        "type": "object",
        "properties": {
            "cmd": {"type": "string", "description": "Command to execute"},
            "work_dir": {
                "type": "string",
                "description": "Optional existing working directory. Relative paths are resolved from the current workspace. Defaults to the workspace.",
            },
            "background": {
                "type": "boolean",
                "description": "Whether to run the command in the background. Waits for the configured background wait time before returning a task ID, then sends the completed result to this session. Defaults to false.",
            },
        },
        "required": ["cmd"],
    }

    async def execute(self, event, **kwargs):
        return await self.plugin.exec(event, **kwargs)


class ManageBackgroundExecTool(AgentTool):
    name = "manage_background_exec"
    description = "List, inspect output from, or stop background shell commands started in the current session."
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list", "output", "stop"],
                "description": "Use 'list' to view running tasks, 'output' to view a task's current output, or 'stop' to stop a task.",
            },
            "task_id": {
                "type": "string",
                "description": "Required for the 'output' and 'stop' actions.",
            },
        },
        "required": ["action"],
    }

    async def execute(self, event, **kwargs):
        return await self.plugin.manage_background_exec(event, **kwargs)


AGENT_TOOLS = (
    ReadFileTool,
    WriteFileTool,
    EditFileTool,
    ListFilesTool,
    GrepTool,
    SearchFilesTool,
    ExecTool,
    ManageBackgroundExecTool,
)

"""Fixed dynamic-tool definitions for the Harness-mediated Developer path."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
)


class DeveloperToolProtocolError(ValueError):
    """A tool name or argument object is outside the fixed protocol."""


class _StrictArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    @field_validator("*", mode="before")
    @classmethod
    def _require_plain_utf8_strings(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                value.encode("utf-8", errors="strict")
            except UnicodeEncodeError as error:
                raise ValueError("string must be valid UTF-8") from error
        return value


class HarnessListFilesArguments(_StrictArguments):
    path: Annotated[StrictStr, Field(max_length=4096)] = "."


class HarnessReadFileArguments(_StrictArguments):
    path: Annotated[StrictStr, Field(max_length=4096)]
    start_line: Annotated[StrictInt, Field(ge=1, le=1_000_000_000)] | None = None
    max_lines: Annotated[StrictInt, Field(ge=1, le=1000)] | None = None


class HarnessWriteFileArguments(_StrictArguments):
    path: Annotated[StrictStr, Field(max_length=4096)]
    content: Annotated[StrictStr, Field(max_length=1_048_576)]
    expected_sha256: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


class HarnessReplaceInFileArguments(_StrictArguments):
    path: Annotated[StrictStr, Field(max_length=4096)]
    old_text: Annotated[StrictStr, Field(min_length=1, max_length=1_048_576)]
    new_text: Annotated[StrictStr, Field(max_length=1_048_576)]
    expected_sha256: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


class HarnessMkdirArguments(_StrictArguments):
    path: Annotated[StrictStr, Field(max_length=4096)]


class HarnessRunCommandArguments(_StrictArguments):
    command_id: Annotated[StrictStr, Field(max_length=128)]


type DeveloperToolArguments = (
    HarnessListFilesArguments
    | HarnessReadFileArguments
    | HarnessWriteFileArguments
    | HarnessReplaceInFileArguments
    | HarnessMkdirArguments
    | HarnessRunCommandArguments
)


_TOOL_DEFINITIONS: tuple[dict[str, object], ...] = (
    {
        "type": "function",
        "name": "harness_list_files",
        "description": "List entries in one workspace-relative directory.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "default": ".", "maxLength": 4096}},
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "harness_read_file",
        "description": (
            "Read a window of lines from one workspace-relative UTF-8 text file. Native "
            "file reading is disabled; use start_line (1-based) and max_lines to page "
            "through large files. The result starts with a header line giving the path, "
            "the returned line range and the total line count, then the lines."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "maxLength": 4096},
                "start_line": {"type": "integer", "minimum": 1, "maximum": 1000000000},
                "max_lines": {"type": "integer", "minimum": 1, "maximum": 1000},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "harness_write_file",
        "description": (
            "Write the whole UTF-8 content of a workspace-relative file. Without "
            "expected_sha256 the file must not exist yet; with it the current file must "
            "match that digest. Native file editing is disabled. For a change to part of an "
            "existing file prefer harness_replace_in_file."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "maxLength": 4096},
                "content": {"type": "string", "maxLength": 1048576},
                "expected_sha256": {
                    "anyOf": [
                        {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                        {"type": "null"},
                    ]
                },
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "harness_replace_in_file",
        "description": (
            "Edit an existing workspace-relative UTF-8 file by exact replacement. Native file "
            "editing is disabled; this is the way to change part of a file. old_text must "
            "occur exactly once in the current file (include enough surrounding lines to "
            "make it unique) or nothing is changed. Optional expected_sha256 is the digest "
            "of the whole file you based the edit on."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "maxLength": 4096},
                "old_text": {"type": "string", "minLength": 1, "maxLength": 1048576},
                "new_text": {"type": "string", "maxLength": 1048576},
                "expected_sha256": {
                    "anyOf": [
                        {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                        {"type": "null"},
                    ]
                },
            },
            "required": ["path", "old_text", "new_text"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "harness_mkdir",
        "description": "Create one workspace-relative directory.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "maxLength": 4096}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "harness_run_command",
        "description": "Run one configured Project command by its command ID.",
        "inputSchema": {
            "type": "object",
            "properties": {"command_id": {"type": "string", "maxLength": 128}},
            "required": ["command_id"],
            "additionalProperties": False,
        },
    },
)
_READ_ONLY_TOOL_DEFINITIONS = tuple(
    item
    for item in _TOOL_DEFINITIONS
    if item["name"] in ("harness_list_files", "harness_read_file", "harness_run_command")
)
_TOOL_NAMES = tuple(str(item["name"]) for item in _TOOL_DEFINITIONS)
_ARGUMENT_MODELS: Mapping[str, type[_StrictArguments]] = {
    "harness_list_files": HarnessListFilesArguments,
    "harness_read_file": HarnessReadFileArguments,
    "harness_write_file": HarnessWriteFileArguments,
    "harness_replace_in_file": HarnessReplaceInFileArguments,
    "harness_mkdir": HarnessMkdirArguments,
    "harness_run_command": HarnessRunCommandArguments,
}
_CANONICAL_TOOLS_JSON = tuple(
    json.dumps(
        definitions, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    for definitions in (_TOOL_DEFINITIONS, _READ_ONLY_TOOL_DEFINITIONS)
)


def developer_tool_names() -> tuple[str, ...]:
    """Return the fixed supported Developer tool names in protocol order."""
    return _TOOL_NAMES


def developer_tool_definitions(*, read_only: bool = False) -> list[dict[str, object]]:
    """Return detached copies of the fixed tool definitions for the session."""
    definitions = _READ_ONLY_TOOL_DEFINITIONS if read_only else _TOOL_DEFINITIONS
    return copy.deepcopy(list(definitions))


def is_canonical_developer_tool_definitions(value: object, *, read_only: bool) -> bool:
    """Whether the value matches the session's fixed ordered tool set."""
    if not isinstance(value, list):
        return False
    try:
        encoded = json.dumps(
            value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
        )
    except (TypeError, ValueError):
        return False
    return encoded == _CANONICAL_TOOLS_JSON[1 if read_only else 0]


def validate_developer_tool_arguments(
    tool_name: object, arguments: object
) -> DeveloperToolArguments:
    """Validate one strict UTF-8 JSON object against the fixed tool argument contract."""
    if not isinstance(tool_name, str) or tool_name not in _ARGUMENT_MODELS:
        raise DeveloperToolProtocolError("unsupported Developer tool")
    model = _ARGUMENT_MODELS[tool_name]
    try:
        return model.model_validate(arguments, strict=True)  # type: ignore[return-value]
    except ValidationError as error:
        raise DeveloperToolProtocolError("invalid Developer tool arguments") from error


__all__ = [
    "DeveloperToolArguments",
    "DeveloperToolProtocolError",
    "HarnessListFilesArguments",
    "HarnessMkdirArguments",
    "HarnessReadFileArguments",
    "HarnessReplaceInFileArguments",
    "HarnessRunCommandArguments",
    "HarnessWriteFileArguments",
    "developer_tool_definitions",
    "developer_tool_names",
    "is_canonical_developer_tool_definitions",
    "validate_developer_tool_arguments",
]

"""Fixed dynamic-tool definitions for the Harness-mediated Developer path."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError, field_validator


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


class HarnessWriteFileArguments(_StrictArguments):
    path: Annotated[StrictStr, Field(max_length=4096)]
    content: Annotated[StrictStr, Field(max_length=1_048_576)]
    expected_sha256: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


class HarnessMkdirArguments(_StrictArguments):
    path: Annotated[StrictStr, Field(max_length=4096)]


class HarnessRunCommandArguments(_StrictArguments):
    command_id: Annotated[StrictStr, Field(max_length=128)]


type DeveloperToolArguments = (
    HarnessListFilesArguments
    | HarnessReadFileArguments
    | HarnessWriteFileArguments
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
        "description": "Read one workspace-relative UTF-8 text file.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "maxLength": 4096}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "harness_write_file",
        "description": "Write UTF-8 text to a workspace-relative path; optional expected digest.",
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
_TOOL_NAMES = tuple(str(item["name"]) for item in _TOOL_DEFINITIONS)
_ARGUMENT_MODELS: Mapping[str, type[_StrictArguments]] = {
    "harness_list_files": HarnessListFilesArguments,
    "harness_read_file": HarnessReadFileArguments,
    "harness_write_file": HarnessWriteFileArguments,
    "harness_mkdir": HarnessMkdirArguments,
    "harness_run_command": HarnessRunCommandArguments,
}
_CANONICAL_TOOLS_JSON = json.dumps(
    _TOOL_DEFINITIONS, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
)


def developer_tool_names() -> tuple[str, ...]:
    """Return the fixed supported Developer tool names in protocol order."""
    return _TOOL_NAMES


def developer_tool_definitions() -> list[dict[str, object]]:
    """Return detached copies of the fixed tool definitions."""
    return copy.deepcopy(list(_TOOL_DEFINITIONS))


def is_canonical_developer_tool_definitions(value: object) -> bool:
    """Whether a JSON-compatible value exactly matches the fixed ordered definitions."""
    if not isinstance(value, list):
        return False
    try:
        encoded = json.dumps(
            value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
        )
    except (TypeError, ValueError):
        return False
    return encoded == _CANONICAL_TOOLS_JSON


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
    "HarnessRunCommandArguments",
    "HarnessWriteFileArguments",
    "developer_tool_definitions",
    "developer_tool_names",
    "is_canonical_developer_tool_definitions",
    "validate_developer_tool_arguments",
]

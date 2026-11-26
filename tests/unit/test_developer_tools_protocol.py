from __future__ import annotations

import copy

import pytest

from agent_harness.providers.codex.developer_tools_protocol import (
    DeveloperToolProtocolError,
    HarnessListFilesArguments,
    HarnessWriteFileArguments,
    developer_tool_definitions,
    developer_tool_names,
    is_canonical_developer_tool_definitions,
    validate_developer_tool_arguments,
)


def test_definitions_are_fixed_and_detached() -> None:
    definitions = developer_tool_definitions()
    assert developer_tool_names() == (
        "harness_list_files",
        "harness_read_file",
        "harness_write_file",
        "harness_replace_in_file",
        "harness_mkdir",
        "harness_run_command",
    )
    assert tuple(item["name"] for item in definitions) == developer_tool_names()
    assert all(item["type"] == "function" for item in definitions)
    assert all(item["inputSchema"]["additionalProperties"] is False for item in definitions)  # type: ignore[index]
    assert is_canonical_developer_tool_definitions(definitions, read_only=False)

    definitions[0]["name"] = "changed"
    definitions[0]["inputSchema"]["properties"]["path"]["default"] = ".."  # type: ignore[index]
    fresh = developer_tool_definitions()
    assert fresh[0]["name"] == "harness_list_files"
    assert fresh[0]["inputSchema"]["properties"]["path"]["default"] == "."  # type: ignore[index]
    assert not is_canonical_developer_tool_definitions(definitions, read_only=False)


def test_definitions_compare_canonically_but_reject_changes() -> None:
    definitions = developer_tool_definitions()
    reversed_first = dict(reversed(tuple(definitions[0].items())))
    definitions[0] = reversed_first
    assert is_canonical_developer_tool_definitions(definitions, read_only=False)

    changed = developer_tool_definitions()
    changed[0]["name"] = "harness_exec"
    assert not is_canonical_developer_tool_definitions(changed, read_only=False)
    changed = developer_tool_definitions()
    changed[0]["inputSchema"]["additionalProperties"] = True  # type: ignore[index]
    assert not is_canonical_developer_tool_definitions(changed, read_only=False)
    assert not is_canonical_developer_tool_definitions(
        tuple(developer_tool_definitions()), read_only=False
    )


def test_argument_validation_is_strict_and_defaults_only_list_path() -> None:
    result = validate_developer_tool_arguments("harness_list_files", {})
    assert result == HarnessListFilesArguments(path=".")
    listed = validate_developer_tool_arguments("harness_list_files", {"path": "src"})
    assert isinstance(listed, HarnessListFilesArguments)
    assert listed.path == "src"
    write = validate_developer_tool_arguments(
        "harness_write_file", {"path": "note.txt", "content": "hello", "expected_sha256": None}
    )
    assert write == HarnessWriteFileArguments(
        path="note.txt", content="hello", expected_sha256=None
    )


def test_range_read_and_replace_arguments_are_bounded() -> None:
    read = validate_developer_tool_arguments(
        "harness_read_file", {"path": "x", "start_line": 5, "max_lines": 1000}
    )
    assert read.model_dump()["start_line"] == 5
    replace = validate_developer_tool_arguments(
        "harness_replace_in_file", {"path": "x", "old_text": "a", "new_text": ""}
    )
    assert replace.model_dump()["expected_sha256"] is None
    for name, arguments in (
        ("harness_read_file", {"path": "x", "start_line": 0}),
        ("harness_read_file", {"path": "x", "max_lines": 1001}),
        ("harness_replace_in_file", {"path": "x", "old_text": "", "new_text": "b"}),
        ("harness_replace_in_file", {"path": "x", "old_text": "a"}),
    ):
        with pytest.raises(DeveloperToolProtocolError):
            validate_developer_tool_arguments(name, arguments)


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("harness_list_files", {"unexpected": 1}),
        ("harness_read_file", {"path": "x", "cwd": "/"}),
        ("harness_mkdir", {"path": 5}),
        ("harness_run_command", {"command_id": "build", "argv": ["sh"]}),
        ("harness_write_file", {"path": "x", "content": b"binary"}),
        ("harness_write_file", {"path": "x", "content": "x", "expected_sha256": "bad"}),
        ("harness_read_file", ["path"]),
    ],
)
def test_argument_validation_refuses_unknown_fields_and_wrong_types(
    name: str, arguments: object
) -> None:
    with pytest.raises(DeveloperToolProtocolError):
        validate_developer_tool_arguments(name, arguments)


def test_argument_validation_rejects_unsupported_names_and_non_utf8_surrogates() -> None:
    with pytest.raises(DeveloperToolProtocolError):
        validate_developer_tool_arguments("exec_command", {"cmd": "true"})
    with pytest.raises(DeveloperToolProtocolError):
        validate_developer_tool_arguments("harness_write_file", {"path": "x", "content": "\ud800"})


def test_argument_validation_bounds_paths_content_and_command_ids() -> None:
    with pytest.raises(DeveloperToolProtocolError):
        validate_developer_tool_arguments("harness_read_file", {"path": "x" * 4097})
    with pytest.raises(DeveloperToolProtocolError):
        validate_developer_tool_arguments(
            "harness_write_file", {"path": "x", "content": "x" * 1_048_577}
        )
    with pytest.raises(DeveloperToolProtocolError):
        validate_developer_tool_arguments("harness_run_command", {"command_id": "x" * 129})


def test_definitions_are_not_mutated_by_comparison() -> None:
    definitions = developer_tool_definitions()
    original = copy.deepcopy(definitions)
    assert is_canonical_developer_tool_definitions(definitions, read_only=False)
    assert definitions == original

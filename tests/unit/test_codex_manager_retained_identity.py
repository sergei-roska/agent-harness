"""The one shared retained manager-anchor identity comparison and its eight call sites."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from test_codex_manager_context import _retained_snapshot

from agent_harness.providers.codex.process_use_recovery import _same_manager

SRC = Path(__file__).resolve().parents[2] / "src" / "agent_harness"

# (module path under src/agent_harness, qualified function name) for each former open-coded
# model_dump(exclude={"observed_at"}) comparison.
SITES = [
    ("providers/codex/manager_context.py", "PinnedManagerAnchor.revalidate"),
    ("runtime/product_generation.py", "ProductRuntimeGeneration._derive_owner_composition"),
    ("runtime/product_owner_operation.py", "OwnerOperationLaunchEvidence.validate_for"),
    ("runtime/product_owner_operation.py", "_ProductOwnerActiveCleanupGuard.revalidate"),
    ("runtime/product_owner_operation.py", "ProductOwnerOperationCoordinator._prove_empty_subtree"),
    ("providers/codex/unit_stopper.py", "_request_stop_active_exact_unit"),
    ("providers/codex/process_use_launch.py", "journaled_spawn_scoped"),
    ("providers/codex/process_use_recovery.py", "_same_manager"),
]


def _functions(tree: ast.AST) -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{child.name}"
                found[name] = child
                visit(child, f"{name}.")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return found


def _calls(node: ast.AST, name: str) -> bool:
    return any(
        isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id == name
        for item in ast.walk(node)
    )


def test_no_open_coded_observed_at_comparison_remains() -> None:
    offenders = [
        str(path.relative_to(SRC))
        for path in SRC.rglob("*.py")
        if 'exclude={"observed_at"}' in path.read_text(encoding="ascii")
        and path.name != "manager_context.py"
    ]
    assert offenders == []


@pytest.mark.parametrize(("module", "function"), SITES)
def test_each_former_comparison_site_uses_the_shared_helper(module: str, function: str) -> None:
    tree = ast.parse((SRC / module).read_text(encoding="ascii"))
    functions = _functions(tree)
    assert function in functions, f"{function} not found in {module}"
    assert _calls(functions[function], "same_retained_manager_identity")


def test_recovery_same_manager_ignores_audit_fields_and_detects_mount_changes() -> None:
    base = _retained_snapshot()
    assert _same_manager(base, _retained_snapshot(mount_id_set_sha256="3" * 64, mount_count=99))
    assert not _same_manager(base, _retained_snapshot(cgroup2_mount_id=73))
    assert not _same_manager(
        base, _retained_snapshot(observer_mount_namespace={"device": 4, "inode": 4026531999})
    )

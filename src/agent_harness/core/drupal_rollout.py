"""Inspect committed Drupal REST removals for deployment review."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from agent_harness.core.workspaces import WorkspaceManager

_CONFIG_ID = re.compile(rb"""(?m)^plugin_id:\s*['"]?([\w:.-]+)['"]?[ \t]*$""")
_PLUGIN_ID = re.compile(
    rb"""(?:@RestResource\(|#\[RestResource\()\s*\*?\s*id"""
    rb"""\s*[=:]\s*['"]([\w:.-]+)['"]"""
)


@dataclass(frozen=True)
class DeletedRestPlugin:
    """One removed plugin and deleted resource configs matched to its declared ID."""

    path: str
    plugin_id: str | None
    deleted_resource_configs: tuple[str, ...]


@dataclass(frozen=True)
class DrupalRolloutReview:
    """Bounded committed evidence, not a statement about active site configuration."""

    task_id: str
    target_commit: str
    candidate_commit: str
    merge_base_commit: str
    deleted_plugins: tuple[DeletedRestPlugin, ...]

    @property
    def requires_deployment_review(self) -> bool:
        return bool(self.deleted_plugins)


def _is_plugin(path: str) -> bool:
    return "/src/Plugin/rest/resource/" in "/" + path and path.endswith(".php")


def _is_resource_config(path: str) -> bool:
    return PurePosixPath(path).match("rest.resource.*.yml")


def review_drupal_rest_removals(
    workspaces: WorkspaceManager, task_id: str, target_commit: str, candidate_commit: str
) -> DrupalRolloutReview:
    """Inspect exact commits through the Task's validated workspace Git boundary."""
    base, files = workspaces.read_deleted_commit_files(
        task_id,
        target_commit,
        candidate_commit,
        lambda path: _is_plugin(path) or _is_resource_config(path),
    )
    configs: dict[bytes, list[str]] = {}
    for path, content in files:
        if _is_resource_config(path):
            match = _CONFIG_ID.search(content)
            if match:
                configs.setdefault(match[1], []).append(path)
    plugins = []
    for path, content in files:
        if _is_plugin(path):
            match = _PLUGIN_ID.search(content)
            plugin_id = match[1] if match else None
            plugins.append(
                DeletedRestPlugin(
                    path=path,
                    plugin_id=plugin_id.decode("ascii") if plugin_id is not None else None,
                    deleted_resource_configs=tuple(configs.get(plugin_id, ()))
                    if plugin_id is not None
                    else (),
                )
            )
    return DrupalRolloutReview(task_id, target_commit, candidate_commit, base, tuple(plugins))

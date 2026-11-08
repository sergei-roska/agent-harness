from __future__ import annotations

import copy
import os
import stat
import tomllib
from pathlib import Path

import pytest

import agent_harness.providers.codex.profile_home as profile_home_module
from agent_harness.providers.codex.profile_home import (
    CHILD_ENVIRONMENT_KEYS,
    CODEX_CONFIG_TOML,
    DISABLED_FEATURES,
    CodexConfigLayerError,
    CodexProfileHomeIntegrityError,
    CodexProfileHomeInvalidInput,
    CodexProfileHomePathError,
    CodexProfileLayout,
    build_app_server_argv,
    build_child_environment,
    inspect_auth_file_identity,
    prepare_launch,
    prepare_profile_home,
    validate_config_read_layers,
    verify_auth_file_identity,
    verify_home_integrity,
    write_config,
)


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "profiles"
    path.mkdir()
    return path


@pytest.fixture
def binary(tmp_path: Path) -> Path:
    path = tmp_path / "codex"
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def test_layout_creation_and_permissions(root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    assert layout.codex_home == root / "acct-main" / "codex"
    assert layout.home == root / "acct-main" / "home"
    assert layout.tmp == root / "acct-main" / "tmp"
    assert layout.xdg_config_home == layout.home / ".config"
    assert layout.xdg_data_home == layout.home / ".local" / "share"
    assert layout.xdg_cache_home == layout.home / ".cache"
    assert layout.xdg_state_home == layout.home / ".local" / "state"
    for path in (
        layout.profile_dir,
        layout.codex_home,
        layout.home,
        layout.tmp,
        layout.xdg_config_home,
        layout.xdg_data_home,
        layout.xdg_cache_home,
        layout.xdg_state_home,
        layout.home / ".local",
    ):
        assert path.is_dir() and not path.is_symlink()
        assert _mode(path) == 0o700, path


def test_layout_is_idempotent_and_repairs_loose_mode(root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    layout.tmp.chmod(0o755)
    marker = layout.codex_home / "auth.json"
    marker.write_text("{}")
    again = prepare_profile_home(root, "acct-main")
    assert again == layout
    assert _mode(layout.tmp) == 0o700
    assert marker.read_text() == "{}"


@pytest.mark.parametrize(
    "bad",
    ["", "..", "../x", "a/b", "A", "x" * 65, ".hidden", "a..b", "a/../b", "-a", "a b", "a\x00b"],
)
def test_profile_id_must_be_opaque_id(root: Path, bad: str) -> None:
    with pytest.raises(CodexProfileHomeInvalidInput):
        prepare_profile_home(root, bad)
    assert list(root.iterdir()) == []


def test_profile_id_must_be_str(root: Path) -> None:
    with pytest.raises(CodexProfileHomeInvalidInput):
        prepare_profile_home(root, 5)  # type: ignore[arg-type]


def test_root_must_be_absolute_existing_real_directory(tmp_path: Path, root: Path) -> None:
    with pytest.raises(CodexProfileHomeInvalidInput):
        prepare_profile_home(Path("relative"), "acct-main")
    with pytest.raises(CodexProfileHomeInvalidInput):
        prepare_profile_home(tmp_path / "missing", "acct-main")
    with pytest.raises(CodexProfileHomeInvalidInput):
        prepare_profile_home(root / ".." / "profiles", "acct-main")
    file_root = tmp_path / "file"
    file_root.write_text("x")
    with pytest.raises(CodexProfileHomePathError):
        prepare_profile_home(file_root, "acct-main")
    link_root = tmp_path / "link"
    link_root.symlink_to(root, target_is_directory=True)
    with pytest.raises(CodexProfileHomePathError):
        prepare_profile_home(link_root, "acct-main")
    assert list(root.iterdir()) == []


@pytest.mark.parametrize(
    "relative",
    ["acct-main", "acct-main/codex", "acct-main/home", "acct-main/home/.local", "acct-main/tmp"],
)
def test_symlinked_component_is_refused(tmp_path: Path, root: Path, relative: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(outside, target_is_directory=True)
    with pytest.raises(CodexProfileHomePathError):
        prepare_profile_home(root, "acct-main")
    assert list(outside.iterdir()) == []


def test_non_directory_component_is_refused(root: Path) -> None:
    (root / "acct-main").mkdir()
    (root / "acct-main" / "codex").write_text("x")
    with pytest.raises(CodexProfileHomePathError):
        prepare_profile_home(root, "acct-main")


def test_config_content_parses_to_exact_hardened_values() -> None:
    parsed = tomllib.loads(CODEX_CONFIG_TOML)
    assert parsed == {
        "approval_policy": "on-request",
        "sandbox_mode": "workspace-write",
        "web_search": "disabled",
        "project_root_markers": [],
        "project_doc_max_bytes": 0,
        "cli_auth_credentials_store": "file",
        "sandbox_workspace_write": {
            "network_access": False,
            "exclude_slash_tmp": True,
            "exclude_tmpdir_env_var": True,
        },
        "skills": {"bundled": {"enabled": False}},
        "analytics": {"enabled": False},
        "features": {name: False for name in DISABLED_FEATURES},
    }
    for required in (
        "plugins",
        "apps",
        "hooks",
        "plugin_sharing",
        "goals",
        "multi_agent",
        "skill_search",
        "memories",
    ):
        assert required in DISABLED_FEATURES
    assert len(set(DISABLED_FEATURES)) == len(DISABLED_FEATURES)
    for forbidden in ("mcp_servers", "profiles", "hooks.", "instructions", "model_provider"):
        assert forbidden not in parsed
    CODEX_CONFIG_TOML.encode("ascii")


def test_config_is_regenerated_over_tampered_file(root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    write_config(layout)
    assert layout.config_path.read_text() == CODEX_CONFIG_TOML
    assert _mode(layout.config_path) == 0o600
    layout.config_path.write_text('sandbox_mode = "danger-full-access"\n[mcp_servers.x]\n')
    layout.config_path.chmod(0o644)
    write_config(layout)
    assert layout.config_path.read_text() == CODEX_CONFIG_TOML
    assert _mode(layout.config_path) == 0o600
    assert [p.name for p in layout.codex_home.iterdir()] == ["config.toml"]


def test_config_symlink_is_replaced_not_followed(tmp_path: Path, root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    victim = tmp_path / "victim.toml"
    victim.write_text("keep")
    layout.config_path.symlink_to(victim)
    write_config(layout)
    assert victim.read_text() == "keep"
    assert not layout.config_path.is_symlink()
    assert layout.config_path.read_text() == CODEX_CONFIG_TOML


def test_config_directory_in_place_is_refused_without_leftovers(root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    layout.config_path.mkdir()
    with pytest.raises(CodexProfileHomePathError):
        write_config(layout)
    assert [p.name for p in layout.codex_home.iterdir()] == ["config.toml"]


def test_environment_has_exact_keys_and_ignores_os_environ(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in {
        "OPENAI_API_KEY": "sk-poison",
        "CODEX_API_KEY": "poison",
        "CODEX_ACCESS_TOKEN": "poison",
        "CODEX_AUTH_FILE": "poison",
        "CODEX_SQLITE_HOME": "/poison",
        "CODEX_HOME": "/poison/codex",
        "HOME": "/poison/home",
        "TMPDIR": "/poison/tmp",
        "XDG_CONFIG_HOME": "/poison/xdg",
        "LANG": "poison",
        "PATH": "/poison/bin",
    }.items():
        monkeypatch.setenv(name, value)
    layout = prepare_profile_home(root, "acct-main")
    env = build_child_environment(layout, path="/usr/bin:/bin")
    assert sorted(env) == sorted(CHILD_ENVIRONMENT_KEYS)
    assert dict(env) == {
        "CODEX_HOME": str(layout.codex_home),
        "HOME": str(layout.home),
        "TMPDIR": str(layout.tmp),
        "XDG_CONFIG_HOME": str(layout.xdg_config_home),
        "XDG_DATA_HOME": str(layout.xdg_data_home),
        "XDG_CACHE_HOME": str(layout.xdg_cache_home),
        "XDG_STATE_HOME": str(layout.xdg_state_home),
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
    }
    assert not any("poison" in value for value in env.values())
    with pytest.raises(TypeError):
        env["OPENAI_API_KEY"] = "x"  # type: ignore[index]


@pytest.mark.parametrize("bad", ["", None, 5, "a\x00b", "a\nb"])
def test_environment_requires_explicit_valid_path(root: Path, bad: object) -> None:
    layout = prepare_profile_home(root, "acct-main")
    with pytest.raises(CodexProfileHomeInvalidInput):
        build_child_environment(layout, path=bad)  # type: ignore[arg-type]


def test_argv_is_exact_for_valid_binary(binary: Path) -> None:
    assert build_app_server_argv(binary) == (
        str(binary),
        "app-server",
        "--strict-config",
        "--listen",
        "stdio://",
    )


def test_argv_rejects_unsafe_binary(tmp_path: Path, binary: Path) -> None:
    with pytest.raises(CodexProfileHomeInvalidInput):
        build_app_server_argv(Path("codex"))
    with pytest.raises(CodexProfileHomeInvalidInput):
        build_app_server_argv(tmp_path / "missing")
    with pytest.raises(CodexProfileHomeInvalidInput):
        build_app_server_argv(tmp_path)
    with pytest.raises(CodexProfileHomeInvalidInput):
        build_app_server_argv(tmp_path / "sub" / ".." / "codex")
    plain = tmp_path / "plain"
    plain.write_text("x")
    plain.chmod(0o644)
    with pytest.raises(CodexProfileHomeInvalidInput):
        build_app_server_argv(plain)
    with pytest.raises(CodexProfileHomeInvalidInput):
        build_app_server_argv(str(binary))  # type: ignore[arg-type]


def test_prepare_launch_combines_everything(root: Path, binary: Path) -> None:
    spec = prepare_launch(root, "acct-main", binary, path="/usr/bin")
    assert spec.argv[0] == str(binary)
    assert spec.env["CODEX_HOME"] == str(spec.layout.codex_home)
    assert spec.layout.config_path.read_text() == CODEX_CONFIG_TOML


def test_developer_mediated_launch_uses_fixed_read_only_profile(root: Path, binary: Path) -> None:
    spec = prepare_launch(root, "acct-main", binary, path="/usr/bin", developer_mediated=True)
    expected = (
        CODEX_CONFIG_TOML.replace(
            'sandbox_mode = "workspace-write"', 'sandbox_mode = "read-only"', 1
        )
        + "shell_tool = false\nview_image = false\nsleep_tool = false\n"
    )
    assert spec.layout.config_path.read_bytes() == expected.encode("ascii")
    config = tomllib.loads(expected)
    assert config["sandbox_mode"] == "read-only"
    assert config["features"]["shell_tool"] is False
    assert config["features"]["view_image"] is False
    assert config["features"]["sleep_tool"] is False
    assert "unified_exec" not in config["features"]

    write_config(spec.layout)
    assert spec.layout.config_path.read_bytes() == CODEX_CONFIG_TOML.encode("ascii")


@pytest.mark.parametrize("bad", [1, 0, None, "yes"])
def test_profile_mode_is_a_strict_boolean(root: Path, binary: Path, bad: object) -> None:
    with pytest.raises(TypeError, match="developer_mediated must be a bool"):
        prepare_launch(
            root,
            "acct-main",
            binary,
            path="/usr/bin",
            developer_mediated=bad,  # type: ignore[arg-type]
        )
    assert list(root.iterdir()) == []


def test_prepare_launch_failure_creates_nothing(root: Path, tmp_path: Path) -> None:
    with pytest.raises(CodexProfileHomeInvalidInput):
        prepare_launch(root, "acct-main", tmp_path / "missing", path="/usr/bin")
    assert list(root.iterdir()) == []


@pytest.mark.parametrize(
    "relative",
    [
        "AGENTS.md",
        "AGENTS.override.md",
        "agents.MD",
        "notes.md",
        "README.md",
        "hooks.json",
        ".env",
        ".env.local",
        ".ENV",
        "rules",
        "my.rules",
        "prompts",
        "plugins",
        "skills/my-skill",
        "skills/notes.md",
    ],
)
def test_integrity_refuses_foreign_instruction_sources_in_codex_home(
    root: Path, relative: str
) -> None:
    layout = prepare_profile_home(root, "acct-main")
    target = layout.codex_home / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if relative in ("rules", "prompts", "plugins", "skills/my-skill"):
        target.mkdir()
    else:
        target.write_text("SECRET-CONTENT")
    with pytest.raises(CodexProfileHomeIntegrityError) as info:
        verify_home_integrity(layout)
    assert str(target) in str(info.value)
    assert "SECRET-CONTENT" not in str(info.value)


@pytest.mark.parametrize("name", [".agents", ".codex"])
def test_integrity_refuses_foreign_sources_in_child_home(root: Path, name: str) -> None:
    layout = prepare_profile_home(root, "acct-main")
    (layout.home / name).mkdir()
    with pytest.raises(CodexProfileHomeIntegrityError) as info:
        verify_home_integrity(layout)
    assert str(layout.home / name) in str(info.value)


def test_integrity_refuses_symlinked_skills(tmp_path: Path, root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    outside = tmp_path / "outside-skills"
    (outside / ".system").mkdir(parents=True)
    (layout.codex_home / "skills").symlink_to(outside, target_is_directory=True)
    with pytest.raises(CodexProfileHomeIntegrityError):
        verify_home_integrity(layout)
    (layout.codex_home / "skills").unlink()
    (layout.codex_home / "skills").mkdir()
    (layout.codex_home / "skills" / ".system").symlink_to(outside, target_is_directory=True)
    with pytest.raises(CodexProfileHomeIntegrityError):
        verify_home_integrity(layout)


def test_integrity_allows_codex_runtime_state(root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    for name in ("state_5.sqlite", "state_5.sqlite-wal", "logs_2.sqlite", "installation_id"):
        (layout.codex_home / name).write_text("x")
    auth_file = layout.codex_home / "auth.json"
    auth_file.write_text("{}")
    auth_file.chmod(0o600)
    for name in ("tmp", "sessions", "archived_sessions", "log"):
        (layout.codex_home / name).mkdir()
    (layout.codex_home / "skills" / ".system" / "skill-installer").mkdir(parents=True)
    (layout.home / ".cache" / "x").mkdir()
    verify_home_integrity(layout)


def test_auth_file_metadata_is_private_and_contains_no_file_content(root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    auth_file = layout.codex_home / "auth.json"
    auth_file.write_text("non-secret test marker", encoding="ascii")
    auth_file.chmod(0o600)

    identity = verify_home_integrity(layout)

    assert identity is not None
    assert identity.owner_uid == os.geteuid()
    assert identity.mode == 0o600
    assert identity.link_count == 1
    assert "non-secret test marker" not in repr(identity)


@pytest.mark.parametrize("mode", [0o644, 0o700, 0o200, 0o4700])
def test_auth_file_refuses_unsafe_metadata_without_exposing_contents(root: Path, mode: int) -> None:
    layout = prepare_profile_home(root, "acct-main")
    auth_file = layout.codex_home / "auth.json"
    auth_file.write_text("non-secret test marker", encoding="ascii")
    auth_file.chmod(mode)

    with pytest.raises(CodexProfileHomeIntegrityError) as info:
        verify_home_integrity(layout)

    assert "non-secret test marker" not in str(info.value)


def test_auth_file_refuses_symlinks_and_hardlinks(tmp_path: Path, root: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    auth_file = layout.codex_home / "auth.json"
    target = tmp_path / "outside-auth"
    target.write_text("non-secret test marker", encoding="ascii")
    target.chmod(0o600)

    auth_file.symlink_to(target)
    with pytest.raises(CodexProfileHomeIntegrityError):
        verify_home_integrity(layout)

    auth_file.unlink()
    os.link(target, auth_file)
    with pytest.raises(CodexProfileHomeIntegrityError):
        verify_home_integrity(layout)

    auth_file.unlink()
    auth_file.mkdir()
    with pytest.raises(CodexProfileHomeIntegrityError):
        verify_home_integrity(layout)

    auth_file.rmdir()
    os.mkfifo(auth_file)
    with pytest.raises(CodexProfileHomeIntegrityError):
        verify_home_integrity(layout)


def test_auth_file_refuses_codex_directory_replacement_during_inspection(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = prepare_profile_home(root, "acct-main")
    auth_file = layout.codex_home / "auth.json"
    auth_file.write_text("safe detached test file", encoding="ascii")
    auth_file.chmod(0o600)
    detached = layout.profile_dir / "codex-detached"
    replacement_auth = layout.codex_home / "auth.json"
    original_open = profile_home_module._private_directory_fd
    replaced = False

    def replace_codex_after_open(parent_fd: int, name: str) -> int:
        nonlocal replaced
        descriptor = original_open(parent_fd, name)
        if name == "codex" and not replaced:
            replaced = True
            layout.codex_home.rename(detached)
            layout.codex_home.mkdir(mode=0o700)
            replacement_auth.write_text("unsafe replacement", encoding="ascii")
            replacement_auth.chmod(0o644)
        return descriptor

    monkeypatch.setattr(profile_home_module, "_private_directory_fd", replace_codex_after_open)
    with pytest.raises(CodexProfileHomeIntegrityError):
        inspect_auth_file_identity(layout)

    assert replaced
    assert stat.S_IMODE(os.lstat(replacement_auth).st_mode) == 0o644


def test_auth_file_refuses_foreign_owner_metadata(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = prepare_profile_home(root, "acct-main")
    auth_file = layout.codex_home / "auth.json"
    auth_file.write_text("non-secret test marker", encoding="ascii")
    auth_file.chmod(0o600)
    real_fstat = os.fstat

    def foreign_owner(descriptor: int) -> os.stat_result:
        info = real_fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            return info
        return os.stat_result(
            (
                info.st_mode,
                info.st_ino,
                info.st_dev,
                info.st_nlink,
                info.st_uid + 1,
                info.st_gid,
                info.st_size,
                info.st_atime,
                info.st_mtime,
                info.st_ctime,
            )
        )

    monkeypatch.setattr(os, "fstat", foreign_owner)
    with pytest.raises(CodexProfileHomeIntegrityError):
        verify_home_integrity(layout)


def test_auth_file_identity_revalidation_refuses_replacement(root: Path, binary: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    auth_file = layout.codex_home / "auth.json"
    auth_file.write_text("first non-secret test marker", encoding="ascii")
    auth_file.chmod(0o600)
    launch = prepare_launch(root, "acct-main", binary, path="/usr/bin")
    assert launch.auth_file_identity == inspect_auth_file_identity(layout)

    replacement = layout.codex_home / "replacement-auth"
    replacement.write_text("second non-secret test marker", encoding="ascii")
    replacement.chmod(0o600)
    replacement.replace(auth_file)

    with pytest.raises(CodexProfileHomeIntegrityError) as info:
        verify_auth_file_identity(layout, launch.auth_file_identity)
    assert "test marker" not in str(info.value)


def test_auth_file_identity_revalidation_refuses_absent_to_present(
    root: Path, binary: Path
) -> None:
    launch = prepare_launch(root, "acct-main", binary, path="/usr/bin")
    assert launch.auth_file_identity is None
    auth_file = launch.layout.codex_home / "auth.json"
    auth_file.write_text("non-secret test marker", encoding="ascii")
    auth_file.chmod(0o600)

    with pytest.raises(CodexProfileHomeIntegrityError):
        verify_auth_file_identity(launch.layout, launch.auth_file_identity)


def test_prepare_launch_refuses_foreign_source_and_writes_nothing(root: Path, binary: Path) -> None:
    layout = prepare_profile_home(root, "acct-main")
    (layout.codex_home / "AGENTS.md").write_text("x")
    with pytest.raises(CodexProfileHomeIntegrityError):
        prepare_launch(root, "acct-main", binary, path="/usr/bin")
    assert not layout.config_path.exists()


def test_prepare_launch_accepts_second_launch_with_runtime_state(root: Path, binary: Path) -> None:
    first = prepare_launch(root, "acct-main", binary, path="/usr/bin")
    (first.layout.codex_home / "skills" / ".system" / "x").mkdir(parents=True)
    (first.layout.codex_home / "state_5.sqlite").write_text("x")
    second = prepare_launch(root, "acct-main", binary, path="/usr/bin")
    assert second.layout == first.layout


def _layers_result(root: Path) -> tuple[dict[str, object], CodexProfileLayout]:
    layout = prepare_profile_home(root, "acct-main")
    user = {
        "name": {"type": "user", "file": str(layout.config_path), "profile": None},
        "version": "sha256:x",
        "config": tomllib.loads(CODEX_CONFIG_TOML),
    }
    return {"layers": [user]}, layout


def _layers_result_for_mode(
    root: Path, *, developer_mediated: bool
) -> tuple[dict[str, object], CodexProfileLayout]:
    layout = prepare_profile_home(root, "acct-main")
    expected = CODEX_CONFIG_TOML
    if developer_mediated:
        expected = (
            CODEX_CONFIG_TOML.replace(
                'sandbox_mode = "workspace-write"', 'sandbox_mode = "read-only"', 1
            )
            + "shell_tool = false\nview_image = false\nsleep_tool = false\n"
        )
    user = {
        "name": {"type": "user", "file": str(layout.config_path), "profile": None},
        "version": "sha256:x",
        "config": tomllib.loads(expected),
    }
    return {"layers": [user]}, layout


def test_layer_validator_pins_the_selected_profile_mode(root: Path) -> None:
    mediated, layout = _layers_result_for_mode(root, developer_mediated=True)
    validate_config_read_layers(mediated, layout, developer_mediated=True)
    with pytest.raises(CodexConfigLayerError, match="generated config"):
        validate_config_read_layers(mediated, layout)

    native, native_layout = _layers_result(root)
    validate_config_read_layers(native, native_layout)
    with pytest.raises(CodexConfigLayerError, match="generated config"):
        validate_config_read_layers(native, native_layout, developer_mediated=True)


def test_layer_validator_accepts_user_layer_alone_or_with_empty_system(root: Path) -> None:
    result, layout = _layers_result(root)
    validate_config_read_layers(result, layout)
    system = {"name": {"type": "system", "file": "/etc/codex/config.toml"}, "config": {}}
    with_system = {"layers": [*result["layers"], system]}  # type: ignore[misc]
    validate_config_read_layers(with_system, layout)


def test_layer_validator_refuses_everything_else(root: Path) -> None:
    result, layout = _layers_result(root)
    user = result["layers"][0]  # type: ignore[index]

    def refused(layers: object) -> None:
        with pytest.raises(CodexConfigLayerError):
            validate_config_read_layers({"layers": layers}, layout)

    system_nonempty = {
        "name": {"type": "system", "file": "/etc/codex/config.toml"},
        "config": {"approval_policy": "never"},
    }
    refused([user, system_nonempty])
    for kind in ("mdm", "legacyManagedConfigTomlFromFile", "project", "sessionFlags"):
        refused([user, {"name": {"type": kind, "file": "/x"}, "config": {}}])
    other_user = copy.deepcopy(user)
    other_user["name"]["file"] = "/home/someone/.codex/config.toml"
    refused([other_user])
    refused([user, copy.deepcopy(user)])
    tampered = copy.deepcopy(user)
    tampered["config"]["sandbox_mode"] = "danger-full-access"
    refused([tampered])
    profiled = copy.deepcopy(user)
    profiled["name"]["profile"] = "p"
    refused([profiled])
    refused([])
    refused(None)
    refused([{"config": {}}])
    refused(["x"])
    with pytest.raises(CodexConfigLayerError):
        validate_config_read_layers({}, layout)

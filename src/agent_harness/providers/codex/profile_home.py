"""Harness-owned Codex profile home, hardened config and launch specification.

Pure and offline: this module creates a per-profile directory layout, renders the
generated config.toml, builds the child environment from scratch and builds the
exact argv. It never starts a process and never reads os.environ.
"""

from __future__ import annotations

import errno
import os
import secrets
import stat
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId

_ID = TypeAdapter(OpaqueId)
_DIR_MODE = 0o700
_FILE_MODE = 0o600
_CONFIG_NAME = "config.toml"
_AUTH_FILE_NAME = "auth.json"

# Features that load external content, spawn agents, reach external services or
# expose non-Harness control surfaces. Each is accepted by --strict-config on
# an earlier CLI release (verified read-only with --print-startup-config).
DISABLED_FEATURES: tuple[str, ...] = (
    "plugins",
    "apps",
    "hooks",
    "plugin_sharing",
    "goals",
    "multi_agent",
    "skill_search",
    "memories",
    "remote_plugin",
    "skill_mcp_dependency_install",
    "tool_suggest",
    "browser_use",
    "browser_use_external",
    "browser_use_full_cdp_access",
    "computer_use",
    "image_generation",
    "daemon_auto_start",
    "guardian_approval",
    "fast_mode",
    "ultrafast_mode",
)

CODEX_CONFIG_TOML = "".join(
    (
        'approval_policy = "on-request"\n',
        'sandbox_mode = "workspace-write"\n',
        'web_search = "disabled"\n',
        "project_root_markers = []\n",
        "project_doc_max_bytes = 0\n",
        'cli_auth_credentials_store = "file"\n',
        "\n[sandbox_workspace_write]\n",
        "network_access = false\n",
        "exclude_slash_tmp = true\n",
        "exclude_tmpdir_env_var = true\n",
        "\n[skills.bundled]\n",
        "enabled = false\n",
        "\n[analytics]\n",
        "enabled = false\n",
        "\n[features]\n",
    )
) + "".join(f"{name} = false\n" for name in DISABLED_FEATURES)

_DEVELOPER_MEDIATED_FEATURES: tuple[str, ...] = (
    "shell_tool",
    "view_image",
    "sleep_tool",
)
_DEVELOPER_MEDIATED_CONFIG_TOML = CODEX_CONFIG_TOML.replace(
    'sandbox_mode = "workspace-write"', 'sandbox_mode = "read-only"', 1
) + "".join(f"{name} = false\n" for name in _DEVELOPER_MEDIATED_FEATURES)

CHILD_ENVIRONMENT_KEYS: tuple[str, ...] = (
    "CODEX_HOME",
    "HOME",
    "LANG",
    "PATH",
    "TMPDIR",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
)


class CodexProfileHomeError(Exception):
    """Base error for Codex profile home preparation."""


class CodexProfileHomeInvalidInput(CodexProfileHomeError):
    """A root, profile ID, PATH value or binary path is invalid."""


class CodexProfileHomePathError(CodexProfileHomeError):
    """A layout component is unsafe (symlink, wrong type, foreign owner)."""


class CodexProfileHomeIntegrityError(CodexProfileHomeError):
    """The home holds an instruction or extension source the Harness did not write."""


class CodexConfigLayerError(CodexProfileHomeError):
    """A config/read result reports a layer other than the generated one."""


@dataclass(frozen=True)
class CodexProfileLayout:
    """Absolute paths of one prepared profile home."""

    profile_id: str
    profile_dir: Path
    codex_home: Path
    home: Path
    tmp: Path
    xdg_config_home: Path
    xdg_data_home: Path
    xdg_cache_home: Path
    xdg_state_home: Path

    @property
    def config_path(self) -> Path:
        return self.codex_home / _CONFIG_NAME


@dataclass(frozen=True)
class CodexAuthFileIdentity:
    """Metadata identity for a private auth file; contains no credential bytes."""

    device: int
    inode: int
    owner_uid: int
    mode: int
    link_count: int
    size: int
    modified_ns: int
    changed_ns: int


@dataclass(frozen=True)
class CodexLaunchSpec:
    """Exact argv and from-scratch child environment for one app-server launch."""

    argv: tuple[str, ...]
    env: Mapping[str, str]
    layout: CodexProfileLayout
    auth_file_identity: CodexAuthFileIdentity | None = None


def _layout_for(root: Path, profile_id: str) -> CodexProfileLayout:
    profile_dir = root / profile_id
    home = profile_dir / "home"
    return CodexProfileLayout(
        profile_id=profile_id,
        profile_dir=profile_dir,
        codex_home=profile_dir / "codex",
        home=home,
        tmp=profile_dir / "tmp",
        xdg_config_home=home / ".config",
        xdg_data_home=home / ".local" / "share",
        xdg_cache_home=home / ".cache",
        xdg_state_home=home / ".local" / "state",
    )


def _validated_profile_id(profile_id: object) -> str:
    try:
        return _ID.validate_python(profile_id)
    except ValidationError as exc:
        raise CodexProfileHomeInvalidInput("profile_id is not a valid OpaqueId") from exc


def _open_root(root: Path) -> int:
    if not isinstance(root, Path) or not root.is_absolute():
        raise CodexProfileHomeInvalidInput("root must be an absolute Path")
    if ".." in root.parts:
        raise CodexProfileHomeInvalidInput("root must not contain '..'")
    try:
        info = os.lstat(root)
    except FileNotFoundError as exc:
        raise CodexProfileHomeInvalidInput("root must be an existing directory") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise CodexProfileHomePathError("root must be a real directory, not a symlink")
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise CodexProfileHomePathError("root cannot be opened as a directory") from exc
    return fd


def _ensure_dir(parent_fd: int, name: str) -> int:
    """Return an open fd for `name` under `parent_fd`, creating it with mode 0700."""
    try:
        os.mkdir(name, _DIR_MODE, dir_fd=parent_fd)
    except FileExistsError:
        pass
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise CodexProfileHomePathError(f"{name!r} is not a real directory") from exc
        raise CodexProfileHomePathError(f"{name!r} cannot be opened") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise CodexProfileHomePathError(f"{name!r} is not an owned directory")
        if stat.S_IMODE(info.st_mode) != _DIR_MODE:
            os.fchmod(fd, _DIR_MODE)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _ensure_chain(root_fd: int, parts: tuple[str, ...]) -> None:
    fds: list[int] = []
    current = root_fd
    try:
        for name in parts:
            current = _ensure_dir(current, name)
            fds.append(current)
    finally:
        for fd in fds:
            os.close(fd)


def prepare_profile_home(root: Path, profile_id: str) -> CodexProfileLayout:
    """Create (or re-verify) the profile layout under an explicit Harness-owned root."""
    pid = _validated_profile_id(profile_id)
    layout = _layout_for(root, pid)
    root_fd = _open_root(root)
    try:
        for parts in (
            (pid, "codex"),
            (pid, "home", ".config"),
            (pid, "home", ".local", "share"),
            (pid, "home", ".local", "state"),
            (pid, "home", ".cache"),
            (pid, "tmp"),
        ):
            _ensure_chain(root_fd, parts)
    finally:
        os.close(root_fd)
    return layout


def _config_for_mode(developer_mediated: bool) -> str:
    if type(developer_mediated) is not bool:
        raise TypeError("developer_mediated must be a bool")
    return _DEVELOPER_MEDIATED_CONFIG_TOML if developer_mediated else CODEX_CONFIG_TOML


def write_config(layout: CodexProfileLayout, *, developer_mediated: bool = False) -> None:
    """Atomically replace config.toml with the generated content (mode 0600).

    Existing content is never merged. A symlink or other entry at the destination is
    replaced by rename, never followed.
    """
    content = _config_for_mode(developer_mediated).encode("ascii")
    root_fd = _open_root(layout.profile_dir.parent)
    try:
        profile_fd = _ensure_dir(root_fd, layout.profile_id)
        try:
            codex_fd = _ensure_dir(profile_fd, "codex")
        finally:
            os.close(profile_fd)
    finally:
        os.close(root_fd)
    temp_name = f".{_CONFIG_NAME}.{os.getpid()}.{secrets.token_hex(8)}.tmp"
    try:
        fd = os.open(
            temp_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            _FILE_MODE,
            dir_fd=codex_fd,
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            os.unlink(temp_name, dir_fd=codex_fd)
            raise
        try:
            os.rename(temp_name, _CONFIG_NAME, src_dir_fd=codex_fd, dst_dir_fd=codex_fd)
        except OSError as exc:
            os.unlink(temp_name, dir_fd=codex_fd)
            raise CodexProfileHomePathError("config.toml cannot be replaced") from exc
        os.fsync(codex_fd)
    finally:
        os.close(codex_fd)


def _validated_path_value(path: object) -> str:
    if not isinstance(path, str) or not path:
        raise CodexProfileHomeInvalidInput("PATH must be a non-empty string")
    if "\x00" in path or "\n" in path:
        raise CodexProfileHomeInvalidInput("PATH contains a forbidden character")
    return path


def build_child_environment(layout: CodexProfileLayout, *, path: str) -> Mapping[str, str]:
    """Build the child environment from scratch (never from os.environ)."""
    return MappingProxyType(
        {
            "CODEX_HOME": str(layout.codex_home),
            "HOME": str(layout.home),
            "TMPDIR": str(layout.tmp),
            "XDG_CONFIG_HOME": str(layout.xdg_config_home),
            "XDG_DATA_HOME": str(layout.xdg_data_home),
            "XDG_CACHE_HOME": str(layout.xdg_cache_home),
            "XDG_STATE_HOME": str(layout.xdg_state_home),
            "PATH": _validated_path_value(path),
            "LANG": "C.UTF-8",
        }
    )


def build_app_server_argv(codex_binary: Path) -> tuple[str, ...]:
    """Return the exact app-server argv for an explicit absolute binary path."""
    if not isinstance(codex_binary, Path) or not codex_binary.is_absolute():
        raise CodexProfileHomeInvalidInput("codex binary must be an absolute Path")
    if ".." in codex_binary.parts:
        raise CodexProfileHomeInvalidInput("codex binary path must not contain '..'")
    if not codex_binary.is_file() or not os.access(codex_binary, os.X_OK):
        raise CodexProfileHomeInvalidInput("codex binary must be an executable file")
    return (str(codex_binary), "app-server", "--strict-config", "--listen", "stdio://")


# Top-level CODEX_HOME names that are instruction, extension or environment sources
# (Codex loads $CODEX_HOME/.env into its process environment at startup). Codex runtime
# state (sqlite files, installation_id, tmp/, sessions/, archived_sessions/, log
# directories, auth.json) is deliberately not listed. skills/.system is bundled by
# Codex; the generated config sets skills.bundled.enabled = false, which keeps those
# skills out of skills/list and the model prompt (a stale directory is tolerated).
_FORBIDDEN_CODEX_HOME_NAMES = frozenset(
    {"agents.md", "agents.override.md", "hooks.json", "rules", "prompts", "plugins"}
)
_BUNDLED_SKILLS_DIR = ".system"
_FORBIDDEN_HOME_NAMES = frozenset({".agents", ".codex"})


def _scan_names(directory: Path) -> list[str]:
    try:
        with os.scandir(directory) as entries:
            return sorted(entry.name for entry in entries)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise CodexProfileHomePathError(f"{directory} cannot be listed") from exc


def _private_directory_fd(parent_fd: int, name: str) -> int:
    try:
        descriptor = os.open(
            name,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
            dir_fd=parent_fd,
        )
    except OSError as exc:
        raise CodexProfileHomeIntegrityError(
            "Codex profile directory changed during auth-file inspection"
        ) from exc
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != _DIR_MODE
        ):
            raise CodexProfileHomeIntegrityError("Codex profile directory metadata is unsafe")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _auth_file_identity(info: os.stat_result) -> CodexAuthFileIdentity:
    return CodexAuthFileIdentity(
        device=info.st_dev,
        inode=info.st_ino,
        owner_uid=info.st_uid,
        mode=stat.S_IMODE(info.st_mode),
        link_count=info.st_nlink,
        size=info.st_size,
        modified_ns=info.st_mtime_ns,
        changed_ns=info.st_ctime_ns,
    )


def _directory_path_matches(path: Path, descriptor: int, *, private: bool = False) -> bool:
    try:
        path_info = os.stat(path, follow_symlinks=False)
        descriptor_info = os.fstat(descriptor)
    except OSError:
        return False
    if not stat.S_ISDIR(path_info.st_mode) or (path_info.st_dev, path_info.st_ino) != (
        descriptor_info.st_dev,
        descriptor_info.st_ino,
    ):
        return False
    if private and (
        path_info.st_uid != os.geteuid()
        or stat.S_IMODE(path_info.st_mode) != _DIR_MODE
        or descriptor_info.st_uid != os.geteuid()
        or stat.S_IMODE(descriptor_info.st_mode) != _DIR_MODE
    ):
        return False
    return True


def inspect_auth_file_identity(layout: CodexProfileLayout) -> CodexAuthFileIdentity | None:
    """Inspect auth.json metadata without reading its contents; None means absent only."""
    profile_id = _validated_profile_id(layout.profile_id)
    if layout.profile_dir.name != profile_id or layout.codex_home != layout.profile_dir / "codex":
        raise CodexProfileHomeInvalidInput("profile layout identity is inconsistent")
    root_fd = _open_root(layout.profile_dir.parent)
    profile_fd: int | None = None
    codex_fd: int | None = None
    auth_fd: int | None = None
    try:
        profile_fd = _private_directory_fd(root_fd, profile_id)
        codex_fd = _private_directory_fd(profile_fd, "codex")
        path_flag = getattr(os, "O_PATH", None)
        if path_flag is None:
            raise CodexProfileHomeIntegrityError(
                "safe auth.json metadata inspection is unsupported on this platform"
            )
        try:
            auth_fd = os.open(
                _AUTH_FILE_NAME,
                path_flag | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=codex_fd,
            )
        except FileNotFoundError:
            auth_fd = None
        except OSError as exc:
            raise CodexProfileHomeIntegrityError("auth.json cannot be opened safely") from exc

        identity: CodexAuthFileIdentity | None = None
        if auth_fd is None:
            try:
                os.stat(_AUTH_FILE_NAME, dir_fd=codex_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise CodexProfileHomeIntegrityError(
                    "auth.json changed during metadata inspection"
                ) from exc
            else:
                raise CodexProfileHomeIntegrityError("auth.json changed during metadata inspection")
        else:
            info = os.fstat(auth_fd)
            mode = stat.S_IMODE(info.st_mode)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or mode & 0o077 != 0
                or mode & 0o7000 != 0
                or mode & stat.S_IRUSR == 0
                or mode & stat.S_IXUSR != 0
                or info.st_nlink != 1
            ):
                raise CodexProfileHomeIntegrityError("auth.json metadata is unsafe")

            try:
                path_info = os.stat(_AUTH_FILE_NAME, dir_fd=codex_fd, follow_symlinks=False)
            except OSError as exc:
                raise CodexProfileHomeIntegrityError(
                    "auth.json changed during metadata inspection"
                ) from exc
            if not stat.S_ISREG(path_info.st_mode) or _auth_file_identity(
                path_info
            ) != _auth_file_identity(info):
                raise CodexProfileHomeIntegrityError("auth.json changed during metadata inspection")
            identity = _auth_file_identity(info)

        if not (
            _directory_path_matches(layout.profile_dir.parent, root_fd)
            and _directory_path_matches(layout.profile_dir, profile_fd, private=True)
            and _directory_path_matches(layout.codex_home, codex_fd, private=True)
        ):
            raise CodexProfileHomeIntegrityError(
                "Codex profile path changed during auth-file inspection"
            )
        return identity
    finally:
        if auth_fd is not None:
            os.close(auth_fd)
        if codex_fd is not None:
            os.close(codex_fd)
        if profile_fd is not None:
            os.close(profile_fd)
        os.close(root_fd)


def verify_auth_file_identity(
    layout: CodexProfileLayout,
    expected: CodexAuthFileIdentity | None,
) -> None:
    """Refuse an auth-file change after preflight, without reading file contents."""
    current = inspect_auth_file_identity(layout)
    if current != expected:
        raise CodexProfileHomeIntegrityError("auth.json changed after preflight")


def remove_auth_file(profiles_root: Path, profile_id: str) -> bool:
    """Remove only this profile's verified auth.json; missing home components are safe absence."""
    pid = _validated_profile_id(profile_id)
    layout = _layout_for(profiles_root, pid)
    root_fd = _open_root(profiles_root)
    profile_fd: int | None = None
    codex_fd: int | None = None
    try:
        try:
            os.stat(pid, dir_fd=root_fd, follow_symlinks=False)
        except FileNotFoundError:
            if not _directory_path_matches(profiles_root, root_fd):
                raise CodexProfileHomeIntegrityError("profiles root changed during removal")
            return True
        profile_fd = _private_directory_fd(root_fd, pid)
        try:
            os.stat("codex", dir_fd=profile_fd, follow_symlinks=False)
        except FileNotFoundError:
            if not (
                _directory_path_matches(profiles_root, root_fd)
                and _directory_path_matches(layout.profile_dir, profile_fd, private=True)
            ):
                raise CodexProfileHomeIntegrityError("Codex profile path changed during removal")
            return True
        codex_fd = _private_directory_fd(profile_fd, "codex")
        expected = inspect_auth_file_identity(layout)
        if expected is None:
            try:
                os.stat(_AUTH_FILE_NAME, dir_fd=codex_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise CodexProfileHomeIntegrityError("auth.json appeared during removal")
        else:
            try:
                before = os.stat(_AUTH_FILE_NAME, dir_fd=codex_fd, follow_symlinks=False)
            except OSError as exc:
                raise CodexProfileHomeIntegrityError("auth.json changed during removal") from exc
            if not stat.S_ISREG(before.st_mode) or _auth_file_identity(before) != expected:
                raise CodexProfileHomeIntegrityError("auth.json changed during removal")
            try:
                os.unlink(_AUTH_FILE_NAME, dir_fd=codex_fd)
                os.fsync(codex_fd)
            except OSError as exc:
                raise CodexProfileHomePathError("auth.json could not be removed safely") from exc
            try:
                os.stat(_AUTH_FILE_NAME, dir_fd=codex_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise CodexProfileHomeIntegrityError(
                    "auth.json removal could not be verified"
                ) from exc
            else:
                raise CodexProfileHomeIntegrityError("auth.json remains after removal")
        if not (
            _directory_path_matches(layout.profile_dir.parent, root_fd)
            and _directory_path_matches(layout.profile_dir, profile_fd, private=True)
            and _directory_path_matches(layout.codex_home, codex_fd, private=True)
        ):
            raise CodexProfileHomeIntegrityError("Codex profile path changed during removal")
        return True
    finally:
        if codex_fd is not None:
            os.close(codex_fd)
        if profile_fd is not None:
            os.close(profile_fd)
        os.close(root_fd)


def verify_home_integrity(layout: CodexProfileLayout) -> CodexAuthFileIdentity | None:
    """Refuse a home that holds instruction or extension sources the Harness did not write.

    Only paths are reported, never file content.
    """
    for name in _scan_names(layout.codex_home):
        lowered = name.lower()
        if (
            lowered in _FORBIDDEN_CODEX_HOME_NAMES
            or lowered == ".env"
            or lowered.startswith(".env.")
            or lowered.endswith(".md")
            or lowered.endswith(".rules")
        ):
            raise CodexProfileHomeIntegrityError(
                f"unexpected instruction or extension source: {layout.codex_home / name}"
            )
    skills = layout.codex_home / "skills"
    if skills.is_symlink():
        raise CodexProfileHomeIntegrityError(f"skills must not be a symlink: {skills}")
    for name in _scan_names(skills):
        if name != _BUNDLED_SKILLS_DIR:
            raise CodexProfileHomeIntegrityError(f"unexpected user skill source: {skills / name}")
    bundled = skills / _BUNDLED_SKILLS_DIR
    if bundled.is_symlink():
        raise CodexProfileHomeIntegrityError(f"bundled skills must not be a symlink: {bundled}")
    for name in _scan_names(layout.home):
        if name in _FORBIDDEN_HOME_NAMES:
            raise CodexProfileHomeIntegrityError(
                f"unexpected instruction or extension source: {layout.home / name}"
            )
    return inspect_auth_file_identity(layout)


def validate_config_read_layers(
    result: Mapping[str, object], layout: CodexProfileLayout, *, developer_mediated: bool = False
) -> None:
    """Validate the `layers` of a config/read result (requested with includeLayers).

    Accepts only the generated user layer (its file is this profile's config.toml and
    its content equals the generated config) plus system layers with an empty config.
    Any other layer (non-empty system, managed, mdm, project, other user file) or a
    missing layer list raises CodexConfigLayerError.
    """
    layers = result.get("layers")
    if not isinstance(layers, list):
        raise CodexConfigLayerError("config/read result has no layers list")
    expected = tomllib.loads(_config_for_mode(developer_mediated))
    seen_user = 0
    for layer in layers:
        name = layer.get("name") if isinstance(layer, Mapping) else None
        if not isinstance(name, Mapping):
            raise CodexConfigLayerError("config layer has no name object")
        kind = name.get("type")
        config = layer.get("config")
        if kind == "user":
            if name.get("file") != str(layout.config_path) or name.get("profile") is not None:
                raise CodexConfigLayerError(f"unexpected user layer: {name.get('file')!r}")
            if config != expected:
                raise CodexConfigLayerError("user layer content differs from the generated config")
            seen_user += 1
        elif kind == "system":
            if config != {}:
                raise CodexConfigLayerError(f"non-empty system layer: {name.get('file')!r}")
        else:
            raise CodexConfigLayerError(f"unexpected config layer type: {kind!r}")
    if seen_user != 1:
        raise CodexConfigLayerError("the generated user layer is missing or duplicated")


def prepare_launch(
    root: Path,
    profile_id: str,
    codex_binary: Path,
    *,
    path: str,
    developer_mediated: bool = False,
) -> CodexLaunchSpec:
    """Prepare the layout, regenerate config.toml and return the launch specification."""
    _config_for_mode(developer_mediated)
    argv = build_app_server_argv(codex_binary)
    layout = prepare_profile_home(root, profile_id)
    env = build_child_environment(layout, path=path)
    auth_file_identity = verify_home_integrity(layout)
    write_config(layout, developer_mediated=developer_mediated)
    return CodexLaunchSpec(
        argv=argv,
        env=env,
        layout=layout,
        auth_file_identity=auth_file_identity,
    )

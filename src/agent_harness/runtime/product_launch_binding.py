"""Parent-pinned filesystem identities passed to one Product Runtime child."""

from __future__ import annotations

from dataclasses import dataclass

_MAX_IDENTITY_VALUE = 2**64 - 1


@dataclass(frozen=True, slots=True)
class ProductRuntimeLaunchBinding:
    """Bounded root, manifest, and control database identities for child startup."""

    root_device: int
    root_inode: int
    manifest_device: int
    manifest_inode: int
    manifest_sha256: str
    control_device: int
    control_inode: int

    def __post_init__(self) -> None:
        for value in (
            self.root_device,
            self.root_inode,
            self.manifest_device,
            self.manifest_inode,
            self.control_device,
            self.control_inode,
        ):
            if type(value) is not int or not 0 <= value <= _MAX_IDENTITY_VALUE:
                raise ValueError("launch binding identity is outside its supported bound")
        if (
            type(self.manifest_sha256) is not str
            or len(self.manifest_sha256) != 64
            or any(character not in "0123456789abcdef" for character in self.manifest_sha256)
        ):
            raise ValueError("launch binding manifest digest is invalid")


__all__ = ["ProductRuntimeLaunchBinding"]

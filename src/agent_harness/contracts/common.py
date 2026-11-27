"""Shared primitives for versioned Harness data contracts."""

import unicodedata
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)
from pydantic.types import AwareDatetime


def _check_schema_version(value: object) -> int:
    if type(value) is not int or value != 1:
        raise ValueError("schema_version must be the integer 1")
    return value


def _require_nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("value must not be blank")
    return value


def _normalize_display_title(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("display_title must be a string")
    return value.strip()


def _require_printable_display_title(value: str) -> str:
    for character in value:
        codepoint = ord(character)
        if 0xFDD0 <= codepoint <= 0xFDEF or (codepoint & 0xFFFF) in {0xFFFE, 0xFFFF}:
            raise ValueError("display_title must not contain Unicode noncharacters")
        if not character.isprintable() and unicodedata.category(character) != "Cn":
            raise ValueError("display_title must be a single printable line")
    return value


def _parse_aware_timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError("timestamp must be an ISO 8601 datetime") from error
    else:
        raise ValueError("timestamp must be an aware datetime or ISO 8601 string")

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return parsed


def _normalize_timestamp(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError as error:
        raise ValueError("timestamp is outside the supported UTC range") from error


class ContractModel(BaseModel):
    """Base for immutable, versioned external-data models."""

    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)

    schema_version: Annotated[Literal[1], BeforeValidator(_check_schema_version)] = 1


OpaqueId = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$",
    ),
]
Name = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=128),
    AfterValidator(_require_nonblank),
]
NonBlankText = Annotated[
    str,
    StringConstraints(strict=True, min_length=1),
    AfterValidator(_require_nonblank),
]
DisplayTitle = Annotated[
    str,
    BeforeValidator(_normalize_display_title),
    StringConstraints(strict=True, min_length=1, max_length=120),
    AfterValidator(_require_printable_display_title),
]
InstructionText = Annotated[str, Field(strict=True)]
PositiveRevision = Annotated[int, Field(strict=True, ge=1)]
PositiveLimit = Annotated[int, Field(strict=True, ge=1, le=64)]
Priority = Annotated[int, Field(strict=True)]
ReservePercent = Annotated[int, Field(strict=True, ge=0, le=100)]
AwareUtcTimestamp = Annotated[
    AwareDatetime,
    BeforeValidator(_parse_aware_timestamp),
    AfterValidator(_normalize_timestamp),
]


def require_unique(values: tuple[str, ...], label: str) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"{label} must not contain duplicates")

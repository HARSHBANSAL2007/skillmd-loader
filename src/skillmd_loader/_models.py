"""Public values and errors for skill discovery and loading."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from pathlib import Path
from types import MappingProxyType
from typing import TypeAlias


class ValidationMode(StrEnum):
    STRICT = "strict"
    COMPATIBILITY = "compatibility"

    @classmethod
    def _missing_(cls, value: object) -> "ValidationMode | None":
        if value == "compat":
            return cls.COMPATIBILITY
        return None


class SkillError(Exception):
    """Base error for skill content and filesystem operations."""


class SkillParseError(SkillError):
    """The skill file could not be decoded or its frontmatter parsed."""


class SkillValidationError(SkillError):
    """Frontmatter does not satisfy the selected validation mode."""


class SkillPathError(SkillError):
    """A path is invalid, unsafe or inaccessible."""


class SkillLimitError(SkillError):
    """A filesystem or input size limit was exceeded."""


class SkillChangedError(SkillError):
    """The manifest changed since discovery. Discover the skill again."""


MetadataValue: TypeAlias = (
    str | int | float | bool | None | tuple["MetadataValue", ...] | Mapping[str, "MetadataValue"]
)


def _freeze(value: object, depth: int = 0) -> MetadataValue:
    if depth > 20:
        raise SkillValidationError("Metadata nesting is too deep.")
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise SkillValidationError("Metadata keys must be strings.")
        return MappingProxyType({_check_text(key): _freeze(item, depth + 1) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item, depth + 1) for item in value)
    if isinstance(value, float) and not isfinite(value):
        raise SkillValidationError("Metadata numbers must be finite.")
    if isinstance(value, str):
        _check_text(value)
        return value
    if value is None or isinstance(value, (int, float, bool)):
        return value
    raise SkillValidationError("Metadata values must be JSON-style data.")


def _check_text(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise SkillValidationError("Metadata contains invalid Unicode.") from None
    return value


@dataclass(frozen=True, slots=True)
class SkillMetadata:
    name: str
    description: str
    license: str | None = None
    compatibility: str | None = None
    allowed_tools: str | tuple[str, ...] | None = None
    metadata: Mapping[str, MetadataValue] = field(default_factory=dict, hash=False)
    extensions: Mapping[str, MetadataValue] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        for name in ("metadata", "extensions"):
            value = getattr(self, name)
            if not isinstance(value, Mapping):
                raise SkillValidationError(f"{name} must be a mapping.")
            object.__setattr__(self, name, _freeze(value))
        if isinstance(self.allowed_tools, list):
            object.__setattr__(self, "allowed_tools", tuple(self.allowed_tools))


@dataclass(frozen=True, slots=True)
class SkillDocument:
    metadata: SkillMetadata
    instructions: str


@dataclass(frozen=True, slots=True)
class Skill:
    """A discovered manifest snapshot and its location."""

    metadata: SkillMetadata
    root: Path
    directory_name: str
    _digest: bytes = field(repr=False)

    @property
    def directory(self) -> Path:
        return self.root / self.directory_name


class DiagnosticCode(StrEnum):
    ROOT_UNAVAILABLE = "root_unavailable"
    INVALID_SKILL = "invalid_skill"
    UNSAFE_PATH = "unsafe_path"
    LIMIT_EXCEEDED = "limit_exceeded"
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: DiagnosticCode
    path: Path
    message: str
    winner: Path | None = None


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    skills: tuple[Skill, ...]
    diagnostics: tuple[Diagnostic, ...]

    def get(self, name: str) -> Skill | None:
        """Look up a skill by its validated name."""
        return next((skill for skill in self.skills if skill.metadata.name == name), None)

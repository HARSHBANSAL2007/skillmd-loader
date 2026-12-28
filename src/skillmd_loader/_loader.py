"""Ordered discovery and explicit, bounded skill reads."""

import os
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path

from ._filesystem import Directory, open_root, resource_parts
from ._models import (
    Diagnostic,
    DiagnosticCode,
    DiscoveryResult,
    Skill,
    SkillChangedError,
    SkillError,
    SkillLimitError,
    SkillParseError,
    SkillPathError,
    ValidationMode,
)
from ._parser import MAX_SKILL_BYTES, parse_skill

MAX_RESOURCE_BYTES = 512 * 1024
_MANIFEST = "SKILL.md"
_PROTECTED_SUFFIXES = {".key", ".pem", ".pfx", ".p12", ".kdbx", ".db", ".sqlite", ".sqlite3"}
_PROTECTED_PREFIXES = ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "client_secret", "service-account")


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise SkillParseError("Expected UTF-8 text.") from None


class SkillLoader:
    """Discover immediate skill directories under explicitly ordered local roots."""

    def __init__(
        self, roots: Iterable[str | os.PathLike[str]], *, mode: ValidationMode | str = ValidationMode.STRICT
    ) -> None:
        if isinstance(roots, (str, bytes, os.PathLike)):
            raise TypeError("Pass an iterable of skill roots, such as [path].")
        absolute_roots = dict.fromkeys(os.path.abspath(root) for root in roots)
        self._roots = tuple(Path(root) for root in absolute_roots)
        self._mode = ValidationMode(mode)

    @property
    def roots(self) -> tuple[Path, ...]:
        return self._roots

    @property
    def mode(self) -> ValidationMode:
        return self._mode

    def discover(self) -> DiscoveryResult:
        """Return valid winners and diagnostics in deterministic traversal order."""
        skills: dict[str, Skill] = {}
        diagnostics: list[Diagnostic] = []
        for path in self.roots:
            try:
                with open_root(path) as root:
                    for name in root.names(directories=True):
                        self._discover_one(path, root, name, skills, diagnostics)
            except SkillLimitError as exc:
                diagnostics.append(Diagnostic(DiagnosticCode.LIMIT_EXCEEDED, path, str(exc)))
            except (SkillPathError, OSError):
                diagnostics.append(
                    Diagnostic(DiagnosticCode.ROOT_UNAVAILABLE, path, "Cannot open skill root.")
                )
        return DiscoveryResult(tuple(skills.values()), tuple(diagnostics))

    def _discover_one(
        self, path: Path, root: Directory, name: str, skills: dict[str, Skill], diagnostics: list[Diagnostic]
    ) -> None:
        directory = path / name
        try:
            with root.child(name) as child:
                if name.startswith("."):
                    return
                entries = child.names()
                if _MANIFEST not in entries:
                    if any(entry.casefold() == _MANIFEST.casefold() for entry in entries):
                        raise SkillParseError("Name the skill manifest exactly SKILL.md.")
                    return
                raw = child.read(_MANIFEST, MAX_SKILL_BYTES)
                document = parse_skill(_decode(raw), mode=self.mode, expected_name=name)
        except SkillLimitError as exc:
            diagnostics.append(Diagnostic(DiagnosticCode.LIMIT_EXCEEDED, directory, str(exc)))
            return
        except (SkillPathError, OSError):
            diagnostics.append(Diagnostic(DiagnosticCode.UNSAFE_PATH, directory, "Cannot safely read skill."))
            return
        except SkillError as exc:
            diagnostics.append(Diagnostic(DiagnosticCode.INVALID_SKILL, directory, str(exc)))
            return
        key = document.metadata.name
        if key in skills:
            diagnostics.append(
                Diagnostic(
                    DiagnosticCode.DUPLICATE,
                    directory,
                    "An earlier valid skill takes precedence.",
                    winner=skills[key].directory,
                )
            )
        else:
            skills[key] = Skill(document.metadata, path, name, sha256(raw).digest())

    @contextmanager
    def _verified(self, skill: Skill) -> Iterator[tuple[Directory, str]]:
        configured = next((root for root in self.roots if str(root) == str(skill.root)), None)
        if configured is None or skill.directory_name.startswith("."):
            raise SkillPathError("Skill is outside the configured roots.")
        try:
            with open_root(configured) as root, root.child(skill.directory_name) as directory:
                if _MANIFEST not in directory.names():
                    raise SkillChangedError("Skill manifest is missing. Discover the skill again.")
                raw = directory.read(_MANIFEST, MAX_SKILL_BYTES)
                if sha256(raw).digest() != skill._digest:
                    raise SkillChangedError("Skill manifest changed. Discover the skill again.")
                document = parse_skill(_decode(raw), mode=self.mode, expected_name=skill.directory_name)
                if document.metadata != skill.metadata:
                    raise SkillChangedError("Skill metadata changed. Discover the skill again.")
                yield directory, document.instructions
        except OSError:
            raise SkillPathError("Cannot safely open the skill or resource.") from None

    def load_instructions(self, skill: Skill) -> str:
        """Return the Markdown body as untrusted text."""
        with self._verified(skill) as (_, instructions):
            return instructions

    def read_resource(self, skill: Skill, path: str, *, max_bytes: int = MAX_RESOURCE_BYTES) -> bytes:
        """Read a named package resource as bytes, subject to path and size restrictions."""
        if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_RESOURCE_BYTES:
            raise ValueError(f"max_bytes must be an integer from 1 to {MAX_RESOURCE_BYTES}.")
        parts = resource_parts(path)
        filename = parts[-1].casefold()
        if (
            any(part.startswith(".") for part in parts)
            or filename == _MANIFEST.casefold()
            or filename.startswith(_PROTECTED_PREFIXES)
            or filename in {"credentials.json", "secrets.json"}
            or Path(filename).suffix in _PROTECTED_SUFFIXES
        ):
            raise SkillPathError("Resource path matches a protected name.")
        with self._verified(skill) as (directory, _), ExitStack() as stack:
            for part in parts[:-1]:
                directory = stack.enter_context(directory.child(part))
            return directory.read(parts[-1], max_bytes)

    def load_resource(self, skill: Skill, path: str, *, max_bytes: int = MAX_RESOURCE_BYTES) -> str:
        """Read a named UTF-8 resource as untrusted text."""
        return _decode(self.read_resource(skill, path, max_bytes=max_bytes))


def discover_skills(
    roots: Iterable[str | os.PathLike[str]], *, mode: ValidationMode | str = ValidationMode.STRICT
) -> DiscoveryResult:
    """Discover skills without retaining a loader instance."""
    return SkillLoader(roots, mode=mode).discover()

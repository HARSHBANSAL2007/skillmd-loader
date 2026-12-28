"""Bounded parsing for declarative SKILL.md documents."""

import re
import unicodedata
from collections.abc import Mapping
from typing import cast

import yaml
from yaml.events import AliasEvent
from yaml.nodes import MappingNode, Node

from ._models import (
    MetadataValue,
    SkillDocument,
    SkillLimitError,
    SkillMetadata,
    SkillParseError,
    SkillValidationError,
    ValidationMode,
)

MAX_SKILL_BYTES = 512 * 1024
_FIELDS = frozenset({"name", "description", "license", "compatibility", "metadata", "allowed-tools"})
_TAG = "tag:yaml.org,2002:"
_SAFE_TAGS = {_TAG + tag for tag in ("str", "int", "float", "bool", "null", "seq", "map")}
_OPENING = re.compile(r"\A\ufeff?---[ \t]*\r?\n")
_CLOSING = re.compile(r"^---[ \t]*(?:\r?\n|$)", re.MULTILINE)
_LEGACY_COLON = re.compile(
    r"""^((?:description|argument-hint|when_to_use):[ \t]+)([^'"\[{|>&*!#\s].*:[ \t].*)$""",
    re.MULTILINE,
)


class _SkillYAML(yaml.SafeLoader):
    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self._depth = 0
        self._nodes = 0

    def compose_node(self, parent: Node | None, index: Node | int | None) -> Node:
        if self.check_event(AliasEvent):
            raise SkillParseError("YAML aliases are disabled.")
        event = self.peek_event()  # type: ignore[no-untyped-call]  # PyYAML's stub omits the signature.
        if getattr(event, "anchor", None) is not None:
            raise SkillParseError("YAML anchors are disabled.")
        if getattr(event, "tag", None) is not None:
            raise SkillParseError("Explicit YAML tags are disabled.")
        self._nodes += 1
        if self._nodes > 500 or self._depth >= 20:
            raise SkillLimitError("YAML frontmatter exceeds its node or depth limit.")
        self._depth += 1
        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_object(self, node: Node, deep: bool = False) -> object:
        if node.tag not in _SAFE_TAGS:
            raise SkillParseError("YAML frontmatter contains an unsupported tag.")
        value: object = super().construct_object(node, deep=deep)
        if isinstance(value, str):
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise SkillParseError("YAML frontmatter contains invalid Unicode.") from None
        return value

    def construct_unique_mapping(self, node: MappingNode) -> dict[str, object]:
        values: dict[str, object] = {}
        for key_node, value_node in node.value:
            if key_node.tag != _TAG + "str":
                raise SkillParseError("YAML mapping keys must be strings. Merge keys are disabled.")
            key = cast(str, self.construct_object(key_node))
            if key in values:
                raise SkillParseError("YAML frontmatter contains a duplicate key.")
            values[key] = self.construct_object(value_node)
        return values


_SkillYAML.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag not in {_TAG + "timestamp", _TAG + "bool"}]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_SkillYAML.add_implicit_resolver(_TAG + "bool", re.compile(r"^(?:true|false)$", re.IGNORECASE), list("tTfF"))
_SkillYAML.add_constructor(_TAG + "map", _SkillYAML.construct_unique_mapping)


def _read_yaml(header: str, mode: ValidationMode) -> dict[str, object]:
    try:
        values = yaml.load(header, Loader=_SkillYAML)
    except yaml.YAMLError:
        if mode is ValidationMode.STRICT:
            raise SkillParseError("Malformed YAML frontmatter.") from None
        repaired = _LEGACY_COLON.sub(lambda match: match[1] + "'" + match[2].replace("'", "''") + "'", header)
        if repaired == header:
            raise SkillParseError("Malformed YAML frontmatter.") from None
        try:
            values = yaml.load(repaired, Loader=_SkillYAML)
        except (yaml.YAMLError, ValueError, OverflowError):
            raise SkillParseError("Malformed YAML frontmatter.") from None
    except (ValueError, OverflowError):
        raise SkillParseError("Malformed YAML scalar.") from None
    if not isinstance(values, dict):
        raise SkillParseError("YAML frontmatter must be a mapping.")
    return values


def _string(
    values: Mapping[str, object], field: str, *, required: bool = False, limit: int | None = None
) -> str | None:
    if field not in values and not required:
        return None
    value = values.get(field)
    if not isinstance(value, str) or not value.strip() or (limit is not None and len(value) > limit):
        raise SkillValidationError(
            f"Invalid {field!r} field. Expected a nonempty string"
            f"{f' of at most {limit} characters' if limit else ''}."
        )
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise SkillValidationError(f"Invalid Unicode in {field!r}.") from None
    return value


def _metadata(values: dict[str, object], mode: ValidationMode, expected_name: str | None) -> SkillMetadata:
    strict = mode is ValidationMode.STRICT
    if strict and values.keys() - _FIELDS:
        raise SkillValidationError("Unknown frontmatter fields. Use metadata or compatibility mode.")
    raw_name = _string(values, "name", required=True, limit=64)
    assert raw_name is not None
    name = unicodedata.normalize("NFKC", raw_name)
    if strict:
        valid = (
            name == name.lower()
            and len(name) <= 64
            and not name.startswith("-")
            and not name.endswith("-")
            and "--" not in name
            and all(char.isalnum() or char == "-" for char in name)
        )
    else:
        name = name.lower()
        valid = bool(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name))
    match_name = unicodedata.normalize("NFKC", expected_name) if expected_name is not None else None
    if match_name is not None and not strict:
        match_name = match_name.lower()
    if not valid or (match_name is not None and match_name != name):
        raise SkillValidationError("Invalid skill name or mismatch with its directory name.")

    description = _string(values, "description", required=True, limit=1024)
    assert description is not None
    extra = values.get("metadata", {})
    if not isinstance(extra, dict) or (
        strict and not all(isinstance(value, str) for value in extra.values())
    ):
        raise SkillValidationError("Invalid metadata mapping for the selected validation mode.")

    allowed_tools: str | tuple[str, ...] | None
    tools = values.get("allowed-tools")
    if (
        not strict
        and isinstance(tools, list)
        and all(isinstance(item, str) and item.strip() for item in tools)
    ):
        allowed_tools = tuple(tools)
    else:
        allowed_tools = _string(values, "allowed-tools")
    return SkillMetadata(
        name=name,
        description=description,
        license=_string(values, "license"),
        compatibility=_string(values, "compatibility", limit=500),
        allowed_tools=allowed_tools,
        metadata=extra,
        extensions=cast(
            dict[str, MetadataValue], {key: value for key, value in values.items() if key not in _FIELDS}
        ),
    )


def parse_skill(
    content: str, *, mode: ValidationMode | str = ValidationMode.STRICT, expected_name: str | None = None
) -> SkillDocument:
    """Parse bounded text into validated metadata and the unchanged Markdown body."""
    selected = ValidationMode(mode)
    if len(content) > MAX_SKILL_BYTES:
        raise SkillLimitError("Skill document exceeds its byte limit.")
    try:
        size = len(content.encode("utf-8"))
    except UnicodeEncodeError:
        raise SkillParseError("Skill document contains invalid Unicode.") from None
    if size > MAX_SKILL_BYTES:
        raise SkillLimitError("Skill document exceeds its byte limit.")
    opening = _OPENING.match(content)
    closing = _CLOSING.search(content, opening.end()) if opening else None
    if opening is None or closing is None:
        raise SkillParseError("Expected YAML frontmatter between two delimiter lines.")
    metadata = _metadata(
        _read_yaml(content[opening.end() : closing.start()], selected), selected, expected_name
    )
    return SkillDocument(metadata, content[closing.end() :])

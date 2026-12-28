import pytest

from skillmd_loader import (
    MAX_SKILL_BYTES,
    SkillLimitError,
    SkillParseError,
    SkillValidationError,
    ValidationMode,
    parse_skill,
)


def manifest(
    frontmatter: str = "",
    *,
    name: str = "trail-notes",
    description: str = "Organize trail notes.",
    body: str = "  Keep route names on one line.\n\n",
) -> str:
    return f"---\nname: {name}\ndescription: {description}\n{frontmatter}---\n{body}"


def test_strict_fields_and_original_body():
    config = (
        "license: CC0-1.0\ncompatibility: Markdown viewer\n"
        "allowed-tools: Read Search\nmetadata:\n  edition: '2'\n  updated: 2026-04-02\n"
    )
    content = "\ufeff" + manifest(config).replace("\n", "\r\n")
    parsed = parse_skill(content, expected_name="trail-notes")
    assert parsed.metadata.name == "trail-notes"
    assert parsed.metadata.license == "CC0-1.0"
    assert parsed.metadata.compatibility == "Markdown viewer"
    assert parsed.metadata.allowed_tools == "Read Search"
    assert dict(parsed.metadata.metadata) == {"edition": "2", "updated": "2026-04-02"}
    assert parsed.instructions == "  Keep route names on one line.\r\n\r\n"


def test_document_without_body():
    assert parse_skill(manifest(body="").rstrip()).instructions == ""


@pytest.mark.parametrize("name", ["UPPER", "trail_notes", "-trail", "trail-", "trail--notes", "a" * 65])
def test_strict_skill_names(name):
    with pytest.raises(SkillValidationError):
        parse_skill(manifest(name=name))


def test_international_names_and_exact_directory_match():
    assert parse_skill(manifest(name="café"), expected_name="cafe\u0301").metadata.name == "café"
    with pytest.raises(SkillValidationError):
        parse_skill(manifest(), expected_name="Trail-Notes")


def test_description_boundaries():
    assert len(parse_skill(manifest(description="x" * 1024)).metadata.description) == 1024
    with pytest.raises(SkillValidationError):
        parse_skill(manifest(description="x" * 1025))


@pytest.mark.parametrize(
    "frontmatter",
    [
        "compatibility: " + "x" * 501 + "\n",
        "compatibility: ''\n",
        "license: 123\n",
        "metadata: null\n",
        "metadata: {count: 2}\n",
        "allowed-tools: [Read]\n",
        "allowed-tools: null\n",
        "launch-mode: assisted\n",
    ],
)
def test_strict_validation(frontmatter):
    with pytest.raises(SkillValidationError):
        parse_skill(manifest(frontmatter))


@pytest.mark.parametrize(
    "content",
    [
        "plain markdown",
        "---\n- list item\n---\n",
        "---\nname: trail-notes\n",
        manifest("name: another-skill\n"),
        manifest("metadata: {edition: one, edition: two}\n"),
        manifest("metadata: {false: edition}\n"),
        manifest("metadata: {? [one, two]: value}\n"),
        manifest("metadata: {source: &source facts, copy: *source}\n"),
        manifest("metadata: &cycle {next: *cycle}\n"),
        manifest("metadata: {unused: &anchor value}\n"),
        manifest("metadata: {<<: {edition: one}}\n"),
        manifest("metadata: {edition: !unexpected one}\n"),
        manifest("metadata: {edition: !!str one}\n"),
        manifest('metadata: {edition: "\\uD800"}\n'),
    ],
)
@pytest.mark.parametrize("mode", list(ValidationMode))
def test_yaml_constraints_in_both_modes(content, mode):
    with pytest.raises(SkillParseError):
        parse_skill(content, mode=mode)


def test_compatibility_mode_handles_common_extensions():
    text = manifest(
        "allowed-tools: [Read, Search]\nmetadata: {nested: [{active: true}]}\n"
        "argument-hint: Trail: name\nwhen_to_use: During a hike\ncustom: [east, west]\n",
        name="Trail_Notes",
        description="Organize notes: start with landmarks.",
    )
    with pytest.raises(SkillParseError):
        parse_skill(text)
    metadata = parse_skill(text, expected_name="trail_notes", mode="compatibility").metadata
    assert metadata.name == "trail_notes"
    assert metadata.description.endswith("start with landmarks.")
    assert metadata.allowed_tools == ("Read", "Search")
    assert metadata.metadata["nested"] == ({"active": True},)
    assert metadata.extensions["argument-hint"] == "Trail: name"
    assert metadata.extensions["custom"] == ("east", "west")
    with pytest.raises(TypeError):
        metadata.metadata["new"] = "value"
    with pytest.raises(TypeError):
        metadata.metadata["nested"][0]["active"] = False


def test_invalid_unicode_and_resource_limits():
    with pytest.raises(SkillParseError):
        parse_skill(manifest(body="\ud800"))
    with pytest.raises(SkillLimitError):
        parse_skill(manifest(body="é" * (MAX_SKILL_BYTES // 2)))
    with pytest.raises(SkillLimitError):
        parse_skill(manifest("metadata: {notes: " + "[" * 25 + "x" + "]" * 25 + "}\n"))
    with pytest.raises(SkillLimitError):
        parse_skill(manifest("metadata: {notes: [" + ",".join("x" for _ in range(510)) + "]}\n"))


def test_raw_body_is_inert(tmp_path):
    marker = tmp_path / "marker"
    body = "Run this example:\n\n" + "    " + f"touch {marker}\n"
    assert parse_skill(manifest(body=body)).instructions == body
    assert not marker.exists()

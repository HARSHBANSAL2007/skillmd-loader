import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from skillmd_loader import (
    MAX_RESOURCE_BYTES,
    DiagnosticCode,
    SkillChangedError,
    SkillLimitError,
    SkillLoader,
    SkillParseError,
    SkillPathError,
    discover_skills,
)


def test_order_and_duplicate_diagnostics(root, make_skill):
    extra = root.parent / "extra"
    make_skill(root, "zebra")
    winner = make_skill(root, "map")
    shadowed = make_skill(extra, "map", description="Find rivers.")
    make_skill(extra, "apples")
    (root / "ignored").mkdir()
    result = SkillLoader([root, extra, root]).discover()
    assert [skill.metadata.name for skill in result.skills] == ["map", "zebra", "apples"]
    assert result.get("map").directory == winner
    assert result.get("missing") is None
    (diagnostic,) = result.diagnostics
    assert diagnostic.code == DiagnosticCode.DUPLICATE
    assert diagnostic.path == shadowed
    assert diagnostic.winner == winner


def test_invalid_skill_does_not_shadow_valid_and_missing_root_reports(root, make_skill):
    extra = root.parent / "extra"
    invalid = make_skill(root, "trail")
    (invalid / "SKILL.md").write_text("not a manifest", encoding="utf-8")
    winner = make_skill(extra, "trail")
    result = SkillLoader([root, root.parent / "missing", extra]).discover()
    assert result.get("trail").directory == winner
    assert [item.code for item in result.diagnostics] == [
        DiagnosticCode.INVALID_SKILL,
        DiagnosticCode.ROOT_UNAVAILABLE,
    ]


def test_manifest_name_and_utf8(root, make_skill):
    folder = make_skill(root, "map")
    manifest = folder / "SKILL.md"
    manifest.rename(folder / "manifest.tmp")
    (folder / "manifest.tmp").rename(folder / "skill.md")
    broken = make_skill(root, "broken")
    (broken / "SKILL.md").write_bytes(b"\xff")
    result = SkillLoader([root]).discover()
    assert not result.skills
    assert [item.code for item in result.diagnostics] == [DiagnosticCode.INVALID_SKILL] * 2


def test_loader_compatibility_mode(root, make_skill):
    make_skill(root, "route_map", description="Read this: use a compass.")
    assert not SkillLoader([root]).discover().skills
    loader = SkillLoader([root], mode="compatibility")
    (skill,) = loader.discover().skills
    assert skill.metadata.name == "route_map"
    assert loader.load_instructions(skill) == "Group supplies by category.\n"


def test_discover_skills_supports_the_compat_alias(root, make_skill):
    make_skill(root, "route_map")
    result = discover_skills([root], mode="compat")
    assert result == SkillLoader([root], mode="compatibility").discover()
    assert result.get("route_map") is not None


def test_bundled_example():
    examples = Path(__file__).resolve().parents[1] / "examples" / "skills"
    loader = SkillLoader([examples])
    (skill,) = loader.discover().skills
    assert "Leave the owner blank" in loader.load_instructions(skill)
    assert loader.load_resource(skill, "references/template.md").startswith("# Meeting summary")


def test_bounded_loads_and_changed_manifest(root, make_skill):
    directory = make_skill(root, "picnic")
    references = directory / "references"
    references.mkdir()
    (references / "guide.md").write_bytes("Use a cloth café napkin.".encode())
    (references / "image.bin").write_bytes(b"\xff\x00")
    loader = SkillLoader([root])
    (skill,) = loader.discover().skills
    assert loader.load_instructions(skill) == "Group supplies by category.\n"
    assert loader.load_resource(skill, "references/guide.md") == "Use a cloth café napkin."
    assert loader.read_resource(skill, "references/image.bin", max_bytes=2) == b"\xff\x00"
    with pytest.raises(SkillLimitError):
        loader.read_resource(skill, "references/image.bin", max_bytes=1)
    with pytest.raises(SkillParseError):
        loader.load_resource(skill, "references/image.bin")
    with pytest.raises(SkillPathError):
        loader.read_resource(skill, "references/missing.md")
    with pytest.raises(ValueError):
        loader.read_resource(skill, "references/image.bin", max_bytes=MAX_RESOURCE_BYTES + 1)
    with (directory / "SKILL.md").open("ab") as stream:
        stream.write(b"Bring cutlery.\n")
    with pytest.raises(SkillChangedError):
        loader.load_instructions(skill)
    with pytest.raises(SkillChangedError):
        loader.read_resource(skill, "references/guide.md")
    assert loader.load_instructions(loader.discover().skills[0]).endswith("Bring cutlery.\n")


@pytest.mark.parametrize(
    "path",
    [
        "",
        ".",
        "..",
        "../neighbor",
        "/outside",
        "//server/share",
        "C:/file",
        r"sub\file",
        "assets//item",
        "assets/./item",
        "assets/../item",
        "a:stream",
        "a\0b",
        "a\x7fb",
        "a. ",
        "a.",
        "aux.txt",
        "Com¹.log",
        ".env",
        "references/.hidden/readme.txt",
        "assets/item.pem",
        "assets/credentials.json",
        "assets/private.sqlite",
        "SKILL.md",
    ],
)
def test_deny_unsafe_resource_paths(root, make_skill, path):
    make_skill(root, "picnic")
    loader = SkillLoader([root])
    (skill,) = loader.discover().skills
    with pytest.raises(SkillPathError):
        loader.read_resource(skill, path)


def test_forged_location_and_root_are_denied(root, make_skill):
    make_skill(root, "picnic")
    loader = SkillLoader([root])
    (skill,) = loader.discover().skills
    with pytest.raises(SkillPathError):
        loader.load_instructions(replace(skill, root=root.parent))
    with pytest.raises(SkillPathError, match="configured roots"):
        loader.load_instructions(replace(skill, root=root.with_name(root.name.upper())))
    with pytest.raises(SkillPathError):
        loader.load_instructions(replace(skill, directory_name="../picnic"))
    with pytest.raises(SkillChangedError):
        loader.load_instructions(replace(skill, metadata=replace(skill.metadata, description="New.")))


def test_directory_limit(root, monkeypatch):
    from skillmd_loader import _filesystem

    monkeypatch.setattr(_filesystem, "_MAX_DIRECTORY_ENTRIES", 2)
    for index in range(3):
        (root / str(index)).mkdir()
    (diagnostic,) = SkillLoader([root]).discover().diagnostics
    assert diagnostic.code is DiagnosticCode.LIMIT_EXCEEDED


def test_hard_link_is_rejected(root, make_skill):
    folder = make_skill(root, "picnic")
    outside = root.parent / "neighbor.txt"
    outside.write_text("out of scope", encoding="utf-8")
    try:
        os.link(outside, folder / "alias.txt")
    except (OSError, NotImplementedError):
        pytest.skip("Hard links are unavailable on this filesystem.")
    loader = SkillLoader([root])
    with pytest.raises(SkillPathError):
        loader.read_resource(loader.discover().skills[0], "alias.txt")


def test_symlinks_at_all_levels(root, make_skill):
    folder = make_skill(root, "picnic")
    outside = root.parent / "outside"
    external_skill = make_skill(outside, "other")
    outside_file = outside / "file.txt"
    outside_file.write_text("out of scope", encoding="utf-8")
    alias_root = root.parent / "alias-root"
    try:
        alias_root.symlink_to(root, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is unavailable.")
    (root / "other").symlink_to(external_skill, target_is_directory=True)
    (folder / "shortcut").symlink_to(outside, target_is_directory=True)
    (folder / "alias.txt").symlink_to(outside_file)
    redirected = root / "redirected"
    redirected.mkdir()
    (redirected / "SKILL.md").symlink_to(external_skill / "SKILL.md")
    loader = SkillLoader([root, alias_root])
    result = loader.discover()
    (skill,) = result.skills
    assert [item.code for item in result.diagnostics] == [
        DiagnosticCode.UNSAFE_PATH,
        DiagnosticCode.UNSAFE_PATH,
        DiagnosticCode.ROOT_UNAVAILABLE,
    ]
    for path in ("shortcut/file.txt", "alias.txt"):
        with pytest.raises(SkillPathError):
            loader.read_resource(skill, path)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction")
def test_windows_junctions(root, make_skill):
    skill_path = make_skill(root, "picnic")
    outside = root.parent / "outside"
    external_skill = make_skill(outside, "other")
    (external_skill / "notes.txt").write_text("out of scope", encoding="utf-8")

    def junction(link, target):
        cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
        subprocess.run(
            [str(cmd), "/d", "/c", "mklink", "/J", str(link), str(target)],
            check=True,
            capture_output=True,
            timeout=10,
        )

    root_alias = root.parent / "root-alias"
    junction(root_alias, root)
    junction(root / "other", external_skill)
    junction(skill_path / "resources", external_skill)
    loader = SkillLoader([root, root_alias])
    (skill,) = loader.discover().skills
    assert {item.code for item in loader.discover().diagnostics} == {
        DiagnosticCode.UNSAFE_PATH,
        DiagnosticCode.ROOT_UNAVAILABLE,
    }
    with pytest.raises(SkillPathError):
        loader.read_resource(skill, "resources/notes.txt")


@pytest.mark.skipif(os.name != "nt", reason="Windows directory pinning")
def test_windows_open_directory_cannot_be_renamed(root, make_skill):
    from skillmd_loader._filesystem import open_root

    folder = make_skill(root, "picnic")
    renamed = root / "moved"
    with open_root(root) as directory, directory.child("picnic"), pytest.raises(OSError):
        folder.rename(renamed)
    folder.rename(renamed)
    assert renamed.is_dir()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFO")
def test_posix_fifo_is_rejected_without_reading(root, make_skill):
    folder = make_skill(root, "picnic")
    os.mkfifo(folder / "pipe")
    loader = SkillLoader([root])
    with pytest.raises(SkillPathError):
        loader.read_resource(loader.discover().skills[0], "pipe")

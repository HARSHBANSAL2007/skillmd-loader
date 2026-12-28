# skillmd-loader

Validate, discover, and read local [Agent Skills](https://agentskills.io/specification)
packages from Python. The loader returns instructions as untrusted text and resources
as text or bytes. Discovery does not contact the network or execute skill contents.

## Install

After the v0.1.0 release is available on PyPI, install it in a Python 3.11 or
later environment:

~~~sh
python -m pip install skillmd-loader==0.1.0
~~~

To install from a checkout, use `python -m pip install .`. PyYAML is the only
runtime dependency.

## Parse a manifest

~~~python
from skillmd_loader import parse_skill

document = parse_skill(
    "---\nname: plan-a-picnic\ndescription: Organize a picnic checklist.\n"
    "---\nGroup supplies by category.\n",
    expected_name="plan-a-picnic",
)
assert document.metadata.name == "plan-a-picnic"
assert document.instructions == "Group supplies by category.\n"
~~~

## Discover and read a local package

From a source checkout, use the bundled [meeting notes skill](examples/skills/meeting-notes/SKILL.md):

~~~python
from pathlib import Path

from skillmd_loader import SkillLoader

# Resolve a root only when you trust its final destination.
roots = [Path("examples/skills").resolve()]
loader = SkillLoader(roots)
result = loader.discover()

for diagnostic in result.diagnostics:
    print(diagnostic.code, diagnostic.path, diagnostic.winner)

skill = result.get("meeting-notes")
if skill:
    instructions = loader.load_instructions(skill)
    template = loader.load_resource(skill, "references/template.md", max_bytes=8192)
~~~

Roots are scanned in the supplied order and immediate child directories are scanned
in lexical order. For a name collision, the first valid manifest wins and each
later valid duplicate reports the winner and shadowed directory. Invalid skills and
unavailable roots produce diagnostics. A directory without a manifest is skipped.

Read with a fresh discovery result if a manifest has changed. For binary data, use
`read_resource(skill, "assets/template.bin")`. Resource paths are relative to the
skill directory and use `/` on every platform. The library returns the bytes
unchanged, so the caller must choose how to interpret them.

## Validation modes

`ValidationMode.STRICT` is the default. It enforces the Agent Skills frontmatter
fields and their types, name rules, and the parent-directory name for discovered
skills. Names use Unicode lowercase alphanumerics and single hyphens, with
NFKC normalization for matching. A text-only caller can supply `expected_name`
to check the directory name. `allowed-tools` remains descriptive data.

Choose `ValidationMode.COMPATIBILITY` or `mode="compatibility"` (`"compat"` is an alias) on
`parse_skill` or `SkillLoader`. This accepts ASCII legacy names with underscores,
case folding and consecutive or trailing hyphens. It preserves extension fields
and structured JSON-style metadata, accepts a string list for `allowed-tools`
and handles plain colon-containing values in `description`, `argument-hint`, and
`when_to_use`. It does not attempt to emulate a specific agent runtime.

Both modes require UTF-8, cap manifests at 512 KiB, and reject duplicate YAML keys,
anchors, aliases, merges, explicit tags and oversized or deeply nested frontmatter. Each
resource read is capped at 512 KiB. Each scanned directory is capped at 2,048
entries. Metadata maps and lists use read-only mappings and tuples.

## API and errors

| API | Result |
| --- | --- |
| `parse_skill(content, *, mode, expected_name)` | `SkillDocument` with metadata and Markdown instructions |
| `discover_skills(roots, *, mode)` | Discover local packages without retaining a loader |
| `SkillLoader(roots, *, mode).discover()` | `DiscoveryResult` with immutable tuples of skills and diagnostics |
| `DiscoveryResult.get(name)` | The first valid `Skill` for the normalized name, or `None` |
| `load_instructions(skill)` | The Markdown body from the verified manifest |
| `read_resource(skill, path, *, max_bytes)` | Bounded resource bytes |
| `load_resource(skill, path, *, max_bytes)` | The same bounded resource decoded as UTF-8 |

`SkillError` covers `SkillParseError`, `SkillValidationError`, `SkillPathError`,
`SkillLimitError`, and `SkillChangedError`. Invalid API options such as an
unrecognized mode or an invalid byte limit raise `ValueError`. Diagnostic paths
can contain local directory names. Redact them before sharing.

## Security and scope

Only register roots you intend to expose to the caller of this library. Treat every
field, instruction, and resource as untrusted. The host owns tool permissions and
decides what to send to a model or show to a user. See [SECURITY.md](SECURITY.md)
for filesystem assumptions and limits.

## License

Copyright 2026 Harsh Bansal. Distributed under the [Apache License 2.0](LICENSE).

[PyYAML](https://github.com/yaml/pyyaml) is installed separately under its
[MIT license](https://github.com/yaml/pyyaml/blob/main/LICENSE).

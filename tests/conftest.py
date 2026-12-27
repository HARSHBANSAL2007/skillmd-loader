from pathlib import Path

import pytest


@pytest.fixture
def root(tmp_path: Path) -> Path:
    # macOS can put temporary paths behind a system symlink.
    path = tmp_path.resolve() / "skills"
    path.mkdir()
    return path


@pytest.fixture
def make_skill():
    def create(
        root: Path,
        name: str,
        *,
        description: str = "Format picnic checklists.",
        instructions: str = "Group supplies by category.\n",
    ) -> Path:
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_bytes(
            f"---\nname: {name}\ndescription: {description}\n---\n{instructions}".encode()
        )
        return folder

    return create

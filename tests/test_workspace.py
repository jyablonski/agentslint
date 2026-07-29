from __future__ import annotations

from pathlib import Path

import pytest
from conftest import track, write

from agentslint.config import ConfigError
from agentslint.discovery import build_workspace
from agentslint.workspace import MAX_INPUT_BYTES


def test_workspace_path_helpers_and_cached_readers(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "data/value.json", '{"value": 1}')
    write(repository / "data/value.toml", "value = 1\n")
    write(repository / "data/value.yml", "value: 1\n")
    track(
        repository,
        "AGENTS.md",
        "data/value.json",
        "data/value.toml",
        "data/value.yml",
    )
    workspace = build_workspace(target=repository)

    assert workspace.top_level_names == frozenset({"AGENTS.md", "data"})
    assert workspace.relative(path=repository / "data/value.json") == Path("data/value.json")
    assert workspace.read_json(relative=Path("data/value.json")) == {"value": 1}
    assert workspace.read_json(relative=Path("data/value.json")) == {"value": 1}
    assert workspace.read_toml(relative=Path("data/value.toml")) == {"value": 1}
    assert workspace.read_toml(relative=Path("data/value.toml")) == {"value": 1}
    assert workspace.read_yaml(relative=Path("data/value.yml")) == {"value": 1}
    assert workspace.read_yaml(relative=Path("data/value.yml")) == {"value": 1}
    assert workspace.matching_paths(pattern="data/*.json") == (Path("data/value.json"),)
    assert workspace.manifests_named(name="value.toml") == (Path("data/value.toml"),)

    with pytest.raises(ConfigError, match="escapes repository"):
        workspace.absolute(relative=Path("../outside"))
    with pytest.raises(ConfigError, match="outside repository"):
        workspace.relative(path=repository.parent / "outside")


@pytest.mark.parametrize(
    ("name", "content", "reader", "message"),
    [
        ("bad.json", "{", "read_json", "invalid JSON"),
        ("bad.toml", "key = [", "read_toml", "invalid TOML"),
        ("bad.yml", "key: [", "read_yaml", "invalid YAML"),
    ],
)
def test_workspace_rejects_malformed_data(
    repository: Path,
    name: str,
    content: str,
    reader: str,
    message: str,
) -> None:
    write(repository / "AGENTS.md")
    write(repository / name, content)
    track(repository, "AGENTS.md", name)
    workspace = build_workspace(target=repository)

    with pytest.raises(ConfigError, match=message):
        getattr(workspace, reader)(relative=Path(name))


def test_workspace_rejects_large_and_non_utf8_inputs(repository: Path) -> None:
    write(repository / "AGENTS.md")
    large = write(repository / "large.txt", "x")
    invalid = write(repository / "invalid.txt")
    large.write_bytes(b"x" * (MAX_INPUT_BYTES + 1))
    invalid.write_bytes(b"\xff")
    track(repository, "AGENTS.md", "large.txt", "invalid.txt")
    workspace = build_workspace(target=repository)

    with pytest.raises(ConfigError, match="input exceeds"):
        workspace.read_text(relative=Path("large.txt"))
    with pytest.raises(ConfigError, match="cannot read"):
        workspace.read_text(relative=Path("invalid.txt"))

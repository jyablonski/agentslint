from __future__ import annotations

from pathlib import Path

import pytest
from conftest import write

from agentslint.config import DEFAULT_MANAGED_TOOLS, ConfigError, discover_config


def test_zero_config_has_additive_defaults(tmp_path: Path) -> None:
    config = discover_config(root=tmp_path)

    assert config.files == ("AGENTS.md", "**/AGENTS.md")
    assert "pytest" in config.managed_tools
    assert config.tool_aliases["dbt"] == "dbt-core"


def test_standalone_config_extends_and_disables_tools(tmp_path: Path) -> None:
    write(
        tmp_path / "agentslint.toml",
        """
additional-managed-tools = ["kubeconform"]
disabled-managed-tools = ["black"]

[tool-aliases]
kubeconform = "kubeconform-cli"
""",
    )

    config = discover_config(root=tmp_path)

    assert "kubeconform" in config.managed_tools
    assert "black" not in config.managed_tools
    assert config.tool_aliases["kubeconform"] == "kubeconform-cli"


def test_both_automatic_config_locations_are_an_error(tmp_path: Path) -> None:
    write(tmp_path / "agentslint.toml", 'files = ["AGENTS.md"]\n')
    write(tmp_path / "pyproject.toml", "[tool.agentslint]\nfiles = ['AGENTS.md']\n")

    with pytest.raises(ConfigError, match="both agentslint.toml"):
        discover_config(root=tmp_path)


def test_ignore_requires_explicit_reference_and_reason(tmp_path: Path) -> None:
    write(
        tmp_path / "agentslint.toml",
        """
[[ignore]]
file = "AGENTS.md"
rule = "path-exists"
""",
    )

    with pytest.raises(ConfigError, match="missing"):
        discover_config(root=tmp_path)


def test_unknown_configuration_key_is_an_error(tmp_path: Path) -> None:
    write(tmp_path / "agentslint.toml", "surprise = true\n")

    with pytest.raises(ConfigError, match="unknown configuration"):
        discover_config(root=tmp_path)


def test_default_tool_set_is_not_mutated_by_config(tmp_path: Path) -> None:
    write(tmp_path / "agentslint.toml", 'disabled-managed-tools = ["black"]\n')

    discover_config(root=tmp_path)

    assert "black" in DEFAULT_MANAGED_TOOLS


def test_missing_explicit_dbt_manifest_is_rejected(tmp_path: Path) -> None:
    write(tmp_path / "AGENTS.md")
    write(tmp_path / "agentslint.toml", 'dbt-manifests = ["target/manifest.json"]\n')

    from agentslint.discovery import build_workspace
    from agentslint.engine import check_workspace

    with pytest.raises(ConfigError, match="configured dbt manifest"):
        check_workspace(workspace=build_workspace(target=tmp_path))


def test_explicit_configuration_paths_and_pyproject_tables(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        discover_config(root=tmp_path, explicit=Path("missing.toml"))

    pyproject = write(tmp_path / "pyproject.toml", '[project]\nname = "fixture"\n')
    with pytest.raises(ConfigError, match=r"no \[tool.agentslint\] table"):
        discover_config(root=tmp_path, explicit=pyproject)

    write(
        pyproject,
        """
[project]
name = "fixture"

[tool.agentslint]
files = ["INSTRUCTIONS.md"]
""",
    )
    config = discover_config(root=tmp_path, explicit=pyproject)

    assert config.files == ("INSTRUCTIONS.md",)
    assert config.source == pyproject


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("this is not = toml", "cannot read configuration"),
        ('files = "AGENTS.md"', "files must be an array"),
        ("files = []", "files must contain at least one"),
        (
            'additional-managed-tools = ["same"]\ndisabled-managed-tools = ["same"]',
            "both added and disabled",
        ),
        ('tool-aliases = "invalid"', "tool-aliases must be a table"),
        ("ignore = {}", "ignore must be an array"),
        ('severity = "error"', "severity must be a table"),
    ],
)
def test_invalid_configuration_value_shapes(tmp_path: Path, content: str, message: str) -> None:
    write(tmp_path / "agentslint.toml", content)

    with pytest.raises(ConfigError, match=message):
        discover_config(root=tmp_path)


@pytest.mark.parametrize(
    ("ignore", "message"),
    [
        ("1", r"ignore\[0\] must be a table"),
        (
            '{ file = "AGENTS.md", rule = "path-exists", reference = "x", '
            'reason = "r", extra = "x" }',
            "unknown extra",
        ),
        (
            '{ file = "", rule = "path-exists", reference = "x", reason = "r" }',
            "fields must be non-empty",
        ),
        (
            '{ file = "AGENTS.md", rule = "path-exists", reference = "x", reason = "r", line = 0 }',
            "line must be a positive integer",
        ),
    ],
)
def test_invalid_ignore_entries(tmp_path: Path, ignore: str, message: str) -> None:
    write(tmp_path / "agentslint.toml", f"ignore = [{ignore}]\n")

    with pytest.raises(ConfigError, match=message):
        discover_config(root=tmp_path)


@pytest.mark.parametrize(
    ("severity", "message"),
    [
        ('path-exists = "warning"', "non-advisory rule"),
        ('command-unsupported = "notice"', "invalid severity"),
        ("command-unsupported = 1", "map rule names to strings"),
    ],
)
def test_invalid_severity_overrides(tmp_path: Path, severity: str, message: str) -> None:
    write(tmp_path / "agentslint.toml", f"[severity]\n{severity}\n")

    with pytest.raises(ConfigError, match=message):
        discover_config(root=tmp_path)

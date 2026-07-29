from __future__ import annotations

from pathlib import Path

import pytest
from conftest import track, write

from agentslint.config import ConfigError
from agentslint.discovery import build_workspace
from agentslint.engine import check_workspace
from agentslint.models import Severity


def test_valid_paths_links_anchors_and_globs_pass(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """Read [setup](docs/guide.md#setup).
Use `src/app.py` and `tests/*.py`.
""",
    )
    write(repository / "docs/guide.md", "# Setup\n")
    write(repository / "src/app.py")
    write(repository / "tests/test_app.py")
    track(repository, "AGENTS.md", "docs/guide.md", "src/app.py", "tests/test_app.py")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert diagnostics == ()


def test_missing_path_and_anchor_fail(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        "Use `missing.py` and read [setup](guide.md#missing).\n",
    )
    write(repository / "guide.md", "# Setup\n")
    track(repository, "AGENTS.md", "guide.md")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert {item.rule for item in diagnostics} == {"path-exists", "document-anchor"}


def test_creation_path_only_requires_parent(repository: Path) -> None:
    write(repository / "AGENTS.md", "Create `src/new_module.py`.\n")
    write(repository / "src/existing.py")
    track(repository, "AGENTS.md", "src/existing.py")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert diagnostics == ()


def test_established_template_requires_concrete_example(repository: Path) -> None:
    write(repository / "AGENTS.md", "Files live at `services/<service>/values.yaml`.\n")
    write(repository / "services/example/README.md")
    track(repository, "AGENTS.md", "services/example/README.md")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert [item.rule for item in diagnostics] == ["template-match"]


def test_reference_bound_ignore_and_unused_ignore(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use `missing.py`.\n")
    write(
        repository / "agentslint.toml",
        """
[[ignore]]
file = "AGENTS.md"
rule = "path-exists"
reference = "missing.py"
reason = "Intentional example"
""",
    )
    track(repository, "AGENTS.md", "agentslint.toml")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()

    write(repository / "missing.py")
    track(repository, "missing.py")
    diagnostics = check_workspace(workspace=build_workspace(target=repository))
    assert [item.rule for item in diagnostics] == ["unused-ignore"]


def test_ignore_outside_focused_scan_is_not_unused(repository: Path) -> None:
    write(repository / "one/AGENTS.md", "Use `missing.py`.\n")
    write(repository / "two/AGENTS.md", "Use `missing.py`.\n")
    write(
        repository / "agentslint.toml",
        """
[[ignore]]
file = "two/AGENTS.md"
rule = "path-exists"
reference = "missing.py"
reason = "Intentional example"
""",
    )
    track(repository, "one/AGENTS.md", "two/AGENTS.md", "agentslint.toml")

    diagnostics = check_workspace(workspace=build_workspace(target=repository / "one"))

    assert len(diagnostics) == 1
    assert diagnostics[0].document == Path("one/AGENTS.md")


def test_unknown_ignore_rule_is_invalid_configuration(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use `missing.py`.\n")
    write(
        repository / "agentslint.toml",
        """
[[ignore]]
file = "AGENTS.md"
rule = "not-a-rule"
reference = "missing.py"
reason = "No"
""",
    )
    track(repository, "AGENTS.md", "agentslint.toml")

    with pytest.raises(ConfigError, match="unknown rule"):
        check_workspace(workspace=build_workspace(target=repository))


def test_ignore_file_must_exist(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(
        repository / "agentslint.toml",
        """
[[ignore]]
file = "missing/AGENTS.md"
rule = "path-exists"
reference = "missing.py"
reason = "Invalid target"
""",
    )
    track(repository, "AGENTS.md", "agentslint.toml")

    with pytest.raises(ConfigError, match="nonexistent instruction file"):
        check_workspace(workspace=build_workspace(target=repository))


def test_ignore_requires_line_when_reference_occurs_more_than_once(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use `missing.py`.\n\nStill use `missing.py`.\n")
    write(
        repository / "agentslint.toml",
        """
[[ignore]]
file = "AGENTS.md"
rule = "path-exists"
reference = "missing.py"
reason = "Repeated example"
""",
    )
    track(repository, "AGENTS.md", "agentslint.toml")

    with pytest.raises(ConfigError, match="matches multiple diagnostics; add line"):
        check_workspace(workspace=build_workspace(target=repository))


def test_severity_override_applies(repository: Path) -> None:
    write(repository / "AGENTS.md", "Files live at `broken/<name/path`.\n")
    write(
        repository / "broken/example",
    )
    write(
        repository / "agentslint.toml",
        '[severity]\ncommand-unsupported = "error"\nunsupported-template = "error"\n',
    )
    track(repository, "AGENTS.md", "agentslint.toml", "broken/example")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert diagnostics[0].severity is Severity.ERROR


def test_core_error_severity_cannot_be_downgraded(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use `missing.py`.\n")
    write(repository / "agentslint.toml", '[severity]\npath-exists = "warning"\n')
    track(repository, "AGENTS.md", "agentslint.toml")

    with pytest.raises(ConfigError, match="non-advisory"):
        build_workspace(target=repository)

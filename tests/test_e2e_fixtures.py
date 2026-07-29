from __future__ import annotations

import json
import shutil
from pathlib import Path

from conftest import track

from agentslint.cli import main
from agentslint.discovery import build_workspace

FIXTURES = Path(__file__).parent / "fixtures" / "e2e"


def _copy_fixture(*, name: str, repository: Path) -> None:
    shutil.copytree(src=FIXTURES / name, dst=repository, dirs_exist_ok=True)
    track(repository, ".")


def test_valid_agents_fixture_passes_end_to_end(repository: Path, capsys) -> None:
    _copy_fixture(name="valid", repository=repository)

    workspace = build_workspace(target=repository)
    status = main(argv=["check", str(repository), "--format", "json", "--strict"])

    assert workspace.instruction_files == (
        Path("AGENTS.md"),
        Path("services/frontend/AGENTS.md"),
    )
    assert status == 0
    assert json.loads(capsys.readouterr().out) == {
        "schema_version": 1,
        "summary": {"files_checked": 2, "errors": 0, "warnings": 0},
        "diagnostics": [],
    }


def test_invalid_agents_fixture_fails_end_to_end(repository: Path, capsys) -> None:
    _copy_fixture(name="invalid", repository=repository)

    status = main(argv=["check", str(repository), "--format", "json"])

    assert status == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"] == {"files_checked": 2, "errors": 3, "warnings": 3}
    assert [
        (item["file"], item["line"], item["rule"], item["reference"])
        for item in payload["diagnostics"]
    ] == [
        ("AGENTS.md", 3, "link-target", "docs/missing.md#setup"),
        ("AGENTS.md", 5, "path-exists", "src/example_app/missing.py"),
        ("AGENTS.md", 10, "python-target", "scripts/missing.py"),
        ("AGENTS.md", 11, "pytest-target", "tests/test_missing.py"),
        ("AGENTS.md", 12, "make-target", "make missing-target"),
        (
            "services/frontend/AGENTS.md",
            3,
            "path-exists",
            "src/missing.ts",
        ),
    ]

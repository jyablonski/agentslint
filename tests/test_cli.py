from __future__ import annotations

import json
import runpy
from pathlib import Path

import pytest
from conftest import track, write

from agentslint import cli
from agentslint.cli import main


def test_module_entry_point_propagates_cli_status(monkeypatch) -> None:
    monkeypatch.setattr(cli, "main", lambda: 7)

    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("agentslint", run_name="__main__")

    assert exc_info.value.code == 7


def test_cli_exit_codes_and_json(repository: Path, capsys) -> None:
    write(repository / "AGENTS.md", "Use `missing.py`.\n")
    track(repository, "AGENTS.md")

    status = main(argv=["check", str(repository), "--format", "json"])

    assert status == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == 1
    assert payload["summary"] == {"files_checked": 1, "errors": 1, "warnings": 0}
    assert payload["diagnostics"][0]["file"] == "AGENTS.md"


def test_text_output_summarizes_clean_and_error_results(repository: Path, capsys) -> None:
    write(repository / "AGENTS.md")
    write(repository / "services/api/AGENTS.md")
    track(repository, "AGENTS.md", "services/api/AGENTS.md")

    assert main(argv=["check", str(repository)]) == 0
    assert capsys.readouterr().out == ("agentslint: checked 2 instruction files; no issues found\n")

    assert main(argv=["check", str(repository), "--format", "github"]) == 0
    assert capsys.readouterr().out == ""

    write(repository / "AGENTS.md", "Use `missing.py`.\n")
    assert main(argv=["check", str(repository)]) == 1
    output = capsys.readouterr().out
    assert "error[path-exists]" in output
    assert output.endswith("agentslint: checked 2 instruction files; 1 error\n")


def test_warning_only_is_zero_unless_strict(repository: Path, capsys) -> None:
    write(repository / "AGENTS.md", "Files live at `broken/<name/path`.\n")
    write(repository / "broken/example")
    track(repository, "AGENTS.md", "broken/example")

    assert main(argv=["check", str(repository)]) == 0
    assert capsys.readouterr().out.endswith("agentslint: checked 1 instruction file; 1 warning\n")
    assert main(argv=["check", str(repository), "--strict"]) == 1


def test_malformed_configuration_returns_two(repository: Path, capsys) -> None:
    write(repository / "AGENTS.md")
    write(repository / "agentslint.toml", "unknown = true\n")
    track(repository, "AGENTS.md", "agentslint.toml")

    assert main(argv=["check", str(repository)]) == 2
    assert "configuration error" in capsys.readouterr().err

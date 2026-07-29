from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from agentslint import __version__
from agentslint.config import ConfigError
from agentslint.diagnostics import render
from agentslint.discovery import build_workspace
from agentslint.engine import check_workspace
from agentslint.models import Severity


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentslint")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("check", help="validate agent instruction references")
    check.add_argument("path", nargs="?", default=".", type=Path)
    check.add_argument("--format", choices=("text", "github", "json"), default="text")
    check.add_argument("--strict", action="store_true")
    check.add_argument("--config", type=Path)
    return parser


def main(*, argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        workspace = build_workspace(target=args.path, explicit_config=args.config)
        diagnostics = check_workspace(workspace=workspace)
    except ConfigError as exc:
        print(f"agentslint: configuration error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - final CLI safety boundary
        print(f"agentslint: internal error: {exc}", file=sys.stderr)
        return 2

    output = render(
        diagnostics=diagnostics,
        output_format=args.format,
        files_checked=len(workspace.instruction_files),
    )
    if output:
        print(output)
    if any(item.severity is Severity.ERROR for item in diagnostics):
        return 1
    if args.strict and any(item.severity is Severity.WARNING for item in diagnostics):
        return 1
    return 0

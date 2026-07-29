from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from markdown_it import MarkdownIt
from markdown_it.token import Token

from agentslint.models import Reference, ReferenceIntent, ReferenceKind
from agentslint.workspace import Workspace

SHELL_FENCES = {"bash", "sh", "shell", "console"}
COMMAND_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"(?:cd\b|make|npm(?:\s+(?:run|test|start)\b)?|pnpm\b|yarn\b|bun\b|npx\b|"
    r"poetry(?:\s+run\b)?|python(?:3(?:\.\d+)?)?|pytest|py\.test|"
    r"uv(?:\s+run\b)?|go\s+test\b|dbt|(?:\./|\.\./)[^\s]+))"
)
CREATION_RE = re.compile(r"\b(?:add|create|define|generate|place|put|write)\b", re.IGNORECASE)
PROHIBITED_RE = re.compile(r"\b(?:do\s+not|don't|must\s+not|never|avoid|without)\b", re.IGNORECASE)
CREATION_TARGET_RE = re.compile(
    r"\b(?:add|create|define|generate|place|put|write)\b"
    r"(?:\s+(?:a|an|the|new|file|directory|folder|module|package|script|config|"
    r"configuration|test|tests|code|output))*"
    r"(?:\s+(?:at|as|to|under|inside|in))?\s*$",
    re.IGNORECASE,
)
EXTERNAL_SCHEMES = {"http", "https", "mailto", "ftp", "tel", "data"}
TREE_BRANCH_RE = re.compile(r"(?:├──|└──|\+--|`--|\|--)\s+")
PATH_BASENAMES = {
    "AGENTS.md",
    "CLAUDE.md",
    "Dockerfile",
    "Makefile",
    "Tiltfile",
    "go.mod",
    "package.json",
    "pyproject.toml",
    "workspace.yaml",
}
PATH_EXTENSIONS = {
    ".c",
    ".css",
    ".cs",
    ".dart",
    ".erl",
    ".ex",
    ".exs",
    ".fs",
    ".fsx",
    ".go",
    ".h",
    ".hrl",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".jsx",
    ".kt",
    ".kts",
    ".lua",
    ".md",
    ".php",
    ".proto",
    ".py",
    ".r",
    ".rb",
    ".rs",
    ".scala",
    ".sh",
    ".sql",
    ".svelte",
    ".swift",
    ".toml",
    ".ts",
    ".tsx",
    ".vue",
    ".yaml",
    ".yml",
}


def extract_references(*, workspace: Workspace, document: Path) -> tuple[Reference, ...]:
    source = workspace.read_text(relative=document)
    lines = source.splitlines()
    tokens = MarkdownIt("commonmark").parse(source)
    references: list[Reference] = []
    section_scopes: dict[int, tuple[Path, ...]] = {}
    heading_level: int | None = None

    for token in tokens:
        if token.type == "heading_open":
            heading_level = int(token.tag.removeprefix("h"))
            section_scopes = {
                level: scopes for level, scopes in section_scopes.items() if level < heading_level
            }
        elif token.type == "inline":
            contextual_scopes = section_scopes[max(section_scopes)] if section_scopes else ()
            references.extend(
                _inline_references(
                    workspace=workspace,
                    document=document,
                    token=token,
                    lines=lines,
                    section_scopes=contextual_scopes,
                )
            )
            if heading_level is not None:
                heading_scopes = _heading_path_scopes(
                    workspace=workspace,
                    document=document,
                    token=token,
                )
                if heading_scopes:
                    section_scopes[heading_level] = heading_scopes
                heading_level = None
        elif token.type == "fence":
            references.extend(
                _fence_references(
                    workspace=workspace, document=document, token=token, source_lines=lines
                )
            )
        elif token.type == "code_block":
            references.extend(
                _indented_code_references(
                    workspace=workspace, document=document, token=token, source_lines=lines
                )
            )

    references.extend(_managed_tool_references(workspace=workspace, document=document, lines=lines))
    return tuple(_deduplicate(references=references))


def _heading_path_scopes(
    *,
    workspace: Workspace,
    document: Path,
    token: Token,
) -> tuple[Path, ...]:
    if token.children is None:
        return ()
    result: list[Path] = []
    for child in token.children:
        if child.type != "code_inline":
            continue
        value = child.content.strip()
        if not _looks_like_path(value=value, workspace=workspace, document=document):
            continue
        cleaned = value.removeprefix("./").rstrip("/")
        for scope in _path_scopes(workspace=workspace, document=document, value=value):
            candidate = Path(cleaned) if scope == Path(".") else scope / cleaned
            if (
                candidate in workspace.existing_paths
                and workspace.absolute(relative=candidate).is_dir()
            ):
                result.append(candidate)
    return tuple(dict.fromkeys(result))


def document_anchors(*, workspace: Workspace, document: Path) -> frozenset[str]:
    source = workspace.read_text(relative=document)
    tokens = MarkdownIt("commonmark").parse(source)
    counts: dict[str, int] = {}
    anchors: set[str] = set()
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or index + 1 >= len(tokens):
            continue
        inline = tokens[index + 1]
        slug = github_slug(value=inline.content)
        count = counts.get(slug, 0)
        counts[slug] = count + 1
        anchor = slug if count == 0 else f"{slug}-{count}"
        anchors.add(anchor)
    return frozenset(anchors)


def github_slug(*, value: str) -> str:
    lowered = value.strip().lower()
    lowered = re.sub(r"[^\w\-\s]", "", lowered, flags=re.UNICODE)
    return re.sub(r"\s+", "-", lowered)


def _inline_references(
    *,
    workspace: Workspace,
    document: Path,
    token: Token,
    lines: list[str],
    section_scopes: tuple[Path, ...] = (),
) -> list[Reference]:
    if token.map is None or token.children is None:
        return []
    start, end = token.map
    result: list[Reference] = []
    cursor_by_line: dict[int, int] = {}
    link_stack: list[str] = []
    for child in token.children:
        if child.type == "link_open":
            href = child.attrGet("href")
            if isinstance(href, str) and href:
                link_stack.append(href)
                line, column = _locate(
                    lines=lines, start=start, end=end, value=href, cursor_by_line=cursor_by_line
                )
                result.append(
                    Reference(
                        document=document,
                        line=line,
                        column=column,
                        kind=ReferenceKind.MARKDOWN_LINK,
                        value=href,
                        candidate_scopes=(document.parent,),
                        metadata={"context": lines[line - 1] if line <= len(lines) else ""},
                    )
                )
        elif child.type == "link_close" and link_stack:
            link_stack.pop()
        elif child.type == "code_inline":
            if link_stack:
                continue
            value = child.content.strip()
            if not value:
                continue
            line, column = _locate(
                lines=lines, start=start, end=end, value=value, cursor_by_line=cursor_by_line
            )
            context = lines[line - 1] if line <= len(lines) else ""
            intent = _intent(context=context, value=value)
            if _looks_like_command(value=value):
                result.append(
                    Reference(
                        document=document,
                        line=line,
                        column=column,
                        kind=ReferenceKind.SHELL_COMMAND,
                        value=value,
                        candidate_scopes=_command_scopes(document=document, context=context),
                        metadata={
                            "context": context,
                            "intent": intent.value,
                            "inline": True,
                        },
                    )
                )
            elif _looks_like_path(value=value, workspace=workspace, document=document):
                kind = ReferenceKind.GLOB if _has_glob(value=value) else ReferenceKind.PATH
                result.append(
                    Reference(
                        document=document,
                        line=line,
                        column=column,
                        kind=kind,
                        value=value,
                        candidate_scopes=_path_scopes(
                            workspace=workspace,
                            document=document,
                            value=value,
                            contextual_scopes=tuple(
                                dict.fromkeys(
                                    (
                                        *section_scopes,
                                        *_contextual_scopes(
                                            document=document,
                                            lines=lines,
                                            line_number=line,
                                            value=value,
                                        ),
                                    )
                                )
                            ),
                        ),
                        metadata={"context": context, "intent": intent.value},
                    )
                )
    return result


def _fence_references(
    *,
    workspace: Workspace,
    document: Path,
    token: Token,
    source_lines: list[str],
) -> list[Reference]:
    if token.map is None:
        return []
    info = token.info.strip().split(maxsplit=1)[0].lower() if token.info.strip() else ""
    first_content_line = token.map[0] + 2
    lines = token.content.splitlines()
    block_context = _block_context(source_lines=source_lines, start=token.map[0])
    if info in SHELL_FENCES:
        return _shell_fence_references(
            workspace=workspace,
            document=document,
            lines=lines,
            first_line=first_content_line,
            block_context=block_context,
        )
    if any(TREE_BRANCH_RE.search(line) for line in lines):
        return _tree_fence_references(
            workspace=workspace,
            document=document,
            lines=lines,
            first_line=first_content_line,
            block_context=block_context,
        )
    result: list[Reference] = []
    for offset, raw_line in enumerate(lines):
        line_number = first_content_line + offset
        context = _combined_context(block_context=block_context, current=raw_line)
        for candidate in _paths_from_non_shell_line(line=raw_line):
            result.append(
                Reference(
                    document=document,
                    line=line_number,
                    column=max(1, raw_line.find(candidate) + 1),
                    kind=ReferenceKind.GLOB if _has_glob(value=candidate) else ReferenceKind.PATH,
                    value=candidate,
                    candidate_scopes=_path_scopes(
                        workspace=workspace, document=document, value=candidate
                    ),
                    metadata={
                        "context": context,
                        "intent": _block_or_reference_intent(
                            block_context=block_context,
                            context=context,
                            value=candidate,
                        ).value,
                    },
                )
            )
    return result


def _indented_code_references(
    *,
    workspace: Workspace,
    document: Path,
    token: Token,
    source_lines: list[str],
) -> list[Reference]:
    if token.map is None:
        return []
    return _shell_fence_references(
        workspace=workspace,
        document=document,
        lines=token.content.splitlines(),
        first_line=token.map[0] + 1,
        block_context=_block_context(source_lines=source_lines, start=token.map[0]),
        only_recognized=True,
    )


def _shell_fence_references(
    *,
    workspace: Workspace,
    document: Path,
    lines: list[str],
    first_line: int,
    block_context: str = "",
    only_recognized: bool = False,
) -> list[Reference]:
    result: list[Reference] = []
    scopes = _command_scopes(document=document, context=block_context)
    pending = ""
    pending_line = first_line
    for offset, raw_line in enumerate(lines):
        line_number = first_line + offset
        stripped = raw_line.strip()
        if stripped in {"# From repository root", "# From repo root"}:
            scopes = (Path("."),)
            continue
        if stripped == "# From service directory":
            scopes = (document.parent,) if document.parent != Path(".") else ()
            continue
        if not stripped or stripped.startswith("#"):
            continue
        command = stripped
        if command.startswith("$ "):
            command = command[2:]
        if only_recognized and not pending and not _looks_like_command(value=command):
            continue
        if command.endswith("\\"):
            if not pending:
                pending_line = line_number
            pending += command[:-1] + " "
            continue
        if pending:
            command = pending + command
            line_number = pending_line
            pending = ""
        result.append(
            Reference(
                document=document,
                line=line_number,
                column=max(1, raw_line.find(stripped) + 1),
                kind=ReferenceKind.SHELL_COMMAND,
                value=command,
                candidate_scopes=scopes,
                metadata={
                    "context": _combined_context(
                        block_context=block_context,
                        current=raw_line,
                    ),
                    "intent": _block_or_reference_intent(
                        block_context=block_context,
                        context=_combined_context(block_context=block_context, current=raw_line),
                        value=command,
                    ).value,
                    "inline": False,
                },
            )
        )
        cd_target = _standalone_cd(command=command)
        if cd_target:
            scopes = _resolve_cd_scopes(scopes=scopes, target=cd_target)
    if pending:
        result.append(
            Reference(
                document=document,
                line=pending_line,
                column=1,
                kind=ReferenceKind.SHELL_COMMAND,
                value=pending.rstrip(),
                candidate_scopes=scopes,
                metadata={
                    "context": _combined_context(
                        block_context=block_context,
                        current=pending,
                    ),
                    "intent": ReferenceIntent.UNKNOWN.value,
                },
            )
        )
    return result


def _managed_tool_references(
    *, workspace: Workspace, document: Path, lines: list[str]
) -> list[Reference]:
    result: list[Reference] = []
    found: set[str] = set()
    for line_number, line in enumerate(lines, start=1):
        if line.lstrip().startswith("```"):
            continue
        for tool in sorted(workspace.config.managed_tools):
            if tool in found:
                continue
            match = _managed_tool_match(line=line, tool=tool)
            if not match:
                continue
            found.add(tool)
            result.append(
                Reference(
                    document=document,
                    line=line_number,
                    column=match.start() + 1,
                    kind=ReferenceKind.TOOL_NAME,
                    value=tool,
                    candidate_scopes=(document.parent,),
                    metadata={
                        "context": line,
                        "intent": _intent(context=line, value=tool).value,
                    },
                )
            )
    return result


def _path_scopes(
    *,
    workspace: Workspace,
    document: Path,
    value: str,
    contextual_scopes: tuple[Path, ...] = (),
) -> tuple[Path, ...]:
    doc_scope = document.parent
    cleaned = value.removeprefix("./")
    first = cleaned.split("/", 1)[0]
    scopes = list(contextual_scopes)
    scopes.append(doc_scope)
    if first in workspace.top_level_names:
        scopes.append(Path("."))
    src_scope = doc_scope / "src"
    if (
        doc_scope != Path(".")
        and src_scope in workspace.existing_paths
        and any(
            path.parts[: len(src_scope.parts) + 1] == (*src_scope.parts, first)
            for path in workspace.existing_paths
            if len(path.parts) > len(src_scope.parts)
        )
    ):
        scopes.append(src_scope)
    src_packages = {
        path.parts[len(src_scope.parts)]
        for path in workspace.existing_paths
        if len(path.parts) > len(src_scope.parts)
        and path.parts[: len(src_scope.parts)] == src_scope.parts
    }
    if len(src_packages) == 1:
        package_scope = src_scope / next(iter(src_packages))
        if any(
            _path_beneath(path=path, root=package_scope / first)
            for path in workspace.existing_paths
        ):
            scopes.append(package_scope)
    if doc_scope != Path(".") and (
        Path(cleaned).name in PATH_BASENAMES or (workspace.root / cleaned).exists()
    ):
        scopes.append(Path("."))
    return tuple(dict.fromkeys(scopes))


def _command_scopes(*, document: Path, context: str) -> tuple[Path, ...]:
    if re.search(r"\bfrom (?:the )?(?:repository|repo) root\b", context, re.IGNORECASE):
        return (Path("."),)
    if re.search(r"\bfrom (?:a|the) service (?:folder|directory)\b", context, re.IGNORECASE):
        return (document.parent,) if document.parent != Path(".") else ()
    return (document.parent,)


def _looks_like_command(*, value: str) -> bool:
    return bool(COMMAND_PREFIX_RE.match(value))


def _looks_like_path(
    *,
    value: str,
    workspace: Workspace | None = None,
    document: Path | None = None,
) -> bool:
    candidate = value.strip().strip(".,:;")
    if not candidate or "\n" in candidate or " " in candidate:
        return False
    if (
        candidate.startswith(("/", "'", '"'))
        or re.match(r"^~(?:/|[A-Za-z0-9_.-]+/)", candidate)
        or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", candidate)
    ):
        return False
    if candidate.startswith("@"):
        return False
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() in EXTERNAL_SCHEMES:
        return False
    if candidate.startswith(("models:/", "source:", "tag:", "/v1", "/v2", "/opt/", "/app/")):
        return False
    if ":" in candidate and not candidate.startswith(("./", "../")):
        return False
    if candidate in {".", "..", "..."} or candidate.startswith("$"):
        return False
    if re.fullmatch(r"[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+", candidate):
        return candidate.count(".") == 1 and Path(candidate).suffix.lower() in PATH_EXTENSIONS
    if _looks_like_qualified_symbol(value=candidate):
        return False
    path = Path(candidate.replace("\\", "/"))
    template_like = any(character in candidate for character in "<>{}")
    literal_prefix = re.split(r"[<{]", candidate, maxsplit=1)[0]
    if "/" in candidate and not (
        candidate.endswith("/")
        or candidate.startswith(("./", "../"))
        or path.suffix.lower() in PATH_EXTENSIONS
        or _has_glob(value=candidate)
        or any(character in candidate for character in "<>{}")
        or (
            workspace is not None
            and document is not None
            and _has_existing_path_prefix(
                workspace=workspace,
                document=document,
                value=candidate,
            )
        )
    ):
        return False
    return (
        "/" in candidate
        or "\\" in candidate
        or candidate.startswith(".")
        or path.name in PATH_BASENAMES
        or path.suffix.lower() in PATH_EXTENSIONS
        or (
            _has_glob(value=candidate)
            and ("/" in candidate or path.suffix.lower() in PATH_EXTENSIONS)
        )
        or (
            template_like
            and (
                "/" in candidate
                or path.suffix.lower() in PATH_EXTENSIONS
                or literal_prefix.endswith("_")
            )
        )
    )


def _looks_like_qualified_symbol(*, value: str) -> bool:
    return (
        Path(value).suffix.lower() not in PATH_EXTENSIONS
        and re.fullmatch(
            r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z_][A-Za-z0-9_]*\.[A-Z][A-Za-z0-9_]*",
            value,
        )
        is not None
    )


def _has_glob(*, value: str) -> bool:
    return "*" in value or "?" in value or ("[" in value and "[..." not in value)


def _intent(*, context: str, value: str = "") -> ReferenceIntent:
    before = context
    if value:
        position = context.rfind(value)
        if position >= 0:
            before = context[:position]
    clauses = re.split(r";|,\s+(?:then\s+)?", before)
    clause = clauses[-1].rstrip().rstrip("`*_ ")
    if PROHIBITED_RE.search(clause):
        return ReferenceIntent.PROHIBITED
    if CREATION_TARGET_RE.search(clause):
        return ReferenceIntent.CREATION
    return ReferenceIntent.EXISTING


def _locate(
    *,
    lines: list[str],
    start: int,
    end: int,
    value: str,
    cursor_by_line: dict[int, int],
) -> tuple[int, int | None]:
    for zero_line in range(start, min(end, len(lines))):
        cursor = cursor_by_line.get(zero_line, 0)
        column = lines[zero_line].find(value, cursor)
        if column < 0:
            column = lines[zero_line].find(value)
        if column >= 0:
            cursor_by_line[zero_line] = column + len(value)
            return zero_line + 1, column + 1
    return start + 1, None


def _paths_from_non_shell_line(*, line: str) -> tuple[str, ...]:
    candidates: list[str] = []
    comment = re.search(r"(?://|#)\s+([^\s#]+)", line)
    if comment and _looks_like_path(value=comment.group(1)):
        candidates.append(comment.group(1).rstrip(".,:;"))
    return tuple(dict.fromkeys(candidates))


def _tree_fence_references(
    *,
    workspace: Workspace,
    document: Path,
    lines: list[str],
    first_line: int,
    block_context: str = "",
) -> list[Reference]:
    result: list[Reference] = []
    base: Path | None = None
    parents: dict[int, Path] = {}
    for offset, raw_line in enumerate(lines):
        line_number = first_line + offset
        branch = re.search(
            r"(?:├──|└──|\+--|`--|\|--)\s+(.+?)(?:\s{2,}#|$)",
            raw_line,
        )
        if branch is None:
            candidate = raw_line.split("#", 1)[0].strip()
            if not _looks_like_path(value=candidate) or candidate in {"...", "…"}:
                continue
            base = Path(candidate.rstrip("/"))
            parents = {0: base}
            value = candidate
        else:
            candidate = branch.group(1).strip().rstrip(".,:;")
            if candidate in {"...", "…"} or candidate.startswith("(") or " " in candidate:
                continue
            depth = len(raw_line[: branch.start()].expandtabs(4)) // 4
            parent = parents.get(depth, base)
            if parent is None:
                continue
            full = parent / candidate.rstrip("/")
            value = full.as_posix() + ("/" if candidate.endswith("/") else "")
            if candidate.endswith("/"):
                parents[depth + 1] = full
                parents = {level: path for level, path in parents.items() if level <= depth + 1}
        context = _combined_context(block_context=block_context, current=raw_line)
        result.append(
            Reference(
                document=document,
                line=line_number,
                column=max(1, raw_line.find(candidate) + 1),
                kind=ReferenceKind.GLOB if _has_glob(value=value) else ReferenceKind.PATH,
                value=value,
                candidate_scopes=_path_scopes(workspace=workspace, document=document, value=value),
                metadata={
                    "context": context,
                    "intent": _block_or_reference_intent(
                        block_context=block_context,
                        context=context,
                        value=candidate,
                    ).value,
                },
            )
        )
    return result


def _block_context(*, source_lines: list[str], start: int) -> str:
    index = start - 1
    while index >= 0 and not source_lines[index].strip():
        index -= 1
    result: list[str] = []
    while index >= 0 and source_lines[index].strip() and len(result) < 3:
        if source_lines[index].lstrip().startswith("```"):
            break
        result.append(source_lines[index].strip())
        index -= 1
    return "\n".join(reversed(result))


def _combined_context(*, block_context: str, current: str) -> str:
    return "\n".join(value for value in (block_context, current) if value)


def _block_or_reference_intent(
    *,
    block_context: str,
    context: str,
    value: str,
) -> ReferenceIntent:
    if PROHIBITED_RE.search(block_context):
        return ReferenceIntent.PROHIBITED
    if CREATION_RE.search(block_context):
        return ReferenceIntent.CREATION
    return _intent(context=context, value=value)


def _has_existing_path_prefix(*, workspace: Workspace, document: Path, value: str) -> bool:
    prefix = Path(value.removeprefix("./").split("/", 1)[0])
    candidates = (document.parent / prefix, prefix)
    return any(candidate in workspace.existing_paths for candidate in candidates)


def _managed_tool_match(*, line: str, tool: str) -> re.Match[str] | None:
    escaped = re.escape(tool)
    stripped = line.strip().strip("`")
    if re.match(rf"^{escaped}(?:\s|$)", stripped, re.IGNORECASE):
        return re.search(escaped, line, re.IGNORECASE)
    return re.search(
        rf"\b(?:use|run|via|with)\s+(?:the\s+)?`?({escaped})`?(?![\w-])",
        line,
        re.IGNORECASE,
    )


def _contextual_scopes(
    *, document: Path, lines: list[str], line_number: int, value: str
) -> tuple[Path, ...]:
    start = max(0, line_number - 7)
    context = "\n".join(lines[start:line_number])
    scopes = []
    for match in re.finditer(
        r"\b(?:inside|in|under)\s+`([^`]+/)`",
        context,
        re.IGNORECASE,
    ):
        raw = match.group(1).removeprefix("./").rstrip("/")
        if value.removeprefix("./").rstrip("/").split("/", 1)[0] == raw:
            continue
        if _has_glob(value=raw):
            continue
        scopes.append(document.parent / raw)
    return tuple(dict.fromkeys(scopes))


def _path_beneath(*, path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _standalone_cd(*, command: str) -> str | None:
    match = re.fullmatch(r"cd\s+([^\s;&|]+)", command)
    return match.group(1) if match else None


def _resolve_cd_scopes(*, scopes: tuple[Path, ...], target: str) -> tuple[Path, ...]:
    if target.startswith("/"):
        return ()
    result = []
    for scope in scopes:
        combined = (
            Path(target) if target.startswith("./") and scope == Path(".") else scope / target
        )
        result.append(Path(combined.as_posix()))
    return tuple(dict.fromkeys(result))


def _deduplicate(*, references: list[Reference]) -> list[Reference]:
    result: list[Reference] = []
    seen: set[tuple[Path, int, ReferenceKind, str]] = set()
    for reference in references:
        key = (reference.document, reference.line, reference.kind, reference.value)
        if key not in seen:
            seen.add(key)
            result.append(reference)
    return result

# How agentslint works

agentslint is a static referential-integrity checker for `AGENTS.md` files. It answers a narrow question: do the files, links, commands, targets, and development tools named in the instructions still exist in the repository?

The checker reads repository metadata and content, but it never executes documented commands, imports application code, installs target-project dependencies, or fetches external URLs.

## Validation pipeline

```mermaid
flowchart TD
    cli[CLI arguments] --> discovery[Repository discovery]
    discovery --> workspace["Workspace<br/>path index, configuration, instruction files"]
    workspace --> extraction[Markdown extraction]
    extraction --> reference["Reference<br/>location, kind, value, scopes, intent"]
    reference --> dispatch[Engine dispatch]
    dispatch --> pathResolver[Path resolver]
    dispatch --> linkResolver[Link resolver]
    dispatch --> shellResolver[Shell resolver]
    dispatch --> toolResolver[Managed-tool resolver]
    shellResolver --> commandResolver[Command-specific resolver]
    pathResolver --> diagnostic["Diagnostic<br/>rule, severity, message"]
    linkResolver --> diagnostic
    commandResolver --> diagnostic
    toolResolver --> diagnostic
    diagnostic --> policy[Severity overrides and ignores]
    policy --> output[Text, GitHub, or JSON output]
```

Each stage has one responsibility: discovery defines what repository content exists, extraction identifies what the instructions refer to, and resolution decides whether each reference can be proven valid.

## 1. Build the workspace

The [discovery module](../src/agentslint/discovery.py) starts from the requested path, finds the Git root, loads configuration, and selects the instruction files to check.

Inside a Git repository, `git ls-files` supplies the canonical inventory. This includes staged additions while excluding ordinary untracked files. A path must also exist in the working tree, so an unstaged deletion does not satisfy a reference. Configured `untracked-roots` can add generated or otherwise untracked content to the resolution index.

Outside Git, agentslint walks the filesystem without following directory symlinks and excludes conventional dependency and version-control directories.

The result is a [Workspace](../src/agentslint/workspace.py) containing:

- The repository root and requested scan boundary.
- The tracked and currently existing path indexes.
- The selected instruction documents.
- Parsed configuration.
- Cached, size-bounded readers for text, JSON, TOML, and YAML.

A focused check such as `agentslint check services/api` selects only instructions under that boundary while retaining the repository-wide path index for resolution.

## 2. Extract references

The [Markdown extractor](../src/agentslint/markdown.py) parses each instruction document with a CommonMark token parser. It inspects links, inline code, indented code, fenced blocks, directory trees, and managed-tool mentions.

Each recognized item becomes an immutable `Reference` with its document, line, column, kind, original value, candidate scopes, and metadata such as surrounding context and intent.

Reference kinds include paths, globs, Markdown links, shell commands, and managed tools. Prose can also mark a reference as an existing object, a creation destination, or a prohibited command.

Environment-specific absolute and home-relative paths are outside the repository index and are not extracted as repository references.

## 3. Infer scope

References in a nested `AGENTS.md` normally begin in that document's directory. Extraction can add other plausible scopes from path-like section headings, explicit repository-root language, nearby literal directory context, conventional `src` layouts, or repository-root paths.

Shell resolution updates scope after a static `cd`. If more than one project or path remains plausible, agentslint reports `scope-ambiguous` instead of choosing whichever candidate happens to pass.

Wildcards remain glob patterns; they are not reused as concrete contextual directories.

## 4. Dispatch to resolvers

The [engine](../src/agentslint/engine.py) routes top-level references by kind:

- Paths, directories, globs, and templates go to the path resolver.
- Relative Markdown links and GitHub-style anchors go to the link resolver.
- Shell examples go to the static shell resolver.
- Managed-tool mentions go to the tool resolver.

The shell resolver tokenizes commands with `shlex`, separates static command segments, removes assignments and redirections, tracks working-directory changes, and dispatches recognized executables to narrow resolvers for Make, npm, pnpm, Python, pytest, uv, Go, and dbt.

Resolvers inspect repository files through `Workspace`. For example, the npm resolver reads `package.json`, the pytest resolver parses Python syntax without collecting tests, and the Make resolver reads literal targets and local includes without invoking Make.

## 5. Produce diagnostics

A resolver returns no diagnostics when it can prove a reference valid. Confirmed stale references are errors. Ambiguous scopes, dynamic syntax, and unsupported constructs are warnings when they cannot be decided safely.

Every `Diagnostic` records the source location, rule, severity, actionable message, and exact reference value. The engine then:

1. Applies configured severity overrides to advisory rules.
2. Removes diagnostics matched by exact, reasoned ignores.
3. Emits `unused-ignore` when a selected instruction file contains a stale suppression.
4. Sorts the remaining diagnostics deterministically.

The [diagnostic renderer](../src/agentslint/diagnostics.py) produces text with a final summary, GitHub workflow annotations, or versioned JSON with structured counts.

## 6. Choose the exit code

The [CLI](../src/agentslint/cli.py) returns:

- `0` when no errors remain; warnings also pass unless `--strict` is enabled.
- `1` for confirmed errors, or for warnings under `--strict`.
- `2` for invalid configuration or an unexpected internal failure.

## Safety boundaries

Repository content is treated as untrusted data:

- Resolved paths are constrained to the repository root.
- Input size and UTF-8 decoding are checked before parsing.
- JSON, TOML, and YAML use data-only parsers.
- Application modules and tests are parsed, never imported.
- Shell commands, Makefiles, and package scripts are inspected, never executed.
- External links are recognized but never requested.

agentslint proves that documented references agree with the current repository structure. It does not prove that a command succeeds at runtime, judge whether the instructions are good advice, or replace project-specific tests and linters.

For implementation details and extension guidance, see [Adding a resolver](adding-a-resolver.md).

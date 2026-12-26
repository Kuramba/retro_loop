"""Find a project's files, its instruction files, and how each of those reaches the AI."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Iterator

MEMORY_FILES = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")  # loaded by Claude Code itself
RULES_FOLDER = ".claude/rules"
ROOT_FILES = [*MEMORY_FILES, "AGENTS.md", "GEMINI.md", ".copilot-instructions.md", ".cursorrules", ".windsurfrules",
              ".github/copilot-instructions.md"]
FOLDERS = [RULES_FOLDER, ".claude/skills", ".claude/agents", ".claude/commands", ".github/instructions", ".cursor/rules"]
BUILT = {"node_modules", "build", "dist", "target", "vendor", "Pods", "DerivedData", "venv", "__pycache__"}
MAX_FILES = 50_000

AUTOMATIC = "automatic"
USER_WIDE = "automatic (user-wide)"
PARENT = "automatic (parent folder)"
CONDITIONAL = "only when a file matching its paths is opened"
WHEN_USED = "when used"
MEMORY = "memory"
OTHER_TOOL = "only if another file or tool loads it"


def git(project: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=True, errors="replace")
    return done.stdout if done.returncode in (0, 1) else ""


def in_git(project: Path) -> bool:
    return git(project, "rev-parse", "--is-inside-work-tree").strip() == "true"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def name(path: Path, project: Path) -> str:
    return str(path.relative_to(project)) if project in path.parents else str(path)


def is_task_list(path: Path) -> bool:
    """Finished work names files that are rightly gone, and its lines are not rules."""
    return path.name.lower().startswith("todo")


def walk(start: Path) -> Iterator[Path]:
    """Every file outside hidden, built and nested-repository folders."""
    count = 0
    for here, folders, names in os.walk(start):
        folders[:] = sorted(d for d in folders if d not in BUILT and not d.startswith(".") and not (Path(here) / d / ".git").exists())
        for n in names:
            yield Path(here) / n
        count += len(names)
        if count > MAX_FILES:
            return


def project_files(project: Path, path: str = ".") -> list[str]:
    """Files that Git knows or would add. Without Git: every file that `walk` finds."""
    if in_git(project):
        # -z: Git quotes names with special characters otherwise
        return [f for f in git(project, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                               "--", path, ":!node_modules").split("\0") if f]
    start = project / path
    return [path] if start.is_file() else sorted(str(f.relative_to(project)) for f in walk(start))


def tokens(text: str) -> Iterator[tuple[int, str]]:
    """Path-like words: `code spans`, [links](x) and @imports, with their line number."""
    for n, line in enumerate(text.splitlines(), 1):
        for m in re.finditer(r"`([^`\n]+)`|\]\(([^)\s]+)\)|(?:^|\s)@([\w./~-]+)|(?:path|file|folder)s?:\s*(/\S(?:\\ |\S)*)", line, re.I):
            word = next(g for g in m.groups() if g).strip().replace("\\ ", " ")
            word = re.sub(r"(:\d+)+(-\d+)?$|#.*$", "", word)  # `file.md:12`, `file.md#part`
            yield n, re.sub(r"^@(?=[\w./~-]+\.\w+$)", "", word)


def is_path(word: str) -> bool:
    if re.search(r"://|[<>{}*$|;=\"',]|\.\.\.|YYYY|^-|^\w+\(|^(?:GET|POST|PUT|DELETE|PATCH)\b", word):
        return False
    return bool(re.search(r"^(?:~|\.{1,2})?/?[\w.@+-]+(?:/[\w .@+-]+)*/[\w .@+-]*$", word)
                or re.search(r"^[\w.-]+\.(?:md|json|ya?ml|toml|txt|dart|swift|kt|py|tsx?|jsx?|go|rs|java|rb|sh)$", word))


def has_paths(rule: Path) -> bool:
    """Does the frontmatter limit this rule to some files?"""
    head = re.match(r"---\s*\n(.*?)\n---", read(rule), re.S)
    return bool(head and re.search(r"(?m)^paths:", head[1]))


def rules_in(folder: Path, how: str) -> Iterator[tuple[Path, str]]:
    for rule in sorted(folder.rglob("*.md")):
        yield rule, CONDITIONAL if has_paths(rule) else how


def project_sources(project: Path) -> Iterator[tuple[Path, str]]:
    for file in ROOT_FILES:
        yield project / file, AUTOMATIC if file in MEMORY_FILES else OTHER_TOOL
    for folder in FOLDERS:
        if folder == RULES_FOLDER:
            yield from rules_in(project / folder, AUTOMATIC)
        else:
            how = WHEN_USED if folder.startswith(".claude") else OTHER_TOOL
            yield from ((p, how) for p in sorted((project / folder).rglob("*.md")))


def user_sources(claude: Path) -> Iterator[tuple[Path, str]]:
    yield claude / "CLAUDE.md", USER_WIDE
    yield from rules_in(claude / "rules", USER_WIDE)


def parent_sources(project: Path) -> Iterator[tuple[Path, str]]:
    """Claude Code also loads the instructions of every folder above the one it starts in."""
    for folder in project.parents:
        yield from ((folder / file, PARENT) for file in MEMORY_FILES)
        yield from rules_in(folder / RULES_FOLDER, PARENT)


def nested_sources(project: Path) -> Iterator[tuple[Path, str]]:
    """Instructions in subfolders are loaded when the AI opens a file there."""
    for path in walk(project):
        if path.name in MEMORY_FILES and path.parent != project:
            yield path, f"only when the AI works in {path.parent.relative_to(project)}/"


def memory_sources(project: Path, claude: Path) -> Iterator[tuple[Path, str]]:
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(project))
    yield from ((p, MEMORY) for p in sorted((claude / "projects" / slug / "memory").glob("*.md")))


def references(source: Path, how: str, project: Path) -> Iterator[tuple[Path, str]]:
    """Instruction files that `source` imports, or names inside the project."""
    body = read(source)
    for _, word in tokens(body):
        if not (word.endswith(".md") and is_path(word)):
            continue
        imported = f"@{word}" in body
        for base in (source.parent, project):
            path = (base / Path(word).expanduser()).resolve()
            # Outside the project only imports count: a mention there may lead into another project.
            if path.is_file() and (imported or project in path.parents):
                yield path, how if imported else f"on request, named in {source.name}"
                break


def discover(project: Path, claude: Path) -> dict[Path, str]:
    """Return {path: how it reaches the AI}. The first source that finds a file decides."""
    found: dict[Path, str] = {}
    for group in (project_sources(project), user_sources(claude), parent_sources(project),
                  nested_sources(project), memory_sources(project, claude)):
        for path, how in group:
            if path.is_file():
                found.setdefault(path, how)
    queue = list(found)
    while queue:  # follow references from one instruction file to the next
        source = queue.pop()
        if found[source] in (MEMORY, WHEN_USED):
            continue
        for path, how in references(source, found[source], project):
            if path not in found:
                found[path] = how
                queue.append(path)
    return found

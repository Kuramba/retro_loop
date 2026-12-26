#!/usr/bin/env python3
"""Check a project's AI instructions against the project itself. Read-only.

`audit.py run`   writes audit.json: facts a machine can establish about the instructions.
`audit.py trend` counts lines matching a pattern in the code before a date and now.
`audit.py where` lists every instruction line that matches a pattern.
Entries are candidates. Credentials are redacted: `secrets` says only where they are.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

import privacy
from code_samples import fenced, samples
from sources import (MEMORY, PARENT, USER_WIDE, discover, git, in_git, is_path, is_task_list, name, project_files, read, tokens)

BROAD = re.compile(r"^Bash(?:\(\*\)|\((?:git|python3?|node|npx|bash|sh|zsh|curl|rm|sudo|ruby|perl|xargs|env|ssh)[ :]?\*\))?$")
FILE_EXT = re.compile(r"\.(?:md|json|ya?ml|toml|txt|dart|swift|kt|py|tsx?|jsx?|go|rs|java|rb|sh|php|sql|html|css)$")
CODE_VALUE = re.compile(r"[$<{(\[]|\w+[.(\[]|(?:string|str|null|true|false|your|xxx)", re.I)  # `token = getToken()`
SIMILAR = 0.5  # share of words two lines have in common before they count as repeated
MIN_WORDS = 5  # shorter lines have words in common by chance
LINE_LIMIT = 1000
NO_INSTRUCTIONS = ("No instruction files found in this project, such as CLAUDE.md, AGENTS.md or .claude/rules. "
                   "The AI works here without project rules, so there is nothing to check for conflicts or outdated rules.")

Files = dict  # {path: how it reaches the AI}
Bodies = dict  # {name in the report: text}


# --- Paths that do not exist ---

def exists_somewhere(word: str, source: Path, project: Path, tree: str, names: set[str]) -> bool:
    bare = word.rstrip("/")
    path = Path(bare).expanduser()
    spots = [path] if path.is_absolute() else [source.parent / bare, project / bare]
    return any(s.exists() for s in spots) or ("/" not in bare and bare in names) or f"/{bare}/" in tree or f"/{bare}\n" in tree


def only_looks_like_a_path(word: str, project: Path) -> bool:
    path = Path(word.rstrip("/")).expanduser()
    if FILE_EXT.search(str(path)):
        return False
    if path.is_absolute():
        return not Path(*path.parts[:2]).is_dir()  # an API route such as /v2/orders
    return not word.endswith("/") and not (project / path.parts[0]).is_dir()  # `and/or`, `application/pdf`


def missing_references(project: Path, files: Files, tracked: list[str]) -> list[dict]:
    rows, tree = [], "\n" + "\n".join(tracked) + "\n"
    names = {Path(t).name for t in tracked} | {p.name for p in files}
    for source in files:
        for n, word in tokens(read(source)) if not is_task_list(source) else ():
            word = re.sub(r"[^/]*[<{*].*$", "", word)  # `docs/<Module>.md` -> `docs/`
            if not is_path(word) or exists_somewhere(word, source, project, tree, names) or only_looks_like_a_path(word, project):
                continue
            bare = word.rstrip("/")
            path = project / Path(bare).expanduser()
            ignored = project in path.parents and git(project, "check-ignore", "--no-index", bare, bare + "/").strip()
            has_siblings = path.parent.is_dir() and path.parent != Path("/")
            rows.append({"file": str(source), "line": n, "reference": word,
                         "note": "ignored by Git, may be generated" if ignored else "",
                         "siblings": sorted(x.name for x in path.parent.iterdir())[:12] if has_siblings else []})
    return rows


# --- Rules ---

def lines_of(text: str) -> Iterator[tuple[int, str]]:
    """Every line with text. Which of them are rules is for the reader to judge: a rule needs no keyword, and no English."""
    return ((n, line.strip()) for n, line in enumerate(text.splitlines(), 1) if line.strip())


def all_rules(files: Files, project: Path) -> str:
    """The text of every instruction file, with line numbers, and how each file reaches the AI."""
    out = []
    for path, how in files.items():
        if not is_task_list(path):
            out.append(f"=== {name(path, project)} ({how})")
            out += [f"{n} {privacy.cut(line, LINE_LIMIT)}" for n, line in lines_of(privacy.redact(read(path)))]
    return "\n".join(out) + "\n"


def repeated_rules(files: Files, project: Path) -> dict:
    """Pairs of lines that share most of their words, the closest first."""
    rules = []
    for path, how in files.items():
        if how == MEMORY or is_task_list(path):
            continue
        samples_at = {n for n, _ in fenced(read(path))} if open_fence(read(path)) is None else set()
        for n, line in lines_of(read(path)):
            words = frozenset(re.findall(r"[^\W\d]{3,}", line.lower()))
            if len(words) >= MIN_WORDS and n not in samples_at:
                rules.append((len(words), words, f"{name(path, project)}:{n}", privacy.redact(line)[:200]))
    pairs = []
    for i, (size_a, words_a, at_a, a) in enumerate(rules):
        for size_b, words_b, at_b, b in rules[i + 1:]:
            if min(size_a, size_b) < SIMILAR * max(size_a, size_b):
                continue  # cannot be similar enough, and this check is much faster
            shared = len(words_a & words_b)
            similarity = shared / (size_a + size_b - shared)
            if similarity >= SIMILAR:
                pairs.append((similarity, {"a": at_a, "b": at_b, "text_a": a, "text_b": b}))
    pairs.sort(key=lambda pair: -pair[0])
    return {"count": len(pairs), "examples": [pair for _, pair in pairs[:25]]}


def open_fence(text: str) -> int | None:
    """The line of a code block that never closes, which turns every later rule into sample code."""
    start = None
    for n, line in enumerate(text.splitlines(), 1):
        m = re.match(r" {0,3}(`{3,}|~{3,})\s*(.*)$", line)
        if not m:
            continue
        if start is None:
            start = (n, m[1])
        elif m[1][0] == start[1][0] and len(m[1]) >= len(start[1]) and not m[2].strip():
            start = None
    return start[0] if start else None


# --- Settings, credentials and plugins ---

def credentials_in(line: str) -> list[dict]:
    """What each credential in a line belongs to, never its value."""
    fields = []
    for m in privacy.LABELLED.finditer(line):
        if not CODE_VALUE.match(m["value"]) and not privacy.is_placeholder(m["value"]):
            prefix = re.search(r"[\w-]*$", line[:m.start()])[0]
            kind = "hash" if re.fullmatch(r"[0-9a-fA-F]{32,}", m["value"]) else "plain value"
            fields.append({"field": prefix + m["label"], "length": len(m["value"]), "looks_like": kind})
    if not fields and privacy.has_credential(privacy.LABELLED.sub("", line)):
        fields.append({"field": "credential in a command or header, a known key format, or random-looking text"})
    return fields


def secrets(project: Path, files: Iterable[Path], claude: Path) -> list[dict]:
    paths = [*files, *sorted((project / ".claude").glob("*.json")), project / ".mcp.json", claude / "settings.json"]
    return [{"file": str(path), "line": n, **field} for path in paths if path.is_file()
            for n, line in enumerate(read(path).splitlines(), 1) for field in credentials_in(line)]


def load_object(path: Path) -> dict | None:
    """A JSON object, {} if there is no file, or None if it cannot be read."""
    try:
        data = json.loads(read(path)) if path.is_file() else {}
    except (ValueError, OSError):
        return None
    return data if isinstance(data, dict) else None


def settings_files(project: Path, claude: Path) -> list[Path]:
    return [claude / "settings.json", project / ".claude/settings.json", project / ".claude/settings.local.json"]


def enabled_plugins(project: Path, claude: Path) -> dict[str, bool]:
    enabled: dict[str, bool] = {}
    for path in settings_files(project, claude):  # the later file wins
        enabled.update((load_object(path) or {}).get("enabledPlugins") or {})
    return enabled


def plugin_folders(project: Path, claude: Path, enabled: dict[str, bool]) -> tuple[list[Path], list[Path]]:
    """Folders of the plugins installed for this project: (switched on, switched off).

    `plugins/` also holds every plugin that a marketplace merely offers, so it cannot be searched as a whole.
    """
    on, off = [], []
    installed = (load_object(claude / "plugins/installed_plugins.json") or {}).get("plugins") or {}
    for plugin, entries in installed.items():
        for entry in entries if isinstance(entries, list) else [entries]:
            only_for = entry.get("projectPath")
            if entry.get("installPath") and (not only_for or Path(only_for) in (project, *project.parents)):
                (on if enabled.get(plugin, True) else off).append(Path(entry["installPath"]))
    return on, off


def skill_names(folders: Iterable[Path]) -> set[str]:
    return {p.parent.name for folder in folders for p in folder.rglob("SKILL.md")}


def named_in(label: str, bodies: Bodies, skip: str = "") -> list[str]:
    """Instruction lines that mention a name."""
    rx = re.compile(rf"(?<![\w-]){re.escape(label)}(?![\w-])", re.I)
    return [f"{file}:{n}" for file, body in bodies.items() if file != skip
            for n, line in enumerate(body.splitlines(), 1) if rx.search(line)][:6]


def settings(project: Path, claude: Path, bodies: Bodies) -> dict:
    loaded = {path: load_object(path) for path in settings_files(project, claude)}
    allow = [rule for data in loaded.values() for rule in ((data or {}).get("permissions") or {}).get("allow") or []]
    enabled = enabled_plugins(project, claude)
    on, off = plugin_folders(project, claude, enabled)
    available = skill_names([project / ".claude/skills", claude / "skills", *on])
    disabled = [{"plugin": p, "named_in": named_in(p.split("@")[0], bodies)} for p, is_on in enabled.items() if not is_on]
    return {"disabled_but_named": [d for d in disabled if d["named_in"]],
            "installed_skills": sorted(available), "skills_in_disabled_plugins": sorted(skill_names(off) - available),
            "cleanupPeriodDays": (loaded[claude / "settings.json"] or {}).get("cleanupPeriodDays") or "not set (30 days by default)",
            "allow_rules": len(allow), "broad_allow_rules": [a for a in allow if BROAD.match(a)],
            "unreadable_files": [str(path) for path, data in loaded.items() if data is None]}


def skills_and_agents(project: Path, claude: Path, bodies: Bodies) -> list[dict]:
    """Installed skills and agents, and the instruction lines that tell the AI to use them."""
    plugins, _ = plugin_folders(project, claude, enabled_plugins(project, claude))
    places = [("skill", root, "SKILL.md") for root in (project / ".claude/skills", claude / "skills", *plugins)]
    places += [("agent", root, "*.md") for root in (project / ".claude/agents", claude / "agents")]
    rows: dict[tuple[str, str], dict] = {}
    for kind, root, pattern in places:
        for path in sorted(root.rglob(pattern)):
            head = read(path)[:3000]
            title = re.search(r"(?m)^name:\s*[\"']?(.+?)[\"']?\s*$", head)
            label = title[1] if title else path.parent.name if kind == "skill" else path.stem
            hits, own = named_in(label, bodies, skip=name(path, project)), project in path.parents
            if hits or own:
                rows.setdefault((kind, label), {
                    "kind": kind, "name": label, "belongs_to": "project" if own else "user-wide", "named_in": hits,
                    "only_the_user_can_start_it": bool(re.search(r"(?m)^disable-model-invocation:\s*true", head))})
    return list(rows.values())


# --- Overview of the files ---

def git_state(path: Path, project: Path, has_git: bool) -> str:
    if project not in path.parents:
        return "outside the project"
    if not has_git:
        return "project has no Git"
    rel = name(path, project)
    if git(project, "ls-files", rel).strip():
        return "tracked"
    ignored = git(project, "check-ignore", "-v", "--no-index", rel).split("\t")[0]
    return f"ignored by {ignored}" if ignored else "not tracked"


def inventory(project: Path, files: Files) -> list[dict]:
    rows, has_git = [], in_git(project)
    for path, how in files.items():
        body = read(path)
        rows.append({"file": name(path, project), "reaches_ai": how, "lines": len(body.splitlines()), "chars": len(body),
                     "modified": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).date().isoformat(),
                     "git": git_state(path, project, has_git), "unclosed_code_block_from_line": open_fence(body)})
    return rows


def identical_agents(project: Path, files: Files, claude: Path) -> list[str]:
    """Project agents that are plain copies of a user-wide one."""
    twins = {p: claude / "agents" / p.name for p in files if p.parent == project / ".claude/agents"}
    return [name(p, project) for p, twin in twins.items() if twin.is_file() and read(twin) == read(p)]


def notice_for(project: Path, files: Files) -> str:
    if any(project in p.parents and how != MEMORY for p, how in files.items()):
        return ""
    others = [text for how, text in ((USER_WIDE, "your user-wide rules"), (PARENT, "the rules in parent folders")) if how in files.values()]
    return NO_INSTRUCTIONS + (f" Only {' and '.join(others)} apply." if others else "")


# --- Commands ---

def run(project: Path, claude: Path, out: Path) -> dict:
    project, claude = Path(project).resolve(), Path(claude).expanduser().resolve()
    files = discover(project, claude)
    bodies = {name(p, project): read(p) for p in files}
    tracked = project_files(project)
    data = {"project": str(project), "files": inventory(project, files),
            "missing_references": missing_references(project, files, tracked),
            "code_samples": samples(project, files, tracked), "settings": settings(project, claude, bodies),
            "secrets": secrets(project, files, claude), "agents_identical_to_user_wide": identical_agents(project, files, claude),
            "skills_and_agents": skills_and_agents(project, claude, bodies),
            "repeated_rules": repeated_rules(files, project), "notice": notice_for(project, files)}
    out = privacy.private_folder(Path(out))
    privacy.write_private(out / "rules.txt", all_rules(files, project))
    privacy.write_json(out / "audit.json", data)
    return data


def trend(project: Path, pattern: str, since: str, path: str) -> dict:
    """Lines matching a pattern in the tracked code before a date, and now."""
    rx, scope = re.compile(pattern), ("--", path, ":!node_modules")

    def count(text: str) -> int:
        return sum(bool(rx.search(line)) for line in text.splitlines())

    # A bare date means "at the current time of day" to Git, which changes the answer from run to run.
    moment = f"{since} 00:00" if re.fullmatch(r"[\d-]+", since) else since
    commit = git(project, "rev-list", "-1", f"--before={moment}", "HEAD").strip()
    then = count(git(project, "grep", "-hI", "-e", "", commit, *scope)) if commit else None
    if in_git(project):  # the same command as above, or untracked and binary files would look like growth
        now = count(git(project, "grep", "-hI", "-e", "", *scope))
    else:
        now = sum(count(read(project / f)) for f in project_files(project, path) if (project / f).is_file())
    return {"pattern": pattern, "since": moment, "path": path, "commit_before": commit[:10], "in_code_then": then,
            "in_code_now": now, "trend": "unknown" if then is None else "up" if now > then else "down" if now < then else "flat"}


def where(files: Files, project: Path, pattern: str) -> list[str]:
    """Every instruction line that matches: all the places a rule lives."""
    rx = re.compile(pattern, re.I)
    return [f"{name(p, project)}:{n} {privacy.redact(' '.join(line.split()))[:240]}" for p in files if not is_task_list(p)
            for n, line in enumerate(read(p).splitlines(), 1) if rx.search(line)]


def main() -> None:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--project", type=Path, default=Path.cwd())
    shared.add_argument("--claude-dir", type=Path, default=Path.home() / ".claude")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", parents=[shared]).add_argument("--out", type=Path, required=True)
    p = sub.add_parser("trend", parents=[shared])
    p.add_argument("--pattern", required=True)
    p.add_argument("--since", required=True)
    p.add_argument("--path", default=".")
    sub.add_parser("where", parents=[shared]).add_argument("--pattern", required=True, action="append")
    args = ap.parse_args()
    project, claude = args.project.expanduser().resolve(), args.claude_dir.expanduser().resolve()
    if args.cmd == "where":
        files = discover(project, claude)
        for pattern in args.pattern:
            print(f"## {pattern}", *where(files, project, pattern), sep="\n")
    elif args.cmd == "trend":
        print(json.dumps(trend(project, args.pattern, args.since, args.path), indent=1))
    else:
        deleted = privacy.purge_old_runs(claude)
        data = run(project, claude, args.out)
        print(json.dumps({"out": str(args.out / "audit.json"), **{k: len(v) for k, v in data.items() if isinstance(v, list)},
                          "repeated_rules": data["repeated_rules"]["count"],
                          "disabled_but_named": len(data["settings"]["disabled_but_named"]),
                          "unreadable_settings": data["settings"]["unreadable_files"],
                          "old_log_copies_deleted": deleted, "cleanup_notice": privacy.cleanup_notice(args.out), "notice": data["notice"]}, indent=1))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Turn Claude Code transcripts into redacted candidates for the five checkpoints.

Read-only on the logs. The output lists candidates, not conclusions.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from privacy import RUNS, cleanup_notice, cut, private_folder, purge_old_runs, redact, redact_value, write_json, write_private

Event = dict  # ref, session, time, cwd, subagent, kind, and fields that depend on the kind

MUTATING = {"Edit", "Write", "NotebookEdit", "MultiEdit"}
DECLINED = "want to proceed with this tool use"  # how Claude Code records a call the user refused
TYPED_COMMAND = re.compile(r"<command-name>/?([\w:.-]+)</command-name>")
# A folder name may hold spaces. The last part may not, or it would swallow the message after the path.
PATH = re.compile(r"(?:~|[\w.@+-]{1,100})?(?:/[\w.@+-]+(?:\\? [\w.@+-]+){0,5}(?=/))+/[\w.@+-]+|[\w.@+-]{1,100}/[\w.@+-]+")
SHORTENS_OUTPUT = re.compile(r"(?:\s*\d?>\s*(?:&\d|/dev/null)|\s*\|\s*(?:head|tail|less|more|cat)(?:\s+(?:-[\w=-]*|\+?\d+))*)+\s*$")
THROWAWAY = re.compile(r"(?:/private)?/(?:tmp|var/folders)/")
EVENT_LIMIT, PROMPT_LIMIT, INPUT_LIMIT, ERROR_LIMIT = 4000, 500, 300, 500
MAX_REFS, MAX_ROWS, MAX_FAILURES, MAX_FOLDERS = 10, 30, 40, 15

NO_LOGS = ("No logs found for this project. Nothing can be said about how the AI worked here: "
           "what you had to repeat, what failed, or which rules and skills were not used.")
ONLY_PROMPTS = ("No full session logs are left, only the prompts you typed. Failed actions, wasted effort and "
                "unused skills cannot be checked. Claude Code deletes full logs after 30 days, unless "
                "`cleanupPeriodDays` is set higher.")


# --- Reading the logs ---

def flatten(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return "" if content is None else json.dumps(content, ensure_ascii=False)


def in_scope(cwd: str, scope: str | None) -> bool:
    return not scope or cwd == scope or cwd.startswith(scope.rstrip("/") + "/")


def is_worktree_of(folder: Path, scope: Path) -> bool:
    """Is `folder` a second checkout of the repository that holds `scope`?"""
    marker = folder / ".git"
    if not marker.is_file():
        return False
    link = re.match(r"gitdir:\s*(.+)/\.git/worktrees/[^/]+\s*$", marker.read_text(errors="replace"))
    if not link:
        return False  # a submodule
    main = (folder / link[1]).resolve()
    return main == scope or main in scope.parents


@lru_cache(maxsize=None)
def own_repository(cwd: str, scope: str | None) -> str | None:
    """The nested Git repository below `scope` that holds `cwd`: another project, not this one."""
    if not scope or cwd == scope:
        return None
    folder, root, hit = Path(cwd), Path(scope), None
    while folder != root and folder != folder.parent:
        if (folder / ".git").exists() and not is_worktree_of(folder, root.resolve()):
            hit = str(folder)
        folder = folder.parent
    return hit


def is_human(row: dict, text: str) -> bool:
    if row.get("isMeta") or row.get("isSidechain") or row.get("isCompactSummary") or not text.strip():
        return False
    origin = row.get("origin")
    if isinstance(origin, dict) and origin.get("kind"):
        return origin["kind"] == "human"
    return not text.lstrip().startswith("<")


def text_events(row: dict, base: Event, raw: str) -> Iterator[Event]:
    text = redact(raw)
    if row["type"] == "assistant":
        yield {**base, "kind": "reply", "text": text}
        return
    typed = TYPED_COMMAND.search(text)
    if typed:
        yield {**base, "kind": "command", "text": typed[1]}
    if is_human(row, text):
        yield {**base, "kind": "prompt", "text": text}


def row_events(row: dict, base: Event, calls: dict) -> Iterator[Event]:
    """The events in one transcript row. `calls` links each result to the call before it."""
    message = row["message"]
    if row["type"] == "assistant" and isinstance(message.get("usage"), dict):
        yield {**base, "kind": "usage", "message": message.get("id"), "output": message["usage"].get("output_tokens") or 0}
    content = message.get("content")
    for block in [{"type": "text", "text": content}] if isinstance(content, str) else content or []:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "tool_use":
            given = json.dumps(redact_value(block.get("input")), ensure_ascii=False, sort_keys=True)
            calls[block.get("id")] = (block.get("name"), given)
            yield {**base, "kind": "call", "tool": block.get("name"), "text": given}
        elif kind == "tool_result":
            tool, given = calls.get(block.get("tool_use_id"), ("?", ""))
            yield {**base, "kind": "error" if block.get("is_error") else "result", "tool": tool, "input": given,
                   "text": redact(flatten(block.get("content")))}
        elif kind == "text":
            yield from text_events(row, base, block.get("text") or "")


def load(logs: Path, scope: str | None = None, since: str | None = None) -> tuple[list[Event], int]:
    """Return (events, unreadable). Rows copied by resume/fork are counted once."""
    events, seen, unreadable = [], set(), 0
    for path in sorted(Path(logs).expanduser().rglob("*.jsonl")):
        calls: dict = {}
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line_no, line in enumerate(fh, 1):
                try:
                    row = json.loads(line)
                except ValueError:
                    unreadable += 1
                    continue
                if not isinstance(row, dict) or row.get("type") not in ("user", "assistant") or not isinstance(row.get("message"), dict):
                    continue
                cwd, time, uid = row.get("cwd") or "", row.get("timestamp") or "", row.get("uuid")
                if not in_scope(cwd, scope) or (since and time < since) or (uid and uid in seen):
                    continue
                seen.add(uid)
                base = {"ref": f"{path.stem}:{line_no}", "session": row.get("sessionId") or path.stem,
                        "time": time, "cwd": cwd, "subagent": bool(row.get("isSidechain"))}
                events.extend(row_events(row, base, calls))
    events.sort(key=lambda e: e["time"])  # stable: keeps file order for equal times
    return events, unreadable


def load_history(path: Path, scope: str | None, since: str | None, covered: set[str]) -> tuple[list[Event], int]:
    """Prompts typed in sessions whose transcript was already cleaned up."""
    events, unreadable = [], 0
    with Path(path).open(encoding="utf-8", errors="replace") as fh:
        for line_no, line in enumerate(fh, 1):
            try:
                row = json.loads(line)
                time = datetime.fromtimestamp(row["timestamp"] / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                text, cwd = row["display"], row.get("project") or ""
            except (ValueError, KeyError, TypeError):
                unreadable += 1
                continue
            session = row.get("sessionId") or f"history-{time[:10]}"
            if session in covered or not in_scope(cwd, scope) or (since and time < since) or not text.strip():
                continue
            events.append({"ref": f"history:{line_no}", "session": session, "time": time, "cwd": cwd,
                           "subagent": False, "kind": "prompt", "text": redact(text)})
    return events, unreadable


# --- Finding candidates ---

def signature(text: str) -> str:
    """Collapse volatile details so the same failure groups together."""
    if len(text) > 2000:
        text = f"{text[:1000]} … {text[-1000:]}"
    text = PATH.sub("<path>", text)
    text = re.sub(r"0x[0-9a-f]+|\b[0-9a-f]{8,}\b", "<id>", text)
    text = re.sub(r"\s+", " ", re.sub(r"\d+", "#", text)).strip()
    return text if len(text) <= 200 else f"{text[:100]} … {text[-100:]}"  # a stack trace names the error last


def core_command(command: str) -> str:
    """A command without the parts that only shorten or hide its output."""
    return " ".join(SHORTENS_OUTPUT.sub("", command).split())


def sessions_of(events: Iterable[Event]) -> int:
    return len({e["session"] for e in events})


def refs_of(events: list[Event]) -> list[str]:
    return [e["ref"] for e in events][:MAX_REFS]


def call_input(event: Event) -> dict:
    """What a tool was called with, or {} if it was not an object."""
    return json.loads(event["text"]) if event["text"].startswith("{") else {}


def declined(events: list[Event]) -> list[dict]:
    return [{"ref": e["ref"], "session": e["session"], "tool": e["tool"], "input": e["input"][:INPUT_LIMIT]}
            for e in events if e["kind"] == "error" and DECLINED in e["text"]]


def failures(events: list[Event]) -> dict:
    groups = defaultdict(list)
    for e in events:
        if e["kind"] == "error" and DECLINED not in e["text"]:
            groups[e["tool"], signature(e["text"])].append(e)
    rows = [{"tool": tool, "signature": sign, "count": len(group), "sessions": sessions_of(group), "refs": refs_of(group),
             "example_input": group[-1]["input"][:INPUT_LIMIT], "example_error": group[-1]["text"][:ERROR_LIMIT]}
            for (tool, sign), group in groups.items()]
    return {"calls": sum(e["kind"] == "call" for e in events),
            "groups": sorted(rows, key=lambda r: (-r["sessions"], -r["count"]))[:MAX_FAILURES]}


def tool_calls(events: list[Event]) -> dict[str, dict[str, int]]:
    tools: dict = defaultdict(Counter)
    for e in events:
        if e["kind"] == "call":
            tools[e["session"]][e["tool"]] += 1
    return {session: dict(counts) for session, counts in tools.items()}


def use_of(event: Event) -> tuple[str, str] | None:
    """(kind, name) of the skill, agent, MCP server or typed command in an event."""
    if event["kind"] == "command":
        return "typed_by_user", event["text"]
    if event["kind"] == "prompt":
        typed = re.match(r"/([\w:.-]+)(?=\s|$)", event["text"].strip())
        return ("typed_by_user", typed[1]) if typed else None
    if event["kind"] != "call":
        return None
    tool, given = event["tool"] or "", call_input(event)
    if tool == "Skill" and given.get("skill"):
        return "skills", given["skill"]
    if tool in ("Agent", "Task"):
        return "agents", given.get("subagent_type") or "default"
    if tool.startswith("mcp__"):
        return "mcp_servers", tool.split("__")[1]
    return None


def used(events: list[Event]) -> dict[str, dict[str, int]]:
    """In how many sessions each skill, agent and MCP server ran, and what the user started by typing /name."""
    found: dict = {kind: defaultdict(set) for kind in ("skills", "agents", "mcp_servers", "typed_by_user")}
    for e in events:
        use = use_of(e)
        if use:
            found[use[0]][use[1]].add(e["session"])
    return {kind: {name: len(s) for name, s in sorted(names.items(), key=lambda x: -len(x[1]))} for kind, names in found.items()}


def repeated(events: list[Event], tool: str, key: str, core: Callable[[str], str] = str.strip, min_sessions: int = 3) -> list[dict]:
    """The same input to a tool, in the same folder, in several sessions."""
    groups = defaultdict(list)
    for e in events:
        value = call_input(e).get(key) if e["kind"] == "call" and e["tool"] == tool else None
        if value:
            groups[e["cwd"], core(str(value))].append(e)
    rows = [{key: value[:INPUT_LIMIT], "cwd": cwd, "sessions": sessions_of(group), "count": len(group), "refs": refs_of(group)}
            for (cwd, value), group in groups.items()]
    return sorted((r for r in rows if r["sessions"] >= min_sessions), key=lambda r: -r["sessions"])[:MAX_ROWS]


def identical_calls(events: list[Event]) -> list[dict]:
    """The same call several times in a row, with no prompt in between."""
    runs: list[list[Event]] = []
    current: dict[str, list[Event]] = {}
    for e in events:
        if e["kind"] == "prompt":
            current.pop(e["session"], None)
        elif e["kind"] == "call":
            run = current.get(e["session"])
            if run and e["tool"] not in MUTATING and (run[0]["tool"], run[0]["text"]) == (e["tool"], e["text"]):
                run.append(e)
            else:
                current[e["session"]] = [e]
                runs.append(current[e["session"]])
    rows = [{"session": run[0]["session"], "tool": run[0]["tool"], "input": run[0]["text"][:INPUT_LIMIT],
             "count": len(run), "refs": [e["ref"] for e in run]} for run in runs if len(run) > 1]
    return sorted(rows, key=lambda r: -r["count"])[:MAX_ROWS]


def waste(events: list[Event]) -> dict:
    tokens: dict = defaultdict(dict)
    calls: Counter = Counter()
    errors: Counter = Counter()
    for e in events:
        if e["kind"] == "usage":  # one message can be logged several times while it streams
            message = tokens[e["session"]]
            message[e["message"]] = max(message.get(e["message"], 0), e["output"])
        elif e["kind"] == "error":
            errors[e["session"]] += 1
        elif e["kind"] == "call":
            calls[e["session"]] += 1
    rows = [{"session": s, "output_tokens": sum(tokens[s].values()), "calls": calls[s], "errors": errors[s]}
            for s in sorted(set(tokens) | set(calls))]
    return {"identical_calls": identical_calls(events),
            "median_output_tokens": statistics.median([r["output_tokens"] for r in rows]) if rows else 0,
            "sessions": sorted(rows, key=lambda r: -r["output_tokens"])}


# --- Projects ---

@lru_cache(maxsize=None)
def repository(folder: str) -> str | None:
    """The Git repository that holds a folder. A worktree or submodule belongs to the repository around it."""
    return next((str(f) for f in (Path(folder), *Path(folder).parents) if (f / ".git").is_dir()), None)


def project_uses(path: Path, is_history: bool) -> Iterator[tuple[str, str, str]]:
    """(folder, time, session) for each use of Claude Code that a log file shows.

    The folder is where the session started, or a repository that the AI moved to from there.
    """
    start = None
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                row = json.loads(line)
                if is_history:
                    yield row["project"], datetime.fromtimestamp(row["timestamp"] / 1000, timezone.utc).isoformat(), row.get("sessionId")
                    continue
                folder, time = row.get("cwd"), row.get("timestamp")
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if not folder or not time:
                continue
            start = start or folder
            root = repository(folder)
            moved = root and root != start and Path(root) not in Path(start).parents
            yield root if moved else start, time, row.get("sessionId")


def projects(claude: Path) -> list[dict]:
    """Folders where Claude Code was used, latest first."""
    history = claude / "history.jsonl"
    last: dict[str, str] = defaultdict(str)
    sessions: dict[str, set] = defaultdict(set)
    for path in [history, *(claude / "projects").glob("*/*.jsonl")]:
        for folder, time, session in project_uses(path, path == history) if path.is_file() else ():
            last[folder] = max(last[folder], time)
            sessions[folder].add(session)
    rows = [{"name": Path(f).name, "path": f, "sessions": len(sessions[f]), "last_used": last[f][:10]}
            for f in sorted(last, key=last.__getitem__, reverse=True) if Path(f).is_dir()]
    return rows


# --- Output ---

def count_by_folder(events: list[Event], folder_of: Callable[[Event], str]) -> dict[str, int]:
    """The number of sessions in each folder, largest first."""
    folders = defaultdict(set)
    for e in events:
        folders[folder_of(e)].add(e["session"])
    return {folder: len(s) for folder, s in sorted(folders.items(), key=lambda x: -len(x[1]))}


def notice_for(sessions: int, prompt_only: int) -> str:
    if not sessions:
        return NO_LOGS
    return ONLY_PROMPTS if prompt_only == sessions else ""


def write_events(out: Path, events: list[Event]) -> None:
    rows = [json.dumps({**e, "text": cut(e["text"], EVENT_LIMIT)}, ensure_ascii=False) for e in events if e["kind"] != "usage"]
    write_private(out / "events.jsonl", "".join(f"{row}\n" for row in rows))


def write_prompts(out: Path, events: list[Event]) -> None:
    order = {session: n for n, session in enumerate(dict.fromkeys(e["session"] for e in events), 1)}
    rows = [f"{e['ref']} s{order[e['session']]} {e['time'][:10]} {cut(' '.join(e['text'].split()), PROMPT_LIMIT)}"
            for e in events if e["kind"] == "prompt"]
    write_private(out / "prompts.txt", "".join(f"{row}\n" for row in rows))


def run(logs: Path, out: Path, scope: str | None = None, since: str | None = None, history: Path | None = None) -> dict:
    events, unreadable = load(logs, scope, since)
    if history and Path(history).is_file():
        old, unreadable_history = load_history(history, scope, since, {e["session"] for e in events})
        unreadable += unreadable_history
        events = sorted(events + old, key=lambda e: e["time"])
    others = [e for e in events if own_repository(e["cwd"], scope)]
    events = [e for e in events if not own_repository(e["cwd"], scope)]
    sessions = sessions_of(events)
    prompt_only = sessions_of(e for e in events if e["ref"].startswith("history:"))
    folders = count_by_folder(events, lambda e: e["cwd"])
    data = {
        "meta": {"logs": str(logs), "scope": scope, "since": since, "unreadable_lines": unreadable, "sessions": sessions,
                 "prompts": sum(e["kind"] == "prompt" for e in events), "prompt_only_sessions": prompt_only,
                 "sessions_by_folder": dict(list(folders.items())[:MAX_FOLDERS]),
                 "other_projects_left_out": count_by_folder(others, lambda e: own_repository(e["cwd"], scope) or ""),
                 "first": events[0]["time"] if events else None, "last": events[-1]["time"] if events else None,
                 "notice": notice_for(sessions, prompt_only)},
        "1-corrections": {"declined_calls": declined(events)},
        "2-failures": failures(events),
        "3-ignored-instructions": {"used_in_sessions": used(events), "tool_calls_by_session": tool_calls(events)},
        "4-missing-instructions": {"repeated_reads": repeated(events, "Read", "file_path"),
                                   "repeated_commands": repeated(events, "Bash", "command", core_command)},
        "5-wasted-effort": waste(events),
    }
    out = private_folder(Path(out))
    write_json(out / "candidates.json", data)
    write_events(out, events)
    write_prompts(out, events)
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--claude-dir", type=Path, default=Path.home() / ".claude", help="where Claude Code keeps its data")
    ap.add_argument("--scope", help="only sessions run in this folder or below it")
    ap.add_argument("--since", help="only rows from this ISO date on, e.g. 2026-11-01")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--list", action="store_true", help="list the projects that have logs, and stop")
    args = ap.parse_args()
    claude = args.claude_dir.expanduser()
    if args.list:
        for r in projects(claude):
            if not THROWAWAY.match(r["path"]):
                print(f"{r['name']}\t{r['sessions']} sessions\tlast {r['last_used']}\t{r['path']}")
        return
    out = args.out or Path.home() / RUNS / datetime.now().strftime("%Y%m%d-%H%M%S")
    scope = str(Path(args.scope).expanduser().resolve()) if args.scope else None
    deleted = purge_old_runs(claude)
    data = run(claude / "projects", out, scope, args.since, claude / "history.jsonl")
    print(json.dumps({"out": str(out), **data["meta"], "old_log_copies_deleted": deleted,
                      "cleanup_notice": cleanup_notice(out),
                      "failure_groups": len(data["2-failures"]["groups"]),
                      "repeated_reads": len(data["4-missing-instructions"]["repeated_reads"]),
                      "identical_call_runs": len(data["5-wasted-effort"]["identical_calls"])}, indent=1))


if __name__ == "__main__":
    main()

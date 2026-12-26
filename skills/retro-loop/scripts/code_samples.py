"""Compare the calls shown in the instructions with their real definitions in the code."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Iterator

from privacy import redact
from sources import is_path, is_task_list, read, tokens

NOT_CODE = {"if", "for", "while", "switch", "return", "catch", "super", "print", "assert", "await", "function"}
SOURCE = re.compile(r"\.(?:dart|swift|kts?|java|py|tsx?|jsx?|go|rs|rb|php|cs|cpp|cc|c|h|m|mm|scala|sh)$")
MARKED_OLD = re.compile(r"(?i)deprecat|to be (?:deleted|removed)|obsolete|do not use")
MAX_SOURCE_BYTES = 1_000_000
MAX_DEFINITIONS = 6  # more than this is a framework hook such as build() or toString()
MAX_ROWS = 30


def fenced(text: str) -> Iterator[tuple[int, str]]:
    """Lines inside code blocks, with their number."""
    inside = False
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(r"\s*(?:```|~~~)", line):
            inside = not inside
        elif inside:
            yield n, line


def defines(name: str, line: str) -> bool:
    """Is this line a definition of `name`, not a call? Covers the common languages."""
    if re.search(rf"\b(?:def|func|fun|fn|function|class|struct|interface)\s+{name}\b", line):
        return True
    if re.search(rf"\b(?:return|await|new|throw|yield|case)\b[^;]*\b{name}\b|[=.(?:,!&|]\s*{name}\b", line):
        return False
    # `Future<T?> navigate<T>({`: something that reads like a type, the name, an open parameter list
    return bool(re.search(rf"^\s*(?:[\w<>?,\[\]]+\s+)+{name}(?:<[^>]*>)?\s*\(.*[({{,>)]\s*$", line))


def balanced(lines: list[str], start: int = 0, limit: int = 40) -> str:
    """The definition or call from `start` until its parameter list closes."""
    depth, out = 0, []
    for line in lines[start:start + limit]:
        out.append(line)
        depth += len(re.findall(r"[({]", line)) - len(re.findall(r"[)}]", line))
        if "(" in "".join(out) and ")" in line and depth <= 1:
            break
    return "\n".join(out)


def shown_calls(files: Iterable[Path]) -> dict[str, list[dict]]:
    """Every call in a code block or code span of the instructions, by name."""
    calls = defaultdict(list)
    for path in files:
        if is_task_list(path):
            continue
        text = read(path)
        lines = text.splitlines()
        for n, line in fenced(text):
            for m in re.finditer(r"\b([A-Za-z_]\w{3,})(?:<[^>()]*>)?\(", line):
                sample = balanced([line[m.start():], *lines[n:]], limit=14)
                calls[m[1]].append({"file": str(path), "line": n, "sample": redact(sample)[:500]})
        for n, word in tokens(text):
            m = re.fullmatch(r"(?:[\w.]+\.)?([A-Za-z_]\w{3,})(\(.*\))?", word)
            if m and not is_path(word):
                calls[m[1]].append({"file": str(path), "line": n, "sample": redact(word)[:200]})
    return calls


def definition(rel: str, i: int, lines: list[str]) -> dict:
    is_type = re.search(r"\b(?:class|struct)\b", lines[i])
    code = "\n".join(lines[i:i + 25]) if is_type else balanced(lines, i)
    return {"at": f"{rel}:{i + 1}", "code": redact(code)[:600],
            "marked_old": bool(MARKED_OLD.search(" ".join(lines[max(0, i - 3):i])))}


def search_code(project: Path, tracked: list[str], wanted: set[str]) -> tuple[dict, dict]:
    """Return ({name: [(file, line index, lines)]}, {name: number of uses})."""
    where, uses = defaultdict(list), defaultdict(int)
    for rel in tracked:
        path = project / rel
        if not SOURCE.search(rel) or not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
            continue
        lines = read(path).splitlines()
        for i, line in enumerate(lines):
            for word in wanted.intersection(re.findall(r"\w+", line)):
                uses[word] += bool(re.search(rf"\b{word}(?:<[^>]*>)?\(", line))
                if defines(word, line):
                    where[word].append((rel, i, lines))
    return where, uses


def unknown_arguments(sample: str, code: str) -> list[str]:
    """Named arguments in a call that its definition does not mention."""
    inner = re.sub(r"\([^()]*\)|\{[^{}]*\}", "", sample.split("(", 1)[1])
    named = re.findall(r"(?:^|[(,{\n])\s*(\w+)\s*(?::|=(?!=))", inner)
    return [a for a in named if not re.search(rf"\b{a}\b", code)]


def is_suspicious(row: dict) -> bool:
    return (any(use.get("arguments_not_in_definition") for use in row["shown_in"])
            or any(d["marked_old"] for d in row["definitions"]))


def samples(project: Path, files: Iterable[Path], tracked: list[str]) -> list[dict]:
    """Pair each call shown in the instructions with its real definition, suspicious ones first."""
    calls = shown_calls(files)
    where, uses = search_code(project, tracked, set(calls) - NOT_CODE)
    rows = []
    for name in sorted(where):
        if len(where[name]) > MAX_DEFINITIONS:
            continue
        definitions = [definition(*place) for place in where[name][:3]]
        code = " ".join(d["code"] for d in definitions)
        shown = [{**use, "arguments_not_in_definition": unknown_arguments(use["sample"], code)}
                 for use in calls[name] if "(" in use["sample"]]
        if shown or any(d["marked_old"] for d in definitions):
            rows.append({"name": name, "shown_in": (shown or calls[name])[:4], "definitions": definitions, "uses_in_code": uses[name]})
    return sorted(rows, key=lambda r: not is_suspicious(r))[:MAX_ROWS]

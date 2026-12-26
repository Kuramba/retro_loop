#!/usr/bin/env python3
"""Check report.json against the logs and files, then write report.md and report.html from it."""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterator

from page import page
from privacy import has_credential, redact, write_private

CHECKPOINTS = ["1-corrections", "2-failures", "3-ignored-instructions",
               "4-missing-instructions", "5-wasted-effort",
               "6-reach", "7-truth", "8-conflicts", "9-clarity", "10-safety"]
AUDIT = ["files", "missing_references", "code_samples", "settings", "secrets",
         "agents_identical_to_user_wide", "skills_and_agents", "repeated_rules", "conflicts"]
THEMES = ["loading_rules", "repeated_guidance", "asking_for_verification", "still_broken", "friction"]
CATEGORIES = {
    "exposed": "Exposed credentials and permissions",
    "conflict": "Rules that contradict each other",
    "not-used": "Skills, agents and tools that were silently not used",
    "not-loaded": "Rules that do not reach the AI",
    "ignored": "Rules that were not followed",
    "outdated": "Rules that are false or outdated",
    "missing": "Rules that are missing",
    "failure": "Actions and results that keep failing",
    "waste": "Wasted effort",
    "unclear": "Rules that are too long, vague or repeated",
}
LEVELS = ["high", "medium", "low"]
# What the user chose to review, and the checkpoints that this source can answer.
SOURCES = {"logs": CHECKPOINTS[:5], "instructions": CHECKPOINTS[5:], "both": CHECKPOINTS}
NEEDED_FILES = {"logs": ["events.jsonl"], "instructions": ["audit.json"], "both": ["events.jsonl", "audit.json"]}
STATUSES = {"found", "clean", "insufficient-data"}
CHANGES_A_RULE = {"edit-rule", "remove-rule"}
RULE_REMEDIES = {"add-rule"} | CHANGES_A_RULE
REMEDIES = RULE_REMEDIES | {"hook", "tooling", "no-change"}
REQUIRED = ("id", "checkpoint", "category", "title", "impact", "root_cause", "remedy", "fix", "evidence", "severity", "confidence")
MIN_QUOTE = 10  # characters: "a" is in every file, so finding it proves nothing
SAME_TITLE = 0.6  # share of words two titles have in common before they count as one problem
CHECKED = "Every quote and reference exists. Whether they prove the finding was not checked by the script."

MAX_NAMES = 8  # files or folders to name before "and N more"

Events = dict  # {ref: [event, ...]}


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def load_events(run: Path) -> Events:
    events = defaultdict(list)
    for line in read(run / "events.jsonl").split("\n"):  # splitlines() would also split inside a text
        if line:
            event = json.loads(line)
            events[event["ref"]].append(event)
    return events


# --- Checking ---

def strings(value: Any, where: str = "report") -> Iterator[tuple[str, str]]:
    """Every text in the report, and where it is."""
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, (dict, list)):
        for key, item in value.items() if isinstance(value, dict) else enumerate(value):
            yield from strings(item, f"{where}.{key}")


def bad_place(place: str, project: Path) -> bool:
    """True if `file:line` does not point to an existing line."""
    file, _, line = place.rpartition(":")
    path = project / Path(file).expanduser()
    return not (line.isdigit() and path.is_file() and 0 < int(line) <= len(read(path).splitlines()))


TYPE_NAMES = {str: "text", list: "a list", dict: "an object", bool: "true or false", type(None): "null"}
# The type of each field. [X] is a list of X. {"*": X} is an object that holds X under any name.
FINDING = {**dict.fromkeys(("id", "checkpoint", "category", "title", "impact", "root_cause", "remedy", "fix", "severity",
                            "confidence", "disproof"), str),
           "evidence": [{"ref": str, "file": str, "quote": str}], "refs": [str], "places": [str], "distinct_from": {}}
SHAPE = {**dict.fromkeys(("title", "scan_dir", "sources", "summary", "coverage"), str), "findings": [FINDING],
         "checkpoints": {"*": {"status": str, "reviewed": str}}, "audit": {}, "themes": {"*": [str]}, "not_findings": [str], "questions": [str]}


def check_shape(value: Any, shape: Any, where: str = "") -> Iterator[str]:
    """Is every value of the type that the other checks expect? Absent fields are their concern."""
    wanted = shape if isinstance(shape, type) else type(shape)
    if not isinstance(value, wanted):
        yield f"{where or 'the report'} must be {TYPE_NAMES[wanted]}, not {TYPE_NAMES.get(type(value), 'a number')}"
    elif isinstance(shape, list):
        for n, item in enumerate(value):
            yield from check_shape(item, shape[0], f"{where}[{n}]")
    elif isinstance(shape, dict):
        for key, item in value.items():
            inner = shape.get(key, shape.get("*"))
            if inner is not None and (item is not None or shape is SHAPE):  # inside a finding, null means absent
                yield from check_shape(item, inner, f"{where}.{key}" if where else key)


def check_run(report: dict) -> list[str]:
    """Problems that make every other check impossible."""
    chosen, run = report.get("sources"), Path(report.get("scan_dir") or "")
    if chosen not in SOURCES:
        return [f"sources must be one of {sorted(SOURCES)}: what the user chose"]
    return [f"scan_dir has no {file}: {run}" for file in NEEDED_FILES[chosen] if not (run / file).is_file()]


def check_coverage(report: dict, events: Events) -> Iterator[str]:
    """Was every checkpoint, audit section and theme answered?"""
    chosen, findings = report["sources"], report.get("findings", [])
    for c in SOURCES[chosen]:
        entry = report.get("checkpoints", {}).get(c)
        if not entry:
            yield f"checkpoint {c} was not done"
            continue
        if entry.get("status") not in STATUSES:
            yield f"{c}: status must be one of {sorted(STATUSES)}"
        if not entry.get("reviewed"):
            yield f"{c}: say what was reviewed"
        if (entry.get("status") == "found") != any(f.get("checkpoint") == c for f in findings):
            yield f"{c}: status and findings disagree"
    for section in AUDIT if chosen != "logs" else []:
        if not (report.get("audit") or {}).get(section):
            yield f"audit.{section}: name the findings, or say why there are none"
    for theme in THEMES if chosen != "instructions" else []:
        refs = (report.get("themes") or {}).get(theme)
        if refs is None:
            yield f"themes.{theme}: list every matching prompt ref, or []"
        yield from (f"themes.{theme}: unknown ref {ref}" for ref in refs or [] if ref not in events)


def check_fields(f: dict, chosen: str) -> Iterator[str]:
    yield from (f"missing {key}" for key in REQUIRED if not f.get(key))
    if f.get("checkpoint") not in SOURCES[chosen]:
        yield f"checkpoint must be one of {SOURCES[chosen]}"
    if chosen == "logs" and f.get("remedy") in CHANGES_A_RULE:
        yield f"the rules were not read, so {f['remedy']} cannot be justified"
    if f.get("category") and f["category"] not in CATEGORIES:
        yield f"category must be one of {sorted(CATEGORIES)}"
    if f.get("remedy") not in REMEDIES:
        yield f"remedy must be one of {sorted(REMEDIES)}"
    if f.get("remedy") in CHANGES_A_RULE and not f.get("places"):
        yield "places must list every file:line that states this rule (audit.py where)"
    if not f.get("disproof"):
        yield "disproof must say how you tried to refute it, and what you found"
    yield from (f"{key} must be one of {LEVELS}" for key in ("severity", "confidence") if f.get(key) and f[key] not in LEVELS)


def is_enough(quote: str, texts: list[str], exposed: bool) -> bool:
    """Does a quote say something? `texts` are the messages, or the lines of the file, that hold it."""
    return len(quote) >= MIN_QUOTE or exposed or any(quote == squash(t) for t in texts)  # exposed: only the field name


def check_quote(ev: dict, events: Events, run: Path, exposed: bool) -> str | None:
    """Why this evidence does not count, or None."""
    quote = squash(ev.get("quote") or "")
    if ev.get("file"):
        path = Path(ev["file"]).expanduser()
        if run in path.resolve().parents:
            return f"quote the source itself, not {path.name}"
        text = read(path) if path.is_file() else ""
        found, texts, place = quote in squash(text), text.splitlines(), f"in {ev['file']}"
    else:
        texts = [e["text"] for e in events.get(ev.get("ref"), []) if quote in squash(e["text"])]
        found, place = bool(texts), f"at {ev.get('ref')}"
    if not quote or not found:
        return f"quote not found {place}"
    if not is_enough(quote, texts, exposed):
        return f"quote is too short to prove anything {place}: use {MIN_QUOTE} characters, or the whole line or message"
    return None


def check_evidence(f: dict, events: Events, run: Path) -> Iterator[str]:
    sessions, in_file = set(), False
    for ev in f.get("evidence") or []:
        problem = check_quote(ev, events, run, f.get("category") == "exposed")
        if problem:
            yield problem
        elif ev.get("file"):
            in_file = True
        else:
            sessions |= {e["session"] for e in events[ev["ref"]]}
    if f.get("remedy") in RULE_REMEDIES:
        # A broken or contradictory rule is its own evidence. A new rule is not.
        defect = in_file and f["remedy"] != "add-rule"
        if len(sessions) < 2 and not defect and not f.get("user_requested"):
            yield "a rule change needs evidence from 2 sessions, or user_requested"


def check(report: dict) -> list[str]:
    errors = list(check_shape(report, SHAPE))
    if not errors and "findings" not in report:
        errors = ["findings must be a list, not null: use [] if there are none"]
    errors = errors or check_run(report)
    if errors:
        return errors
    chosen, run, findings = report["sources"], Path(report["scan_dir"]).resolve(), report.get("findings", [])
    events = load_events(run) if chosen != "instructions" else {}
    project = Path(json.loads(read(run / "audit.json"))["project"]) if chosen != "logs" else None
    errors += [f"{where} holds a credential: remove the value and keep only the field name"
               for where, text in strings(report) if has_credential(text)]
    errors += check_coverage(report, events)
    ids = [f.get("id") for f in findings]
    if len(ids) != len(set(ids)):
        errors.append("finding ids must be unique")
    for f in findings:
        problems = [*check_fields(f, chosen), *check_evidence(f, events, run)]
        problems += [f"no such line: {place}" for place in (f.get("places") or [] if project else []) if bad_place(place, project)]
        problems += [f"unknown ref {ref}" for ref in f.get("refs") or [] if ref not in events]
        errors += [f"{f.get('id', '?')}: {problem}" for problem in problems]
    return [redact(e) for e in errors + duplicates(findings)]


def evidence_marks(f: dict) -> set[tuple[str, str]]:
    return {("place", p) for p in f.get("places") or []} | {
        (str(e.get("ref") or e.get("file")), squash(e.get("quote") or "")) for e in f.get("evidence") or []}


def title_words(f: dict) -> set[str]:
    return set(re.findall(r"\w{4,}", (f.get("title") or "").lower()))


def duplicates(findings: list[dict]) -> list[str]:
    """Pairs that look like one problem found twice."""
    errors = []
    for i, a in enumerate(findings):
        for b in findings[i + 1:]:
            if b.get("id") in (a.get("distinct_from") or {}) or a.get("id") in (b.get("distinct_from") or {}):
                continue
            shared, both = evidence_marks(a) & evidence_marks(b), title_words(a) | title_words(b)
            if shared or (both and len(title_words(a) & title_words(b)) >= SAME_TITLE * len(both)):
                why = f"share {' '.join(sorted(shared)[0])[:120]}" if shared else "have nearly the same title"
                errors.append(f"{a.get('id')} and {b.get('id')} {why}: merge them and keep every reference, "
                              "or say in distinct_from why they are two problems")
    return errors


# --- Rendering ---

def line_of(path: Path, quote: str) -> int | None:
    """The line where a quote starts, or None."""
    lines, quote = read(path).splitlines(), squash(quote)
    for n, line in enumerate(lines, 1):
        if quote in squash(line):
            return n
    for n in range(len(lines)):  # the quote runs over several lines
        if quote in squash(" ".join(lines[n:n + 40])) and quote not in squash(" ".join(lines[n + 1:n + 41])):
            return n + 1
    return None


def who(event: dict) -> str:
    tool = event.get("tool") or "a tool"
    return {"prompt": "you", "command": "you", "reply": "the AI", "call": f"the AI used {tool}",
            "error": f"{tool} failed", "result": f"output of {tool}"}[event["kind"]]


def listed(names: Any) -> str:
    """`a`, `b` and 3 more"""
    names = list(names)
    more = len(names) - MAX_NAMES
    return ", ".join(f"`{n}`" for n in names[:MAX_NAMES]) + (f" and {more} more" if more > 0 else "")


def cell(text: str) -> str:
    """A pipe or a line break would end a table cell."""
    return squash(text).replace("|", "\\|")


class Renderer:
    """Write the report for people from the checked data, so that the two cannot disagree."""
    checked = CHECKED

    def __init__(self, report: dict, final: Path):
        self.final = final.resolve()  # the formatted version, which every version links to
        self.title = report.get("title") or "Project review"
        self.report, self.chosen, self.run = report, report["sources"], Path(report["scan_dir"])
        rows = load_events(self.run) if self.chosen != "instructions" else {}
        self.events = {ref: group[0] for ref, group in rows.items()}
        self.total_sessions = len({e["session"] for e in self.events.values()})
        scan, audit = self.load("candidates.json").get("meta", {}), self.load("audit.json")
        self.scan, self.audit = scan, audit
        self.logs = Path(scan.get("logs") or Path.home() / ".claude/projects")
        self.project = Path(audit["project"]) if audit else None
        self.rule_files = {str(self.project / f["file"]) for f in audit.get("files", [])}
        # What was missing from the start, so that a short report is not mistaken for a healthy project.
        self.notices = [data.get("notice") for data, unread in ((scan, "instructions"), (audit, "logs")) if self.chosen != unread]
        self.log_files: dict[str, str] = {}
        self.findings = sorted(report["findings"], key=self.weight)  # F1 is the most important finding
        self.ids = {f["id"]: f"F{n}" for n, f in enumerate(self.findings, 1)}

    def load(self, file: str) -> dict:
        path = self.run / file
        return json.loads(read(path)) if path.is_file() else {}

    def weight(self, f: dict) -> tuple:
        return LEVELS.index(f["severity"]), f["category"] != "exposed", -self.sessions(f), LEVELS.index(f["confidence"])

    def sessions(self, f: dict) -> int:
        refs = [*(f.get("refs") or []), *(e["ref"] for e in f["evidence"] if e.get("ref"))]
        return len({self.events[r]["session"] for r in refs if r in self.events})

    def text(self, value: str) -> str:
        """Findings are renumbered in report order, so mentions of them change too."""
        if not self.ids:
            return value
        known = "|".join(map(re.escape, sorted(self.ids, key=len, reverse=True)))
        return re.sub(rf"\b(?:{known})\b", lambda m: self.ids[m[0]], value)

    def short(self, path: Path | str) -> str:
        for root, label in ((self.project, ""), (Path.home(), "~/")):
            if root and str(path).startswith(f"{root}/"):
                return label + str(path)[len(str(root)) + 1:]
        return str(path)

    def log_file(self, ref: str) -> str:
        stem = ref.rpartition(":")[0]
        if stem not in self.log_files:
            path = self.logs.parent / "history.jsonl" if stem == "history" else next(self.logs.rglob(f"{stem}.jsonl"), f"{stem}.jsonl")
            self.log_files[stem] = self.short(path)
        return self.log_files[stem]

    def source(self, ev: dict) -> tuple[str, str]:
        """(kind of source, where exactly)"""
        if ev.get("ref"):
            event = self.events[ev["ref"]]
            return "logs", f"{who(event)}, {event['time'][:10]}, `{self.log_file(ev['ref'])}:{ev['ref'].rpartition(':')[2]}`"
        path = Path(ev["file"]).expanduser()
        n = line_of(path, ev["quote"])
        kind = ("instructions" if str(path) in self.rule_files else
                "settings" if path.name.startswith("settings") or path.name == ".mcp.json" else "project files")
        return kind, f"`{self.short(path)}{f':{n}' if n else ''}`"

    def references(self, f: dict) -> tuple[list[tuple[str, str]], list[str]]:
        """([(place, quote)], [other places that show the same])"""
        quotes: dict[str, str] = {}
        for ev in f["evidence"]:
            quotes.setdefault(self.source(ev)[1], squash(ev["quote"])[:240])
        quoted, rest = {e.get("ref") for e in f["evidence"]}, defaultdict(list)
        for ref in dict.fromkeys(f.get("refs") or []):
            if ref not in quoted:
                rest[self.log_file(ref)].append(ref.rpartition(":")[2])
        return list(quotes.items()), [f"`{file}`, line{'s' * (len(ns) > 1)} {', '.join(ns)}" for file, ns in rest.items()]

    def category(self, f: dict) -> str:
        return CATEGORIES[f["category"]]

    def found_in(self, f: dict) -> str:
        return ", ".join(dict.fromkeys(self.source(e)[0] for e in f["evidence"]))

    def strength(self, f: dict) -> str:
        seen = f" · seen in {self.sessions(f)} of {self.total_sessions} sessions" if self.sessions(f) else ""
        return f"confidence {f['confidence']}{seen}"

    def places(self, f: dict) -> str:
        return ", ".join(f"`{self.short(p)}`" for p in dict.fromkeys(f["places"]))

    def warnings(self) -> list[tuple[str, str]]:
        """(first sentence, the rest) of each notice"""
        return [(first, rest) for first, _, rest in (n.partition(". ") for n in self.notices if n)]

    def groups(self) -> list[tuple[str, list[dict]]]:
        groups = defaultdict(list)
        for f in self.findings:
            groups[self.category(f)].append(f)  # a category ranks as high as its most important finding
        return list(groups.items())

    def checkpoints(self) -> list[tuple[str, str, str]]:
        """(checkpoint, result, what was reviewed)"""
        rows = []
        for c in SOURCES[self.chosen]:
            entry = self.report["checkpoints"][c]
            found = ", ".join(self.ids[f["id"]] for f in self.findings if f["checkpoint"] == c)
            rows.append((c, found or entry["status"], entry["reviewed"]))
        return rows

    def log_folders(self) -> list[str]:
        """The folders below the logs that hold the sessions in this review."""
        used = {ref.rpartition(":")[0] for ref in self.events}
        paths = [p for p in self.logs.rglob("*.jsonl") if p.stem in used]
        return sorted({self.short(self.logs / p.relative_to(self.logs).parts[0]) for p in paths})

    def collected_from(self) -> list[tuple[str, str]]:
        """What this review is based on, and what it left out."""
        rows = []
        project = self.project or self.scan.get("scope")
        if project:
            rows.append(("Project", f"`{self.short(project)}`"))
        if self.chosen == "instructions":
            rows.append(("Session logs", "Not reviewed"))
        else:
            count = f"{self.scan.get('sessions', self.total_sessions)} sessions"
            if "prompts" in self.scan:
                count += f", {self.scan['prompts']} prompts"
            if self.scan.get("first"):
                count += f", {self.scan['first'][:10]} to {self.scan['last'][:10]}"
            folders = self.log_folders()
            rows.append(("Session logs", count + (f", from {listed(folders)}" if folders else "")))
            if self.scan.get("prompt_only_sessions"):
                rows.append(("Prompts only", f"{self.scan['prompt_only_sessions']} of these sessions have no full log left. "
                                             f"Their prompts come from `{self.short(self.logs.parent / 'history.jsonl')}`"))
            if self.scan.get("other_projects_left_out"):
                rows.append(("Left out", f"Separate repositories: {listed(map(self.short, self.scan['other_projects_left_out']))}"))
        files = [f["file"] for f in self.audit.get("files", [])]
        rows.append(("Instruction files", "Not reviewed" if self.chosen == "logs" else
                     f"{len(files)} files: {listed(map(self.short, files))}" if files else "None found"))
        quoted = [self.source(e) for f in self.findings for e in f["evidence"] if e.get("file")]
        code = dict.fromkeys(re.sub(r":\d+$", "", place.strip("`")) for kind, place in quoted if kind == "project files")
        if code:
            rows.append(("Project files quoted", listed(code)))
        return rows + [("Collected data", f"`{self.short(self.run.resolve())}`")]

    def header(self) -> list[str]:
        out = [f"# {self.title}", ""]
        for first, rest in self.warnings():
            out += ["> [!WARNING]", f"> **{first}.** {rest}", ""]
        out += ["## Where the data came from", "", "| Source | What was read |", "|---|---|"]
        out += [f"| {label} | {cell(text)} |" for label, text in self.collected_from()]
        return out + ["", "## Summary", "", self.text(self.report.get("summary", "")), ""]

    def overview(self) -> list[str]:
        out = ["## Overview", "", "| | Problem | Category | Severity | Sessions | Found in |", "|---|---|---|---|---|---|"]
        for f in self.findings:
            out.append(f"| {self.ids[f['id']]} | {cell(f['title'])} | {self.category(f)} | {f['severity']} "
                       f"| {self.sessions(f) or '-'} | {self.found_in(f)} |")
        return out

    def finding(self, f: dict) -> list[str]:
        out = ["", f"### {self.ids[f['id']]}. {f['title']}", "",
               f"**{f['severity'].capitalize()}** · {self.strength(f)}", "", self.text(f["impact"]), ""]
        if f["severity"] != "low":
            out.append(f"- **Cause:** {self.text(f['root_cause'])}")
        out.append(f"- **Fix:** {self.text(f['fix'])}")
        if f.get("places"):
            out.append(f"- **Change it in:** {self.places(f)}")
        quotes, more = self.references(f)
        return (out + ["- **References:**"] + [f"  - \"{quote}\" ({place})" for place, quote in quotes] + [f"  - Also in {place}" for place in more])

    def by_category(self) -> list[str]:
        out = []
        for n, (name, group) in enumerate(self.groups(), 1):
            out += ["", f"## {n}. {name}", *(line for f in group for line in self.finding(f))]
        return out

    def closing(self) -> list[str]:
        out = []
        if self.report.get("not_findings"):
            out += ["", "## Checked, no action needed", "", *(f"- {self.text(x)}" for x in self.report["not_findings"])]
        if self.report.get("questions"):
            out += ["", "## Decisions for you", "", *(f"{n}. {self.text(q)}" for n, q in enumerate(self.report["questions"], 1))]
        out += ["", "## Coverage", "", self.text(self.report.get("coverage", "")), "", CHECKED, "",
                "| Checkpoint | Result | Reviewed |", "|---|---|---|"]
        out += [f"| {name} | {result} | {cell(reviewed)} |" for name, result, reviewed in self.checkpoints()]
        return out + ["", f"**Final review file:** [report.html]({self.final.as_uri()})"]

    def render(self) -> str:
        return redact("\n".join([*self.header(), *self.overview(), *self.by_category(), *self.closing()]) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("report", type=Path)
    path = ap.parse_args().report
    if not path.is_file():
        print(f"FAIL no such file: {path}")
        return 1
    path.chmod(0o600)
    try:
        report = json.loads(read(path))
    except json.JSONDecodeError as e:
        print(f"FAIL {path.name} is not valid JSON: line {e.lineno}, column {e.colno}: {e.msg}")
        return 1
    errors = check(report)
    if errors:
        print("\n".join(f"FAIL {e}" for e in errors))
        return 1
    renderer = Renderer(report, path.with_suffix(".html"))
    write_private(path.with_suffix(".md"), renderer.render())
    write_private(renderer.final, page(renderer))
    print(f"OK {CHECKED}\nwrote {path.with_suffix('.md')}\nfinal review file: {renderer.final.as_uri()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

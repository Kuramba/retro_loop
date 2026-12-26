import copy
import json
import subprocess
import sys

from helpers import FAKE, SCRIPTS, TempCase

import report


class ReportCase(TempCase):
    def setUp(self):
        super().setUp()
        self.run_dir = self.tmp / "run"
        self.rules = self.write(self.project / "notes.md", f"Run migrations with yoyo\nDB_PASS={FAKE}\nBe nice\nask someone@example.com\n")
        self.write(self.run_dir / "audit.json", json.dumps({"project": str(self.project), "files": [], "notice": ""}))
        events = [{"ref": f"s{n}:1", "session": f"s{n}", "time": "2026-12-01", "kind": "prompt", "text": t}
                  for n, t in ((1, "we moved to alembic last month"), (2, "again?"))]
        self.write(self.run_dir / "events.jsonl", "\n".join(map(json.dumps, events)) + "\n")
        self.data = self.build("both")

    def build(self, sources):
        finding = {"id": "F1", "checkpoint": "7-truth", "category": "outdated", "title": "Old migration tool", "severity": "high",
                   "confidence": "high", "impact": "Wrong command.", "root_cause": "It was replaced.", "remedy": "edit-rule",
                   "fix": "Run alembic", "disproof": "Searched all rules for alembic.", "places": ["notes.md:1"],
                   "evidence": [{"file": str(self.rules), "quote": "Run migrations with yoyo"}], "refs": []}
        return {"scan_dir": str(self.run_dir), "sources": sources, "summary": "s", "coverage": "c", "findings": [finding],
                "checkpoints": {c: {"status": "found" if c == "7-truth" else "clean", "reviewed": "all"} for c in report.SOURCES[sources]},
                "audit": {k: "none" for k in report.AUDIT}, "themes": {k: [] for k in report.THEMES}}

    def errors(self, **change):
        data = copy.deepcopy(self.data)
        data["findings"][0].update(change)
        return report.check(data)

    def quote(self, text):
        return self.errors(evidence=[{"file": str(self.rules), "quote": text}])


class Check(ReportCase):
    def test_good_report_passes(self):
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.errors(refs=["s1:1"]), [])

    def test_quote_must_say_something(self):
        for text in ("a", "with", "yoyo"):
            self.assertIn("too short", " ".join(self.quote(text)), text)

    def test_short_quote_is_fine_if_it_is_the_whole_line_or_message(self):
        self.assertEqual(self.quote("Be nice"), [])
        self.assertEqual(self.errors(evidence=[{"file": str(self.rules), "quote": "Be nice"}, {"ref": "s2:1", "quote": "again?"}]), [])

    def test_field_name_is_enough_for_an_exposed_credential(self):
        self.assertEqual(self.errors(category="exposed", evidence=[{"file": str(self.rules), "quote": "DB_PASS"}]), [])

    def test_unknown_ref_is_rejected(self):
        self.assertIn("F1: unknown ref nope:1", self.errors(refs=["nope:1"]))

    def test_refs_are_rejected_when_the_logs_were_not_read(self):
        self.data = self.build("instructions")
        self.assertEqual(self.errors(), [])
        self.assertIn("F1: unknown ref s1:1", self.errors(refs=["s1:1"]))

    def test_credential_anywhere_blocks_the_report_without_repeating_it(self):
        for change in ({"evidence": [{"file": str(self.rules), "quote": f"DB_PASS={FAKE}"}]}, {"fix": f"Remove DB_PASS={FAKE}"},
                       {"title": f"password is {FAKE}"}):
            errors = " ".join(self.errors(**change))
            self.assertIn("holds a credential", errors)
            self.assertNotIn(FAKE, errors)

    def test_missing_run_folder_is_an_error_not_a_crash(self):
        self.data = self.build("instructions")
        del self.data["scan_dir"]
        self.assertIn("audit.json", " ".join(self.errors()))


class Shape(ReportCase):
    """A draft with the wrong structure gets a message that names the place, not a stack trace."""
    def run_on(self, text):
        path = self.run_dir / "report.json"
        if text is not None:
            self.write(path, text)
        done = subprocess.run([sys.executable, "-B", SCRIPTS / "report.py", path], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (1, ""))
        return done.stdout

    def test_unreadable_file(self):
        self.assertIn("no such file", self.run_on(None))
        self.assertIn("not valid JSON: line 1, column 15", self.run_on('{"title": "x",'))

    def test_wrong_types_are_named(self):
        finding = self.data["findings"][0]
        for change, message in (
                ({"findings": "none"}, "findings must be a list, not text"),
                ({"findings": None}, "findings must be a list, not null"),
                ({"findings": ["F1"]}, "findings[0] must be an object, not text"),
                ({"findings": [finding, {**finding, "title": 5}]}, "findings[1].title must be text, not a number"),
                ({"findings": [{**finding, "evidence": ["quote"]}]}, "findings[0].evidence[0] must be an object, not text"),
                ({"findings": [{**finding, "evidence": [{"file": 3}]}]}, "findings[0].evidence[0].file must be text, not a number"),
                ({"findings": [{**finding, "places": [14]}]}, "findings[0].places[0] must be text, not a number"),
                ({"findings": [{**finding, "distinct_from": ["F2"]}]}, "findings[0].distinct_from must be an object, not a list"),
                ({"checkpoints": []}, "checkpoints must be an object, not a list"),
                ({"checkpoints": {"6-reach": "clean"}}, "checkpoints.6-reach must be an object, not text"),
                ({"audit": "none"}, "audit must be an object, not text"),
                ({"themes": {"friction": "s1:1"}}, "themes.friction must be a list, not text"),
                ({"sources": ["both"]}, "sources must be text, not a list"),
                ({"summary": None}, "summary must be text, not null"),
                ({"questions": "Why?"}, "questions must be a list, not text")):
            with self.subTest(message):
                self.assertIn(f"FAIL {message}\n", self.run_on(json.dumps({**self.data, **change})))
        self.assertIn("FAIL the report must be an object, not a list", self.run_on("[]"))

    def test_missing_findings_list(self):
        del self.data["findings"]
        self.assertIn("FAIL findings must be a list, not null: use []", self.run_on(json.dumps(self.data)))


class Command(ReportCase):
    def command(self):
        path = self.write(self.run_dir / "report.json", json.dumps(self.data))
        return subprocess.run([sys.executable, "-B", SCRIPTS / "report.py", path], capture_output=True, text=True)

    def test_success_promises_no_more_than_was_checked(self):
        done = self.command()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("evidence verified", done.stdout)
        self.assertIn("not checked", done.stdout)
        self.assertIn("not checked", (self.run_dir / "report.md").read_text())

    def test_report_is_private(self):
        self.command()
        self.assertEqual({self.mode(self.run_dir / n) for n in ("report.md", "report.html", "report.json")}, {"0o600"})

    def test_email_is_redacted_in_the_report(self):
        self.data["findings"][0]["evidence"][0]["quote"] = "ask someone@example.com"
        self.command()
        for file in ("report.md", "report.html"):
            text = (self.run_dir / file).read_text()
            self.assertIn("ask __HIDDEN__", text)
            self.assertNotIn("someone@example.com", text)

    def test_pipe_in_a_title_does_not_break_the_table(self):
        self.data["findings"][0]["title"] = "Use a | b"
        self.command()
        self.assertIn("| F1 | Use a \\| b |", (self.run_dir / "report.md").read_text())

    def test_blocked_report_is_not_written(self):
        self.data["findings"][0]["fix"] = f"Remove DB_PASS={FAKE}"
        self.assertEqual(self.command().returncode, 1)
        self.assertFalse((self.run_dir / "report.md").exists() or (self.run_dir / "report.html").exists())


class Formatted(ReportCase):
    """What report.md and report.html both show, and what only the page has to get right."""
    def setUp(self):
        super().setUp()
        self.logs = self.claude / "projects"
        self.write(self.logs / "-work-project/s1.jsonl", "{}")
        self.write(self.run_dir / "candidates.json", json.dumps({"meta": {
            "logs": str(self.logs), "scope": str(self.project), "sessions": 2, "prompts": 5, "prompt_only_sessions": 1,
            "first": "2026-11-01T00:00:00.000Z", "last": "2026-12-01T00:00:00.000Z", "other_projects_left_out": {"/work/other": 3}}}))
        self.write(self.run_dir / "audit.json", json.dumps({"project": str(self.project), "notice": "", "files": [{"file": "notes.md"}]}))

    def render(self):
        path = self.write(self.run_dir / "report.json", json.dumps(self.data))
        done = subprocess.run([sys.executable, "-B", SCRIPTS / "report.py", path], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout, (self.run_dir / "report.md").read_text(), (self.run_dir / "report.html").read_text()

    def test_sources_come_before_the_findings(self):
        _, *files = self.render()
        for text in files:
            top = text[:text.index("Old migration tool")]
            for part in ("Where the data came from", "-work-project", "2 sessions", "5 prompts", "2026-11-01", "history.jsonl", "/work/other", "notes.md"):
                self.assertIn(part, top)

    def test_sources_name_the_project_files_that_were_quoted(self):
        code = self.write(self.project / "src/db.py", "import alembic.command\n")
        self.data["findings"][0]["evidence"].append({"file": str(code), "quote": "import alembic.command"})
        self.assertIn("| Project files quoted | `src/db.py` |", self.render()[1])

    def test_sources_say_what_was_not_read(self):
        for sources, unread in (("logs", "Instruction files"), ("instructions", "Session logs")):
            self.data = self.build(sources)
            if sources == "logs":
                self.data["findings"] = []
                self.data["checkpoints"] = {c: {"status": "clean", "reviewed": "all"} for c in report.SOURCES["logs"]}
            _, text, _ = self.render()
            self.assertIn(f"| {unread} | Not reviewed", text)

    def test_every_version_ends_with_a_link_to_the_final_file(self):
        out, text, page = self.render()
        uri = (self.run_dir / "report.html").as_uri()
        self.assertIn(uri, out)
        self.assertIn(uri, text.splitlines()[-1])
        self.assertIn(uri, page[page.index("<footer"):])

    def test_text_from_logs_cannot_become_markup(self):
        self.data["findings"][0].update(title="<script>alert(1)</script>", fix="Use `<b>` and\n```\n<img src=x>\n```")
        self.data["summary"] = '"><img src=x onerror=alert(1)>'
        page = self.render()[2]
        for tag in ("<script", "<img", "<b>"):
            self.assertNotIn(tag, page)
        self.assertIn("<pre>&lt;img src=x&gt;</pre>", page)

    def test_page_loads_nothing_from_the_network(self):
        page = self.render()[2]
        self.assertIn("default-src 'none'", page)
        self.assertNotRegex(page, r"(?:src|href)=.https?:|@import|url\(")

    def test_links_in_the_page_lead_somewhere(self):
        page = self.render()[2]
        self.assertIn('href="#F1"', page)
        self.assertIn('id="F1"', page)

    def test_redaction_does_not_damage_the_page(self):
        self.data["findings"][0]["impact"] = "The token: **is shown** in the log."
        self.assertIn("<strong>is shown</strong>", self.render()[2])

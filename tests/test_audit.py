import json
import os
import subprocess
from unittest import mock

from helpers import FAKE, TempCase

import audit
import sources

# Neutral names: the tests check how files are found, and never write a real instruction file.
NAMES = ("RULES.md", "RULES.local.md", "conf/RULES.md")


class Discovery(TempCase):
    def setUp(self):
        super().setUp()
        for key, value in (("MEMORY_FILES", NAMES), ("RULES_FOLDER", "conf/rules"), ("ROOT_FILES", ["RULES.md"]),
                           ("FOLDERS", ["conf/rules"])):
            patch = mock.patch.object(sources, key, value)
            patch.start()
            self.addCleanup(patch.stop)

    def found(self):
        return sources.discover(self.project, self.claude)

    def test_parent_folders(self):
        top = self.write(self.project.parent / "RULES.md", "Always follow the parent rule.\n")
        rule = self.write(self.project.parent / "conf/rules/a.md", "Always follow this too.\n")
        self.assertEqual({self.found().get(p) for p in (top, rule)}, {"automatic (parent folder)"})

    def test_imports_of_a_parent_file_are_followed_but_mentions_are_not(self):
        self.write(self.project.parent / "RULES.md", "@shared/in.md\nSee `shared/out.md`.\n")
        linked = self.write(self.project.parent / "shared/in.md", "Always x.\n")
        named = self.write(self.project.parent / "shared/out.md", "Always y.\n")
        found = self.found()
        self.assertEqual(found.get(linked), "automatic (parent folder)")
        self.assertNotIn(named, found)

    def test_subfolders(self):
        sub = self.write(self.project / "api/RULES.md", "Always follow the nested rule.\n")
        self.assertEqual(self.found().get(sub), "only when the AI works in api/")

    def test_built_folders_and_other_repositories_are_skipped(self):
        self.write(self.project / "node_modules/x/RULES.md", "x")
        self.write(self.project / "other/RULES.md", "x")
        (self.project / "other/.git").mkdir()
        self.assertEqual(self.found(), {})

    def test_rule_with_paths_is_conditional(self):
        some = self.write(self.project / "conf/rules/ts.md", "---\npaths:\n  - 'src/**'\n---\nAlways x.\n")
        every = self.write(self.project / "conf/rules/all.md", "Always y. See paths: below.\n")
        found = self.found()
        self.assertEqual(found[some], "only when a file matching its paths is opened")
        self.assertEqual(found[every], "automatic")

    def test_notice_mentions_parent_rules(self):
        self.write(self.project.parent / "RULES.md", "Always follow the parent rule.\n")
        self.assertIn("parent folders", audit.run(self.project, self.claude, self.tmp / "run")["notice"])


class Names(TempCase):
    def test_real_names(self):
        self.assertEqual(set(sources.MEMORY_FILES), {"CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"})
        self.assertEqual(sources.RULES_FOLDER, ".claude/rules")


class Output(TempCase):
    def test_no_section_holds_a_secret(self):
        rule = f"Always connect using the staging password: {FAKE} when testing database code\n"
        a = self.write(self.project / "a.md", rule + f'\n```py\nconnect_db(password="{FAKE}")\n```\n')
        b = self.write(self.project / "b.md", rule)
        self.write(self.project / "db.py", f'def connect_db(password="{FAKE}"):\n    pass\n')
        with mock.patch.object(audit, "discover", return_value={a: "automatic", b: "automatic"}):
            data = audit.run(self.project, self.claude, self.tmp / "run")
        self.assertTrue(data["code_samples"] and data["repeated_rules"]["count"])  # the leak had a way out
        for path in (self.tmp / "run").iterdir():
            self.assertNotIn(FAKE, path.read_text(), path.name)
        self.assertEqual({(r["field"], r["line"]) for r in data["secrets"] if r["file"] == str(a)}, {("password", 1), ("password", 4)})

    def test_output_is_private(self):
        audit.run(self.project, self.claude, self.tmp / "run")
        self.assertEqual(self.mode(self.tmp / "run"), "0o700")
        self.assertEqual({self.mode(p) for p in (self.tmp / "run").iterdir()}, {"0o600"})

    def test_secrets_are_located_with_their_full_name(self):
        path = self.write(self.project / "a.md", f"DB_PASS={FAKE}\nrun mysql -p{FAKE}\nAPI_TOKEN=${{TOKEN}}\n")
        rows = audit.secrets(self.project, [path], self.claude)
        self.assertEqual([(r["line"], r["field"]) for r in rows], [(1, "DB_PASS"), (2, "credential in a command or header, a known key format, or random-looking text")])

    def test_invalid_settings_are_reported(self):
        for text in ("{ bad", "[]"):
            path = self.write(self.claude / "settings.json", text)
            data = audit.run(self.project, self.claude, self.tmp / "run")
            self.assertEqual(data["settings"]["unreadable_files"], [str(path)])


class Rules(TempCase):
    RULES = ["State lives in Riverpod, not in setState", "Keep answers short", "Run migrations with yoyo",
             "Всегда запускай тесты перед коммитом", "- Tests go in /test", "| naming | snake_case |", "No"]

    def run_on(self, **texts):
        files = {self.write(self.project / f"{n}.md", text): "automatic" for n, text in texts.items()}
        with mock.patch.object(audit, "discover", return_value=files):
            data = audit.run(self.project, self.claude, self.tmp / "run")
        return data, (self.tmp / "run/rules.txt").read_text()

    def test_secret_below_its_label_is_hidden(self):
        _, text = self.run_on(a=f"Password:\n{FAKE}\nThen log in\n")
        self.assertEqual(text.splitlines(), ["=== a.md (automatic)", "1 Password:", "2 __HIDDEN__", "3 Then log in"])

    def test_every_line_is_listed_in_any_wording_and_language(self):
        _, text = self.run_on(a="# Title\n\n" + "\n".join(self.RULES) + "\n")
        self.assertEqual(text.splitlines(), ["=== a.md (automatic)", "1 # Title", *(f"{n} {r}" for n, r in enumerate(self.RULES, 3))])

    def test_long_line_says_that_it_was_cut(self):
        _, text = self.run_on(a="x" * 1100)
        self.assertIn("[cut: 100 more characters]", text)

    def test_repeated_rules_need_no_keyword_and_no_english(self):
        for rule in ("Commit messages: imperative mood, max fifty characters long", "Ответы давай кратко, понятно, вежливо и на русском языке"):
            data, _ = self.run_on(a=rule, b=rule + "!")
            self.assertEqual([(p["a"], p["b"]) for p in data["repeated_rules"]["examples"]], [("a.md:1", "b.md:1")], rule)

    def test_different_rules_are_not_repeated(self):
        data, _ = self.run_on(a="Commit messages: imperative mood, max fifty characters long", b="State lives in Riverpod, never inside the widget itself")
        self.assertEqual(data["repeated_rules"]["count"], 0)

    def test_closest_repetition_comes_first(self):
        data, _ = self.run_on(a="alpha bravo charlie delta echo foxtrot", b="alpha bravo charlie delta other words", c="alpha bravo charlie delta echo foxtrot")
        self.assertEqual((data["repeated_rules"]["examples"][0]["a"], data["repeated_rules"]["examples"][0]["b"]), ("a.md:1", "c.md:1"))


class Skills(TempCase):
    def setUp(self):
        super().setUp()
        plugins = {}
        for name, extra in (("used", {}), ("off", {}), ("elsewhere", {"projectPath": "/somewhere/else"})):
            folder = self.claude / f"plugins/cache/m/{name}/1"
            self.write(folder / f"skills/{name}-skill/SKILL.md", f"---\nname: {name}-skill\n---\n")
            plugins[f"{name}@m"] = [{"installPath": str(folder), **extra}]
        self.write(self.claude / "plugins/marketplaces/m/skills/offered-skill/SKILL.md", "---\nname: offered-skill\n---\n")
        self.write(self.claude / "skills/own-skill/SKILL.md", "---\nname: own-skill\n---\n")
        self.write(self.claude / "plugins/installed_plugins.json", json.dumps({"version": 2, "plugins": plugins}))
        self.write(self.claude / "settings.json", json.dumps({"enabledPlugins": {"off@m": False}}))

    def test_only_available_skills_count_as_installed(self):
        got = audit.settings(self.project, self.claude, {})
        self.assertEqual(got["installed_skills"], ["own-skill", "used-skill"])
        self.assertEqual(got["skills_in_disabled_plugins"], ["off-skill"])

    def test_named_skill_that_is_not_installed_is_not_listed(self):
        rows = audit.skills_and_agents(self.project, self.claude, {"a.md": "Use offered-skill and used-skill."})
        self.assertEqual([r["name"] for r in rows], ["used-skill"])

    def test_missing_plugin_list(self):
        (self.claude / "plugins/installed_plugins.json").unlink()
        self.assertEqual(audit.settings(self.project, self.claude, {})["installed_skills"], ["own-skill"])


class Trend(TempCase):
    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.write(self.project / "a.py", "foo()\n")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "commit", "-qm", "x")

    def git(self, *args):
        date = "2026-01-01T00:00:00"
        subprocess.run(["git", "-C", str(self.project), *args], check=True,
                       env={**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})

    def trend(self):
        return audit.trend(self.project, r"foo\(", "2026-06-01", ".")["trend"]

    def test_untracked_files_do_not_count(self):
        self.write(self.project / "scratch.py", "foo()\n")
        self.assertEqual(self.trend(), "flat")

    def test_changes_to_tracked_files_count(self):
        self.write(self.project / "a.py", "foo()\nfoo()\n")
        self.assertEqual(self.trend(), "up")

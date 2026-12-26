import time
import unittest

from helpers import FAKE, TempCase, bash

import scan


class Run(TempCase):
    def run_scan(self):
        return scan.run(self.claude / "projects", self.tmp / "run", str(self.project))

    def test_output_is_private(self):
        self.log((self.project, "s1", "user", "hello there"))
        self.run_scan()
        self.assertEqual(self.mode(self.tmp / "run"), "0o700")
        for name in ("candidates.json", "events.jsonl", "prompts.txt"):
            self.assertEqual(self.mode(self.tmp / "run" / name), "0o600", name)

    def test_existing_readable_file_becomes_private(self):
        old = self.write(self.tmp / "run/prompts.txt", "old")
        old.chmod(0o644)
        self.log((self.project, "s1", "user", "hello there"))
        self.run_scan()
        self.assertEqual(self.mode(old), "0o600")

    def test_no_output_holds_a_secret(self):
        self.log((self.project, "s1", "user", f"my password is {FAKE}"),
                 (self.project, "s1", "assistant", bash(f"mysql -p{FAKE}")))
        self.run_scan()
        for path in (self.tmp / "run").iterdir():
            self.assertNotIn(FAKE, path.read_text(), path.name)

    def test_own_worktree_belongs_to_the_project(self):
        (self.project / ".git/worktrees/feat").mkdir(parents=True)
        tree = self.project / ".claude/worktrees/feat"
        self.write(tree / ".git", f"gitdir: {self.project}/.git/worktrees/feat\n")
        self.log((tree, "s1", "user", "work in the worktree"))
        meta = self.run_scan()["meta"]
        self.assertEqual((meta["sessions"], meta["other_projects_left_out"]), (1, {}))

    def test_nested_repository_and_its_worktree_are_left_out(self):
        other = self.project / "other"
        (other / ".git/worktrees/x").mkdir(parents=True)
        tree = self.project / "trees/x"
        self.write(tree / ".git", f"gitdir: {other}/.git/worktrees/x\n")
        self.log((other, "s1", "user", "another project"), (tree, "s2", "user", "its worktree"))
        meta = self.run_scan()["meta"]
        self.assertEqual((meta["sessions"], len(meta["other_projects_left_out"])), (0, 2))

    def test_commands_that_differ_late_are_not_identical(self):
        long = "x" * 400
        self.log((self.project, "s1", "assistant", bash(long + "1")), (self.project, "s1", "assistant", bash(long + "2")))
        self.assertEqual(self.run_scan()["5-wasted-effort"]["identical_calls"], [])

    def test_identical_commands_are_counted(self):
        self.log((self.project, "s1", "assistant", bash("ls")), (self.project, "s1", "assistant", bash("ls")))
        runs = self.run_scan()["5-wasted-effort"]["identical_calls"]
        self.assertEqual([r["count"] for r in runs], [2])
        self.assertEqual(set(runs[0]), {"session", "tool", "input", "count", "refs"})

    def test_shortened_prompt_says_so(self):
        self.log((self.project, "s1", "user", "a" * 700), (self.project, "s1", "user", "short one"))
        self.run_scan()
        first, second = (self.tmp / "run/prompts.txt").read_text().splitlines()
        self.assertIn("[cut: 200 more characters]", first)
        self.assertNotIn("[cut", second)

    def test_same_command_with_shortened_output_is_repeated(self):
        for n, command in enumerate(("npm test", "npm test 2>&1 | tail -5", "npm  test | head -n 20")):
            self.log((self.project, f"s{n}", "assistant", bash(command)), name=f"s{n}")
        rows = self.run_scan()["4-missing-instructions"]["repeated_commands"]
        self.assertEqual([(r["command"], r["sessions"]) for r in rows], [("npm test", 3)])


class Command(unittest.TestCase):
    def test_only_what_shortens_the_output_is_dropped(self):
        for command, core in {"npm test > /dev/null 2>&1": "npm test", "ls | head | cat": "ls",
                              "cd api && npm test": "cd api && npm test", "npm test | grep FAIL": "npm test | grep FAIL",
                              "ls > out.txt": "ls > out.txt", "cat a | cat b": "cat a | cat b", "head -5 a.txt": "head -5 a.txt"}.items():
            with self.subTest(command):
                self.assertEqual(scan.core_command(command), core)


class Signature(unittest.TestCase):
    def same(self, a, b):
        return scan.signature(a) == scan.signature(b)

    def test_same_failure_on_another_file(self):
        for a, b in (("/a/b/c.py: No such file", "/x/y.py: No such file"), ("src/a.py: No such file", "lib/deep/b.py: No such file"),
                     ("cat: /Users/me/My Work/a.txt: denied", "cat: /Users/me/Other/b.txt: denied"),
                     ("Error at line 12", "Error at line 99")):
            with self.subTest(a):
                self.assertTrue(self.same(a, b))

    def test_other_failure_after_a_path(self):
        for a, b in (("cat: /a/b/c.py Permission denied", "cat: /x/y/z.py No such file or directory"),
                     ("Exit code 1\n/usr/bin/foo failed to connect", "Exit code 1\n/usr/bin/foo is not installed")):
            with self.subTest(a):
                self.assertFalse(self.same(a, b))

    def test_other_failure_at_the_end_of_a_long_text(self):
        trace = "Traceback (most recent call last):\n" + '  File "/a/b/c.py", line 1, in run\n' * 20
        self.assertFalse(self.same(trace + "KeyError: 'name'", trace + "ConnectionError: refused"))

    def test_long_text_is_fast(self):
        start = time.monotonic()
        for piece in ("a", "/a", "/a b", "a b "):
            scan.signature(piece * 200_000)
        self.assertLess(time.monotonic() - start, 1)


class Projects(TempCase):
    def listed(self):
        return {r["path"]: (r["sessions"], r["last_used"]) for r in scan.projects(self.claude)}

    def test_repository_below_the_start_folder_is_listed(self):
        repo = self.project / "app"
        (repo / ".git").mkdir(parents=True)
        (repo / "lib").mkdir()
        self.log((self.project, "s1", "user", "start"), (repo, "s1", "user", "one"), (repo / "lib", "s1", "user", "two"))
        self.log((self.project, "s2", "user", "start"), (repo / "lib", "s2", "user", "one"), name="s2")
        self.assertEqual(self.listed(), {str(self.project): (2, "2026-12-01"), str(repo): (2, "2026-12-01")})

    def test_latest_use_on_the_same_day_comes_first(self):
        other = self.tmp / "home/work/another"
        other.mkdir()
        self.log((self.project, "s1", "user", "one"), (self.project, "s1", "user", "two"), name="s1")
        self.log((other, "s2", "user", "one"), name="a0")
        self.assertEqual(list(self.listed()), [str(self.project), str(other)])
        self.log((other, "s2", "user", "1"), (other, "s2", "user", "2"), (other, "s2", "user", "3"), name="a0")
        self.assertEqual(list(self.listed()), [str(other), str(self.project)])

    def test_plain_subfolder_belongs_to_the_start_folder(self):
        (self.project / "docs").mkdir()
        self.log((self.project, "s1", "user", "start"), (self.project / "docs", "s1", "user", "one"))
        self.assertEqual(list(self.listed()), [str(self.project)])

    def test_moving_up_inside_one_repository_adds_nothing(self):
        (self.project / ".git").mkdir()
        (self.project / "lib").mkdir()
        self.log((self.project / "lib", "s1", "user", "start"), (self.project, "s1", "user", "one"))
        self.assertEqual(list(self.listed()), [str(self.project / "lib")])

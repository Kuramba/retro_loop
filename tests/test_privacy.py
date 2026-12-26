import json
import os
import subprocess
import sys
import time
import unittest

from helpers import FAKE, SCRIPTS, TempCase

import privacy


class Redaction(unittest.TestCase):
    # Split, so that secret scanners do not mistake these for real keys.
    SECRETS = {
        "aws secret": ("aws_secret_access_key = {}", "wJalrFAKEKEYbPxRfiCYEXAMPLE"),
        "aws temporary id": ("id {}", "ASIA" + "ABCDEFGHIJKLMNOP"),
        "stripe": ("key {}", "sk_" + "live_51FAKEFAKEFAKEFAKE"),
        "gitlab": ("use {}", "glpat-" + "FAKEFAKEFAKEFAKEFAKE"),
        "anthropic": ("use {}", "sk-ant-" + "api03-FAKEFAKEFAKE"),
        "short label": ("DB_PASS={}", FAKE),
        "upper case label": ("PASSWORD={}", FAKE),
        "camel case label": ("accessToken: '{}'", FAKE),
        "typed assignment": ('password: str = "{}"', FAKE),
        "quoted with spaces": ('password = "{}"', "correct horse battery"),
        "escaped json": ('{{\\"password\\": \\"{}\\"}}', FAKE),
        "markdown bold": ("**Password:** {}", FAKE),
        "basic auth": ("Authorization: Basic {}", "ZmFrZTpmYWtlZmFrZQ=="),
        "bearer": ("curl -H 'Authorization: Bearer {}'", "abc123def456"),
        "sentence": ("my password is {}", FAKE),
        "mysql flag": ("mysql -u root -p{} db", FAKE),
        "long flag": ("tool --token {}", FAKE),
        "curl user": ("curl -u admin:{} http://x", FAKE),
        "url": ("postgres://admin:{}@host/db", FAKE),
        "url without user": ("redis://:{}@host", FAKE),
        "docker login": ("docker login -u me -p {}", FAKE),
        "xml": ("<password>{}</password>", FAKE),
        "plural": ("passwords: {}", FAKE),
        "code span": ("the password `{}`", FAKE),
        "cookie": ("Set-Cookie: session={}; Path=/", FAKE),
        "email": ("write to {}", "someone@example.com"),
        "slack webhook": ("https://hooks.slack.com/{}", "services/" + "T0FAKE/B0FAKE/FAKEFAKEFAKEFAKE"),
        "telegram": ("https://api.telegram.org/bot{}/getMe", "123456789:" + "AA" + "FAKE" * 8 + "x"),
        "digitalocean": ("use {}", "dop_v1_" + "ab12" * 16),
        "google refresh": ("use {}", "1//0" + "FAKE" * 10),
        "signed link": ("https://x.example/file?a=1&sig={}&b=2", "FAKE%2B" * 5),
        "auth variable": ("NPM_AUTH={}", "FAKE1234FAKE"),
        "redis flag": ("redis-cli -h localhost -a {} ping", FAKE),
        "next line": ("Password:\n{}\nthen log in", "hunter2fake"),
        "url with @ in password": ("https://admin:p@{}@host/db", FAKE),
    }

    def test_secret_values_are_removed(self):
        for name, (template, value) in self.SECRETS.items():
            with self.subTest(name):
                self.assertNotIn(value, privacy.redact(template.format(value)))

    RANDOM = "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9v"
    HEX = "4f9a1c7e0b3d8265" * 2

    def test_random_looking_text_is_removed(self):
        for text in ("ntn_" + self.RANDOM, "lin_api_" + self.RANDOM, "dp.pt." + self.RANDOM, "PMAK-" + self.RANDOM, "x=" + self.RANDOM,
                     "shpat_" + self.HEX, "sbp_" + self.HEX, "dapi" + self.HEX, "SK" + self.HEX, "key-" + self.HEX,
                     "https://discord.com/api/webhooks/123456789012345678/" + self.RANDOM):
            with self.subTest(text[:12]):
                hidden = privacy.redact(f"use {text} now")
                self.assertFalse(self.RANDOM in hidden or self.HEX in hidden, hidden)
                self.assertTrue(hidden.startswith("use ") and hidden.endswith(" now"))

    def test_names_and_ids_are_not_random(self):
        commit = "effad85c1b2a3948576a0b1c2d3e4f5061728394"
        for text in (commit, f"commit-{commit}", f"sha256:{commit}{commit[:24]}", "41551501-6550-41fa-8221-8387e3955a40",
                     "agent-a4f9a1c7e0b3d8265", "agent-aside_question-4f9a1c7e0b3d8265", "toolu_01" + self.RANDOM[:22],
                     "test_user_can_login_with_2_factors_in_2026", "applicationDidFinishLaunchingWithOptions2",
                     "Screenshot-2026-12-26-at-10-11-12-PM", f"assets/{self.RANDOM}/logo", f"{self.RANDOM}.png",
                     "-private-var-folders-ab-c12d3e4f5g678h-T-tmp-Ab1c2dE34"):
            with self.subTest(text):
                self.assertEqual(privacy.redact(text), text)

    def test_label_stays_readable(self):
        self.assertEqual(privacy.redact(f"DB_PASS={FAKE}"), "DB_PASS=__HIDDEN__")

    def test_host_stays_readable_after_a_hidden_login(self):
        """The marker followed by @host looks like an email address."""
        self.assertEqual(privacy.redact(f"postgres://admin:{FAKE}@db.example.com/x"), "postgres://__HIDDEN__@db.example.com/x")

    def test_marker_of_older_versions_is_left_alone(self):
        self.assertFalse(privacy.has_credential("DB_PASS=[REDACTED]"))

    def test_redacting_twice_changes_nothing(self):
        for name, (template, value) in self.SECRETS.items():
            with self.subTest(name):
                once = privacy.redact(template.format(value))
                self.assertEqual(privacy.redact(once), once)

    def test_ordinary_text_is_kept(self):
        for text in ("password: ${DB_PASSWORD}", "password: string", "token: <your-token>", "output_tokens: 1234567",
                     "password is required", "Always run the tests before you commit", "bypass: everything",
                     "Send Authorization: Bearer {token}", "key: process.env.API_KEY", "apiKey: process.env.API_KEY",
                     "a basic understanding", "bearer authentication", "REQUIRE_AUTH=disabled", "_auth: getAuth2Provider()",
                     "password:\nRequired to log in", "token:\n  type: string", "secret:\n  name_v1234:",
                     "redis-cli -h localhost ping", "https://x.example/a?sig=short", "http://localhost:3000/a and b"):
            with self.subTest(text):
                self.assertEqual(privacy.redact(text), text)

    def test_values_under_a_secret_key_are_removed(self):
        for key in ("password", "accessToken", "client_secret", "DB_PASS", "apiKey"):
            with self.subTest(key):
                self.assertEqual(privacy.redact_value({key: "abc"}), {key: "__HIDDEN__"})

    def test_line_numbers_stay_the_same(self):
        key = "-----BEGIN " + "PRIVATE KEY-----\nFAKE\nFAKE\n-----END " + "PRIVATE KEY-----"
        self.assertEqual(privacy.redact(f"a\n{key}\nb").splitlines(), ["a", "__HIDDEN__", "", "", "", "b"])

    def test_email_is_not_a_credential(self):
        self.assertFalse(privacy.has_credential("someone@example.com"))
        self.assertTrue(privacy.has_credential(f"DB_PASS={FAKE}"))

    def test_repetitive_text_is_fast(self):
        """A pattern that rescans the line from every word takes minutes on minified output."""
        for piece in ("a_b-c.", "password", "password: ", "curl ", "mysql ", "docker login ", "redis-cli ", "aB3", "aB3-", "/aB3dE5fG7hJ9kL1mN3pQ5rS7", "_auth=", "password:\n", "?sig=", "://a:b@", "--a", "://a", "cookie: ", "<password>"):
            with self.subTest(piece):
                start = time.monotonic()
                privacy.redact(piece * 10_000)
                self.assertLess(time.monotonic() - start, 1)


class Folder(TempCase):
    def test_new_folder_is_private(self):
        self.assertEqual(self.mode(privacy.private_folder(self.tmp / "a/new")), "0o700")

    def test_access_to_an_existing_folder_does_not_change(self):
        shared = self.tmp / "shared"
        shared.mkdir()
        shared.chmod(0o755)
        self.assertEqual(self.mode(privacy.private_folder(shared)), "0o755")


class Retention(TempCase):
    def setUp(self):
        super().setUp()
        self.runs = self.claude / "retro-loop/runs"
        for run, age in (("old", 40), ("new", 5)):
            for name in ("events.jsonl", "inner/prompts.txt", "report.md", "mine.txt"):
                path = self.write(self.runs / run / name, "x")
                then = time.time() - age * 86400
                os.utime(path, (then, then))

    def left(self):
        return sorted(str(p.relative_to(self.runs)) for p in self.runs.rglob("*") if p.is_file())

    def test_only_old_log_copies_are_deleted(self):
        self.assertEqual(privacy.purge(self.runs, 30), 2)
        self.assertEqual(self.left(), ["new/events.jsonl", "new/inner/prompts.txt", "new/mine.txt", "new/report.md",
                                       "old/mine.txt", "old/report.md"])

    def test_links_are_not_followed(self):
        outside = self.write(self.tmp / "outside/events.jsonl", "x")
        os.utime(outside, (0, 0))
        (self.runs / "old/link").symlink_to(outside.parent)
        privacy.purge(self.runs, 30)
        self.assertTrue(outside.exists())

    def test_period_follows_claude_code(self):
        for text, days in (("{}", 30), ('{"cleanupPeriodDays": 365}', 365), ("{ bad", None)):
            self.write(self.claude / "settings.json", text)
            self.assertEqual(privacy.keep_days(self.claude), days)

    def test_unknown_period_deletes_nothing(self):
        self.assertEqual(privacy.purge(self.runs, None), 0)
        self.assertEqual(len(self.left()), 8)

    def test_only_a_custom_folder_needs_cleaning_by_hand(self):
        self.assertEqual(privacy.cleanup_notice(self.runs / "now", self.runs), "")
        self.assertIn(str(self.tmp / "review"), privacy.cleanup_notice(self.tmp / "review", self.runs))

    def test_command_lines_say_that_a_custom_folder_is_not_cleaned(self):
        env = {**os.environ, "HOME": str(self.tmp / "home")}
        for script in (["scan.py", "--scope"], ["audit.py", "run", "--project"]):
            for out, warns in ((self.tmp / "review", True), (self.runs / "now", False)):
                with self.subTest(script=script[0], warns=warns):
                    done = subprocess.run([sys.executable, "-B", SCRIPTS / script[0], *script[1:], self.project, "--out", out],
                                          env=env, capture_output=True, text=True)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertEqual(bool(json.loads(done.stdout)["cleanup_notice"]), warns)

    def test_command_line_cleans_up_and_reports_it(self):
        self.log((self.project, "s1", "user", "hello there"))
        done = subprocess.run([sys.executable, "-B", SCRIPTS / "scan.py", "--scope", self.project, "--out", self.runs / "now"],
                              env={**os.environ, "HOME": str(self.tmp / "home")}, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["old_log_copies_deleted"], 2)

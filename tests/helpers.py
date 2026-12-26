"""Shared fixtures. Every test works in a temporary folder and never touches ~/.claude."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "skills/retro-loop"
SCRIPTS = SKILL / "scripts"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))

FAKE = "hunter2fake"  # stands for a password in every test


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()
        self.project = self.tmp / "home/work/project"
        self.project.mkdir(parents=True)
        self.claude = self.tmp / "home/.claude"
        self.write(self.claude / "settings.json", "{}")

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def log(self, *rows, name="s1"):
        """Write a transcript. Each row is (cwd, session, type, content)."""
        lines = [json.dumps({"type": kind, "uuid": f"{name}-{n}", "sessionId": session, "cwd": str(cwd),
                             "timestamp": f"2026-12-01T00:00:{n:02}.000Z", "message": {"content": content}})
                 for n, (cwd, session, kind, content) in enumerate(rows)]
        self.write(self.claude / f"projects/p/{name}.jsonl", "\n".join(lines) + "\n")

    def mode(self, path):
        return oct(path.stat().st_mode & 0o777)


def bash(command, call="t1"):
    return [{"type": "tool_use", "id": call, "name": "Bash", "input": {"command": command}}]

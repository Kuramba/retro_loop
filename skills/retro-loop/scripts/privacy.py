"""Keep credentials out of everything the skill writes, and keep what it writes private.

Every script writes through this module, so a new output cannot forget to redact.
Pattern matching cannot find every secret: a short password without a label looks like any other word.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

HIDDEN = "__HIDDEN__"
RUNS = Path(".claude/retro-loop/runs")  # below the home folder
# Copies of logs and rules. report.json and report.md are the user's result, and are kept.
LOG_COPIES = {"events.jsonl", "prompts.txt", "candidates.json", "audit.json", "rules.txt"}
DEFAULT_KEEP_DAYS = 30  # what Claude Code uses for its own logs

LABEL = (r"(?:passwords?|passwd|passphrase|passcode|secret|token|credential|"
         r"(?:api|access|account|private|encryption|signing)[_-]?key|(?<![A-Za-z0-9])(?:pass|pwd))"
         r"(?:[_-]?(?:access|key|value|base|prod|dev|staging|live|test|\d+))*")
# The marker before an @host is not an address: `://__HIDDEN__@host`
EMAIL = re.compile(r"\b(?!__HIDDEN__@)[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+\b")
# The whole match is a credential.
KNOWN_FORMATS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\b(?:sk-[\w-]{12,}|(?:sk|pk|rk)_(?:live|test)_\w{10,}|whsec_\w{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|"
               r"glpat-[\w-]{16,}|npm_\w{30,}|hf_\w{20,}|A[KS]IA[0-9A-Z]{16}|AIza[\w-]{30,}|ya29\.[\w-]{20,}|"
               r"GOCSPX-[\w-]{20,}|do[opr]_v1_[0-9a-f]{40,}|SG\.[\w-]{16,}\.[\w-]{16,}|xox[abeprs]-[\w-]{10,}|xapp-[\w-]{10,})"),
    re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]+"),
    re.compile(r"(?<=hooks\.slack\.com/)(?:services|workflows|triggers)/[\w/-]{10,}"),
    re.compile(r"(?<=/api/webhooks/)\d+/[\w-]{20,}"),  # Discord
    re.compile(r"(?<!\d)\d{8,10}:AA[\w-]{30,}"),  # Telegram bot
    re.compile(r"(?<![\w/])1//0[\w-]{20,}"),  # Google refresh token
    # The password itself may hold an @, so the last one before the host counts.
    re.compile(r"""(?<=://)[^/\s:@]{0,256}:[^/\s@]+(?:@[^/\s@"'`<>,]+)*(?=@)"""),
]
# Only the group `value` is a credential. The rest stays, so that people can see what was there.
LABELLED = re.compile(
    rf"""(?ix)(?P<label>{LABEL})
    [\\"'`*]*  (?:[ \t]*:[ \t]*\w+(?=[ \t]*=))?     # closing quote, type annotation
    [ \t]*(?::=|=>|={{1,3}}|:)\**[ \t]*  [\\"'`]*   # separator, opening quote
    (?P<value>(?<=")[^"\n]{{6,}}|(?<=')[^'\n]{{6,}}|[^\s"'`,\\]{{6,}})""")
IN_CONTEXT = [
    re.compile(r"""(?i)\bauthorization[\\"']*\s*[:=]\s*[\\"']*(?:basic|bearer|digest|token)\s+(?P<value>[^\s"'\\]{6,})"""),
    re.compile(r"(?i)\bbearer\s+(?P<value>(?=\S*\d|\S{20,})[^\s\"',\\]{6,})"),
    re.compile(r"""(?i)--(?:[\w-]{0,40}-)?(?:password|passwd|pass|token|secret|api-?key)[ =]+["']?(?P<value>[^\s"']{4,})"""),
    # {0,200}: without a limit, each `curl` in a long line would search the rest of that line
    re.compile(r"""\b(?:mysql\w*|mariadb)\b[^\n|;]{0,200}?\s-p["']?(?P<value>[^\s"'|;]{4,})"""),
    re.compile(r"""\bdocker\s+login\b[^\n|;]{0,200}?\s-p[ =]*["']?(?P<value>[^\s"'|;]{4,})"""),
    re.compile(r"""\bsshpass\s+-p\s*["']?(?P<value>[^\s"']+)"""),
    re.compile(r"""\bredis-cli\b[^\n|;]{0,200}?\s(?:-a|--pass)[ =]*["']?(?P<value>[^\s"'|;]{4,})"""),
    re.compile(r"""\bcurl\b[^\n|;]{0,200}?\s(?:-u|--user)[ =]*["']?[^\s:"']+:(?P<value>[^\s"']+)"""),
    re.compile(r"(?i)\bcookie[\\\"']*\s*:\s*[\\\"']*(?P<value>[^\s\"'\\=;]+=[^\n\"'\\]+)"),
    re.compile(r"(?i)<(?:password|passwd|secret|token|api-?key)>(?P<value>[^<\n]{4,200})</"),
    re.compile(r"(?i)\b(?:password|passphrase|passcode|secret|token)\s+`(?P<value>(?=[^\s`]*\d)[^\s`]{6,})`"),
    re.compile(r"""(?i)[?&](?:sig|signature|x-(?:amz|goog)-signature)=(?P<value>[^\s&"'`<>#]{16,})"""),
    # NPM_AUTH=...: only with a digit, and not a call such as getAuth2Provider(). {0,100}: see `curl` above
    re.compile(r"""(?i)_auth[\\"']*[ \t]*[=:][ \t]*[\\"']*(?P<value>(?![\w.]{0,100}\()(?=[^\s"'\\]{0,100}\d)[^\s"'\\(){}]{12,})"""),
    # The value alone on the line below its label
    re.compile(r"""(?im)\b(?:password|passphrase|passcode|secret|token|api[ _-]?key)[*"'`]*:\**[ \t]*\r?\n[ \t]*["'`]*"""
               r"""(?P<value>(?=[^\s"'`]*\d)[^\s"'`]{7,}[^\s"'`:])["'`]*[ \t]*\r?$"""),
    # "my password is ...": only with a digit or symbol, or "password is required" would match too
    re.compile(r"""(?i)\b(?:password|passphrase|passcode|secret|token|api[ _-]?key)\s+(?:is|was)\s*:?\s*["'`]*"""
               r"""(?P<value>(?=[^\s"'`]*[\d!@#$%^&*])[^\s"'`]{6,})"""),
]
# Most tokens are long and mix letters and digits at random, whatever service they belong to. Not parts of paths or file names.
LONG_WORD = re.compile(r"(?a)(?<![\w/+-])\w[\w-]{23,}(?![\w/+-]|\.[A-Za-z]\w{0,4}\b)")
RANDOM = 0.35  # share of neighbours that differ in kind: about 0.5 in tokens, below 0.3 in names such as `loginWith2Factors`
# Commits, checksums, UUIDs, and the ids that Claude Code gives to calls, messages and subagents
PLAIN_ID = re.compile(r"(?i)(?:(?:sha\d*|md5|commit|hash)[_-]?)?[0-9a-f-]+|(?:toolu|msg|req|agent)[_-].*|.*[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}.*")
# Values that only stand for a credential.
PLACEHOLDER = re.compile(
    r"(?:__HIDDEN__|\[REDACTED\]).*|\$\{?[A-Z_][A-Z0-9_]*\}?|\$?\{+[\w. ]+\}+|<[\w -]*>?|\*+|x+"
    r"|(?:process\.env|import\.meta\.env)\.\w+|os\.(?:environ|getenv)\S*"
    r"|(?i:string|optional|required|null|none|true|false|undefined|boolean|number|integer)\??")
SECRET_KEY = re.compile(rf"(?i:{LABEL})$")


def is_placeholder(value: str) -> bool:
    return bool(PLACEHOLDER.fullmatch(value) or PLACEHOLDER.fullmatch(value.rstrip(".,;:)")))


def _hide_value(match: re.Match) -> str:
    if is_placeholder(match["value"]):
        return match[0]
    start, end = (position - match.start() for position in match.span("value"))
    return match[0][:start] + HIDDEN + match[0][end:]


def looks_random(word: str) -> bool:
    if PLAIN_ID.fullmatch(word):
        return False
    kinds = ["d" if c.isdigit() else "u" if c.isupper() else "l" for c in word if c.isalnum()]
    changes = sum(a != b for a, b in zip(kinds, kinds[1:]))
    return kinds.count("d") >= 3 and changes >= RANDOM * len(kinds)


def _hide_credentials(text: str) -> str:
    for pattern in KNOWN_FORMATS:
        text = pattern.sub(lambda m: HIDDEN + "\n" * m[0].count("\n"), text)  # line numbers must stay right
    for pattern in (*IN_CONTEXT, LABELLED):
        text = pattern.sub(_hide_value, text)
    return LONG_WORD.sub(lambda m: HIDDEN if looks_random(m[0]) else m[0], text)


def has_credential(text: str) -> bool:
    return _hide_credentials(text) != text


def redact(text: str) -> str:
    """Hide credentials and email addresses."""
    return EMAIL.sub(HIDDEN, _hide_credentials(text))


def redact_value(value: Any, key: str = "") -> Any:
    """Redact inside JSON values, so the result is still valid JSON."""
    if isinstance(value, dict):
        return {k: redact_value(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(v, key) for v in value]
    if isinstance(value, str):
        return HIDDEN if SECRET_KEY.search(key) else redact(value)
    return value


def cut(text: str, limit: int) -> str:
    """Shorten a text, and say so: a silent cut looks like the whole text."""
    return text if len(text) <= limit else f"{text[:limit]} [cut: {len(text) - limit} more characters]"


def private_folder(path: Path) -> Path:
    """Create a folder that only its owner can open. One that exists keeps its access: others may use it."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def write_private(path: Path, text: str) -> None:
    """Write a file that only its owner can read, from the first byte on."""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        os.chmod(path, 0o600)  # the mode above does not apply to a file that existed
        fh.write(text)


def write_json(path: Path, data: Any) -> None:
    write_private(path, json.dumps(redact_value(data), ensure_ascii=False, indent=1))


def keep_days(claude: Path) -> int | None:
    """How long Claude Code keeps logs here. None if the setting cannot be read."""
    path = claude / "settings.json"
    try:
        days = json.loads(path.read_text(encoding="utf-8")).get("cleanupPeriodDays") if path.is_file() else None
    except (ValueError, AttributeError, OSError):
        return None
    return days if isinstance(days, int) and days > 0 else DEFAULT_KEEP_DAYS


def purge(runs: Path, days: int | None) -> int:
    """Delete copies of logs older than `days`, or they would outlive the logs themselves."""
    if days is None:
        return 0
    oldest, deleted = time.time() - days * 86400, 0
    for folder, _, names in os.walk(runs):  # does not follow links
        for path in (Path(folder) / n for n in LOG_COPIES.intersection(names)):
            if path.lstat().st_mtime < oldest:
                path.unlink()
                deleted += 1
    return deleted


def cleanup_notice(out: Path, runs: Path | None = None) -> str:
    """What to tell the user if `purge_old_runs` will never look in this folder."""
    runs, out = (runs or Path.home() / RUNS).resolve(), Path(out).expanduser().resolve()
    if runs in out.parents:
        return ""
    return f"The copies of logs and rules in {out} are not deleted automatically. Delete that folder when you no longer need it."


def purge_old_runs(claude: Path) -> int:
    return purge(Path.home() / RUNS, keep_days(claude))

# report.json

Write only this file. `report.py` checks it and turns it into `report.md` and the formatted `report.html`. Both start with where the data came from, which the script takes from the run: do not write it yourself. In texts, `code`, **bold** and fenced code blocks are shown as such.

```json
{
  "title": "PROJECT: AI instructions and operation",
  "scan_dir": "/abs/path/to/RUN",
  "sources": "both",
  "summary": "Two or three sentences: the main problem, and what to do first.",
  "coverage": "343 prompts from 43 sessions. Only 1 transcript is left, so errors, retries and tokens cannot be judged.",
  "checkpoints": {
    "1-corrections": {"status": "found", "reviewed": "343 prompts"},
    "2-failures": {"status": "insufficient-data", "reviewed": "1 transcript"},
    "3-ignored-instructions": {"status": "clean", "reviewed": "..."},
    "4-missing-instructions": {"status": "...", "reviewed": "..."},
    "5-wasted-effort": {"status": "...", "reviewed": "..."},
    "6-reach": {"status": "...", "reviewed": "..."},
    "7-truth": {"status": "...", "reviewed": "..."},
    "8-conflicts": {"status": "...", "reviewed": "..."},
    "9-clarity": {"status": "...", "reviewed": "..."},
    "10-safety": {"status": "...", "reviewed": "..."}
  },
  "audit": {
    "files": "F1, F9",
    "missing_references": "F4, F5",
    "code_samples": "F3",
    "settings": "F2",
    "secrets": "none: no credentials found",
    "agents_identical_to_user_wide": "F8",
    "skills_and_agents": "F11",
    "repeated_rules": "F10",
    "conflicts": "F6, F7"
  },
  "themes": {
    "loading_rules": [],
    "repeated_guidance": [],
    "asking_for_verification": ["history:12", "SESSION_FILE:88"],
    "still_broken": [],
    "friction": []
  },
  "findings": [{
    "id": "F1",
    "checkpoint": "7-truth",
    "category": "outdated",
    "title": "The migration rule names a tool that was replaced",
    "severity": "high",
    "confidence": "high",
    "impact": "What it costs, in one or two sentences, with numbers.",
    "evidence": [
      {"ref": "history:12", "quote": "we moved to alembic last month"},
      {"file": "/abs/path/CLAUDE.md", "quote": "Run migrations with yoyo"}
    ],
    "refs": ["history:12", "SESSION_FILE:88"],
    "root_cause": "Why it happens. Start with 'Likely' if inferred.",
    "remedy": "edit-rule",
    "fix": "The exact wording, file or command.",
    "places": ["CLAUDE.md:14", "docs/database.md:3"],
    "disproof": "Searched all rules for yoyo and alembic: two places, both old. alembic.ini exists."
  }],
  "not_findings": ["Compile errors: 4 reports in June, none since."],
  "questions": ["Is the plugin off for good?"]
}
```

- `sources`: what the user chose: `logs` (checkpoints 1 to 5 and `themes`), `instructions` (6 to 10 and `audit`) or `both`. Leave out the parts that do not belong to the choice.
- `status`: `found`, `clean` or `insufficient-data`. Use `found` exactly when a finding names that checkpoint.
- `category`: choose by what is wrong, not by where you found it: `exposed`, `conflict` (two instructions cannot both be followed), `not-used` (a skill, agent or tool should have run and did not), `not-loaded` (a rule file does not reach the AI), `ignored` (the rule was available and not followed), `outdated` (gone, renamed, switched off or wrong), `missing`, `failure`, `waste`, `unclear` (too long, vague or repeated).
- `distinct_from`: `{"F4": "reason"}`, only if the check calls two findings duplicates and they need two different fixes.
- `evidence`: quote a prompt or event by `ref`, copied from `events.jsonl`, or an instruction, record or code file by `file` (absolute path). Quote the source itself: files in RUN, such as `audit.json`, are not accepted. Quote at least one item, and both sides of a conflict. A quote needs 10 characters, unless it is the whole line or message. For a credential, quote only the field name: a report that holds a value is rejected.
- `refs`: every ref that shows the problem. The report counts sessions from it. Each one must exist.
- `places`: for `edit-rule` and `remove-rule`, every `file:line` that states the rule. Each one must exist.
- `disproof`: how you tried to refute the finding. It is not printed in the report.
- `remedy`: `add-rule`, `edit-rule`, `remove-rule`, `hook`, `tooling` (code, settings or files) or `no-change`. The three rule remedies need evidence from 2 sessions; a defect quoted from the rule's own file also counts, except for `add-rule`. `user_requested: true` lifts this if the user asked for the rule.
- `audit` and `themes`: every key is required. Use `[]` for an empty theme.

# retro-loop

**A Claude Code skill that finds what is wrong with your AI instructions, and proves it from your own logs.**

Claude Code already saves your sessions on your machine. retro-loop reads the logs of one project, compares them with its instruction files and code, and writes a report: which rules are false, contradictory, never loaded or ignored, and what you keep having to repeat.

It changes nothing. You get one report, numbered by importance and grouped by kind of problem: conflicts, skills that were silently not used, outdated rules and so on. A problem found in several sources appears once, with the file and line of every place it was found and an exact fix. It comes as a formatted page, `report.html`, and as text, `report.md`. Both start with where the data was collected from.

```
 session logs ──▶ scan.py  ─┐
                            ├─▶ 10 checkpoints ─▶ try to disprove ─▶ report.py ─▶ report.html
 rules + code ──▶ audit.py ─┘                                      (quotes exist?)
```

## What it checks

| How the AI works | The instructions |
|---|---|
| 1. What did you have to repeat or correct? | 6. Do the rules reach the AI? |
| 2. What keeps failing for the same reason? | 7. Is what they say true? |
| 3. Which rules were skipped, and why? | 8. Do they agree with each other? |
| 4. What is rediscovered every session? | 9. Can the AI follow them? |
| 5. Where did effort produce nothing? | 10. Is anything exposed? |

## Install

Needs Python 3 (no packages) and Git. In a Claude Code session, type:

```
/plugin marketplace add Kuramba/retro_loop
/plugin install retro-loop@kuramba
```

Start a new session and run `/retro-loop project_name both`

<details>
<summary>Or install it as a plain skill, without the plugin</summary>

```bash
git clone https://github.com/Kuramba/retro_loop
mkdir -p ~/.claude/skills && cp -R retro_loop/skills/retro-loop ~/.claude/skills/
```

</details>

## Use

```
/retro-loop project_name both
```

- **`project_name`:** the name of the project's folder, or its path.
- **`both`:** review the logs and the instructions (recommended). Use `logs` or `instructions` to review only one. Logs show what goes wrong; instructions usually explain why.

Leave them out, and `/retro-loop` asks you for both. If another command is already called `/retro-loop`, use `/retro-loop:retro-loop`.

Claude Code deletes transcripts after 30 days by default, and then only your prompts are left. To give the skill more to work with, set `cleanupPeriodDays` in `~/.claude/settings.json`.

## Privacy

- The scripts read files locally and upload nothing. **What Claude reads during a review does go to your model provider**, as in any session.
- Common secret formats, and long random-looking text, are redacted in everything the scripts write, and a report that holds one is rejected. Redaction is pattern matching: a short password without a label looks like any other word, and a harmless id can be hidden by mistake. Do not publish run folders.
- Runs are kept in `~/.claude/retro-loop/runs`, readable only by you. Copies of logs and rules are deleted at the next review once they are older than `cleanupPeriodDays` (30 days by default). Your reports are kept. In a folder that you choose yourself nothing is deleted, so remove the copies when you are done.
## Limits

- Findings can still be wrong. The script checks that quotes and references exist, not that they prove the finding. Read the evidence before you apply a fix.
- Git worktrees outside the project's folder are not included.
- The transcript format is internal to Claude Code and may change. Built against version 2.1.358.
- It reads Claude Code logs only. Rule files for Copilot and Cursor are checked, but not their history.
- Whether a skill was silently not used can only be judged from sessions whose full transcript still exists.
- Tested on multiple projects, on macOS. The automated tests pass on macOS with Python 3.9 and 3.13. Linux is untested, and Windows is not supported.

## License

Free for everyone to use, change and share, also commercially, under the [MIT license](LICENSE).

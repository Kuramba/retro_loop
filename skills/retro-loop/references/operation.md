# Reviewing how the AI works

Claude Code deletes transcripts after 30 days by default. For older sessions only the prompts are left (refs `history:LINE`). They support checkpoints 1 and 3. If fewer than 5 sessions have transcripts, mark 2, 4 and 5 `insufficient-data`, say so in `coverage`, and mention `cleanupPeriodDays`.

## Sort the prompts first

Read `prompts.txt` from top to bottom, in any language. Put the ref of every matching prompt under a theme. The report counts sessions from these lists, so make them complete.

| Theme | The user... |
|---|---|
| `loading_rules` | tells the AI to read its instructions, or asks if it did |
| `repeated_guidance` | points to a source, component, pattern or preference that a rule already covers, or that they gave before |
| `asking_for_verification` | asks whether something was checked, tested, kept or finished, or asks to check again. Asking whether the rules were read is `loading_rules` |
| `still_broken` | reports that work the AI just delivered is wrong, does not build or misses the request. A product bug with no link to recent AI work does not count, nor does a pasted log without a complaint |
| `friction` | complains about speed, permissions, tools or settings, or repeats a task in a new session |

A new request, a change of mind, or an answer to the AI's question belongs to no theme. If prompts repeat something else, such as a wish about answers or style, treat it the same way.

Then look at each theme with refs from 2 or more sessions. Each one is a finding, or a line in `not_findings` that says why not. Within `repeated_guidance`, split by subject: two subjects are two findings.

**Logs only?** You have no rules to compare with, so skip `audit.py` and `rules.txt`. Mark `3-ignored-instructions` `insufficient-data`, unless a prompt or event itself states the rule.

## 1-corrections: what did the user have to repeat, correct or stop?

The strongest signal: the user has already said what they wanted.

- **Detect:** the themes above, `declined_calls`, and prompts containing "[Request interrupted". With a transcript, read the reply before the prompt in `events.jsonl`. It is a correction if it rejects, narrows, undoes or repeats something about delivered work.
- **Confirm:** group by the underlying preference, not the wording. A decline without a stated reason is a question for the user.
- **Cause:** search the rules first (`audit.py where`). No rule covers it: unknown preference. A rule covers it: checkpoint 3. A careful person could have read the request the same way: ambiguous.
- **Do:** `add-rule` in the user's own terms, after 2 sessions, or after one if they said "always", "never" or "from now on" (`user_requested: true`, quoted). Personal taste belongs in the user's own file, not a shared one.

## 2-failures: which actions keep failing for the same reason?

- **Detect:** `groups`, by number of sessions rather than count: 20 failures in one session may be one bad afternoon. Groups come from the text of the error, so merge those with one cause, and split one that holds two. Read what came **next** in the session: the step that finally worked is usually the fix.
- **Confirm:** a failing test in test-first work, `grep` finding nothing, or a probe is expected. Read the output, not only the exit code.
- **Cause:** ask "why" until you can change the answer: wrong assumption about the environment, wrong order, misused tool, or something really broken.
- **Do:** `add-rule` with the correct command. Broken or flaky tool: `tooling`, because a rule that works around a bug hides it. Must always be blocked: `hook`. One cheap step to recover: usually `no-change`.

## 3-ignored-instructions: which rules were not followed, and why?

- **Detect:** for each rule you find in `rules.txt` that leaves a trace (a command, a file, a phrase, a code pattern), name its trigger and its trace. Search `events.jsonl` and `tool_calls_by_session` for both. Report `followed / triggered`, never `followed / all sessions`. List the rest as "cannot be checked from logs".
- **Confirm:** did the rule exist then (`modified` in `audit.json`, version control)? Was it loaded? Did the user override it?
- **Cause and what to do:**

| Cause | Do |
|---|---|
| Vague, or never says *when* | `edit-rule` with a trigger and an exact action |
| Contradicted, or impossible here | `edit-rule` or `remove-rule`; ask the user which side is right |
| Buried in a long file | Shorten the file, or move the rule to where it applies |
| The approved component or function cannot do what the task needs | `tooling`: change the code, or name the exception. Open it and check |
| Clear, but still skipped | `hook`. A second copy or capitals do not make a rule stronger |

**Rules about code** leave a trace even when transcripts are gone. Take the rules the user cared about most and compare the code before each rule with the code now:

```bash
python3 "$S/audit.py" trend --project PROJECT --pattern '\bconsole\.log\(' --since DATE_OF_THE_RULE --path src
```

Say "keeps growing" only if `trend` is `up`. The count includes the definition of a component itself.

**Skills, agents and tools that were silently not used** (category `not-used`). Compare `used_in_sessions` in `candidates.json` with `skills_and_agents` in `audit.json`:

| Sign | Meaning |
|---|---|
| A rule names it, its moment came, and it never ran | Not used, although required |
| Its description fits what the user asked, and it never ran | It did not trigger. Compare the description with the user's words |
| The user keeps typing `/name` (`typed_by_user`, ignore built-in commands) | It does not start by itself |
| The AI said it used it, but no call exists | Quote the claim and name the missing call |

Only sessions with a transcript can show that something did **not** run. Give the number of sessions where its moment came. It is not a finding if `only_the_user_can_start_it` is true, the task was too small for it, or the AI said why it skipped it.

## 4-missing-instructions: what is rediscovered in every session?

- **Detect:** `repeated_reads`, `repeated_commands` (without `| tail` and the like), the same opening search in several sessions, and facts the **user** supplies again and again.
- **Confirm** all four: needed in most sessions; not written in any instruction file; stable for months; more than one quick call to find.
- **Do:** `add-rule` with a pointer ("Ports are defined in `config/ports.yaml`"), never a copy of the value, which goes stale. For a decision, add its reason. Found in one call: `no-change`, but list it in `not_findings`. Long, or for some tasks only: a skill or a path-limited rule.

## 5-wasted-effort: where did effort produce nothing?

- **Detect:** `identical_calls`; sessions above twice `median_output_tokens`; the same goal tried 3 or more times in slightly different ways.
- **Confirm:** long is not wasteful, and re-running tests after a change is right. Name the point where a careful engineer would have stopped. If you cannot, it is not a finding.
- **Do:** most waste is caused by a failure or a missing fact, so file it under 2 or 4 and mention the cost there. Otherwise `add-rule`: one wait with a time limit for polling, a stop condition for guessing ("after two failed attempts, find new evidence"), the exact decision to ask about for a late question.

## The AI's own records

Lesson, plan and state files show what the AI believed. Compare them with each other and with the prompts: tasks marked done while another file says in progress, "not tested" notes nobody followed up, lessons recorded again after the same mistake. Before you say what came first, put both timestamps in one time zone: refs are in UTC, and records may use local time.

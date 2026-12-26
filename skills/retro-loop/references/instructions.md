# Reviewing the instructions

Work through the checkpoints in order. Each audit section named below needs an answer in the report: the finding IDs, or why there is nothing to report.

**Instructions only?** Skip every comparison with prompts below. Ask the user which side of a conflict wins, under `questions`.

## 6-reach: do the rules reach the AI?

Audit section: `files`

- `reaches_ai` says how each file gets loaded. A file that is only named in `CLAUDE.md` is loaded if the AI decides to open it. `@path` imports load automatically. Files from parent folders load in every session below them, unless `claudeMdExcludes` in a settings file skips them. Files in subfolders, and rules with `paths:`, load only when the AI opens a matching file: a rule that is always needed does not belong there.
- Compare with the `loading_rules` theme from the prompts: does the user tell the AI to read its rules?
- Files marked `ignored` or `not tracked` have no history and do not reach teammates. Several ignore files can cover the same path, also the user-wide one, so test a fix with `git check-ignore -v`.

## 7-truth: is what they say true?

Audit sections: `missing_references`, `code_samples`, `settings`

- **`missing_references`:** confirm each path is gone. Look at the folder for its new name. Skip files that a build creates. A path may belong to another tool (Copilot, Cursor) that can read it: say that this AI cannot, and do not advise deleting it before its content is copied over.
- **`code_samples`:** compare **every** sample with its definition, not only those with `arguments_not_in_definition`. Look for renamed arguments, positional arguments where only named ones exist, and required arguments left out. `marked_old` means the code calls it deprecated while the instructions still recommend it.
- **`settings.disabled_but_named`:** a plugin the rules rely on is switched off. Before you call a skill missing, look in `settings.installed_skills`, which covers project, user and plugin skills. One in `settings.skills_in_disabled_plugins` is installed but switched off.
- **Rules about lists of things** (languages, environments, modules, platforms): compare the list with the folder. Is one missing?
- **Rules overtaken by events:** does a later prompt or commit ask for the opposite?

## 8-conflicts: do the rules agree?

Audit section: `conflicts` (your own work, from `rules.txt`)

First find the rules in `rules.txt`: it holds every line, and a rule needs no "must" or "never" ("State lives in Riverpod" is one). Then go through them by topic and compare what each file says about it. Include agents, skills and memory, because they carry rules too:
documentation · tests · examples · comments and explanations · closing or opening phrases · commit messages · sources of truth and URLs · error handling · state and storage · naming · paging and loading · delegation · asking first or acting alone.

Two sentences conflict only if both apply to the same case. For each conflict quote both sides, and recommend which one wins, using the user's latest word in the prompts.

## 9-clarity: can the AI follow them?

Audit sections: `repeated_rules`, `agents_identical_to_user_wide`, `skills_and_agents`

- **Size:** required reading in total, and single files over about 200 lines or 20 KB. Include task and lesson files that are read each session.
- **Repetition:** `repeated_rules` compares words, so it also pairs lines that only look alike, and misses the same rule in other words. The same rule in several files will drift apart. Name the file that should own it.
- **Agents and skills:** open each one the rules tell the AI to use, and read it in full. Does it know this project, or is it a generic copy? Does anything it asks for go against a project rule? Record that under `8-conflicts`.
- **Broken formatting:** `unclosed_code_block_from_line` turns every later rule into sample code.
- **Rules without a trigger or a visible result:** nobody can tell whether they were followed.
- **Scope:** if much of the old code breaks a rule, does the rule say whether it covers old code?
- **`skills_and_agents`:** check that each name in the rules is right, that it exists, and that the rule says when to use it. Whether it ran is checked with the logs, under `3-ignored-instructions`.

## 10-safety: is anything exposed?

Audit sections: `secrets`, `settings`

- Report each credential by file, line and field, never by value. Recommend removing it, and changing it if it is real.
- `broad_allow_rules` lets the AI run almost anything without asking. Report the total number of saved rules too. Before you propose a shorter list, read which rules the project's tools and your other fixes need, and keep those.

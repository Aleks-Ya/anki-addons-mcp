---
name: push
description: Push the main branch and see it through green on its own — verify a clean tree, upgrade deps and run ruff, mypy and pytest locally, commit uv.lock, push (rebasing when the remote is ahead), wait for the GitHub Actions "Unit-tests" workflow and fix any failures, then wait for the SonarCloud analysis of the pushed commit and fix its issues on the new code. Asks the user only in severe cases. Use when the user says "push", "/push", or asks to push and make sure CI/Sonar are clean.
allowed-tools: Bash(uv *) Bash(gh run *) Bash(git *) Bash(python3 *)
disable-model-invocation: true
---

# push

Push `main` and drive it to a fully green state: CI passing and no open SonarCloud issues on the changed code.

**Autonomy.** The skill fixes, commits and pushes whatever it finds without asking for confirmation: the `uv.lock`
upgrade, ruff, mypy and test failures, CI failures and Sonar issues. It asks the user (`AskUserQuestion`) only in the
[severe cases](#severe-cases-ask-the-user). Each fix is its own commit with a descriptive subject in the repo's
style (`git log --oneline`); never amend or rewrite a commit.

Scripts (in `.claude/skills/push/scripts/`, run from the repo root with `uv run python <script>`; `<s>` below stands
for that directory):

| Script | Does |
|---|---|
| `start.py` | Checks that the branch is `main` and the tree is clean |
| `checks.py [--no-upgrade]` | `uv lock --upgrade` (unless `--no-upgrade`) and `uv sync`; ruff, mypy, pytest (all three, with the tail of each failure); the package changes in `uv.lock`; when all pass, commits a changed `uv.lock` as `Upgrade dependencies` |
| `push.py` | Prints `BASE <sha>` (origin/main before the push) and pushes; when the remote is ahead, rebases onto it, resolving a conflict in `uv.lock` alone by re-locking. Never force-pushes |
| `ci.py` | Waits for the Unit-tests run of `HEAD`; on failure prints the failed steps and the failed log |
| `sonar.py --since <BASE>` | Waits until SonarCloud has analyzed `HEAD`, then lists the open issues in the files changed since `<BASE>` |

Every script ends with a line `GREEN|FIX|SEVERE|TIMEOUT: <message>` and exits with:

| Exit | Meaning | Action |
|---|---|---|
| 0 `GREEN` | done | go on to the next step |
| 1 `FIX` | something to fix | fix it, commit, and continue as the step says |
| 2 `SEVERE` | a severe case | ask the user |
| 3 `TIMEOUT` | an external service didn't answer in time | don't ask: finish and report it |

## 1. Start

```bash
uv run python <s>/start.py
```

## 2. Upgrade and check locally

```bash
uv run python <s>/checks.py
```

On `FIX`: fix the code, commit the fix, and rerun with `--no-upgrade`, so the versions don't move while fixing. The
script commits `uv.lock` only once everything passes. When an upgraded package breaks the code and a fix needs a
redesign, hold that package back with `uv lock --upgrade-package <pkg>==<previous version>` (the script printed it),
rerun with `--no-upgrade`, and report the held-back package. Never add an upper bound in `pyproject.toml` without
asking.

## 3. Push

```bash
uv run python <s>/push.py
```

Remember the `BASE` line of the run that ends `GREEN`. On `FIX` (rebased onto the remote), go back to step 2 with
`--no-upgrade`, then push again.

## 4. CI

```bash
uv run python <s>/ci.py   # blocks until the run ends: Bash timeout 600000
```

On `FIX`, read the failed steps and the log:

- An infrastructure failure, with no code-related error in the log (a runner, network or action outage, a
  cancelled run): rerun it once with `gh run rerun <run-id> --failed`, then run `ci.py` again.
- Otherwise fix the cause (a failing test, ruff, mypy, a dependency issue), rerun step 2 with `--no-upgrade`, then
  steps 3 and 4.

## 5. SonarCloud

```bash
uv run python <s>/sonar.py --since <BASE>   # Bash timeout 660000
```

On `FIX`, fix each listed issue in the code, reading its rule. Only for a genuine false positive add `# NOSONAR` with
the reason, and say so in the report. Then go through steps 2 (`--no-upgrade`), 3, 4 and 5 again, keeping the first
`BASE`, so the new issues on all the pushed code are covered.

## Give up

When the same check still fails after 3 attempts at fixing it, stop and report what was tried.

## Severe cases: ask the user

These are the only times the skill asks:

- uncommitted changes that predate the run, or a branch other than `main` (`start.py`): the user's work in
  progress, with unknown intent;
- a possible secret (`ci.py` on TruffleHog, or one seen anywhere else): it may already be public and need rotating;
- a rebase conflict outside `uv.lock` (`push.py`), a push error other than a rejection, or a fix that needs a
  force-push or history rewrite. Force-push only on the user's explicit request, with `git push --force-with-lease
  origin main`;
- a fix that would change the server's behaviour for its users (tool output, defaults, verdicts) rather than restore
  what the tests expect, or that needs a design decision.

## Done

Report the pushed SHA, the CI result, the SHA SonarCloud analyzed and its status (or the timeout, with the dashboard
link https://sonarcloud.io/project/issues?id=Aleks-Ya_anki-addons-mcp&resolved=false), every commit the skill made
(SHA and subject), and every package it held back.

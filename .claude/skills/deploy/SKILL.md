---
name: deploy
description: Deploy a chosen commit (the latest release, main, or any commit) to the Fly.io app that hosts the public MCP server, and see it running — suggest the candidates with their GitHub state, ask which one to deploy, build and deploy exactly that commit with `fly deploy`, wait until the app runs it, and smoke-test the live endpoint on the fly.dev address and on mcp.anki-addons-catalog.com. Use when the user says "deploy", "/deploy", or asks to update/redeploy the hosted server.
allowed-tools: Bash(git *) Bash(uv *) Bash(fly *)
disable-model-invocation: true
---

# deploy

Deploy a commit to the Fly.io app `anki-addons-mcp` (docs/maintaining.md → "Deploy to Fly.io") and prove that the app
runs that commit. The user picks the commit: usually the latest release or the head of `main`, but any commit works,
pushed to GitHub or not. Only commits are deployed, never the working tree. The skill runs no CI or local checks and
does not fix code; `/push` does that. Work through the steps in order; stop and report if a step can't be completed.

- Endpoint: `https://mcp.anki-addons-catalog.com/mcp`, also `https://anki-addons-mcp.fly.dev/mcp`; health `/healthz`
- Config: `fly/production.toml`

Scripts are in `.claude/skills/deploy/scripts/`; run them from the repository root with `uv run python <script>`.

## 1. Preconditions

```bash
uv run python .claude/skills/deploy/scripts/preconditions.py
```

One `PASS`/`FAIL` line per check: `fly`, `login`, `config`, `app`, `committed`.

- Exit 0: continue.
- Exit 1: a Fly check failed. Stop and point the user to what it prints: install the CLI, `! fly auth login`, or
  create the app (docs/maintaining.md → "Deploy to Fly.io").
- Exit 2: uncommitted changes, which would not be deployed. Ask with AskUserQuestion, naming the files, e.g. "These
  changes are not committed and would not be deployed: M src/x.py. Commit them first?". Options, with no default:
  - `Commit and deploy`: `git add -u` (untracked files only if the user names them) and commit on the current
    branch with a message written from the diff in the style of the repository's commits. Run the script again; it
    must exit 0. Don't push.
  - `Deploy without them`: continue; say in the report that they are not deployed.
  - `Stop`.

## 2. Pick the commit

```bash
uv run python .claude/skills/deploy/scripts/candidates.py
```

It prints `local`, `dev` (origin/main), `release` and `deployed` as `<name>: <sha> <version> <pushed|tagged|unpushed>`
(or `none`), then `running: <stage> <sha>`. Ask with AskUserQuestion, with what the app runs in the question, e.g.
"The app runs 0.15.0 (8861878, stopped). Which commit to deploy?", one option per distinct candidate with the version
and short sha as the label and its state in the description:

- `0.16.0 (abc1234)`: the latest release
- `0.17.0.dev0 (e5a1cbb)`: the head of main, not pushed to GitHub

Don't mark a default. Drop `none` candidates and offer a commit once when several names share it. With "Other",
accept any commit.

## 3. Deploy and wait

```bash
uv run python .claude/skills/deploy/scripts/deploy.py <rev>
```

Use a Bash timeout of 600000 ms; if it times out, run it again (it doesn't redeploy a commit the app already got).
It prints `target`, `deployed`, `running` and `plan`. On `push` it builds the commit on Fly's remote builder, then
polls until the app's machine runs it.

- Exit 0: the app runs the commit (`plan: none` means it already did). Continue.
- Exit 3 (`rollback`): the commit would replace newer commits of `main`, which the script lists. Show them and ask
  with AskUserQuestion whether to roll back. Only after a yes, run the same command with `--rollback-ok`.
- Exit 1: `foreign` (the app runs a commit that is on no branch here; never overwrite it), a failed `fly deploy`
  (an authentication error: tell the user to run `! fly auth login`) or an error stage. Stop and report, with the
  logs (below).
- Exit 2: still not running the commit after 15 min. Report the last stage.

## 4. Smoke-test the live endpoint

```bash
uv run python .claude/skills/deploy/scripts/smoke.py <sha>
```

It checks the fly.dev address and the custom domain: `/healthz` must report the version **and the commit** of
`<sha>`, which proves the app runs exactly that commit. MCP `initialize` must report the version, `tools/list` must
list read-only tools, and `search_addons` must return cards. Exit 0 means every check passed. If the deployed commit
added, removed or renamed tools, check that the printed list shows it. A `WARN` for the domain means it has no DNS
record (docs/maintaining.md → "Custom domain"). On a `FAIL`, report it with the logs.

## On Fly.io

- **Sleep:** the app stops when nobody uses it and the next request starts it. Every start loads the latest dataset,
  so the first request takes several seconds. A stopped machine counts as running in the scripts.
- **Downtime:** one machine, so a deploy replaces it; the server is down for a few seconds plus the dataset load.
- **Logs:** `fly logs --app anki-addons-mcp --no-tail`, or the app's **Monitoring** page on fly.io (memory, CPU).

## Done

Report the deployed commit and version (and what the app ran before), the plan, and the smoke-test lines, or the
first step that failed and why. Mention a commit made in step 1. When the commit is not on GitHub, suggest `/push`.

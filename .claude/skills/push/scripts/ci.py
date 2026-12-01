"""Wait for the Unit-tests run of HEAD and report its result, with the failed steps and their log.

Usage: uv run python .claude/skills/push/scripts/ci.py   (blocks until the run ends: Bash timeout 600000 ms)
Exit: 0 green; 1 failed (fix it, or rerun once with `gh run rerun <id> --failed` for an infrastructure outage);
2 the TruffleHog step failed (a possible secret); 3 no run of HEAD appeared within 2 minutes.
"""
import json
import time

from _common import FIX, GREEN, SEVERE, TIMEOUT, WORKFLOW, finish, out, run, tail


def _find_run(sha: str) -> int | None:
    for _ in range(24):
        runs = json.loads(out("gh", "run", "list", "--branch", "main", "--commit", sha, "--workflow", WORKFLOW,
                              "--limit", "1", "--json", "databaseId"))
        if runs:
            return int(runs[0]["databaseId"])
        time.sleep(5)
    return None


def main() -> None:
    sha = out("git", "rev-parse", "HEAD")
    run_id = _find_run(sha)
    if run_id is None:
        finish(TIMEOUT, f"no {WORKFLOW} run for {sha} after 2 minutes")
    print(f"Run {run_id} for {sha}", flush=True)
    run("gh", "run", "watch", str(run_id), "--exit-status", "--interval", "15")

    view = json.loads(out("gh", "run", "view", str(run_id), "--json", "conclusion,url,jobs"))
    print(f"{view['url']}: {view['conclusion']}")
    if view["conclusion"] == "success":
        finish(GREEN, f"CI passed for {sha}")
    failed_steps = [f"{job['name']} / {step['name']}" for job in view["jobs"] for step in job.get("steps", [])
                    if step.get("conclusion") == "failure"]
    print("Failed steps: " + (", ".join(failed_steps) or "none reported (cancelled or infrastructure?)"))
    if any("trufflehog" in step.lower() for step in failed_steps):
        finish(SEVERE, "TruffleHog failed: a possible secret was pushed")
    print("\n## Failed log (tail)")
    print(tail(run("gh", "run", "view", str(run_id), "--log-failed").stdout, 150))
    finish(FIX, f"CI run {run_id} failed")


if __name__ == "__main__":
    main()

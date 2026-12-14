"""Deploy a commit to the Fly.io app and wait until the app runs it.

Usage: uv run python .claude/skills/deploy/scripts/deploy.py <rev> [--rollback-ok]
Run after candidates.py (it fetches origin). Prints the target, what the app was last given and runs, and the plan:
- none: the app already runs <rev>; nothing is deployed (exit 0).
- wait: the app was given <rev> but doesn't run it yet (e.g. a rerun after a timeout); it only waits.
- push: <rev> contains what the app has (or the app has nothing yet); it is deployed.
- rollback: <rev> would replace commits of main or origin/main, which are listed. Deployed only with --rollback-ok,
  which /deploy passes after the user confirms; otherwise exit 3.
- foreign: the app runs a commit that is on neither main nor origin/main (e.g. a deploy from another clone); exit 1,
  never overwritten.
The deploy builds the commit as it is, not the working tree: `git archive` exports it into a temporary directory,
`fly/production.toml` is copied there as fly.toml, and `fly deploy` builds it on Fly's remote builder with the build
arg GIT_SHA=<sha> (for /healthz) and the image label <sha> (the image tag shows which commit a machine runs), as one
machine. Then the script polls the machines every 20 s for up to 15 min.
Exits 0 when the app runs <sha>, 1 on a failed deploy or an error stage, 2 on a timeout, 3 on an unconfirmed rollback.
"""
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from _common import APP, CONFIG, ROOT, git, is_ancestor, ref_sha, status, version_at

INTERVAL_SECONDS = 20
ATTEMPTS = 45


def plan(sha: str, deployed: str | None, running_sha: str | None) -> str:
    if deployed == sha:
        return "none" if running_sha == sha else "wait"
    if deployed is None or is_ancestor(deployed, sha):
        return "push"
    known = any(is_ancestor(deployed, ref) for ref in ("main", "origin/main") if ref_sha(ref))
    return "rollback" if known else "foreign"


def fly_deploy(sha: str) -> int:
    archive = subprocess.run(["git", "archive", "--format=tar", sha], cwd=ROOT, check=True,
                             capture_output=True).stdout
    with tempfile.TemporaryDirectory(prefix="fly-deploy-") as tmp:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(tmp, filter="data")
        shutil.copy(CONFIG, Path(tmp) / "fly.toml")
        print(f"Deploying {sha[:7]} to the Fly.io app {APP}", flush=True)
        return subprocess.run(["fly", "deploy", "--app", APP, "--config", "fly.toml", "--remote-only", "--ha=false",
                               "--build-arg", f"GIT_SHA={sha}", "--image-label", sha], cwd=tmp,
                              check=False).returncode


def wait_running(sha: str) -> int:
    for attempt in range(ATTEMPTS):
        now = status()
        print(time.strftime("%H:%M:%S"), now.stage, now.sha, flush=True)
        if now.state == "running" and now.sha == sha:
            return 0
        if now.state == "error":
            return 1
        if attempt < ATTEMPTS - 1:
            time.sleep(INTERVAL_SECONDS)
    return 2


def main(rev: str, rollback_ok: bool) -> int:
    sha = ref_sha(rev)
    if sha is None:
        print(f"Not a commit: {rev}")
        return 1
    now = status()
    mode = plan(sha, now.deployed, now.sha)
    print(f"target: {sha} {version_at(sha)}")
    print(f"deployed: {now.deployed or 'none'}")
    print(f"running: {now.stage} {now.sha}")
    print(f"plan: {mode}")
    if mode == "none":
        return 0
    if mode == "foreign":
        print(f"The app runs {now.deployed}, which is on neither main nor origin/main: not overwriting it")
        return 1
    if mode == "rollback" and not rollback_ok:
        print("The app would lose:")
        print(git("log", "--oneline", f"{sha}..{now.deployed}"))
        return 3
    if mode != "wait" and fly_deploy(sha) != 0:
        print("fly deploy failed")
        return 1
    return wait_running(sha)


if __name__ == "__main__":
    arguments = [a for a in sys.argv[1:] if a != "--rollback-ok"]
    sys.exit(main(arguments[0], "--rollback-ok" in sys.argv))

"""Print the commits /deploy offers and what the environment's app runs now.

Usage: uv run python .claude/skills/deploy/scripts/candidates.py <production|staging>
Fetches origin first. Prints "<name>: <sha> <version> <pushed|tagged|unpushed>" (or "<name>: none") for
- local: the tip of the local main, which may not be pushed yet;
- dev: the tip of origin/main;
- release: the newest commit on main or origin/main whose __version__ is a plain X.Y.Z (the /release commit);
- deployed: the commit the app was last given, which may not run yet;
then "running: <stage> <sha>", what the app's machines run. pushed: on origin/main; tagged: not there, but a tag on
GitHub points at it (a /release commit before /push).
"""
import re
import sys

from _common import VERSION_FILE, get_env, git, is_ancestor, ref_sha, status, version_at

RELEASE = re.compile(r"\d+\.\d+\.\d+")


def latest_release(*refs: str) -> str | None:
    for sha in git("log", "--format=%H", *refs, "--", VERSION_FILE).splitlines():
        if RELEASE.fullmatch(version_at(sha)):
            return sha
    return None


def push_state(sha: str, tagged: set[str]) -> str:
    return "pushed" if is_ancestor(sha, "origin/main") else "tagged" if sha in tagged else "unpushed"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: candidates.py <production|staging>")
    env = get_env(sys.argv[1])
    git("fetch", "-q", "--tags", "origin")
    refs = [ref for ref in ("main", "origin/main") if ref_sha(ref)]
    tagged = {line.split()[0] for line in git("ls-remote", "--tags", "origin").splitlines()}
    now = status(env.app)
    for name, sha in (("local", ref_sha("main")), ("dev", ref_sha("origin/main")),
                      ("release", latest_release(*refs) if refs else None), ("deployed", now.deployed)):
        print(f"{name}: {sha} {version_at(sha)} {push_state(sha, tagged)}" if sha else f"{name}: none")
    print(f"running: {now.stage} {now.sha}")

"""Push main; when the remote is ahead, rebase onto it (resolving a uv.lock-only conflict by re-locking).

Usage: uv run python .claude/skills/push/scripts/push.py
Prints "BASE <sha>": origin/main before the push, for sonar.py --since. Never force-pushes.
Exit: 0 pushed; 1 rebased onto the remote (rerun checks.py --no-upgrade, then push.py); 2 a rebase conflict outside
uv.lock (the rebase is left stopped) or a push error other than a rejection.
"""
import os

from _common import FIX, GREEN, SEVERE, finish, out, run, tail

REJECTED = ("rejected", "non-fast-forward", "fetch first")


def _conflicts() -> list[str]:
    return out("git", "diff", "--name-only", "--diff-filter=U").splitlines()


def _rebase() -> None:
    result = run("git", "pull", "--rebase", "origin", "main")
    env = {**os.environ, "GIT_EDITOR": "true"}
    while result.returncode:
        conflicts = _conflicts()
        if conflicts != ["uv.lock"]:
            print(tail(result.stdout + result.stderr, 30))
            finish(SEVERE, f"rebase conflict in {conflicts or 'unknown files'}; the rebase is stopped")
        # In a rebase, "ours" is the upstream side: take its lock and upgrade it again.
        for cmd in (("git", "checkout", "--ours", "uv.lock"), ("uv", "lock", "--upgrade"), ("git", "add", "uv.lock")):
            run(*cmd, check=True)
        print("Resolved the uv.lock conflict by re-locking upstream's uv.lock")
        result = run("git", "rebase", "--continue", env=env)
    finish(FIX, f"REBASED onto origin/main, now {out('git', 'rev-parse', '--short', 'HEAD')}: rerun checks.py "
                "--no-upgrade, then push.py")


def main() -> None:
    run("git", "fetch", "-q", "origin", "main", check=True)
    print(f"BASE {out('git', 'rev-parse', 'origin/main')}")
    result = run("git", "push", "origin", "main")
    print(tail(result.stdout + result.stderr, 10))
    if result.returncode == 0:
        finish(GREEN, f"pushed {out('git', 'rev-parse', 'HEAD')}")
    if any(word in result.stderr for word in REJECTED):
        _rebase()
    finish(SEVERE, "the push failed for a reason other than a rejection (auth, network, protection rule)")


if __name__ == "__main__":
    main()

"""Precondition of a push: the branch is main and the tree holds no uncommitted work.

Usage: uv run python .claude/skills/push/scripts/start.py
Exit: 0 ready; 2 not on main, or uncommitted changes that predate the run (the user's work in progress).
"""
from _common import GREEN, SEVERE, finish, out


def main() -> None:
    branch = out("git", "rev-parse", "--abbrev-ref", "HEAD")
    if branch != "main":
        finish(SEVERE, f"the branch is {branch!r}, not 'main'")
    dirty = out("git", "status", "--porcelain")
    if dirty:
        print(dirty)
        finish(SEVERE, "uncommitted changes predate the run: commit them, or stash them and push only HEAD?")
    finish(GREEN, f"on main, clean tree at {out('git', 'rev-parse', '--short', 'HEAD')}")


if __name__ == "__main__":
    main()

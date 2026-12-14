"""Check what /deploy needs: the fly CLI, its login, the app, the config, and a tree with nothing uncommitted.

Usage: uv run python .claude/skills/deploy/scripts/preconditions.py
Prints one "PASS|FAIL <check>: <detail>" line per check. Exits 0 when all pass, 1 when a Fly check fails (stop), and
2 when only uncommitted changes fail: only commits are deployed, so ask whether to commit them first.
"""
import shutil
import sys

from _common import APP, CONFIG, ROOT, fly, git


def fly_checks() -> list[tuple[str, bool, str]]:
    path = shutil.which("fly")
    if path is None:
        return [("fly", False, "the fly CLI is not on the PATH: https://fly.io/docs/flyctl/install/")]
    checks = [("fly", True, path)]
    login = fly("auth", "whoami").returncode == 0
    checks.append(("login", login, "logged in" if login else "run: fly auth login"))
    checks.append(("config", CONFIG.is_file(), str(CONFIG.relative_to(ROOT))))
    if login:
        app = fly("status", "--app", APP).returncode == 0
        checks.append(("app", app, APP if app else f"no app {APP}: see docs/maintaining.md → 'Deploy to Fly.io'"))
    return checks


def main() -> int:
    checks = fly_checks()
    dirty = git("status", "--porcelain")
    for name, ok, detail in [*checks, ("committed", not dirty, ", ".join(dirty.splitlines()) or "clean tree")]:
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
    return 1 if not all(ok for _, ok, _ in checks) else 2 if dirty else 0


if __name__ == "__main__":
    sys.exit(main())

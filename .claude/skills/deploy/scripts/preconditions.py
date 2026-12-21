"""Check what /deploy needs: the fly CLI, its login, the environment's app and config, and a clean tree.

Usage: uv run python .claude/skills/deploy/scripts/preconditions.py <production|staging>
Prints one "PASS|FAIL <check>: <detail>" line per check. Exits 0 when all pass, 1 when a Fly check fails (stop), and
2 when only uncommitted changes fail: only commits are deployed, so ask whether to commit them first.
"""
import shutil
import sys

from _common import ROOT, Env, fly, get_env, git


def fly_checks(env: Env) -> list[tuple[str, bool, str]]:
    path = shutil.which("fly")
    if path is None:
        return [("fly", False, "the fly CLI is not on the PATH: https://fly.io/docs/flyctl/install/")]
    checks = [("fly", True, path)]
    login = fly("auth", "whoami").returncode == 0
    checks.append(("login", login, "logged in" if login else "run: fly auth login"))
    checks.append(("config", env.config.is_file(), str(env.config.relative_to(ROOT))))
    if login:
        app = fly("status", "--app", env.app).returncode == 0
        section = "Staging" if env.name == "staging" else "Deploy to Fly.io"
        checks.append(("app", app, env.app if app else f"no app {env.app}: see docs/maintaining.md → '{section}'"))
    return checks


def main(env: Env) -> int:
    checks = fly_checks(env)
    dirty = git("status", "--porcelain")
    for name, ok, detail in [*checks, ("committed", not dirty, ", ".join(dirty.splitlines()) or "clean tree")]:
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
    return 1 if not all(ok for _, ok, _ in checks) else 2 if dirty else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: preconditions.py <production|staging>")
    sys.exit(main(get_env(sys.argv[1])))

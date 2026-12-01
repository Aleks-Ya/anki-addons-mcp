"""Upgrade the dependencies and run the CI checks locally; commit uv.lock once everything passes.

Usage: uv run python .claude/skills/push/scripts/checks.py [--no-upgrade]
--no-upgrade keeps uv.lock as it is (use it when rerunning after a fix, so versions don't move while fixing).
Exit: 0 all checks pass (uv.lock committed as "Upgrade dependencies" if it differs from HEAD); 1 a check failed.
"""
import argparse
import subprocess
import tomllib

from _common import FIX, GREEN, ROOT, finish, run, tail

CHECKS = {
    "ruff": ("uv", "run", "ruff", "check", "src", "tests"),
    "mypy": ("uv", "run", "mypy"),
    "pytest": ("uv", "run", "pytest", "-q"),
}


def _versions(lock_text: str) -> dict[str, str]:
    return {p["name"]: p.get("version", "?") for p in tomllib.loads(lock_text).get("package", [])}


def _lock_changes() -> list[str]:
    """Package changes of the working uv.lock against HEAD's."""
    head = run("git", "show", "HEAD:uv.lock").stdout
    old, new = _versions(head), _versions((ROOT / "uv.lock").read_text())
    changes = [f"{n} {old[n]} -> {new[n]}" for n in sorted(old.keys() & new.keys()) if old[n] != new[n]]
    changes += [f"{n} added {new[n]}" for n in sorted(new.keys() - old.keys())]
    changes += [f"{n} removed {old[n]}" for n in sorted(old.keys() - new.keys())]
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-upgrade", action="store_true", help="don't run uv lock --upgrade")
    args = parser.parse_args()

    setup = [("uv", "sync")] if args.no_upgrade else [("uv", "lock", "--upgrade"), ("uv", "sync")]
    for cmd in setup:
        result = run(*cmd)
        if result.returncode:
            print(tail(result.stdout + result.stderr, 40))
            finish(FIX, f"{' '.join(cmd)} failed")

    changes = _lock_changes()
    print("## uv.lock vs HEAD")
    print("\n".join(changes) if changes else "no package change")

    failed = []
    for name, cmd in CHECKS.items():
        result = run(*cmd)
        status = "PASS" if result.returncode == 0 else "FAIL"
        print(f"\n## {name}: {status}")
        print(tail(result.stdout + result.stderr, 3 if status == "PASS" else 60))
        if result.returncode:
            failed.append(name)
    if failed:
        finish(FIX, f"{', '.join(failed)} failed: fix the code, commit the fix, rerun with --no-upgrade")

    if run("git", "diff", "--quiet", "HEAD", "--", "uv.lock").returncode:
        subprocess.run(["git", "commit", "-q", "-m", "Upgrade dependencies", "--", "uv.lock"], cwd=ROOT, check=True)
        print(f"\nCommitted uv.lock: {run('git', 'log', '--oneline', '-1').stdout.strip()}")
    finish(GREEN, "ruff, mypy and pytest pass")


if __name__ == "__main__":
    main()

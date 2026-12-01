"""Shared helpers of the push scripts: the repo root, the exit-code protocol and command runners."""
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

ROOT = Path(__file__).resolve().parents[4]
WORKFLOW = "unit-tests.yml"
SONAR_PROJECT = "Aleks-Ya_anki-addons-mcp"
SONAR_DASHBOARD = f"https://sonarcloud.io/project/issues?id={SONAR_PROJECT}&resolved=false"

# The exit-code protocol shared by every script (SKILL.md states it once).
GREEN = 0  # go on
FIX = 1  # something to fix: fix it, commit, rerun
SEVERE = 2  # ask the user
TIMEOUT = 3  # report it, don't ask


def run(*cmd: str, check: bool = False, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a command in the repo root and capture its output."""
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=check, env=env)


def out(*cmd: str) -> str:
    """The stripped stdout of a command that must succeed."""
    return run(*cmd, check=True).stdout.strip()


def tail(text: str, lines: int) -> str:
    return "\n".join(text.rstrip().splitlines()[-lines:])


def finish(code: int, message: str) -> NoReturn:
    label = {GREEN: "GREEN", FIX: "FIX", SEVERE: "SEVERE", TIMEOUT: "TIMEOUT"}[code]
    print(f"\n{label}: {message}", flush=True)
    sys.exit(code)

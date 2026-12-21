"""Shared helpers of the deploy scripts: the Fly.io app, git, and what the app's machines run.

Fly.io is the only host, and this module is the only one that knows it besides `deploy.py`. A deploy labels the
image with the commit (`--image-label <sha>`), so the image tag of a machine is the commit it runs, and passes the
commit as the build arg GIT_SHA, so `/healthz` reports it too.
"""
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

ROOT = Path(__file__).resolve().parents[4]
APP = "anki-addons-mcp"
CONFIG = ROOT / "fly" / "production.toml"
SITE = "https://anki-addons-mcp.fly.dev"
DOMAIN = "https://mcp.anki-addons-catalog.com"
VERSION_FILE = "src/anki_addons_mcp/__init__.py"

SHA = re.compile(r"[0-9a-f]{40}")
# The app is always running, but a machine that stops anyway serves the next request (auto-start), so it counts.
RUNNING = {"started", "stopped", "suspended"}
FAILED = {"failed", "launch_failed", "destroyed", "destroying"}
State = Literal["running", "starting", "error"]


def run(*cmd: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    """Run a command in the repo root and capture its output."""
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False)


def git(*args: str) -> str:
    result = run("git", *args)
    if result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def ref_sha(ref: str) -> str | None:
    """The full sha of a commit, or None when `ref` names no commit."""
    return run("git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").stdout.strip() or None


def is_ancestor(ancestor: str, descendant: str) -> bool:
    return run("git", "merge-base", "--is-ancestor", ancestor, descendant).returncode == 0


def version_at(sha: str) -> str:
    match = re.search(r'__version__ = "([^"]+)"', git("show", f"{sha}:{VERSION_FILE}"))
    return match.group(1) if match else "?"


def fly(*args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return run("fly", *args, timeout=timeout)


def machines() -> list[dict[str, Any]]:
    result = fly("machines", "list", "--app", APP, "--json")
    if result.returncode != 0:
        raise SystemExit(f"fly machines list --app {APP} failed: {result.stderr.strip()}")
    return json.loads(result.stdout or "[]") or []


def tag_sha(tag: str | None) -> str | None:
    """The commit an image tag names; None for a tag that is not a commit."""
    return tag if tag and SHA.fullmatch(tag) else None


def machine_state(machine: dict[str, Any]) -> State:
    state = machine.get("state", "")
    if state in FAILED:
        return "error"
    if state == "started":
        checks = machine.get("checks") or []
        return "running" if all(check.get("status") == "passing" for check in checks) else "starting"
    return "running" if state in RUNNING else "starting"  # created, starting, replacing, updating, ...


@dataclass(frozen=True)
class Status:
    stage: str  # the machine states, as Fly prints them
    sha: str | None  # the commit the machines run, None when none or several
    deployed: str | None  # the commit the machines were last given (their config image), which may not run yet
    state: State
    count: int


def status(listed: list[dict[str, Any]] | None = None) -> Status:
    listed = machines() if listed is None else listed
    if not listed:
        return Status("no machines", None, None, "starting", 0)
    states = [machine_state(m) for m in listed]
    running = {tag_sha((m.get("image_ref") or {}).get("tag")) for m in listed}
    deployed = {tag_sha(((m.get("config") or {}).get("image") or "").rpartition(":")[2]) for m in listed}
    state: State = "error" if "error" in states else "starting" if "starting" in states else "running"
    return Status(", ".join(sorted({str(m.get("state")) for m in listed})),
                  running.pop() if len(running) == 1 else None,
                  deployed.pop() if len(deployed) == 1 else None, state, len(listed))

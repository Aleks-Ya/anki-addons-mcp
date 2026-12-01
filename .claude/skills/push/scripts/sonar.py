"""Wait for SonarCloud to analyze HEAD, then list the open issues in the files changed since a revision.

Usage: uv run python .claude/skills/push/scripts/sonar.py --since <sha>   (Bash timeout 660000 ms)
<sha> is the BASE that push.py printed. A green CI run only uploads the report; SonarCloud processes it later, and
querying before the analysis of HEAD is done returns the previous one.
Exit: 0 no open issue in the changed files; 1 issues to fix; 3 SonarCloud has not analyzed HEAD within 10 minutes.
"""
import argparse
import json
import time
import urllib.parse
import urllib.request
from typing import Any

from _common import FIX, GREEN, SONAR_DASHBOARD, SONAR_PROJECT, TIMEOUT, finish, out

API = "https://sonarcloud.io/api"


def _get(path: str, **params: Any) -> dict[str, Any]:
    with urllib.request.urlopen(f"{API}/{path}?{urllib.parse.urlencode(params)}", timeout=30) as response:
        result: dict[str, Any] = json.load(response)
        return result


def _wait_for(sha: str) -> None:
    for _ in range(40):
        analyses = _get("project_analyses/search", project=SONAR_PROJECT, ps=1).get("analyses", [])
        revision = analyses[0].get("revision") if analyses else None
        print(time.strftime("%H:%M:%S"), revision, flush=True)
        if revision == sha:
            return
        time.sleep(15)
    finish(TIMEOUT, f"SonarCloud has not analyzed {sha}; last seen {revision}. Dashboard: {SONAR_DASHBOARD}")


def _open_issues() -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    page = 1
    while True:
        data = _get("issues/search", componentKeys=SONAR_PROJECT, resolved="false",
                    statuses="OPEN,CONFIRMED,REOPENED", ps=500, p=page)
        issues += data.get("issues", [])
        if page * 500 >= data.get("paging", {}).get("total", 0):
            return issues
        page += 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, help="origin/main before the push (BASE from push.py)")
    args = parser.parse_args()

    sha = out("git", "rev-parse", "HEAD")
    _wait_for(sha)
    changed = set(out("git", "diff", "--name-only", f"{args.since}..HEAD").splitlines())
    issues = _open_issues()
    mine = [i for i in issues if i["component"].removeprefix(f"{SONAR_PROJECT}:") in changed]
    for issue in mine:
        path = issue["component"].removeprefix(f"{SONAR_PROJECT}:")
        print(f"{issue['severity']:<8} {issue['rule']:<20} {path}:{issue.get('line', '?')}  {issue['message']}")
    print(f"\n{len(mine)} open issue(s) in {len(changed)} changed file(s); {len(issues) - len(mine)} elsewhere")
    if mine:
        finish(FIX, "fix the issues above (or mark a genuine false positive # NOSONAR with a reason)")
    finish(GREEN, f"SonarCloud analyzed {sha}: no open issue in the changed files")


if __name__ == "__main__":
    main()

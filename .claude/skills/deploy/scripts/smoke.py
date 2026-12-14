"""Smoke-test the live server after /deploy, on the fly.dev address and on the custom domain.

Usage: uv run python .claude/skills/deploy/scripts/smoke.py <sha>
For each address it checks:
- healthz: /healthz reports the version of <sha> and the commit <sha> itself (the deploy passes it as GIT_SHA), which
  proves the app runs that commit;
- initialize: the MCP server answers with the version of <sha>;
- tools/list: it lists tools, all annotated read-only, and the names are printed;
- search_addons: a search returns addon cards without an error.
The app sleeps when idle, so the first request may wait for it to start and load the dataset. Prints one
"PASS|FAIL <address> <check>: <detail>" line per check (WARN when the custom domain has no DNS record yet) and exits
0 when nothing failed, 1 otherwise.
"""
import json
import socket
import sys
import urllib.error
import urllib.request
from typing import Any

from _common import DOMAIN, SITE, version_at

TIMEOUT_SECONDS = 120
HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
           "MCP-Protocol-Version": "2025-06-18"}


def get(url: str) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
        return response.status, response.read().decode()


def rpc(base: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = urllib.request.Request(f"{base}/mcp", body, HEADERS)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        message: dict[str, Any] = json.loads(response.read())
    if "error" in message:
        raise RuntimeError(f"{method}: {message['error']}")
    result: dict[str, Any] = message["result"]
    return result


def checks(base: str, sha: str, version: str) -> list[tuple[str, bool, str]]:
    results = []
    status, body = get(f"{base}/healthz")
    health = json.loads(body)
    results.append(("healthz", status == 200 and health == {"status": "ok", "version": version, "commit": sha},
                    f"HTTP {status} {health}"))
    init = rpc(base, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "deploy-smoke", "version": "1"}})
    server = init.get("serverInfo", {})
    results.append(("initialize", server.get("version") == version, f"{server.get('name')} {server.get('version')}"))
    tools = rpc(base, "tools/list", {}).get("tools", [])
    writable = [t["name"] for t in tools if not (t.get("annotations") or {}).get("readOnlyHint")]
    results.append(("tools/list", bool(tools) and not writable,
                    f"{len(tools)} tools: {', '.join(sorted(t['name'] for t in tools))}"
                    + (f"; not read-only: {writable}" if writable else "")))
    call = rpc(base, "tools/call", {"name": "search_addons", "arguments": {"query": "image occlusion", "limit": 3}})
    items = (call.get("structuredContent") or {}).get("items") or []
    results.append(("search_addons", not call.get("isError") and bool(items),
                    f"{len(items)} cards: {', '.join(str(i.get('title') or i.get('id')) for i in items)}"
                    if items else json.dumps(call)[:300]))
    return results


def main(sha: str) -> int:
    version = version_at(sha)
    failed = False
    for base in (SITE, DOMAIN):
        try:
            results = checks(base, sha, version)
        except urllib.error.URLError as e:
            no_dns = base == DOMAIN and isinstance(e.reason, socket.gaierror)
            print(f"{'WARN' if no_dns else 'FAIL'} {base}: {e.reason}"
                  + (" (no DNS record yet: docs/maintaining.md → 'Custom domain')" if no_dns else ""))
            failed |= not no_dns
            continue
        except (RuntimeError, ValueError, KeyError, TimeoutError) as e:
            print(f"FAIL {base}: {e}")
            failed = True
            continue
        for name, ok, detail in results:
            print(f"{'PASS' if ok else 'FAIL'} {base} {name}: {detail}")
            failed |= not ok
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

"""Where the server's dataset stands: the adopted version and commit, the followed branch's head, tags and local copies.

Usage: uv run python .claude/skills/update-dataset/scripts/versions.py [--target REV]
"""
import argparse
import json

from _common import (
    DATASET_REPO,
    LOCAL_BUNDLE,
    REPO_ID,
    adopted,
    baseline_revision,
    has_local_tag,
    read_metadata,
    revision_sha,
    section,
    version_tags,
)
from huggingface_hub import HfApi


def _describe(api: HfApi, revision: str) -> dict[str, str]:
    sha = revision_sha(api, revision)
    metadata = read_metadata(sha)
    return {"revision": revision, "sha": sha, **{k: str(v) for k, v in metadata.items()}}


def _major(version: str) -> int:
    return int(version.split(".")[0])


def _branch_sha(api: HfApi, branch: str) -> str | None:
    try:
        return revision_sha(api, branch)
    except Exception:  # noqa: BLE001 - a missing branch is an answer
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", help="Target revision; default: the head of the followed branch, or of the "
                                         "next MAJOR branch when it exists")
    args = parser.parse_args()
    api = HfApi()

    section("Adopted (.claude/skills/update-dataset/adopted.json): the base of every comparison")
    record = adopted()
    base = _describe(api, record["revision"])
    print(json.dumps(base, indent=2))
    if base.get("dataset_version") != record["dataset_version"]:
        print(f"WARNING: adopted.json says dataset_version {record['dataset_version']}, the commit says "
              f"{base.get('dataset_version')}")

    section("Followed branch (hf_revision default in src/anki_addons_mcp/config.py)")
    branch = baseline_revision()
    head = _describe(api, branch)
    print(json.dumps(head, indent=2))
    next_branch = f"v{_major(record['dataset_version']) + 1}"
    next_sha = _branch_sha(api, next_branch)
    print(f"Next MAJOR branch {next_branch}: "
          + (f"EXISTS at {next_sha[:12]}: a MAJOR update, move hf_revision to it" if next_sha else "none"))

    section("Target")
    if args.target:
        target = _describe(api, args.target)
    elif next_sha:
        target = _describe(api, next_branch)
    else:
        target = head
    print(json.dumps(target, indent=2))
    old, new = record["dataset_version"], target.get("dataset_version", "?")
    if target["sha"] == base["sha"]:
        print("The target is the adopted commit: only the coverage audit and the dataset checks can produce work.")
    elif old == new:
        print(f"Same dataset_version {new}: new data only, no schema change expected; the coverage audit and the "
              "dataset checks can still produce work.")
    else:
        kind = "MAJOR (breaking changes expected)" if _major(old) != _major(new) else "MINOR (additive)"
        print(f"dataset_version {old} -> {new}: {kind}")
    print(f"Compare with: --base {base['sha']} --target {target['sha']}")

    section("Version tags on HuggingFace, oldest first (information only; backup-* ignored)")
    for tag in version_tags(api):
        print(f"{tag.name}  dataset_version {tag.dataset_version}")

    section("Dataset repo (read-only)")
    print(f"Path: {DATASET_REPO} ({'present' if DATASET_REPO.is_dir() else 'missing: dataset_docs.py uses gh api'})")
    for label, meta in (("adopted", base), ("target", target)):
        script = meta.get("script_version")
        if script:
            print(f"{label} script tag v{script}: {'local' if has_local_tag(script) else 'not local, use gh api'}")

    section("Local bundle")
    local = LOCAL_BUNDLE / "latest" / "metadata.json"
    if not local.is_file():
        print(f"{local}: missing; live_check.py reads the target from HuggingFace")
    else:
        bundle = json.loads(local.read_text())
        keys = ("dataset_version", "script_version", "report_generation_date")
        same = all(str(bundle.get(k)) == target.get(k) for k in keys)
        print(json.dumps(bundle, indent=2))
        print(f"MATCHES the target: live_check.py --data-dir {LOCAL_BUNDLE}" if same
              else "Differs from the target: live_check.py must read HuggingFace (slow) "
                   "or the bundle is a newer, not yet uploaded build")
    print(f"\nDataset: https://huggingface.co/datasets/{REPO_ID}/tree/{target['sha']}")


if __name__ == "__main__":
    main()

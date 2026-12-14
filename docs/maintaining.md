# Maintainer guide

Deploying, releasing, updating the dataset version and CI. For running and testing the code, see the [Developer guide](development.md).

## Deploy to a HuggingFace Space

Space: https://huggingface.co/spaces/Ya-Alex/anki-addons-mcp

1. Create a Space with the **Docker** SDK.
2. Let git use your HuggingFace login (once per machine; requires `hf auth login`):
   ```bash
   git config --global credential.helper store
   hf auth login --token "$(hf auth token)" --add-to-git-credential
   ```
3. Push this repository to it. The YAML header of `README.md` configures the Space (`sdk: docker`,
   `app_port: 7860`):
   ```bash
   git remote add space https://huggingface.co/spaces/Ya-Alex/anki-addons-mcp
   git push space main
   ```
4. Optionally add an `HF_TOKEN` secret for higher download rate limits.

The endpoint is `https://ya-alex-anki-addons-mcp.hf.space/mcp`. The Space loads the latest snapshot at
startup; its disk is ephemeral, so snapshots are downloaded again after a restart.

Step 3 for an existing Space is automated by the skill `/deploy`: it suggests the latest release and `main`
(those ahead of the Space, with whether they are on GitHub and passed CI), deploys the chosen one (running the
tests locally first when it has no green CI), waits for the rebuild and smoke-tests the endpoint. It only moves
the Space forward and never force-pushes.

## Follow dataset updates

The server reads the dataset at the revision `hf_revision` (`src/anki_addons_mcp/config.py`), by default the branch
`v2`. The dataset publishes these refs (its
[versioning](https://github.com/Aleks-Ya/anki-addons-dataset/blob/main/docs/dataset/versioning.md) and
[changelog](https://github.com/Aleks-Ya/anki-addons-dataset/blob/main/docs/dataset/changelog.md)):

| Revision | Gets |
|---|---|
| `vMAJOR` branch, e.g. `v2` (the default) | every daily update of `latest/`, never a breaking change |
| `main` branch | every daily update of `latest/` and every change, including breaking |
| `vMAJOR.MINOR-<date>` tag, e.g. `v2.0-2026-12-01` | never changes; one per monthly snapshot |

Every `ANKI_MCP_REFRESH_INTERVAL_SECONDS` (hourly) the server checks the branch head, switches to a new one without a
restart and deletes the cached revisions older than the one it replaced. New data and MINOR (additive) dataset
versions reach users without a server release. The cost: a MINOR change is served before the code describes it, e.g.
a new enum value shows up as a plain string. Anyone who needs reproducible results sets a tag in
`ANKI_MCP_HF_REVISION`.

The dataset version the code is adapted to, and the HuggingFace commit it was verified on, are recorded in
`.claude/skills/update-dataset/adopted.json`.

1. Check the dataset version of the branch head against `adopted.json`:
   ```bash
   uv run python -c "import json; from huggingface_hub import hf_hub_download; print(json.load(open(hf_hub_download('Ya-Alex/anki-addons', 'latest/metadata.json', repo_type='dataset', revision='v2')))['dataset_version'])"
   ```
2. A new MINOR: read the dataset changelog since the adopted version, describe the new values and expose the new
   columns, and record the new version and commit in `adopted.json`. `hf_revision` stays.
3. A new MAJOR comes as a new branch (`v3`): adapt the code to the breaking changes, set `hf_revision` and the
   `ANKI_MCP_HF_REVISION` default in [Configuration](configuration.md) to the new branch, and update `adopted.json`.
4. Run the tests, then start the server and check that the log shows the commit and that `list_snapshots` lists the
   newest snapshot:
   ```bash
   uv run anki-addons-mcp --transport http --port 8000
   ```
5. [Release a new version](#release-a-new-version) and [deploy](#deploy-to-a-huggingface-space) it. A MINOR
   adaptation only improves descriptions, so it can wait for the next release.

Steps 1–4 are automated by the skill `/update-dataset`. Its scripts compare the adopted commit with the branch head
(changelog, docs, real Parquet schemas and values), list the dataset columns the server doesn't read yet, check the
dataset for inconsistencies and run every tool against the real data. The skill negotiates a modification plan
before it edits anything, and it writes what must change in the dataset itself as a ready-to-paste AI prompt for the
dataset repo.

## Release a new version

The version lives in `src/anki_addons_mcp/__init__.py` (`__version__`) and is bumped with
[bump-my-version](https://github.com/callowayproject/bump-my-version) (`.bumpversion.toml`). Development
versions carry the `.dev0` suffix; each bump makes a commit and needs a clean working tree.
Step 1 is automated by the skill `/push`, steps 2–8 by the skill `/release`.

1. Push `main` and wait for a green [Unit-tests](#continuous-integration) run and a clean SonarCloud report
2. Show the next versions: `uv run bump-my-version show-bump`
3. Switch the dev version to a release and tag it (`0.1.0.dev0` -> `0.1.0`, tag `v0.1.0`):
   `uv run bump-my-version bump release --tag`
4. Switch the release to the next dev version (`0.1.0` -> `0.2.0.dev0`): `uv run bump-my-version bump minor`
5. Push the branch and tags: `git push origin HEAD --tags`
6. Create a GitHub release from the tag: `gh release create v0.1.0 --title v0.1.0 --generate-notes`
7. Wait for the publish workflow: https://github.com/Aleks-Ya/anki-addons-mcp/actions
8. Verify the release: `uvx --refresh anki-addons-mcp@0.1.0 --version`

## Publish to PyPI
PyPI package: https://pypi.org/project/anki-addons-mcp

Publishing is automated: creating a GitHub release runs `.github/workflows/publish.yml`
(PyPI Trusted Publishing, no API tokens). The PyPI description is generated from `README.md` by
[hatch-fancy-pypi-readme](https://github.com/hynek/hatch-fancy-pypi-readme): it skips the HuggingFace
Space header and turns relative links into GitHub links.

One-time setup on [pypi.org](https://pypi.org/manage/project/anki-addons-mcp/settings/publishing/): add a
Trusted Publisher pointing at repo `Aleks-Ya/anki-addons-mcp`, workflow `publish.yml`, environment `pypi`.

Manual build/publish (fallback):
```bash
rm -rf dist && uv build                 # creates dist/*.whl and dist/*.tar.gz
uvx twine check --strict dist/*
uv publish                              # requires a PyPI API token (UV_PUBLISH_TOKEN)
```

A version can be uploaded to PyPI only once. To try an upload first, publish to TestPyPI (a separate
account and token): `uv publish --publish-url https://test.pypi.org/legacy/`.

## Continuous integration
`.github/workflows/unit-tests.yml` runs on every push and pull request to `main`: TruffleHog secret scan,
`uv sync --locked` (a stale `uv.lock` fails the build), ruff, mypy, pytest with coverage, and a SonarCloud
scan (`sonar-project.properties`).

- Actions: https://github.com/Aleks-Ya/anki-addons-mcp/actions
- SonarCloud: https://sonarcloud.io/summary/overall?id=Aleks-Ya_anki-addons-mcp&branch=main

One-time setup: import the repository into the `aleks-ya` organization on [SonarCloud](https://sonarcloud.io),
switch its analysis method to CI-based (turn off Automatic Analysis), and add the `SONAR_TOKEN` repository
secret on GitHub.

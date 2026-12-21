# Maintainer guide

Deploying, releasing, updating the dataset version and CI. For running and testing the code, see the [Developer guide](development.md).

## Deploy to Fly.io

The public server runs on the Fly.io app `anki-addons-mcp`, configured by `fly/production.toml`: one
`shared-cpu-1x` machine with 1 GB in `iad` (Ashburn), 512 MB of swap and no volume. It reads the dataset from the HF
Hub like any other instance. The endpoint is `https://mcp.anki-addons-catalog.com/mcp`, also reachable at
`https://anki-addons-mcp.fly.dev/mcp`. `/healthz` reports the version and the commit the image was built from.

Deploy with the skill `/deploy` (`/deploy staging` first, then `/deploy production`; without an argument it asks
which [environment](#staging)). It suggests the latest release and the head of `main` (any commit can be chosen),
exports the commit with `git archive`, and runs `fly deploy` there on Fly's remote builder with the environment's
config, the build arg `GIT_SHA` and the commit as the image label. Then it waits until the machine runs that commit
and smoke-tests the addresses. A rollback of production to an older commit needs a confirmation. There is no
`fly.toml` in the repository root, so a plain `fly deploy` stops.

How the app behaves:
- **Always running:** `auto_stop_machines = "off"` and `min_machines_running = 1`, so the one machine never
  sleeps. The server checks for a new dataset revision hourly, as everywhere. A deploy or restart downloads the
  latest snapshot into the HF cache on the ephemeral rootfs and loads it (measured: the machine starts in 1 s, the
  server in 3 s, and the dataset loads in 6 s). `auto_start_machines = true` starts the machine again if it ever
  stops.
- **Memory** (RSS measured in the image on 1 CPU, 2026-12-14): 280 MB after start, about 440 MB under a heavy
  workload, about 600 MB with the tables of all 20 snapshots loaded. The peak is a refresh, which loads the new
  daily dataset while the old one is still in memory: about 625 MB after a normal workload, 790 MB at worst. Hence
  1 GB, with swap as a safety net. Each monthly snapshot adds about 17 MB to the worst case. Check the app's
  **Monitoring** page on fly.io when it grows.
- **Scanners:** bots probe every public hostname (e.g. `/v1/mcp`, `/.env`) now and then. They get 404s.
- **Logs:** `fly logs --app anki-addons-mcp --no-tail`, or the **Monitoring** page.
- **Usage:** every initialize, tool call, resource read and prompt get logs one `anki_addons_mcp.usage` line, e.g.
  `usage method=tools/call name=search_addons client=claude-ai/1.0 ua="…" status=ok ms=84`. `client` is the
  client's name and version, or `unknown` when an older-protocol request doesn't carry it (the `initialize` line
  before it does); `status` is `ok`, `tool_error` or `error`. Arguments are never logged. Search for
  `anki_addons_mcp.usage` in the app's log search (Grafana, from the **Monitoring** page), which keeps 7 days, so
  look at it weekly; `fly logs` shows only the latest lines.
- **Cost:** about $6.70 a month for the always-running machine (shared-cpu-1x, 1 GB), plus $0.02/GB of outbound
  traffic. The certificate (one of the org's first 10) and the shared IPv4 and IPv6 addresses are free.

To create the app again:

1. Install the [`fly` CLI](https://fly.io/docs/flyctl/install/) and log in with `fly auth login`.
2. Create the app: `fly apps create anki-addons-mcp`.
3. Optionally set a read-only HF token for higher download rate limits (Fly's outbound IPs are shared). `--stage`
   applies it with the next deploy: `fly secrets set --stage --app anki-addons-mcp HF_TOKEN=…`
4. Deploy with `/deploy production`.
5. Set up the custom domain (below).

### Custom domain (mcp.anki-addons-catalog.com)

The DNS of `anki-addons-catalog.com` is in Cloudflare. Fly's certificate is validated by a DNS challenge, so it is
issued before any traffic goes to the app.

1. Add the certificate: `fly certs add mcp.anki-addons-catalog.com --app anki-addons-mcp`. Then get the records
   with `fly certs setup mcp.anki-addons-catalog.com --app anki-addons-mcp`.
2. In the Cloudflare dashboard → **DNS**, add each record as a **new** record (**Add record**, never by editing an
   existing row), with the proxy status **DNS only** (grey cloud) so that Fly terminates TLS:
   - `CNAME _acme-challenge.mcp` → `mcp.anki-addons-catalog.com.x218l0k.flydns.net` (the certificate's DNS
     challenge; keep it, Fly renews through it)
   - `CNAME mcp` → `x218l0k.anki-addons-mcp.fly.dev` (the app)

   The `_fly-ownership` TXT record that `fly certs setup` also lists is not needed: the app has an IPv6 address and
   the records are not proxied. A CNAME instead of the A/AAAA records keeps the record valid if Fly changes the app's
   addresses.
3. Wait until `fly certs check mcp.anki-addons-catalog.com --app anki-addons-mcp` says "Issued", then check
   `https://mcp.anki-addons-catalog.com/healthz`. `/deploy` smoke-tests the domain too.

A future move to another host only changes the `CNAME mcp` record, not the address users registered.

### Staging

The app `anki-addons-mcp-staging` (`https://anki-addons-mcp-staging.fly.dev/mcp`, `fly/staging.toml`) runs any commit
before it goes to production. Deploy to it with `/deploy staging`. It has the same machine, so it tests the same
memory. It differs from production:

- **Sleep:** `auto_stop_machines = "stop"` and `min_machines_running = 0`. Fly's proxy stops the machine a few
  minutes after the last request, and the next request starts it. Every start loads the latest dataset, so the first
  request after a pause takes about 10 seconds longer (the machine starts in 1 s, the server in 3 s, and the dataset
  loads in 6 s). "suspend" is not used: a resumed machine would serve its old dataset until the hourly check.
- **No custom domain**, and `/deploy` deploys a rollback or a commit from another clone without asking.
- **Cost:** per second while running, $0.15/GB-month of rootfs while stopped (about $0.10 a month when nobody uses
  it), so well under $1 a month for occasional tests.

To create it again: `fly apps create anki-addons-mcp-staging`, optionally
`fly secrets set --stage --app anki-addons-mcp-staging HF_TOKEN=…`, then `/deploy staging`.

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
5. [Release a new version](#release-a-new-version) and [deploy](#deploy-to-flyio) it (`/deploy staging`, then
   `/deploy production`). A MINOR adaptation only improves descriptions, so it can wait for the next release.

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
   `uv run bump-my-version bump --new-version 0.1.0 --tag`. `--new-version` also makes a patch release below the
   dev version, e.g. `0.17.0.dev0` -> `0.16.1`.
4. Switch the release to the next dev version (`0.1.0` -> `0.2.0.dev0`): `uv run bump-my-version bump minor`
5. Push the branch and tags: `git push origin HEAD --tags`
6. Create a GitHub release from the tag: `gh release create v0.1.0 --title v0.1.0 --generate-notes`
7. Wait for the publish workflow (PyPI, then the [MCP Registry](#publish-to-the-mcp-registry)):
   https://github.com/Aleks-Ya/anki-addons-mcp/actions
8. Verify the release: `uvx --refresh anki-addons-mcp@0.1.0 --version`, and that the registry lists `0.1.0` as the
   latest version (see [Publish to the MCP Registry](#publish-to-the-mcp-registry))

## Publish to PyPI
PyPI package: https://pypi.org/project/anki-addons-mcp

Publishing is automated: creating a GitHub release runs `.github/workflows/publish.yml`
(PyPI Trusted Publishing, no API tokens). The PyPI description is generated from `README.md` by
[hatch-fancy-pypi-readme](https://github.com/hynek/hatch-fancy-pypi-readme), which turns relative links into
GitHub links.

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

## Publish to the MCP Registry
Registry entry: `io.github.Aleks-Ya/anki-addons-mcp` on the [MCP Registry](https://registry.modelcontextprotocol.io)
(in preview, so breaking changes or data resets may happen). It lists the PyPI package (run with `uvx`, STDIO) and
the hosted server (`https://mcp.anki-addons-catalog.com/mcp`, Streamable HTTP). The registry stores only metadata:
`server.json` in the repository root ([format](https://modelcontextprotocol.io/registry/quickstart)).

Publishing is automated: after the PyPI upload, the job `mcp-registry` of `.github/workflows/publish.yml` checks
that both versions in `server.json` equal the tag, waits until the version is on PyPI, downloads `mcp-publisher`
(pinned in `MCP_PUBLISHER_VERSION`, verified with cosign), logs in with GitHub OIDC and publishes `server.json`. No
secrets are needed: OIDC proves the `io.github.Aleks-Ya` namespace. If the job fails, fix the cause and re-run
only that job; the PyPI upload is not repeated.

- **Ownership:** the registry accepts the PyPI package only if its description contains the line
  `<!-- mcp-name: io.github.Aleks-Ya/anki-addons-mcp -->`, which is at the top of `README.md`. Keep it there.
- **Versions:** bump-my-version updates both versions in `server.json` (`.bumpversion.toml`), so they always equal
  `__version__`. A published version and its metadata can never change, and the name can't be changed at all. To
  change only the metadata (e.g. the description), publish a prerelease of the same package version, e.g.
  `0.17.0-1` with the package version `0.17.0`; note that it sorts before `0.17.0`.
- **Limits:** `description` is at most 100 characters, `title` at most 100.
- **Check:** `curl -s "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.Aleks-Ya/anki-addons-mcp"`
  shows the versions; `_meta."io.modelcontextprotocol.registry/official".isLatest` marks the latest one.

Manual publish (fallback), with [mcp-publisher](https://github.com/modelcontextprotocol/registry/releases) and a
`server.json` of a version already on PyPI:
```bash
mcp-publisher validate                  # checks server.json
mcp-publisher login github              # device flow in the browser
mcp-publisher publish
```

Take a version down (it stays stored and can be set `active` again):
`mcp-publisher status --status deleted --message "<reason>" io.github.Aleks-Ya/anki-addons-mcp <version>`.

## Continuous integration
`.github/workflows/unit-tests.yml` runs on every push and pull request to `main`: TruffleHog secret scan,
`uv sync --locked` (a stale `uv.lock` fails the build), ruff, mypy, pytest with coverage, and a SonarCloud
scan (`sonar-project.properties`).

- Actions: https://github.com/Aleks-Ya/anki-addons-mcp/actions
- SonarCloud: https://sonarcloud.io/summary/overall?id=Aleks-Ya_anki-addons-mcp&branch=main

One-time setup: import the repository into the `aleks-ya` organization on [SonarCloud](https://sonarcloud.io),
switch its analysis method to CI-based (turn off Automatic Analysis), and add the `SONAR_TOKEN` repository
secret on GitHub.

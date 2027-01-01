# Configuration

The server reads environment variables with the prefix `ANKI_MCP_`, also from a `.env` file in the working
directory. CLI flags override environment variables; `uvx anki-addons-mcp --help` lists them.

| Variable | CLI flag | Default | Meaning |
|---|---|---|---|
| `ANKI_MCP_TRANSPORT` | `--transport` | `stdio` | `stdio` or `http` |
| `ANKI_MCP_HOST` / `ANKI_MCP_PORT` / `ANKI_MCP_PATH` | `--host` / `--port` / `--path` | `127.0.0.1` / `8000` / `/mcp` | HTTP binding |
| `ANKI_MCP_ALLOWED_HOSTS` | | `[]` | JSON list of Host headers to allow (enables DNS-rebinding protection) |
| `ANKI_MCP_BACKEND` | `--backend` | `hf_parquet` | `hf_parquet` (HuggingFace Hub) or `local_parquet` (a local copy) |
| `ANKI_MCP_HF_REPO_ID` / `ANKI_MCP_HF_REVISION` | `--hf-revision` | `Ya-Alex/anki-addons` / `v3` | Dataset to serve; the revision is any git ref: the `v3` branch (daily updates, no breaking changes), `main` (may break), a version tag such as `v3.0-2027-01-01` or a commit SHA for reproducible results; it must hold dataset version 3.0 or newer (see [Follow dataset updates](maintaining.md#follow-dataset-updates)) |
| `ANKI_MCP_DATA_DIR` | `--data-dir` | | Dataset directory for `local_parquet` (`latest/`, `history/<date>/`) |
| `ANKI_MCP_CACHE_DIR` | `--cache-dir` | HF cache | Download cache |
| `ANKI_MCP_REFRESH_INTERVAL_SECONDS` | `--refresh-interval` | `3600` | Check for a new dataset revision: picks up the daily updates of a branch (the default `v3`) and deletes cached revisions older than the replaced one; a tag or SHA never changes; `0` disables |
| `ANKI_MCP_WARM_UP` | | `true` | Load the latest snapshot in the background at start; `false` loads it on the first request |
| `ANKI_MCP_SQL_ENABLED` / `_SQL_MAX_ROWS` / `_SQL_TIMEOUT_SECONDS` | `--no-sql` | `true` / `200` / `10` | `query_sql` limits |
| `ANKI_MCP_MAINTENANCE_ACTIVE_DAYS` / `_STALE_DAYS` | | `180` / `730` | Maintenance label thresholds |
| `ANKI_MCP_LOG_LEVEL` | `--log-level` | `INFO` | Logs go to stderr |
| `ANKI_MCP_COMMIT` | | | The commit the server runs, shown in `/healthz`; the Docker image sets it from the build arg `GIT_SHA` |
| `HF_TOKEN` / `ANKI_MCP_HF_TOKEN` | | | Optional HuggingFace token for higher download rate limits (on Fly.io, an app secret) |

## Serve a local copy of the dataset

The `local_parquet` backend reads the dataset from disk, offline and without downloads. The directory has the
published layout: `latest/` and `history/<date>/`, e.g. the bundle built by
[anki-addons-dataset](https://github.com/Aleks-Ya/anki-addons-dataset).

```bash
uvx anki-addons-mcp --backend local_parquet --data-dir /path/to/dataset
```

## Serve over HTTP

```bash
uvx anki-addons-mcp --transport http --port 8000
```

The endpoint is `http://localhost:8000/mcp`. See [Run over HTTP](development.md#run-over-http) for details.

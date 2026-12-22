import json
import logging
import threading
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from anki_addons_mcp.domain.errors import SnapshotNotFound
from anki_addons_mcp.domain.models import SnapshotInfo

log = logging.getLogger(__name__)

LATEST_DIR = "latest"
HISTORY_DIR = "history"
DATA_FILE = "parquet/data.parquet"
TAGS_FILE = "parquet/tags.parquet"
ANKI_VERSIONS_FILE = "parquet/anki_versions.parquet"
REVIEWS_FILE = "parquet/reviews.parquet"
PACKAGES_FILE = "parquet/packages.parquet"
AUTHORS_FILE = "parquet/authors.parquet"
PACKAGES_DIR = "packages"
METADATA_FILE = "metadata.json"
README_FILE = "README.md"


class DatasetSource(Protocol):
    @property
    def revision(self) -> str: ...

    def head_revision(self) -> str: ...

    def latest_date(self) -> date: ...

    def snapshot_dates(self) -> list[date]: ...

    def snapshot_info(self, snapshot: date) -> SnapshotInfo: ...

    def data_file(self, snapshot: date) -> Path: ...

    def tags_file(self, snapshot: date) -> Path: ...

    def reviews_file(self, snapshot: date) -> Path: ...

    def packages_file(self, snapshot: date) -> Path: ...

    def package_url(self, addon_id: int, file_name: str) -> str | None:
        """Where a package can be downloaded; None when the dataset is not served from a URL."""
        ...

    def anki_versions_file(self, snapshot: date) -> Path | None:
        """None for a snapshot collected before the dataset published the table."""
        ...

    def authors_file(self, snapshot: date) -> Path | None:
        """None for a snapshot built before the dataset published the table (history/ until a monthly release)."""
        ...

    def readme(self) -> str | None: ...

    def prune(self, keep: set[str]) -> None:
        """Delete the cached files of the revisions not in keep; a no-op for an uncached source."""
        ...


def _info(raw: dict[str, Any], snapshot: date, latest: bool) -> SnapshotInfo:
    return SnapshotInfo(
        date=snapshot,
        latest=latest,
        report_generation_date=raw.get("report_generation_date") or None,
        script_version=raw.get("script_version"),
        dataset_version=raw.get("dataset_version"),
    )


def _parse_dir_date(name: str) -> date | None:
    try:
        return date.fromisoformat(name)
    except ValueError:
        return None


class _BaseSource:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: date | None = None
        self._infos: dict[date, SnapshotInfo] = {}

    def _read_json(self, relative: str) -> dict[str, Any]:
        raise NotImplementedError

    def _history_names(self) -> list[str]:
        raise NotImplementedError

    def package_url(self, addon_id: int, file_name: str) -> str | None:
        raise NotImplementedError

    def prune(self, keep: set[str]) -> None:  # NOSONAR - DatasetSource method, nothing cached to prune
        return None

    def latest_date(self) -> date:
        with self._lock:
            if self._latest is None:
                raw = self._read_json(f"{LATEST_DIR}/{METADATA_FILE}")
                self._latest = date.fromisoformat(raw["data_collection_date"])
            return self._latest

    def snapshot_dates(self) -> list[date]:
        dates = {d for d in (_parse_dir_date(n) for n in self._history_names()) if d}
        dates.add(self.latest_date())
        return sorted(dates)

    def snapshot_info(self, snapshot: date) -> SnapshotInfo:
        latest = self.latest_date()
        if snapshot not in self.snapshot_dates():
            raise SnapshotNotFound(snapshot)
        cached = self._infos.get(snapshot)
        if cached is not None:
            return cached
        folder = LATEST_DIR if snapshot == latest else f"{HISTORY_DIR}/{snapshot.isoformat()}"
        try:
            raw = self._read_json(f"{folder}/{METADATA_FILE}")
        except Exception:
            log.warning("Cannot read metadata for snapshot %s", snapshot, exc_info=True)
            raw = {}
        info = _info(raw, snapshot, snapshot == latest)
        self._infos[snapshot] = info
        return info

    def _snapshot_relative(self, snapshot: date, file: str) -> str:
        if snapshot == self.latest_date():
            return f"{LATEST_DIR}/{file}"
        if snapshot not in self.snapshot_dates():
            raise SnapshotNotFound(snapshot)
        return f"{HISTORY_DIR}/{snapshot.isoformat()}/{file}"


class LocalDatasetSource(_BaseSource):
    def __init__(self, root: Path):
        super().__init__()
        self._root = root
        if not (root / LATEST_DIR / METADATA_FILE).is_file():
            raise FileNotFoundError(f"Not a dataset directory (missing {LATEST_DIR}/{METADATA_FILE}): {root}")

    @property
    def revision(self) -> str:
        return self.head_revision()

    def head_revision(self) -> str:
        return str((self._root / LATEST_DIR / METADATA_FILE).stat().st_mtime_ns)

    def _read_json(self, relative: str) -> dict[str, Any]:
        result: dict[str, Any] = json.loads((self._root / relative).read_text())
        return result

    def _history_names(self) -> list[str]:
        history = self._root / HISTORY_DIR
        return [p.name for p in history.iterdir() if p.is_dir()] if history.is_dir() else []

    def data_file(self, snapshot: date) -> Path:
        return self._root / self._snapshot_relative(snapshot, DATA_FILE)

    def tags_file(self, snapshot: date) -> Path:
        return self._root / self._snapshot_relative(snapshot, TAGS_FILE)

    def reviews_file(self, snapshot: date) -> Path:
        return self._root / self._snapshot_relative(snapshot, REVIEWS_FILE)

    def packages_file(self, snapshot: date) -> Path:
        return self._root / self._snapshot_relative(snapshot, PACKAGES_FILE)

    def package_url(self, addon_id: int, file_name: str) -> str | None:
        return None

    def anki_versions_file(self, snapshot: date) -> Path | None:
        return self._optional_file(snapshot, ANKI_VERSIONS_FILE)

    def authors_file(self, snapshot: date) -> Path | None:
        return self._optional_file(snapshot, AUTHORS_FILE)

    def _optional_file(self, snapshot: date, file: str) -> Path | None:
        path = self._root / self._snapshot_relative(snapshot, file)
        return path if path.is_file() else None

    def readme(self) -> str | None:
        path = self._root / README_FILE
        return path.read_text() if path.is_file() else None


class HfDatasetSource(_BaseSource):
    def __init__(self, repo_id: str, revision: str, cache_dir: Path | None = None,
                 token: str | None = None):
        from huggingface_hub import HfApi

        super().__init__()
        self._repo_id = repo_id
        self._requested_revision = revision
        self._cache_dir = cache_dir
        self._token = token
        self._api = HfApi(token=token)
        self._sha = self.head_revision()
        self._history: list[str] | None = None
        log.info("Using dataset %s at revision %s", repo_id, self._sha)

    @property
    def revision(self) -> str:
        return self._sha

    def head_revision(self) -> str:
        info = self._api.dataset_info(self._repo_id, revision=self._requested_revision)
        return info.sha or self._requested_revision

    def _download(self, relative: str) -> Path:
        from huggingface_hub import hf_hub_download

        path = hf_hub_download(self._repo_id, relative, repo_type="dataset", revision=self._sha,
                               cache_dir=self._cache_dir, token=self._token)
        return Path(path)

    def _read_json(self, relative: str) -> dict[str, Any]:
        result: dict[str, Any] = json.loads(self._download(relative).read_text())
        return result

    def prune(self, keep: set[str]) -> None:
        from huggingface_hub import scan_cache_dir

        cache = scan_cache_dir(self._cache_dir)
        stale = [revision.commit_hash for repo in cache.repos
                 if repo.repo_id == self._repo_id and repo.repo_type == "dataset"
                 for revision in repo.revisions if revision.commit_hash not in keep]
        if not stale:
            return
        strategy = cache.delete_revisions(*stale)
        strategy.execute()
        log.info("Pruned %d cached dataset revision(s), freed %s", len(stale), strategy.expected_freed_size_str)

    def _history_names(self) -> list[str]:
        from huggingface_hub import RepoFolder

        with self._lock:
            if self._history is None:
                entries = self._api.list_repo_tree(self._repo_id, path_in_repo=HISTORY_DIR, repo_type="dataset",
                                                   revision=self._sha)
                self._history = [e.path.rsplit("/", 1)[-1] for e in entries if isinstance(e, RepoFolder)]
            return self._history

    def data_file(self, snapshot: date) -> Path:
        relative = self._snapshot_relative(snapshot, DATA_FILE)
        log.info("Fetching %s", relative)
        return self._download(relative)

    def tags_file(self, snapshot: date) -> Path:
        return self._download(self._snapshot_relative(snapshot, TAGS_FILE))

    def reviews_file(self, snapshot: date) -> Path:
        return self._download(self._snapshot_relative(snapshot, REVIEWS_FILE))

    def packages_file(self, snapshot: date) -> Path:
        return self._download(self._snapshot_relative(snapshot, PACKAGES_FILE))

    def package_url(self, addon_id: int, file_name: str) -> str | None:
        from huggingface_hub import hf_hub_url

        return hf_hub_url(self._repo_id, f"{PACKAGES_DIR}/{addon_id}/{file_name}", repo_type="dataset",
                          revision=self._sha)

    def anki_versions_file(self, snapshot: date) -> Path | None:
        return self._optional_file(snapshot, ANKI_VERSIONS_FILE)

    def authors_file(self, snapshot: date) -> Path | None:
        return self._optional_file(snapshot, AUTHORS_FILE)

    def _optional_file(self, snapshot: date, file: str) -> Path | None:
        from huggingface_hub.errors import EntryNotFoundError

        relative = self._snapshot_relative(snapshot, file)
        try:
            return self._download(relative)
        except EntryNotFoundError:
            log.info("Snapshot %s has no %s", snapshot, file)
            return None

    def readme(self) -> str | None:
        try:
            return self._download(README_FILE).read_text()
        except Exception:
            log.warning("Cannot fetch dataset card", exc_info=True)
            return None

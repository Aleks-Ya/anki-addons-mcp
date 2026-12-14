from pathlib import Path

from anki_addons_mcp.adapters.hf_parquet.repository import DuckDbAddonRepository
from anki_addons_mcp.adapters.hf_parquet.source import HfDatasetSource, LocalDatasetSource
from tests.fixtures.dataset import KANJI


def test_hf_package_url_is_pinned_to_the_revision() -> None:
    source = HfDatasetSource.__new__(HfDatasetSource)
    source._repo_id, source._sha = "owner/dataset", "abc123"
    url = source.package_url(1001, "0-2021-03-01-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.ankiaddon")
    assert url is not None
    assert url.endswith("/datasets/owner/dataset/resolve/abc123/packages/1001/0-2021-03-01-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.ankiaddon")


def test_local_dataset_has_no_package_url(dataset_dir: Path, duckdb_repository: DuckDbAddonRepository) -> None:
    assert LocalDatasetSource(dataset_dir).package_url(1001, "file.ankiaddon") is None
    assert {p.download_url for p in duckdb_repository.list_packages(KANJI)} == {None}


def _cached_repo(cache: Path, folder: str, files_by_sha: dict[str, dict[str, str]]) -> None:
    """A repo in the HF cache layout: snapshots/<sha>/<file> symlinks to blobs/<content>."""
    repo = cache / folder
    (repo / "blobs").mkdir(parents=True)
    (repo / "refs").mkdir()
    for sha, files in files_by_sha.items():
        for name, content in files.items():
            blob = repo / "blobs" / content
            blob.write_text(content)
            link = repo / "snapshots" / sha / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(Path("../..") / "blobs" / content)
    (repo / "refs" / "v2").write_text(list(files_by_sha)[-1])


def test_hf_prune_deletes_the_revisions_not_kept(tmp_path: Path) -> None:
    old, previous, current = "1" * 40, "2" * 40, "3" * 40
    _cached_repo(tmp_path, "datasets--owner--dataset", {
        old: {"history.parquet": "shared", "latest.parquet": "old-latest"},
        previous: {"history.parquet": "shared", "latest.parquet": "previous-latest"},
        current: {"history.parquet": "shared", "latest.parquet": "current-latest"},
    })
    other = "4" * 40
    _cached_repo(tmp_path, "models--owner--model", {other: {"model.bin": "weights"}})
    source = HfDatasetSource.__new__(HfDatasetSource)
    source._repo_id, source._cache_dir = "owner/dataset", tmp_path

    source.prune({previous, current})

    dataset = tmp_path / "datasets--owner--dataset"
    assert sorted(p.name for p in (dataset / "snapshots").iterdir()) == [previous, current]
    assert sorted(p.name for p in (dataset / "blobs").iterdir()) == ["current-latest", "previous-latest", "shared"]
    assert (tmp_path / "models--owner--model" / "snapshots" / other / "model.bin").read_text() == "weights"


def test_local_prune_is_a_noop(dataset_dir: Path) -> None:
    LocalDatasetSource(dataset_dir).prune(set())
    assert (dataset_dir / "latest").is_dir()

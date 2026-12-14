from pathlib import Path

import pytest

from anki_addons_mcp.adapters.hf_parquet.repository import DuckDbAddonRepository
from anki_addons_mcp.adapters.hf_parquet.source import LocalDatasetSource


class _Branch:
    """A branch whose head moves when a test says so; records what the sources prune."""

    def __init__(self) -> None:
        self.head = "sha-1"
        self.pruned: list[set[str]] = []
        self.prune_error: Exception | None = None


class _SpySource(LocalDatasetSource):
    def __init__(self, root: Path, branch: _Branch):
        super().__init__(root)
        self._branch = branch
        self._sha = branch.head

    @property
    def revision(self) -> str:
        return self._sha

    def head_revision(self) -> str:
        return self._branch.head

    def prune(self, keep: set[str]) -> None:
        self._branch.pruned.append(keep)
        if self._branch.prune_error is not None:
            raise self._branch.prune_error


@pytest.fixture
def branch() -> _Branch:
    return _Branch()


@pytest.fixture
def repository(dataset_dir: Path, branch: _Branch) -> DuckDbAddonRepository:
    repository = DuckDbAddonRepository(lambda: _SpySource(dataset_dir, branch))
    repository.warm_up()
    return repository


def test_unchanged_head_neither_switches_nor_prunes(repository: DuckDbAddonRepository, branch: _Branch) -> None:
    assert repository.refresh() is False
    assert branch.pruned == []


def test_new_head_switches_and_keeps_the_replaced_revision(repository: DuckDbAddonRepository,
                                                           branch: _Branch) -> None:
    branch.head = "sha-2"
    assert repository.refresh() is True
    assert branch.pruned == [{"sha-1", "sha-2"}]
    assert repository.refresh() is False


def test_a_failed_prune_does_not_fail_the_refresh(repository: DuckDbAddonRepository, branch: _Branch) -> None:
    branch.head = "sha-2"
    branch.prune_error = OSError("disk")
    assert repository.refresh() is True
    assert repository.refresh() is False

from abc import ABC, abstractmethod
from datetime import date
from typing import Protocol, runtime_checkable

from anki_addons_mcp.domain.models import (
    AddonCard,
    AddonDetails,
    AddonHistoryPoint,
    AddonPackage,
    AddonReviews,
    Aggregation,
    AnkiRelease,
    AuthorInfo,
    AuthorSummary,
    GroupedAddons,
    GroupField,
    Page,
    SnapshotInfo,
    SqlResult,
    Tag,
    TextKind,
)
from anki_addons_mcp.domain.query import AddonQuery, AuthorSort, GroupQuery, ReviewQuery


class AddonRepository(ABC):
    @abstractmethod
    def list_snapshots(self) -> list[SnapshotInfo]: ...

    @abstractmethod
    def get_addon(self, addon_id: int, snapshot: date | None = None) -> AddonDetails | None: ...

    @abstractmethod
    def get_addons(self, addon_ids: list[int], snapshot: date | None = None) -> list[AddonDetails]: ...

    @abstractmethod
    def find(self, query: AddonQuery, snapshot: date | None = None) -> Page[AddonCard]: ...

    @abstractmethod
    def get_text(self, addon_id: int, kind: TextKind, snapshot: date | None = None) -> str | None: ...

    @abstractmethod
    def get_history(
        self, addon_id: int, from_: date | None = None, to: date | None = None
    ) -> list[AddonHistoryPoint]: ...

    @abstractmethod
    def list_reviews(self, addon_id: int, query: ReviewQuery, snapshot: date | None = None) -> AddonReviews:
        """AnkiWeb reviews of an addon, newest first; reviews of the same day keep the dataset's order."""
        ...

    @abstractmethod
    def list_packages(self, addon_id: int, snapshot: date | None = None) -> list[AddonPackage]:
        """The addon's .ankiaddon packages, one per branch, by minimum Anki version; none before 2026-11-01."""
        ...

    @abstractmethod
    def get_aggregation(self, snapshot: date | None = None) -> Aggregation: ...

    @abstractmethod
    def group_counts(self, field: GroupField, snapshot: date | None = None) -> dict[str, int]: ...

    @abstractmethod
    def list_tags(self, snapshot: date | None = None) -> list[Tag]: ...

    @abstractmethod
    def list_anki_versions(self, snapshot: date | None = None) -> list[AnkiRelease]: ...

    @abstractmethod
    def group_addons(self, query: GroupQuery, snapshot: date | None = None) -> GroupedAddons:
        """The addons passing the filters, grouped by one field and ranked by the metric (descending, nulls last,
        then by key); note is left to the caller."""
        ...

    @abstractmethod
    def get_author(self, author_id: int, snapshot: date | None = None) -> AuthorInfo | None: ...

    @abstractmethod
    def find_authors(self, name: str, snapshot: date | None = None) -> list[AuthorInfo]:
        """Authors whose name, github_account, or one of whose github_users or forum_users, equals name
        case-insensitively (name is stripped); most addons first, then by author_id. Empty for a snapshot
        without author data."""
        ...

    @abstractmethod
    def list_authors(self, sort: AuthorSort, limit: int, snapshot: date | None = None) -> list[AuthorSummary]:
        """AnkiWeb authors, best first by sort, then by author_id; empty for a snapshot without the authors table."""
        ...

    @abstractmethod
    def get_documentation(self) -> str: ...


@runtime_checkable
class SqlQueryable(Protocol):
    def sql_overview(self) -> str:
        """The tables in one line each and a few example queries."""
        ...

    def sql_schema(self, tables: list[str] | None = None) -> str:
        """The columns of the given tables, of all when None."""
        ...

    def execute_readonly(
        self, sql: str, snapshot: date | None, max_rows: int, timeout_seconds: float
    ) -> SqlResult: ...


@runtime_checkable
class Refreshable(Protocol):
    def warm_up(self) -> None: ...

    def refresh(self) -> bool: ...

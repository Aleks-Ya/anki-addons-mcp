import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import duckdb

from anki_addons_mcp.adapters.hf_parquet.mapping import CARD_COLUMNS, row_to_card, row_to_details
from anki_addons_mcp.adapters.hf_parquet.source import DatasetSource
from anki_addons_mcp.adapters.hf_parquet.sql import (
    ANKI_VERSIONS_VIEW,
    AUTHOR_COLUMNS,
    AUTHORS_VIEW,
    FLAT_COLUMNS,
    HELPER_COLUMNS,
    PACKAGE_COLUMNS,
    PACKAGES_VIEW,
    REVIEW_SEQ,
    REVIEWS_VIEW,
    SEARCH_COLUMNS,
    SQL_VIEW,
    TAGS_VIEW,
    anki_versions_select,
    authors_select,
    flat_select,
    json_safe,
    packages_select,
    reviews_select,
    schema_description,
    sql_overview,
    tags_select,
    validate_readonly_select,
)
from anki_addons_mcp.domain.compatibility import require_point
from anki_addons_mcp.domain.errors import DataSourceUnavailable, InvalidQuery, SnapshotNotFound
from anki_addons_mcp.domain.models import (
    NONE_GROUP,
    STATUS_LABELS,
    AddonCard,
    AddonDetails,
    AddonGroup,
    AddonHistoryPoint,
    AddonPackage,
    AddonReview,
    AddonReviews,
    Aggregation,
    AnkiRelease,
    AuthorInfo,
    AuthorSummary,
    GroupedAddons,
    GroupExample,
    GroupField,
    GroupMetric,
    Page,
    SnapshotInfo,
    SqlResult,
    Tag,
    TextKind,
)
from anki_addons_mcp.domain.ports import AddonRepository
from anki_addons_mcp.domain.query import AddonFilters, AddonQuery, AuthorSort, GroupQuery, ReviewQuery, SortField

log = logging.getLogger(__name__)

_PARALLEL_DOWNLOADS = 4

_TEXT_COLUMNS = {
    TextKind.DESCRIPTION: "description",
    TextKind.DESCRIPTION_HTML: "description_html",
    TextKind.README: "github_readme",
}
_DETAIL_COLUMNS = [name for name, _, _ in FLAT_COLUMNS if name not in _TEXT_COLUMNS.values()]

# 95% Wilson lower bound of likes among votes; mirrors domain.models.approval_score.
_APPROVAL = ("(CASE WHEN coalesce(likes, 0) + coalesce(dislikes, 0) = 0 THEN 0.0 ELSE "
             "(coalesce(likes, 0) + 1.9208 - 1.96 * sqrt(coalesce(likes, 0) * coalesce(dislikes, 0) "
             "/ (coalesce(likes, 0) + coalesce(dislikes, 0)) + 0.9604)) "
             "/ (coalesce(likes, 0) + coalesce(dislikes, 0) + 3.8416) END)")

_SORT_EXPR = {
    SortField.RELEVANCE: "score",
    SortField.RATING: _APPROVAL,
    SortField.LIKES: "likes",
    SortField.STARS: "github_stars",
    SortField.UPDATE_DATE: "NULLIF(update_date, '')",
    SortField.LAST_COMMIT: "github_last_commit",
    SortField.FORUM_POSTS: "forum_posts_count",
    SortField.ANKI_VERSION: "anki_point_version",
}

_AUTHOR_SORT = {
    AuthorSort.ADDONS: "addon_count",
    AuthorSort.LIKES: "likes",
    AuthorSort.RATING: _APPROVAL,
    AuthorSort.SHARED_ITEMS: "shared_item_count",
    AuthorSort.RECENTLY_UPDATED: "last_update",
    AuthorSort.ANKI_CONTRIBUTIONS: "anki_contributions",
}

# The author summary of every author of a snapshot ({rel}, with its authors table {authors}); mirrors
# domain.authors.author_infos.
_AUTHOR_INFO = """
WITH a AS (SELECT * FROM {rel} WHERE author_id IS NOT NULL),
spelling AS (
  SELECT author_id, lower(github_user) AS owner, github_user AS spelling, count(*) AS n FROM a
  WHERE coalesce(github_user, '') <> '' AND coalesce(github_repo_sharing, '') <> 'cross_author' GROUP BY ALL),
owner AS (
  SELECT author_id, owner, sum(n) AS total, first(spelling ORDER BY n DESC, spelling) AS spelling FROM spelling
  GROUP BY author_id, owner),
owners AS (
  SELECT author_id, list(spelling ORDER BY total DESC, spelling)[1:3] AS github_users FROM owner GROUP BY author_id),
forum_spelling AS (
  SELECT author_id, lower(forum_created_by) AS opener, forum_created_by AS spelling, count(*) AS n FROM a
  WHERE coalesce(forum_created_by, '') <> '' AND forum_topic_source IN ('contact_author', 'override') GROUP BY ALL),
forum_opener AS (
  SELECT author_id, opener, sum(n) AS total, first(spelling ORDER BY n DESC, spelling) AS spelling
  FROM forum_spelling GROUP BY author_id, opener),
forum_openers AS (
  SELECT author_id, list(spelling ORDER BY total DESC, spelling)[1:3] AS forum_users FROM forum_opener
  GROUP BY author_id),
agg AS (
  SELECT author_id, count(*) AS addon_count, sum(coalesce(likes, 0)) AS likes,
         max(NULLIF(update_date, '')) AS last_update, first(title ORDER BY coalesce(likes, 0) DESC, id) AS best_title
  FROM a GROUP BY author_id)
SELECT agg.author_id, t.github_account, coalesce(owners.github_users, []) AS github_users,
       coalesce(forum_openers.forum_users, []) AS forum_users,
       CASE WHEN t.github_account IS NOT NULL THEN t.github_account
            WHEN len(owners.github_users) > 0 THEN array_to_string(owners.github_users, ', ')
            WHEN len(forum_openers.forum_users) > 0 THEN array_to_string(forum_openers.forum_users, ', ')
            ELSE 'author of ' || coalesce(best_title, '') END AS name,
       agg.addon_count, agg.likes, agg.last_update
FROM agg LEFT JOIN owners USING (author_id) LEFT JOIN forum_openers USING (author_id)
LEFT JOIN {authors} t USING (author_id)
"""
_AND = " AND "

# One key per GitHub repo: addons sharing a repo list each other in github_shared_with.
_REPO_KEY = "CASE WHEN has_github THEN least(id, coalesce(list_min(github_shared_with), id)) END"

_GROUP_METRIC = {
    GroupMetric.ADDONS: "addon_count",
    GroupMetric.LIKES: "likes",
    GroupMetric.STARS: "stars",
    GroupMetric.RATING: _APPROVAL,
    GroupMetric.RECENTLY_UPDATED: "last_update",
}

# Every language of the GitHub repo or the newest package, each once; mirrors AddonDetails.languages.
_LANGUAGES = ("list_distinct(list_filter("
              "list_transform(coalesce(github_language_bytes, []), lambda x: x.name) || [github_primary_language] "
              "|| list_transform(coalesce(package.language_bytes, []), lambda x: x.name), "
              "lambda x: coalesce(x, '') <> ''))")

# The author summary columns joined to an addon row from {ai}.
_AUTHOR_COLUMNS = ("ai.name AS author_name, ai.github_account AS author_github_account, "
                   "ai.github_users AS author_github_users, "
                   "ai.forum_users AS author_forum_users, ai.likes AS author_likes, "
                   "ai.last_update AS author_last_update, ai.addon_count AS author_addon_count")

_SCALAR_GROUPS = {
    GroupField.LICENSE: "license",
    GroupField.LICENSE_SOURCE: "license_source",
    GroupField.PRIMARY_LANGUAGE: "github_primary_language",
    GroupField.PACKAGE_LANGUAGE: "package.primary_language",
    GroupField.DESCRIPTION_LANGUAGE: "description_language",
    GroupField.ANKI_VERSION: "anki_version",
    GroupField.ANKI_VERSION_KIND: "anki_version_kind",
    GroupField.UPDATE_YEAR: "left(update_date, 4)",
    GroupField.AUTHOR: "CAST(author_id AS VARCHAR)",
    GroupField.GITHUB_OWNER: "lower(github_user)",
    GroupField.FORK_STATUS: ("CASE WHEN forked_from IS NOT NULL THEN 'fork' WHEN len(forks) > 0 THEN 'has_forks' "
                             "ELSE 'standalone' END"),
    GroupField.COPY_STATUS: ("CASE WHEN duplicate_of IS NOT NULL THEN 'copy' WHEN len(duplicates) > 0 THEN "
                             "'has_copies' ELSE 'unique' END"),
}

_LIST_GROUPS = {
    GroupField.LANGUAGE: _LANGUAGES,
    GroupField.GITHUB_TOPIC: "github_topics",
    GroupField.AI_DECLARATION_MARKER: "ai_declaration_markers",
    GroupField.AI_TOOLING_MARKER: "github_ai_tooling_markers",
    GroupField.AI_TAG: "ai_tags",
}

_LOWER_TAGS = "list_transform(ai_tags, lambda x: lower(x))"

# A branch supports (or likely supports) point version $p; mirrors domain.compatibility.branch_support.
_COMPATIBLE_BRANCH = ("len(list_filter(branches, lambda b: b.min_point_version <= $p AND ("
                      "b.max_version_kind IN ('open', 'tested') "
                      "OR (b.max_version_kind = 'hard' AND $p <= b.max_point_version) "
                      "OR (b.max_version_kind = 'unknown' AND b.min_point_version = $p)))) > 0")


def _lower_all(values: list[str]) -> list[str]:
    return [v.lower() for v in values]


_Add = Callable[..., None]


def _anki_web_filters(f: AddonFilters, add: _Add) -> None:
    if f.addon_ids is not None:
        add("list_contains(?, id)", f.addon_ids)
    if f.min_rating is not None:
        add("rating >= ?", f.min_rating)
    if f.min_likes is not None:
        add("likes >= ?", f.min_likes)
    if f.has_forum is not None:
        add("has_forum = ?", f.has_forum)
    if f.description_language is not None:
        add("lower(description_language) = lower(?)", f.description_language)
    if f.updated_after is not None:
        add("NULLIF(update_date, '') >= ?", f.updated_after.isoformat())
    if f.updated_before is not None:
        add("NULLIF(update_date, '') <= ?", f.updated_before.isoformat())
    if f.has_ai_declaration is not None:
        add("(coalesce(len(ai_declaration_markers), 0) > 0) = ?", f.has_ai_declaration)
    if f.author_id is not None:
        add("author_id = ?", f.author_id)
    if f.author_ids is not None:
        add("list_contains(?, author_id)", f.author_ids)


def _relation_filters(f: AddonFilters, add: _Add) -> None:
    if f.is_fork is not None:
        add("(forked_from IS NOT NULL) = ?", f.is_fork)
    if f.has_forks is not None:
        add("(coalesce(len(forks), 0) > 0) = ?", f.has_forks)
    if f.fork_of is not None:
        add("forked_from.id = ?", f.fork_of)
    if f.is_duplicate is not None:
        add("(duplicate_of IS NOT NULL) = ?", f.is_duplicate)
    if f.has_duplicates is not None:
        add("(coalesce(len(duplicates), 0) > 0) = ?", f.has_duplicates)
    if f.duplicate_of is not None:
        add("duplicate_of.id = ?", f.duplicate_of)


def _github_filters(f: AddonFilters, add: _Add) -> None:
    if f.min_stars is not None:
        add("has_github AND github_stars >= ?", f.min_stars)
    if f.has_github is not None:
        add("has_github = ?", f.has_github)
    if f.has_tests is not None:
        add("(coalesce(github_tests_count, 0) > 0) = ?", f.has_tests)
    if f.github_user is not None:
        add("lower(github_user) = lower(?)", f.github_user)
    if f.archived is not None:
        add("coalesce(github_archived, false) = ?", f.archived)
    if f.has_ai_tooling is not None:
        add("(coalesce(len(github_ai_tooling_markers), 0) > 0) = ?", f.has_ai_tooling)


def _language_filters(f: AddonFilters, add: _Add) -> None:
    if f.language:
        add(f"list_has_all(list_transform({_LANGUAGES}, lambda x: lower(x)), ?)", _lower_all(f.language))
    if f.primary_language is not None:
        add("lower(primary_language) = lower(?)", f.primary_language)


def _version_and_tag_filters(f: AddonFilters, add: _Add) -> None:
    if f.compatible_with_anki is not None:
        add(_COMPATIBLE_BRANCH.replace("$p", str(require_point(f.compatible_with_anki))))
    if f.anki_version_kind is not None:
        add("anki_version_kind = ?", f.anki_version_kind.value)
    if f.anki_version_at_least is not None:
        add("anki_point_version >= ?", require_point(f.anki_version_at_least))
    if f.tags:
        add(f"list_has_all({_LOWER_TAGS}, ?)", _lower_all(f.tags))
    if f.exclude_tags:
        add(f"NOT list_has_any(coalesce({_LOWER_TAGS}, []), ?)", _lower_all(f.exclude_tags))


def _filters_sql(f: AddonFilters) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    def add(clause: str, *values: Any) -> None:
        clauses.append(clause)
        params.extend(values)

    _anki_web_filters(f, add)
    _relation_filters(f, add)
    _github_filters(f, add)
    _language_filters(f, add)
    _version_and_tag_filters(f, add)
    return [f"coalesce({c}, false)" for c in clauses], params


def _dicts(cursor: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    names = [d[0] for d in cursor.description or []]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


class _State:
    def __init__(self, source: DatasetSource):
        self.source = source
        self.con = duckdb.connect(":memory:")
        self.relations: dict[date, str] = {}
        self.tables: set[str] = set()
        self.fts: set[str] = set()
        self.lock = threading.RLock()
        self.fts_available = self._load_fts()

    def _load_fts(self) -> bool:
        try:
            self.con.execute("LOAD fts")
            return True
        except duckdb.Error:
            try:
                self.con.execute("INSTALL fts")
                self.con.execute("LOAD fts")
                return True
            except duckdb.Error as e:
                log.warning("DuckDB fts extension unavailable, falling back to substring search: %s", e)
                return False

    def relation(self, snapshot: date | None) -> str:
        resolved = snapshot or self.source.latest_date()
        with self.lock:
            if resolved in self.relations:
                return self.relations[resolved]
        if resolved not in self.source.snapshot_dates():
            raise SnapshotNotFound(resolved)
        path = str(self.source.data_file(resolved))
        with self.lock:
            if resolved in self.relations:
                return self.relations[resolved]
            name = f"snap_{resolved.strftime('%Y%m%d')}"
            if resolved == self.source.latest_date():
                self.con.execute(f"CREATE TABLE {name} AS {flat_select(path)}")
                self._index(name)
            else:
                self.con.execute(f"CREATE VIEW {name} AS {flat_select(path)}")
            self.relations[resolved] = name
            log.info("Loaded snapshot %s as %s", resolved, name)
            return name

    def _table(self, prefix: str, snapshot: date | None, select: Callable[[date], str]) -> str:
        """A table of one snapshot file, created on first use; select fetches the file (outside the lock) and
        gives its SELECT."""
        resolved = snapshot or self.source.latest_date()
        name = f"{prefix}_{resolved.strftime('%Y%m%d')}"
        with self.lock:
            if name in self.tables:
                return name
        if resolved not in self.source.snapshot_dates():
            raise SnapshotNotFound(resolved)
        query = select(resolved)
        with self.lock:
            if name not in self.tables:
                self.con.execute(f"CREATE TABLE {name} AS {query}")
                self.tables.add(name)
            return name

    def tag_table(self, snapshot: date | None) -> str:
        return self._table("tags", snapshot, lambda d: tags_select(str(self.source.tags_file(d))))

    def anki_version_table(self, snapshot: date | None) -> str:
        def select(resolved: date) -> str:
            path = self.source.anki_versions_file(resolved)
            return anki_versions_select(str(path) if path else None)

        return self._table("anki_versions", snapshot, select)

    def author_table(self, snapshot: date | None) -> str:
        def select(resolved: date) -> str:
            path = self.source.authors_file(resolved)
            return authors_select(str(path) if path else None)

        return self._table("authors", snapshot, select)

    def author_info_table(self, snapshot: date | None) -> str:
        return self._table("author_info", snapshot, lambda d: _AUTHOR_INFO.replace("{rel}", self.relation(d))
                           .replace("{authors}", self.author_table(d)))

    def review_table(self, snapshot: date | None) -> str:
        return self._table("reviews", snapshot, lambda d: reviews_select(str(self.source.reviews_file(d))))

    def package_table(self, snapshot: date | None) -> str:
        return self._table("packages", snapshot, lambda d: packages_select(str(self.source.packages_file(d))))

    def _index(self, table: str) -> None:
        if not self.fts_available:
            return
        columns = ", ".join(f"'{c}'" for c in SEARCH_COLUMNS)
        self.con.execute(f"PRAGMA create_fts_index('{table}', 'id', {columns}, "
                         "stemmer='porter', stopwords='english', overwrite=1)")
        self.fts.add(table)

    def cursor(self) -> duckdb.DuckDBPyConnection:
        return self.con.cursor()

    def close(self) -> None:
        self.con.close()


class DuckDbAddonRepository(AddonRepository):
    def __init__(self, source_factory: Callable[[], DatasetSource]):
        self._source_factory = source_factory
        self._state: _State | None = None
        self._state_lock = threading.Lock()

    def _current(self) -> _State:
        state = self._state
        if state is not None:
            return state
        with self._state_lock:
            if self._state is None:
                try:
                    self._state = _State(self._source_factory())
                except Exception as e:
                    raise DataSourceUnavailable(f"Cannot open the dataset: {e}") from e
            return self._state

    def warm_up(self) -> None:
        self._current().relation(None)
        self.list_snapshots()

    def refresh(self) -> bool:
        current = self._current()
        if current.source.head_revision() == current.source.revision:
            return False
        new_state = _State(self._source_factory())
        new_state.relation(None)
        with self._state_lock:
            self._state = new_state
        log.info("Dataset changed, switched to revision %s", new_state.source.revision)
        try:
            new_state.source.prune({new_state.source.revision, current.source.revision})
        except Exception:
            log.warning("Pruning the cached dataset revisions failed", exc_info=True)
        return True

    def list_snapshots(self) -> list[SnapshotInfo]:
        source = self._current().source
        with ThreadPoolExecutor(_PARALLEL_DOWNLOADS) as pool:
            return list(pool.map(source.snapshot_info, source.snapshot_dates()))

    def _select(self, sql: str, params: list[Any], snapshot: date | None) -> list[dict[str, Any]]:
        state = self._current()
        relation = state.relation(snapshot)
        if "{ai}" in sql:
            sql = sql.replace("{ai}", state.author_info_table(snapshot))
        cursor = state.cursor()
        try:
            cursor.execute(sql.replace("{rel}", relation).replace("{fts}", f"fts_main_{relation}"), params)
            return _dicts(cursor)
        finally:
            cursor.close()

    def get_addon(self, addon_id: int, snapshot: date | None = None) -> AddonDetails | None:
        found = self.get_addons([addon_id], snapshot)
        return found[0] if found else None

    def get_addons(self, addon_ids: list[int], snapshot: date | None = None) -> list[AddonDetails]:
        if not addon_ids:
            return []
        columns = ", ".join(f"r.{c}" for c in _DETAIL_COLUMNS if c != "author_addon_count")
        rows = self._select(f"SELECT {columns}, {_AUTHOR_COLUMNS} FROM {{rel}} r LEFT JOIN {{ai}} ai "
                            "ON ai.author_id = r.author_id WHERE list_contains(?, r.id)", [list(addon_ids)], snapshot)
        by_id = {row["id"]: row_to_details(row) for row in rows}
        return [by_id[i] for i in dict.fromkeys(addon_ids) if i in by_id]

    def find(self, query: AddonQuery, snapshot: date | None = None) -> Page[AddonCard]:
        state = self._current()
        relation = state.relation(snapshot)
        clauses, params = _filters_sql(query.filters)
        score_expr = "NULL::DOUBLE"
        score_params: list[Any] = []
        if query.has_text():
            text = (query.text or "").strip()
            if relation in state.fts:
                score_expr = "{fts}.match_bm25(r.id, ?)"
                score_params = [text]
            else:
                terms = [t for t in text.lower().split() if t]
                haystack = "lower(concat_ws(' ', " + ", ".join(SEARCH_COLUMNS) + "))"
                score_expr = "NULLIF(" + " + ".join(f"CAST(contains({haystack}, ?) AS DOUBLE)" for _ in terms) + ", 0)"
                score_params = terms
            clauses.append("score IS NOT NULL")
        where = _AND.join(clauses) or "true"
        order = (f"{_SORT_EXPR[query.effective_sort()]} {'DESC' if query.descending else 'ASC'} NULLS LAST, id")
        base = (f"WITH base AS (SELECT r.*, ai.name AS author_name, {score_expr} AS score FROM {{rel}} r "
                "LEFT JOIN {ai} ai ON ai.author_id = r.author_id) "
                f"SELECT {', '.join(CARD_COLUMNS)}, score FROM base WHERE {where} ORDER BY {order}")
        all_params = score_params + params
        total_rows = self._select(f"SELECT count(*) AS n FROM ({base})", all_params, snapshot)
        total = int(total_rows[0]["n"])
        paging = f" LIMIT {int(query.limit)}" if query.limit is not None else ""
        paging += f" OFFSET {int(query.offset)}" if query.offset else ""
        rows = self._select(base + paging, all_params, snapshot)
        items = [row_to_card(r, r["score"]) for r in rows]
        return Page[AddonCard](items=items, total=total, offset=query.offset, limit=query.limit)

    def get_text(self, addon_id: int, kind: TextKind, snapshot: date | None = None) -> str | None:
        column = _TEXT_COLUMNS[kind]
        rows = self._select(f"SELECT {column} AS text FROM {{rel}} WHERE id = ?", [addon_id], snapshot)
        return (rows[0]["text"] or None) if rows else None

    def get_history(self, addon_id: int, from_: date | None = None, to: date | None = None) -> list[AddonHistoryPoint]:
        state = self._current()
        dates = [d for d in state.source.snapshot_dates() if not ((from_ and d < from_) or (to and d > to))]
        with ThreadPoolExecutor(_PARALLEL_DOWNLOADS) as pool:
            list(pool.map(state.relation, dates))
        points = []
        for d in dates:
            rows = self._select("SELECT title, rating, likes, dislikes, github_stars, update_date, anki_version, "
                                "anki_version_kind FROM {rel} WHERE id = ?", [addon_id], d)
            if not rows:
                points.append(AddonHistoryPoint(snapshot=d, present=False))
                continue
            row = rows[0]
            points.append(AddonHistoryPoint(
                snapshot=d, present=True, title=row["title"], rating=row["rating"], likes=row["likes"],
                dislikes=row["dislikes"], github_stars=row["github_stars"], update_date=row["update_date"] or None,
                anki_version=row["anki_version"] or None, anki_version_kind=row["anki_version_kind"],
            ))
        return points

    def list_reviews(self, addon_id: int, query: ReviewQuery, snapshot: date | None = None) -> AddonReviews:
        state = self._current()
        table = state.review_table(snapshot)
        filters: list[str] = []
        params: list[Any] = []
        if query.vote is not None:
            filters.append("vote = ?")
            params.append(query.vote.value)
        if query.since is not None:
            filters.append("date >= ?")
            params.append(query.since)
        contains = query.contains_text()
        if contains is not None:
            filters.append("contains(lower(concat_ws(' ', text, author_reply)), ?)")
            params.append(contains)
        matching = _AND.join(filters) or "true"
        cursor = state.cursor()
        try:
            cursor.execute(f"SELECT count(*) FILTER (WHERE {matching}) AS total, "
                           "count(*) FILTER (WHERE vote = 'like') AS likes, "
                           f"count(*) FILTER (WHERE vote = 'dislike') AS dislikes FROM {table} WHERE addon_id = ?",
                           [*params, addon_id])
            counts = _dicts(cursor)[0]
            cursor.execute(f"SELECT date, vote, text, author_reply FROM {table} WHERE addon_id = ? AND {matching} "
                           f"ORDER BY date DESC, {REVIEW_SEQ} LIMIT {int(query.limit)} OFFSET {int(query.offset)}",
                           [addon_id, *params])
            items = [AddonReview.model_validate(row) for row in _dicts(cursor)]
        finally:
            cursor.close()
        return AddonReviews(addon_id=addon_id, total=counts["total"], likes=counts["likes"],
                            dislikes=counts["dislikes"], offset=query.offset, limit=query.limit, items=items)

    def list_packages(self, addon_id: int, snapshot: date | None = None) -> list[AddonPackage]:
        state = self._current()
        table = state.package_table(snapshot)
        columns = ", ".join(name for name, _ in PACKAGE_COLUMNS if name != "addon_id")
        cursor = state.cursor()
        try:
            cursor.execute(f"SELECT {columns} FROM {table} WHERE addon_id = ? ORDER BY min_point_version", [addon_id])
            return [AddonPackage.model_validate({**row, "files": row["files"] or [],
                                                 "language_bytes": row["language_bytes"] or [],
                                                 "download_url": state.source.package_url(addon_id, row["file_name"])})
                    for row in _dicts(cursor)]
        finally:
            cursor.close()

    def get_aggregation(self, snapshot: date | None = None) -> Aggregation:
        row = self._select(
            "SELECT count(*) AS addon_number, count_if(has_github) AS addon_with_github_number, "
            "count_if(has_forum) AS addon_with_anki_forum_page_number, "
            "count_if(coalesce(github_tests_count, 0) > 0) AS addon_with_unit_tests_number, "
            "count(DISTINCT author_id) AS author_number FROM {rel}",
            [], snapshot)[0]
        return Aggregation.model_validate(row)

    def group_counts(self, field: GroupField, snapshot: date | None = None) -> dict[str, int]:
        if field in _SCALAR_GROUPS:
            expr = _SCALAR_GROUPS[field]
            sql = (f"SELECT coalesce(NULLIF({expr}, ''), '{NONE_GROUP}') AS k, count(*) AS n "
                   "FROM {rel} GROUP BY k")
        else:
            column = _LIST_GROUPS[field]
            sql = (f"SELECT k, count(*) AS n FROM (SELECT unnest(CASE WHEN len({column}) > 0 THEN {column} "
                   f"ELSE ['{NONE_GROUP}'] END) AS k FROM {{rel}}) GROUP BY k")
        return {row["k"]: int(row["n"]) for row in self._select(sql, [], snapshot)}

    def list_tags(self, snapshot: date | None = None) -> list[Tag]:
        state = self._current()
        table = state.tag_table(snapshot)
        cursor = state.cursor()
        try:
            cursor.execute(f'SELECT name, "group", description FROM {table} ORDER BY "group", name')
            return [Tag.model_validate(row) for row in _dicts(cursor)]
        finally:
            cursor.close()

    def list_anki_versions(self, snapshot: date | None = None) -> list[AnkiRelease]:
        state = self._current()
        table = state.anki_version_table(snapshot)
        cursor = state.cursor()
        try:
            cursor.execute(f"SELECT version, point_version, release_date FROM {table} ORDER BY point_version DESC")
            return [AnkiRelease.model_validate(row) for row in _dicts(cursor)]
        finally:
            cursor.close()

    def list_authors(self, sort: AuthorSort, limit: int, snapshot: date | None = None) -> list[AuthorSummary]:
        state = self._current()
        table = state.author_table(snapshot)
        info = state.author_info_table(snapshot)
        columns = ", ".join(f"t.{name}" for name, _, _ in AUTHOR_COLUMNS)
        cursor = state.cursor()
        try:
            cursor.execute(f"SELECT * FROM (SELECT {columns}, t.author_id AS id, i.name, i.github_users, i.forum_users "
                           f"FROM {table} t "
                           f"LEFT JOIN {info} i ON i.author_id = t.author_id) "
                           f"ORDER BY {_AUTHOR_SORT[sort]} DESC NULLS LAST, author_id LIMIT ?", [limit])
            return [AuthorSummary.model_validate(row) for row in _dicts(cursor)]
        finally:
            cursor.close()

    def get_author(self, author_id: int, snapshot: date | None = None) -> AuthorInfo | None:
        rows = self._select("SELECT author_id AS id, name, github_account, github_users, forum_users, addon_count, "
                            "likes, last_update FROM {ai} "
                            "WHERE author_id = ?", [author_id], snapshot)
        return AuthorInfo.model_validate(rows[0]) if rows else None

    def find_authors(self, name: str, snapshot: date | None = None) -> list[AuthorInfo]:
        key = name.strip().lower()
        rows = self._select("SELECT author_id AS id, name, github_account, github_users, forum_users, addon_count, "
                            "likes, last_update FROM {ai} "
                            "WHERE lower(name) = ? OR lower(github_account) = ? "
                            "OR list_contains(list_transform(github_users, lambda u: lower(u)), ?) "
                            "OR list_contains(list_transform(forum_users, lambda u: lower(u)), ?) "
                            "ORDER BY addon_count DESC, author_id", [key, key, key, key], snapshot)
        return [AuthorInfo.model_validate(row) for row in rows]

    def group_addons(self, query: GroupQuery, snapshot: date | None = None) -> GroupedAddons:
        resolved = snapshot or self._current().source.latest_date()
        clauses, params = _filters_sql(query.filters)
        where = _AND.join(clauses) or "true"
        values = (f"[CAST({_SCALAR_GROUPS[query.by]} AS VARCHAR)]" if query.by in _SCALAR_GROUPS
                  else _LIST_GROUPS[query.by])
        keys = f"coalesce(list_filter(list_distinct({values}), lambda x: coalesce(x, '') <> ''), [])"
        none_key = "[NULL::VARCHAR]" if query.include_none else "[]::VARCHAR[]"
        # m: matching addons with their group keys; k: one row per addon and key; g: the groups with their numbers.
        groups_sql = f"""
WITH m AS (SELECT *, {keys} AS group_keys FROM {{rel}} WHERE {where}),
k AS (SELECT unnest(CASE WHEN len(group_keys) > 0 THEN group_keys ELSE {none_key} END) AS key, id, title,
             coalesce(likes, 0) AS likes, coalesce(dislikes, 0) AS dislikes, NULLIF(update_date, '') AS update_date,
             github_user, coalesce(github_stars, 0) AS github_stars, {_REPO_KEY} AS repo FROM m),
repos AS (SELECT key, repo, max(github_stars) AS stars FROM k WHERE repo IS NOT NULL GROUP BY ALL),
g AS (SELECT key, count(*) AS addon_count, sum(likes) AS likes, sum(dislikes) AS dislikes,
             max(update_date) AS last_update, (SELECT coalesce(sum(stars), 0) FROM repos r WHERE r.key IS NOT DISTINCT
             FROM k.key) AS stars, first(github_user ORDER BY github_user) AS any_user
      FROM k GROUP BY key)"""
        totals = self._select(groups_sql + " SELECT (SELECT count(*) FROM m) AS matching, "
                              "(SELECT count(*) FROM m WHERE len(group_keys) = 0) AS without_value, "
                              "(SELECT count(*) FROM g) AS total_groups", params, snapshot)[0]
        order = f"{_GROUP_METRIC[query.metric]} DESC NULLS LAST, key NULLS LAST"
        rows = self._select(groups_sql + f" SELECT * EXCLUDE (any_user) FROM g ORDER BY {order} "
                            f"LIMIT {int(query.limit)} OFFSET {int(query.offset)}", params, snapshot)
        page_keys = [row["key"] for row in rows]
        examples = self._group_examples(groups_sql, params, page_keys, query, snapshot)
        labels = self._group_labels(groups_sql, params, page_keys, query.by, snapshot)
        groups = [AddonGroup(key=row["key"], label=labels.get(row["key"], row["key"] or NONE_GROUP),
                             addon_count=row["addon_count"], likes=int(row["likes"]), dislikes=int(row["dislikes"]),
                             stars=int(row["stars"]), last_update=row["last_update"],
                             examples=examples.get(row["key"], [])) for row in rows]
        return GroupedAddons(by=query.by, metric=query.metric, snapshot=resolved,
                             matching_addons=int(totals["matching"]), without_value=int(totals["without_value"]),
                             total_groups=int(totals["total_groups"]), offset=query.offset, limit=query.limit,
                             groups=groups)

    def _group_examples(self, groups_sql: str, params: list[Any], page_keys: list[str | None], query: GroupQuery,
                        snapshot: date | None) -> dict[str | None, list[GroupExample]]:
        if not query.examples or not page_keys:
            return {}
        rows = self._select(
            groups_sql + f" SELECT key, id, title FROM (SELECT key, id, title, row_number() OVER (PARTITION BY key "
            f"ORDER BY {_APPROVAL} DESC, id) AS n FROM k WHERE list_contains(?, key) OR (key IS NULL AND ?)) "
            "WHERE n <= ? ORDER BY key, n",
            [*params, [k for k in page_keys if k is not None], None in page_keys, query.examples], snapshot)
        result: dict[str | None, list[GroupExample]] = {}
        for row in rows:
            result.setdefault(row["key"], []).append(GroupExample(id=row["id"], title=row["title"] or ""))
        return result

    def _group_labels(self, groups_sql: str, params: list[Any], page_keys: list[str | None], by: GroupField,
                      snapshot: date | None) -> dict[str | None, str]:
        keys = [k for k in page_keys if k is not None]
        if by in (GroupField.FORK_STATUS, GroupField.COPY_STATUS):
            return {k: STATUS_LABELS[k] for k in keys}
        if not keys or by not in (GroupField.AUTHOR, GroupField.GITHUB_OWNER):
            return {}
        if by == GroupField.AUTHOR:
            rows = self._select("SELECT CAST(author_id AS VARCHAR) AS key, name AS label FROM {ai} "
                                "WHERE list_contains(?, CAST(author_id AS VARCHAR))", [keys], snapshot)
        else:
            rows = self._select(
                groups_sql + " SELECT key, first(github_user ORDER BY n DESC, github_user) AS label FROM "
                "(SELECT key, github_user, count(*) AS n FROM k WHERE list_contains(?, key) GROUP BY ALL) GROUP BY key",
                [*params, keys], snapshot)
        return {row["key"]: row["label"] for row in rows}

    def get_documentation(self) -> str:
        return self._current().source.readme() or "Anki addons dataset (no dataset card available)."

    def sql_overview(self) -> str:
        return sql_overview()

    def sql_schema(self, tables: list[str] | None = None) -> str:
        return schema_description(tables)

    def execute_readonly(self, sql: str, snapshot: date | None, max_rows: int, timeout_seconds: float) -> SqlResult:
        state = self._current()
        relation = state.relation(snapshot)
        tag_table = state.tag_table(snapshot)
        anki_version_table = state.anki_version_table(snapshot)
        review_table = state.review_table(snapshot)
        package_table = state.package_table(snapshot)
        author_table = state.author_table(snapshot)
        cursor = state.cursor()
        timer = threading.Timer(timeout_seconds, cursor.interrupt)
        try:
            validate_readonly_select(cursor, sql, {SQL_VIEW, TAGS_VIEW, ANKI_VERSIONS_VIEW, REVIEWS_VIEW, PACKAGES_VIEW,
                                                   AUTHORS_VIEW})
            helpers = ", ".join(HELPER_COLUMNS)
            cursor.execute(f"CREATE OR REPLACE TEMP VIEW {SQL_VIEW} AS SELECT * EXCLUDE ({helpers}) FROM {relation}")
            cursor.execute(f"CREATE OR REPLACE TEMP VIEW {TAGS_VIEW} AS SELECT * FROM {tag_table}")
            cursor.execute(f"CREATE OR REPLACE TEMP VIEW {ANKI_VERSIONS_VIEW} AS SELECT * FROM {anki_version_table}")
            cursor.execute(f"CREATE OR REPLACE TEMP VIEW {REVIEWS_VIEW} AS "
                           f"SELECT * EXCLUDE ({REVIEW_SEQ}) FROM {review_table}")
            cursor.execute(f"CREATE OR REPLACE TEMP VIEW {PACKAGES_VIEW} AS SELECT * FROM {package_table}")
            cursor.execute(f"CREATE OR REPLACE TEMP VIEW {AUTHORS_VIEW} AS SELECT * FROM {author_table}")
            timer.start()
            try:
                cursor.execute(sql)
                rows = cursor.fetchmany(max_rows + 1)
            except duckdb.InterruptException as e:
                raise InvalidQuery(f"Query exceeded the {timeout_seconds}s time limit") from e
            except duckdb.BinderException as e:
                raise InvalidQuery(f"SQL error: {e} (get_sql_schema lists the columns)") from e
            except duckdb.Error as e:
                raise InvalidQuery(f"SQL error: {e}") from e
            columns = [d[0] for d in cursor.description or []]
            truncated = len(rows) > max_rows
            rows = rows[:max_rows]
            return SqlResult(columns=columns, rows=[[json_safe(v) for v in row] for row in rows],
                             row_count=len(rows), truncated=truncated)
        finally:
            timer.cancel()
            cursor.close()

from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from anki_addons_mcp.adapters.hf_parquet.repository import DuckDbAddonRepository
from anki_addons_mcp.adapters.hf_parquet.sql import SQL_EXAMPLES, SQL_TABLES, authors_select
from anki_addons_mcp.domain.errors import InvalidQuery
from anki_addons_mcp.domain.ports import SqlQueryable
from tests.fixtures.dataset import KANJI, LEGACY, NEW_ADDON, OCCLUSION, OLD, SAME_AUTHOR


def test_is_sql_queryable(duckdb_repository: DuckDbAddonRepository) -> None:
    assert isinstance(duckdb_repository, SqlQueryable)
    assert "github_stars" in duckdb_repository.sql_schema()


def test_select(duckdb_repository: DuckDbAddonRepository) -> None:
    result = duckdb_repository.execute_readonly(
        "WITH t AS (SELECT * FROM addons WHERE has_github) SELECT license, count(*) AS n FROM t "
        "GROUP BY 1 ORDER BY n DESC, 1 LIMIT 1", None, 10, 5)
    assert result.columns == ["license", "n"]
    assert result.rows == [["MIT", 4]]
    assert not result.truncated


def test_snapshot_and_complex_values(duckdb_repository: DuckDbAddonRepository) -> None:
    result = duckdb_repository.execute_readonly("SELECT count(*), max(branches) FROM addons", OLD, 10, 5)
    assert result.rows[0][0] == 8
    assert isinstance(result.rows[0][1], list)


def test_tags_table(duckdb_repository: DuckDbAddonRepository) -> None:
    assert "Table `tags`" in duckdb_repository.sql_schema()
    result = duckdb_repository.execute_readonly(
        'SELECT t."group", count(*) AS n FROM (SELECT unnest(ai_tags) AS tag FROM addons) a '
        'JOIN tags t ON t.name = a.tag GROUP BY 1 ORDER BY 1', None, 10, 5)
    assert result.rows == [["function", 11], ["status", 3]]
    helpers = duckdb_repository.execute_readonly("SELECT * FROM addons LIMIT 1", OLD, 10, 5)
    assert "tags_text" not in helpers.columns
    assert "ai_tags" in helpers.columns



def test_anki_versions_table(duckdb_repository: DuckDbAddonRepository) -> None:
    assert "Table `anki_versions`" in duckdb_repository.sql_schema()
    latest = duckdb_repository.execute_readonly(
        "SELECT version, point_version FROM anki_versions ORDER BY point_version DESC LIMIT 2", None, 10, 5)
    assert latest.rows == [["26.09.3", 260903], ["26.09", 260900]]
    joined = duckdb_repository.execute_readonly(
        "SELECT v.version, count(*) FROM addons a JOIN anki_versions v ON v.point_version = a.anki_point_version "
        "GROUP BY 1 ORDER BY 1", None, 10, 5)
    assert joined.rows
    old = duckdb_repository.execute_readonly("SELECT count(*) FROM anki_versions", OLD, 10, 5)
    assert old.rows == [[0]]


def test_reviews_table(duckdb_repository: DuckDbAddonRepository) -> None:
    assert "Table `reviews`" in duckdb_repository.sql_schema()
    counts = duckdb_repository.execute_readonly(
        "SELECT a.title, r.vote, count(*) FROM reviews r JOIN addons a ON a.id = r.addon_id GROUP BY ALL "
        "ORDER BY ALL", None, 10, 5)
    assert counts.rows == [["Image Occlusion Plus", "like", 1], ["Kanji Helper", "dislike", 2],
                           ["Kanji Helper", "like", 3]]
    columns = duckdb_repository.execute_readonly("SELECT * FROM reviews LIMIT 1", None, 10, 5).columns
    assert columns == ["addon_id", "date", "vote", "text", "author_reply"]
    old = duckdb_repository.execute_readonly("SELECT count(*) FROM reviews", OLD, 10, 5)
    assert old.rows == [[3]]


def test_packages_table(duckdb_repository: DuckDbAddonRepository) -> None:
    assert "Table `packages`" in duckdb_repository.sql_schema()
    joined = duckdb_repository.execute_readonly(
        "SELECT a.title, count(*), sum(p.python_lines), max(len(p.files)) FROM packages p "
        "JOIN addons a ON a.id = p.addon_id GROUP BY 1 ORDER BY 1", None, 10, 5)
    assert joined.rows == [["Image Occlusion Plus", 1, 900, 1], ["Kanji Helper", 2, 570, 3]]
    columns = duckdb_repository.execute_readonly("SELECT * FROM packages LIMIT 1", None, 10, 5).columns
    assert columns == ["addon_id", "file_name", "min_point_version", "updated", "size_bytes", "manifest_json",
                       "config_json", "file_count", "uncompressed_bytes", "python_file_count", "python_lines", "files",
                       "language_bytes", "clamav_signatures", "clamav_database_version", "license", "license_source",
                       "license_file"]
    scanned = duckdb_repository.execute_readonly(
        "SELECT file_name[:2], clamav_signatures, clamav_database_version, license, license_source, license_file "
        "FROM packages ORDER BY addon_id, min_point_version", None, 10, 5)
    assert scanned.rows == [["0-", ["PUA.Win.Packer.Upx-1"], 28183, "MIT", "header", None],
                            ["25", [], 28183, "MIT", "file", "LICENSE"], ["66", [], 28183, None, None, "LICENSE.txt"]]
    old = duckdb_repository.execute_readonly("SELECT count(*), count(license), count(clamav_signatures) FROM packages",
                                             OLD, 10, 5)
    assert old.rows == [[0, 0, 0]]


# The package's language wins; before 2026-11-01 there are no packages, so the GitHub repo's is used.
@pytest.mark.parametrize(("snapshot", "expected"), [(None, "Python"), (OLD, "JavaScript")])
def test_primary_language_column(duckdb_repository: DuckDbAddonRepository, snapshot: date | None,
                                 expected: str) -> None:
    result = duckdb_repository.execute_readonly(
        f"SELECT github_primary_language, primary_language FROM addons WHERE id = {OCCLUSION}", snapshot, 10, 5)
    assert result.rows == [["JavaScript", expected]]


# The package struct is null-typed where no addon has a package, and the license columns bind on every snapshot.
@pytest.mark.parametrize(("snapshot", "expected"), [(None, ["MIT", "package_file", [], "MIT", "file"]),
                                                    (OLD, ["MIT", "readme", None, None, None])])
def test_license_columns(duckdb_repository: DuckDbAddonRepository, snapshot: date | None,
                         expected: list[object]) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT license, license_source, package.clamav_signatures, package.license, package.license_source "
        f"FROM addons WHERE id = {KANJI}", snapshot, 10, 5)
    assert result.rows == [expected]


# forum.created_by is absent in snapshots built before dataset 2.4: the column binds there as NULL.
@pytest.mark.parametrize(("snapshot", "expected"), [(None, [[KANJI, "alice"], [OCCLUSION, "reporter"]]),
                                                    (OLD, [[KANJI, None], [OCCLUSION, None]])])
def test_forum_created_by_column(duckdb_repository: DuckDbAddonRepository, snapshot: date | None,
                                 expected: list[list[object]]) -> None:
    result = duckdb_repository.execute_readonly(
        f"SELECT id, forum_created_by FROM addons WHERE id IN ({KANJI}, {OCCLUSION}) ORDER BY id = {OCCLUSION}",
        snapshot, 10, 5)
    assert result.rows == expected


# Snapshots built before dataset 2.5 and 2.6 have no forum.shared_with and github.owner_anki_contributions fields:
# the columns bind there as NULL.
@pytest.mark.parametrize(("snapshot", "expected"), [(None, [[KANJI, [SAME_AUTHOR], 3], [OCCLUSION, [], 120]]),
                                                    (OLD, [[KANJI, None, None], [OCCLUSION, None, None]])])
def test_forum_shared_with_and_owner_anki_contributions_columns(duckdb_repository: DuckDbAddonRepository,
                                                                snapshot: date | None,
                                                                expected: list[list[object]]) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT id, forum_shared_with, github_owner_anki_contributions FROM addons "
        f"WHERE id IN ({KANJI}, {OCCLUSION}) ORDER BY id = {OCCLUSION}", snapshot, 10, 5)
    assert result.rows == expected


def test_authors_select_without_optional_columns(tmp_path: Path) -> None:
    """An authors.parquet built before dataset 2.6 binds anki_contributions and github_account as NULL."""
    path = tmp_path / "authors.parquet"
    pq.write_table(pa.table({"author_id": [1], "addon_count": [1], "addon_ids": [[1]], "forked_addon_count": [0],
                             "shared_item_count": [1], "likes": [2], "dislikes": [0],
                             "first_update": pa.array([date(2026, 1, 1)], pa.date32()),
                             "last_update": pa.array([date(2026, 2, 1)], pa.date32())}), path)
    rows = duckdb.connect().execute("SELECT author_id, likes, anki_contributions, github_account "
                                    f"FROM ({authors_select(str(path))})")
    assert rows.fetchall() == [(1, 2, None, None)]


def test_authors_table(duckdb_repository: DuckDbAddonRepository) -> None:
    assert "Table `authors`" in duckdb_repository.sql_schema()
    columns = duckdb_repository.execute_readonly("SELECT * FROM authors LIMIT 1", None, 10, 5).columns
    assert columns == ["author_id", "addon_count", "addon_ids", "forked_addon_count", "shared_item_count", "likes",
                       "dislikes", "first_update", "last_update", "anki_contributions", "github_account"]
    # The account is plain text, without the quotes of the JSON it is read through.
    accounts = duckdb_repository.execute_readonly(
        "SELECT author_id, github_account FROM authors WHERE github_account IS NOT NULL ORDER BY author_id",
        None, 10, 5)
    assert accounts.rows == [[KANJI, "Alice"], [LEGACY, "Dave-New"]]
    joined = duckdb_repository.execute_readonly(
        "SELECT au.author_id, au.addon_count, count(*), au.first_update, au.last_update FROM authors au "
        "JOIN addons a ON a.author_id = au.author_id GROUP BY ALL ORDER BY au.addon_count DESC LIMIT 1", None, 10, 5)
    assert joined.rows == [[KANJI, 3, 3, "2025-11-11", "2026-09-20"]]


# A snapshot without authors.parquet has an empty, typed table, so the same SQL binds on every snapshot.
def test_authors_table_missing(duckdb_repository: DuckDbAddonRepository) -> None:
    old = duckdb_repository.execute_readonly(
        "SELECT count(*), sum(likes), max(last_update), max(len(addon_ids)) FROM authors", OLD, 10, 5)
    assert old.rows == [[0, None, None, None]]


def test_anki_versions_release_date_column(duckdb_repository: DuckDbAddonRepository) -> None:
    latest = duckdb_repository.execute_readonly(
        "SELECT release_date FROM anki_versions ORDER BY point_version DESC LIMIT 1", None, 10, 5)
    assert latest.rows == [["2026-09-23"]]
    old = duckdb_repository.execute_readonly("SELECT count(release_date) FROM anki_versions", OLD, 10, 5)
    assert old.rows == [[0]]


# The columns stay typed where the parquet field is null-typed, so the same SQL binds on every snapshot.
@pytest.mark.parametrize(("snapshot", "expected"), [(None, [2, 1, 6, 1, 2, 75, 1, 12.5]),
                                                    (OLD, [0, 0, 0, 0, 0, None, 0, None])])
def test_dataset_4_1_columns(duckdb_repository: DuckDbAddonRepository, snapshot: date | None,
                             expected: list[object]) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT count(package), count(*) FILTER (len(github_releases) > 0), count(github_contributors), "
        "count(*) FILTER (github_commits_last_year > 0), count(*) FILTER (package.size_bytes > 0), "
        "sum(github_releases[2].assets[1].download_count), count(*) FILTER (NOT github_has_issues_enabled), "
        "max(github_median_first_response_hours) FROM addons", snapshot, 10, 5)
    assert result.rows == [expected]


# Dataset 4.2.0 renamed github.forks and added package languages (Linguist names since 4.2.1); package is
# null-typed in OLD.
@pytest.mark.parametrize(("snapshot", "expected"), [(None, [7, 2, 1, 3]), (OLD, [6, 0, 0, 0])])
def test_dataset_4_2_columns(duckdb_repository: DuckDbAddonRepository, snapshot: date | None,
                             expected: list[object]) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT (SELECT sum(github_fork_count) FROM addons), "
        "(SELECT count(package.primary_language) FROM addons), "
        "(SELECT count(*) FROM addons WHERE list_contains(list_transform(package.language_bytes, lambda x: x.name), "
        "'Handlebars')), "
        "(SELECT count(*) FROM packages WHERE len(language_bytes) > 0)", snapshot, 10, 5)
    assert result.rows == [expected]


# Dataset 4.3.0 added duplicates, shared repos and the manifest path; OLD has neither duplicates nor repo_sharing.
@pytest.mark.parametrize(("snapshot", "expected"), [(None, [1, 1, 2, 3, 2]), (OLD, [0, 0, 2, 0, 2])])
def test_dataset_4_3_columns(duckdb_repository: DuckDbAddonRepository, snapshot: date | None,
                             expected: list[object]) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT count(*) FILTER (duplicate_of.evidence = 'same_package'), sum(len(duplicates)), "
        "count(*) FILTER (len(github_shared_with) > 0), count(github_repo_sharing), count(github_manifest_path) "
        "FROM addons", snapshot, 10, 5)
    assert result.rows == [expected]


@pytest.mark.parametrize("snapshot", [None, OLD])
def test_package_size_kb_column(duckdb_repository: DuckDbAddonRepository, snapshot: date | None) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT count(*), count(package_size_kb) FROM addons", snapshot, 10, 5)
    assert result.rows == [[8, 7]]


@pytest.mark.parametrize(("snapshot", "expected"), [(None, [6, 8, 1]), (OLD, [0, 8, 2])])
def test_dataset_2_4_columns(duckdb_repository: DuckDbAddonRepository, snapshot: date | None,
                             expected: list[int]) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT count(DISTINCT author_id), count(description_html), count_if(description_pre_wrap) FROM addons",
        snapshot, 10, 5)
    assert result.rows == [expected]


@pytest.mark.parametrize(("snapshot", "expected"), [(None, [4, 3, 1]), (OLD, [3, 2, 0])])
def test_dataset_2_5_columns(duckdb_repository: DuckDbAddonRepository, snapshot: date | None,
                             expected: list[int]) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT count(forked_from), count_if(len(forks) > 0), count(github_fork_source) FROM addons",
        snapshot, 10, 5)
    assert result.rows == [expected]


def test_fork_evidence_column(duckdb_repository: DuckDbAddonRepository) -> None:
    result = duckdb_repository.execute_readonly(
        "SELECT forked_from.id, forked_from.evidence FROM addons WHERE forked_from IS NOT NULL ORDER BY 1, 2", None, 10,
        5)
    assert result.rows == [[KANJI, "ai"], [KANJI, "github_fork"], [LEGACY, "ai"], [NEW_ADDON, "override"]]


def test_row_cap(duckdb_repository: DuckDbAddonRepository) -> None:
    result = duckdb_repository.execute_readonly("SELECT id FROM addons", None, 3, 5)
    assert result.row_count == 3
    assert result.truncated


def test_timeout(duckdb_repository: DuckDbAddonRepository) -> None:
    with pytest.raises(InvalidQuery, match="time limit"):
        duckdb_repository.execute_readonly(
            "SELECT count(*) FROM addons a, addons b, addons c, addons d, addons e, addons f, addons g, addons h, "
            "addons i, addons j WHERE hash(a.id, b.id, c.id, d.id, e.id, f.id, g.id, h.id, i.id, j.id) = 0",
            None, 3, 0.2)


@pytest.mark.parametrize("sql", [
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM '/etc/passwd'",
    "FROM 'data.parquet'",
    "SELECT * FROM snap_20261001",
    "SELECT * FROM main.addons",
    "SELECT * FROM duckdb_settings()",
    "SELECT getenv('HOME')",
    "SELECT 1; SELECT 2",
    "COPY (SELECT 1) TO '/tmp/x.csv'",
    "ATTACH '/tmp/x.db'",
    "INSTALL httpfs",
    "PRAGMA version",
    "SET threads = 1",
    "CREATE TABLE x AS SELECT 1",
    "DROP VIEW addons",
    "SELECT * FROM addons WHERE id IN (SELECT id FROM glob('*'))",
    "not sql at all",
])
def test_rejected(duckdb_repository: DuckDbAddonRepository, sql: str) -> None:
    with pytest.raises(InvalidQuery):
        duckdb_repository.execute_readonly(sql, None, 10, 5)


def test_sql_overview_is_short(duckdb_repository: DuckDbAddonRepository) -> None:
    overview = duckdb_repository.sql_overview()
    assert len(overview) < 3000
    assert all(f"`{table}`" in overview for table in SQL_TABLES)
    assert "github_stars" not in overview


# The examples in the query_sql description run on every snapshot.
@pytest.mark.parametrize("snapshot", [None, OLD])
@pytest.mark.parametrize(("title", "sql"), SQL_EXAMPLES)
def test_sql_examples_run(duckdb_repository: DuckDbAddonRepository, snapshot: date | None, title: str,
                          sql: str) -> None:
    result = duckdb_repository.execute_readonly(sql, snapshot, 50, 5)
    assert result.columns, title


def test_sql_schema_per_table(duckdb_repository: DuckDbAddonRepository) -> None:
    authors = duckdb_repository.sql_schema(["authors"])
    assert authors.startswith("Table `authors`")
    assert "Table `addons`" not in authors
    assert all(f"Table `{table}`" in duckdb_repository.sql_schema() for table in SQL_TABLES)
    with pytest.raises(InvalidQuery, match="Unknown table"):
        duckdb_repository.sql_schema(["users"])


def test_binder_error_points_to_the_schema(duckdb_repository: DuckDbAddonRepository) -> None:
    with pytest.raises(InvalidQuery, match="get_sql_schema"):
        duckdb_repository.execute_readonly("SELECT no_such_column FROM addons", None, 10, 5)

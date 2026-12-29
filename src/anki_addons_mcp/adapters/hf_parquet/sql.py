import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import duckdb

from anki_addons_mcp.domain.errors import InvalidQuery

_ISO_TIMESTAMP = "VARCHAR, ISO timestamp"
_UNTRACKED = "; NULL in snapshots before 2026-11-01 and when GitHub gave no answer"
# Explicit types: these fields are null-typed in snapshots before 2026-11-01, and SQL over them must bind on every one.
_PACKAGE_TYPE = ("STRUCT(file_name VARCHAR, updated VARCHAR, size_bytes BIGINT, file_count BIGINT, "
                 "uncompressed_bytes BIGINT, python_file_count BIGINT, python_lines BIGINT, primary_language VARCHAR, "
                 "language_bytes STRUCT(name VARCHAR, bytes BIGINT)[], clamav_signatures VARCHAR[], license VARCHAR, "
                 "license_source VARCHAR)")
_RELEASES_TYPE = ("STRUCT(tag_name VARCHAR, name VARCHAR, published_at VARCHAR, prerelease BOOLEAN, "
                  "assets STRUCT(name VARCHAR, size BIGINT, download_count BIGINT)[])[]")
_CONTRIBUTORS_TYPE = "STRUCT(login VARCHAR, contributions BIGINT)[]"

FLAT_COLUMNS: list[tuple[str, str, str]] = [
    ("id", "id", "BIGINT, AnkiWeb addon id"),
    ("title", "anki_web.title", "VARCHAR"),
    ("url", "anki_web.addon_page_url", "VARCHAR, AnkiWeb page"),
    ("contact_author_url", "anki_web.contact_author_url", "VARCHAR"),
    ("rating", "anki_web.rating", "BIGINT, AnkiWeb total votes (likes + dislikes), not a quality score"),
    ("likes", "anki_web.likes", "BIGINT"),
    ("dislikes", "anki_web.dislikes", "BIGINT"),
    ("update_date", "anki_web.update_date", "VARCHAR, YYYY-MM-DD of the last AnkiWeb upload"),
    ("anki_version", "anki_web.anki_version",
     "VARCHAR, newest supported Anki version as AnkiWeb lists it: '25.02~' (tested), '<=2.1.66' (hard), '' (unknown)"),
    ("anki_point_version", "anki_web.anki_point_version",
     "BIGINT, anki_version as Anki's point version: 2.1.x -> x, YY.MM[.PP] -> YYMMPP (sortable)"),
    ("anki_version_kind", "anki_web.anki_version_kind",
     ("VARCHAR, meaning of the upper version: 'hard' (Anki disables the addon on newer versions), "
      "'tested' (tested up to it, newer still run it), 'open' (no upper limit), 'unknown'")),
    ("branches", "anki_web.branches",
     ("STRUCT(min_version, max_version, updated, min_point_version, max_point_version, max_version_kind)[], "
      "AnkiWeb branches; raw max_version '+' = open, 'B+' = tested, 'B' = hard, empty = unknown")),
    ("links", "anki_web.links",
     ("STRUCT(url, section, count, texts VARCHAR[])[], links found on the AnkiWeb page; "
      "section 'description' or 'contact_author', texts = anchor texts")),
    ("ai_declaration_markers", "anki_web.ai_declaration_markers", "VARCHAR[], AI-usage words in the description"),
    ("description_language", "anki_web.description_language", "VARCHAR, ISO code"),
    ("description_language_confidence", "anki_web.description_language_confidence", "DOUBLE"),
    ("description", "anki_web.description", "VARCHAR, AnkiWeb description as plain text"),
    ("description_html", "anki_web.description_html",
     "VARCHAR, AnkiWeb description as the author's HTML; not sanitized"),
    ("description_pre_wrap", "anki_web.description_pre_wrap",
     "BOOLEAN, AnkiWeb renders the description with preserved line breaks"),
    ("other_items_count", "anki_web.other_items_count",
     "BIGINT, other items the author shared on AnkiWeb (shared decks included)"),
    ("package_size_kb", "anki_web.package_size_kb",
     "BIGINT, package size shown on AnkiWeb in kB, rounded to 10 kB: 0 = under 10 kB, NULL = not shown"),
    ("author_id", "CAST(json_extract(to_json(author), '$.id') AS BIGINT)",
     ("BIGINT, derived AnkiWeb author: the smallest addon id among the author's addons, an anonymous label; "
      "NULL in snapshots collected before authors were tracked")),
    ("author_addon_count", "CAST(json_extract(to_json(author), '$.addon_count') AS BIGINT)",
     "BIGINT, number of the author's addons in the snapshot"),
    ("forked_from", "forked_from",
     ("STRUCT(id BIGINT, evidence VARCHAR), the addon this one was forked from or NULL (at most one); "
      "evidence 'github_fork', "
      "'ai' (LLM-detected, may be inaccurate) or 'override'; detection is incomplete")),
    ("forks", "forks", "BIGINT[], addons forked from this one (the reverse of forked_from)"),
    ("duplicate_of", "duplicate_of",
     ("STRUCT(id BIGINT, evidence VARCHAR), the addon this one is a copy of or NULL; evidence 'same_package' "
      "(the newest packages are byte-identical; the best rated of a group is the original) or 'override'; "
      "always NULL in snapshots before 2026-11-01, which have no packages")),
    ("duplicates", "duplicates", "BIGINT[], copies of this addon (the reverse of duplicate_of)"),
    ("package", f"TRY_CAST(package AS {_PACKAGE_TYPE})",
     (f"{_PACKAGE_TYPE}, the .ankiaddon package of the branch with the highest min_point_version (see `packages`); "
      "primary_language is the language with the most bytes, ignoring data formats such as JSON, CSV or YAML; "
      "language names are GitHub Linguist names such as 'Python', as in github_primary_language; "
      "clamav_signatures, license and license_source as in `packages`; "
      "NULL when the snapshot holds no package of the addon, always in snapshots before 2026-11-01")),
    ("primary_language", f"coalesce(TRY_CAST(package AS {_PACKAGE_TYPE}).primary_language, github.primary_language)",
     ("VARCHAR, main programming language: package.primary_language, else github_primary_language; NULL when "
      "neither is known; packages exist from 2026-11-01 on")),
    ("license", "license.spdx_id",
     ("VARCHAR, the addon's license as an SPDX id (MIT, GPL-3.0, ...) from the first source naming one; 'AGPL-3.0' "
      "with license_source 'ankiweb_terms' when none does, as the AnkiWeb terms assume it; NULL there in snapshots "
      "built before that rule, which is not proof of no license")),
    ("license_source", "license.source",
     ("VARCHAR, where license comes from, strongest first: 'package_file', 'github', 'package_header' (.py headers; "
      "many copy Anki's AGPL header), 'readme', 'description', 'ankiweb_terms' (no source names one: AGPL-3.0 "
      "assumed); no package sources before 2026-11-01")),
    ("has_github", "github IS NOT NULL", "BOOLEAN"),
    ("github_user", "github.user", "VARCHAR"),
    ("github_repo", "github.repo", "VARCHAR"),
    ("github_repo_source", "github.repo_source",
     "VARCHAR, how the repo was matched: 'override', 'contact_author', 'self_reference', 'ai', 'most_linked'"),
    ("github_shared_with", "github.shared_with",
     ("BIGINT[], other addons with the same repo, empty when not shared; repo-level github_* columns repeat "
      "across them: count each repo once before summing")),
    ("github_repo_sharing", "github.repo_sharing",
     ("VARCHAR, 'same_author' or 'cross_author' when the repo is shared; NULL otherwise or when an author is "
      "unknown (always in snapshots before 2026-11-01)")),
    # to_json: snapshots built before dataset 2.6 have no owner_anki_contributions field in the github struct.
    ("github_owner_anki_contributions",
     "TRY_CAST(json_extract(to_json(github), '$.owner_anki_contributions') AS BIGINT)",
     ("BIGINT, commits the repo owner made to Anki itself (ankitects/anki), counting only commits made with a GitHub "
      "account: a sign of knowing Anki's internals; 0 for an owner who made none, an organization included; NULL "
      "without a repo and in snapshots before 2026-12-29")),
    ("github_fork_source", "github.fork_source",
     "VARCHAR, root repo (owner/repo) of the GitHub fork network when the repo is a GitHub fork"),
    ("github_languages", "github.languages", "VARCHAR[], the names of github_language_bytes, most bytes first"),
    ("github_stars", "github.stars", "BIGINT"),
    ("github_last_commit", "github.last_commit", _ISO_TIMESTAMP),
    ("github_links", "github.links", "STRUCT(url, user, repo)[]"),
    ("github_action_count", "github.action_count", "BIGINT, GitHub Actions workflows"),
    ("github_tests_count", "github.tests_count", "BIGINT, test files"),
    ("github_license", "github.license",
     ("VARCHAR, SPDX id GitHub detects in the repo; 'NOASSERTION' for a license file GitHub cannot identify; "
      "the addon's license is the license column")),
    ("github_fork_count", "github.fork_count", "BIGINT, GitHub fork count of the repo; unrelated to forks/forked_from"),
    ("github_open_issues", "github.open_issues",
     "BIGINT, open issues and open pull requests together; see github_open_issue_count, github_open_pr_count"),
    ("github_size_kb", "github.size_kb", "BIGINT"),
    ("github_topics", "github.topics", "VARCHAR[]"),
    ("github_repo_description", "github.repo_description", "VARCHAR"),
    ("github_homepage", "github.homepage", "VARCHAR"),
    ("github_archived", "github.archived", "BOOLEAN"),
    ("github_pushed_at", "github.pushed_at", _ISO_TIMESTAMP),
    ("github_created_at", "github.created_at", _ISO_TIMESTAMP),
    ("github_primary_language", "github.primary_language", "VARCHAR"),
    ("github_language_bytes", "github.language_bytes", "STRUCT(name, bytes)[]"),
    ("github_manifest", "CAST(to_json(github.manifest) AS VARCHAR)",
     ("VARCHAR, JSON of the addon's own manifest.json in the repo, at github_manifest_path; NULL when a repo "
      "of several addons has none clearly this addon's; "
      "min/max_point_version as written (negative max = hard), min/max_version and max_version_kind parsed")),
    ("github_manifest_path", "github.manifest_path", "VARCHAR, path of the addon's manifest.json in the repo"),
    ("github_dependencies", "TRY_CAST(github.dependencies AS VARCHAR[])", "VARCHAR[], Python dependencies"),
    ("github_readme", "TRY_CAST(github.readme AS VARCHAR)", "VARCHAR, README text"),
    ("github_ai_tooling_markers", "github.ai_tooling_markers", "VARCHAR[], AI coding tool traces in the repo"),
    ("github_releases", f"TRY_CAST(github.releases AS {_RELEASES_TYPE})",
     f"{_RELEASES_TYPE}, the newest 100 GitHub releases, drafts excluded{_UNTRACKED}"),
    ("github_release_count", "TRY_CAST(github.release_count AS BIGINT)", f"BIGINT, length of github_releases{_UNTRACKED}"),
    ("github_latest_release_tag", "TRY_CAST(github.latest_release_tag AS VARCHAR)",
     f"VARCHAR, tag of the newest release that is not a prerelease{_UNTRACKED}"),
    ("github_latest_release_at", "TRY_CAST(github.latest_release_at AS VARCHAR)",
     f"{_ISO_TIMESTAMP} of the newest release that is not a prerelease{_UNTRACKED}"),
    ("github_release_downloads", "TRY_CAST(github.release_downloads AS BIGINT)",
     f"BIGINT, asset downloads over the listed releases; only counts installs distributed through GitHub{_UNTRACKED}"),
    ("github_contributors", f"TRY_CAST(github.contributors AS {_CONTRIBUTORS_TYPE})",
     (f"{_CONTRIBUTORS_TYPE}, most active first, at most 100; commits without a GitHub account are not "
      f"counted{_UNTRACKED}")),
    ("github_contributor_count", "TRY_CAST(github.contributor_count AS BIGINT)",
     f"BIGINT, length of github_contributors{_UNTRACKED}"),
    ("github_weekly_commits", "TRY_CAST(github.weekly_commits AS BIGINT[])",
     f"BIGINT[], commits to the default branch in each of the last 52 weeks, oldest first{_UNTRACKED}"),
    ("github_commits_last_year", "TRY_CAST(github.commits_last_year AS BIGINT)",
     f"BIGINT, sum of github_weekly_commits{_UNTRACKED}"),
    ("github_open_issue_count", "TRY_CAST(github.open_issue_count AS BIGINT)", f"BIGINT{_UNTRACKED}"),
    ("github_closed_issue_count", "TRY_CAST(github.closed_issue_count AS BIGINT)", f"BIGINT{_UNTRACKED}"),
    ("github_open_pr_count", "TRY_CAST(github.open_pr_count AS BIGINT)", f"BIGINT{_UNTRACKED}"),
    ("github_closed_pr_count", "TRY_CAST(github.closed_pr_count AS BIGINT)",
     f"BIGINT, pull requests closed without merging{_UNTRACKED}"),
    ("github_merged_pr_count", "TRY_CAST(github.merged_pr_count AS BIGINT)", f"BIGINT{_UNTRACKED}"),
    ("github_has_issues_enabled", "TRY_CAST(github.has_issues_enabled AS BOOLEAN)",
     f"BOOLEAN, false = issues are turned off, unlike a repo with no issues{_UNTRACKED}"),
    ("github_last_issue_closed_at", "TRY_CAST(github.last_issue_closed_at AS VARCHAR)",
     f"{_ISO_TIMESTAMP}, latest close among the 20 most recently updated closed issues{_UNTRACKED}"),
    ("github_median_first_response_hours", "TRY_CAST(github.median_first_response_hours AS DOUBLE)",
     ("DOUBLE, median wait for a first response over the newest 100 issues and 100 pull requests; unanswered items are "
      f"left out, so a low value can hide ignored issues{_UNTRACKED}")),
    ("github_first_response_sample", "TRY_CAST(github.first_response_sample AS BIGINT)",
     f"BIGINT, items behind github_median_first_response_hours{_UNTRACKED}"),
    ("github_outside_pr_merge_share", "TRY_CAST(github.outside_pr_merge_share AS DOUBLE)",
     f"DOUBLE, github_outside_prs_merged / github_outside_prs_decided, NULL when none were decided{_UNTRACKED}"),
    ("github_outside_prs_decided", "TRY_CAST(github.outside_prs_decided AS BIGINT)",
     ("BIGINT, among the newest 100 pull requests, those merged or closed that were opened by neither a bot nor an "
      f"owner, organization member or collaborator{_UNTRACKED}")),
    ("github_outside_prs_merged", "TRY_CAST(github.outside_prs_merged AS BIGINT)",
     f"BIGINT, how many of github_outside_prs_decided were merged{_UNTRACKED}"),
    ("has_forum", "forum IS NOT NULL AND forum.anki_forum_url IS NOT NULL", "BOOLEAN"),
    ("forum_url", "forum.anki_forum_url", "VARCHAR"),
    ("forum_topic_slug", "forum.topic_slug", "VARCHAR"),
    ("forum_topic_id", "forum.topic_id", "BIGINT"),
    ("forum_last_posted_at", "TRY_CAST(forum.last_posted_at AS VARCHAR)", "VARCHAR, timestamp"),
    ("forum_posts_count", "TRY_CAST(forum.posts_count AS BIGINT)", "BIGINT"),
    ("forum_topic_source", "forum.topic_source",
     ("VARCHAR, how the topic was found: 'override', 'contact_author', 'ai' (a description link an LLM confirmed "
      "as the addon's own topic), 'most_linked' (an unverified description link), 'title_match' (a forum Add-ons "
      "topic the page doesn't link, matched by title and confirmed by an LLM), 'topic_link' (such a topic whose "
      "first post links the addon's AnkiWeb page, by its author or confirmed by an LLM; it wins over "
      "'title_match'), 'package_link' (such a topic a file of the newest package links, confirmed by an LLM), "
      "'topic_code' (such a topic whose first post names the addon's AnkiWeb code without linking it, by its "
      "author or confirmed by an LLM)")),
    # to_json: snapshots built before dataset 2.4 have no created_by field in the forum struct.
    ("forum_created_by", "json_extract_string(to_json(forum), '$.created_by')",
     ("VARCHAR, Anki Forum username of the user who opened the topic: often the addon's author, but not always; "
      "NULL in snapshots built before dataset 2.4")),
    # to_json: snapshots built before dataset 2.5 have no shared_with field in the forum struct.
    ("forum_shared_with", "TRY_CAST(json_extract(to_json(forum), '$.shared_with') AS BIGINT[])",
     ("BIGINT[], other addons with the same forum topic, empty when not shared; forum_posts_count, "
      "forum_last_posted_at and forum_created_by repeat across them: count each topic once before summing; NULL "
      "without a topic and in snapshots built before dataset 2.5")),
    ("ai_summary", "ai.summary", "VARCHAR, LLM-generated summary (may be inaccurate)"),
    ("ai_model", "ai.model", "VARCHAR, model that wrote ai_summary"),
    ("ai_tags", "ai.tags", "VARCHAR[], LLM-picked tags (may be inaccurate), names from the `tags` table"),
]
TOPICS_TEXT = "topics_text"
TAGS_TEXT = "tags_text"
HELPER_COLUMNS = [TOPICS_TEXT, TAGS_TEXT]
SEARCH_COLUMNS = ["title", "description", "ai_summary", TOPICS_TEXT, TAGS_TEXT, "github_repo_description"]
SQL_VIEW = "addons"
TAGS_VIEW = "tags"
TAG_COLUMNS: list[tuple[str, str]] = [
    ("name", "VARCHAR, tag name as used in addons.ai_tags"),
    ("group", "VARCHAR, 'function' (what the addon does) or 'status' (paid, obsolete, beta, ...)"),
    ("description", "VARCHAR, meaning of the tag"),
]
ANKI_VERSIONS_VIEW = "anki_versions"
ANKI_VERSION_COLUMNS: list[tuple[str, str]] = [
    ("version", "VARCHAR, the version as Anki writes it, e.g. 25.09.2 or 2.1.66"),
    ("point_version", "BIGINT, the same encoding as addons.anki_point_version and the branch point versions"),
    ("release_date", ("DATE, when the version was published as a GitHub release; NULL for a version without one (most "
                      "before 2.1.22) and in snapshots before 2026-11-01; late for 2.1.15 and 2.1.20")),
]
REVIEWS_VIEW = "reviews"
REVIEW_COLUMNS: list[tuple[str, str]] = [
    ("addon_id", "BIGINT, the reviewed addon (addons.id)"),
    ("date", "DATE, when the review was written"),
    ("vote", "VARCHAR, 'like' or 'dislike'"),
    ("text", "VARCHAR, review text; '' for a review left without text"),
    ("author_reply", "VARCHAR, the addon author's comment on the review, or NULL"),
]
# Row position in the parquet file, which lists each addon's reviews newest first: orders reviews of the same day.
REVIEW_SEQ = "seq"
PACKAGES_VIEW = "packages"
PACKAGE_COLUMNS: list[tuple[str, str]] = [
    ("addon_id", "BIGINT, the addon (addons.id)"),
    ("file_name", "VARCHAR, the .ankiaddon file"),
    ("min_point_version", "BIGINT, the branch's minimum Anki point version"),
    ("updated", "DATE, the branch's date on the addon page"),
    ("size_bytes", "BIGINT, size of the package file"),
    ("manifest_json", "VARCHAR, raw manifest.json at the package root; NULL when absent or over 64 kB"),
    ("config_json", "VARCHAR, raw config.json at the package root; NULL when absent or over 64 kB"),
    ("file_count", "BIGINT, files in the package, bundled libraries included"),
    ("uncompressed_bytes", "BIGINT"),
    ("python_file_count", "BIGINT"),
    ("python_lines", "BIGINT, lines of .py files up to 5 MB, comments and blank lines included"),
    ("files", "VARCHAR[], the paths in the package"),
    ("language_bytes", "STRUCT(name, bytes)[], bytes per detected language, most first; Linguist names, e.g. 'Python'"),
    ("clamav_signatures",
     ("VARCHAR[], ClamAV signatures matched: [] when clean, NULL when not scanned; a match is not proof of malware, "
      "and [] does not mean the code is safe")),
    ("clamav_database_version", "BIGINT, ClamAV signature database version of the scan"),
    ("license", "VARCHAR, the package's own SPDX license; may differ from the GitHub repo's"),
    ("license_source", "VARCHAR, 'file' (root license file) or 'header' (root .py headers; weaker)"),
    ("license_file", "VARCHAR, root license file name, also when its text is not recognized"),
]
AUTHORS_VIEW = "authors"
AUTHOR_COLUMNS: list[tuple[str, str, str]] = [
    ("author_id", "BIGINT", "the derived AnkiWeb author, addons.author_id: the smallest of addon_ids, an anonymous label"),
    ("addon_count", "BIGINT", "the author's addons in the catalog"),
    ("addon_ids", "BIGINT[]", "the author's addons (addons.id)"),
    ("forked_addon_count", "BIGINT", "how many of them are forks (addons.forked_from is set)"),
    ("shared_item_count", "BIGINT",
     "everything the author shared on AnkiWeb, shared decks included: max(other_items_count) + 1, at least addon_count"),
    ("likes", "BIGINT", "sum of the addons' likes"),
    ("dislikes", "BIGINT", "sum of the addons' dislikes"),
    ("first_update", "DATE", "oldest update_date of the addons"),
    ("last_update", "DATE", "newest update_date of the addons"),
    ("anki_contributions", "BIGINT",
     ("the largest addons.github_owner_anki_contributions of the author's addons; NULL when none of them has a "
      "GitHub repo, and in snapshots before 2026-12-29")),
    ("github_account", "VARCHAR",
     ("the author's own GitHub account; NULL when none is certain, and in snapshots built before dataset 2.7; can "
      "differ from addons.github_user, the owner of a repo")),
]
# Columns an authors.parquet can lack: older dataset versions did not write them. Read through to_json, as NULL there.
# Scalars only: json_extract_string gives the text of a value, without the JSON quotes of a string.
_OPTIONAL_AUTHOR_COLUMNS = frozenset({"anki_contributions", "github_account"})
_DENIED_FUNCTIONS = frozenset({"getenv", "current_setting"})


def flat_select(parquet_path: str) -> str:
    columns = ",\n  ".join(f"{expr} AS {name}" for name, expr, _ in FLAT_COLUMNS)
    escaped = parquet_path.replace("'", "''")
    return (f"SELECT\n  {columns},\n  array_to_string(github.topics, ' ') AS {TOPICS_TEXT},\n"
            f"  array_to_string(ai.tags, ' ') AS {TAGS_TEXT}\n"
            f"FROM read_parquet('{escaped}')")


def tags_select(parquet_path: str) -> str:
    escaped = parquet_path.replace("'", "''")
    return f"SELECT name, \"group\", description FROM read_parquet('{escaped}')"


def anki_versions_select(parquet_path: str | None) -> str:
    if parquet_path is None:
        return "SELECT NULL::VARCHAR AS version, NULL::BIGINT AS point_version, NULL::DATE AS release_date WHERE false"
    escaped = parquet_path.replace("'", "''")
    return f"SELECT version, point_version, release_date FROM read_parquet('{escaped}')"


def authors_select(parquet_path: str | None) -> str:
    if parquet_path is None:
        nulls = ", ".join(f"NULL::{kind} AS {name}" for name, kind, _ in AUTHOR_COLUMNS)
        return f"SELECT {nulls} WHERE false"
    escaped = parquet_path.replace("'", "''")
    columns = ", ".join(f"TRY_CAST(json_extract_string(to_json(t), '$.{name}') AS {kind}) AS {name}"
                        if name in _OPTIONAL_AUTHOR_COLUMNS else f"{name}::{kind} AS {name}"
                        for name, kind, _ in AUTHOR_COLUMNS)
    return f"SELECT {columns} FROM read_parquet('{escaped}') t"


def reviews_select(parquet_path: str) -> str:
    escaped = parquet_path.replace("'", "''")
    columns = ", ".join(f'"{name}"' for name, _ in REVIEW_COLUMNS)
    return (f"SELECT {columns}, file_row_number AS {REVIEW_SEQ} "
            f"FROM read_parquet('{escaped}', file_row_number = true)")


def packages_select(parquet_path: str) -> str:
    escaped = parquet_path.replace("'", "''")
    columns = ", ".join(name for name, _ in PACKAGE_COLUMNS)
    return f"SELECT {columns} FROM read_parquet('{escaped}')"


# One line per table: what a row is and how it joins; schema_description adds the columns.
TABLE_INTROS: dict[str, str] = {
    SQL_VIEW: "one row per addon of the requested snapshot: AnkiWeb, GitHub, forum, AI, license, author, forks",
    TAGS_VIEW: "the AI tag vocabulary of the snapshot (name, \"group\", description); quote \"group\"",
    ANKI_VERSIONS_VIEW: ("the stable Anki releases from 2.1.0 on known when the snapshot was collected; empty for "
                         "snapshots collected before the dataset published it"),
    REVIEWS_VIEW: (f"AnkiWeb user reviews, one row per review; join on {SQL_VIEW}.id = {REVIEWS_VIEW}.addon_id; "
                   f"reviewers are anonymous, and the vote counts can differ slightly from {SQL_VIEW}.likes/dislikes"),
    PACKAGES_VIEW: (f"the .ankiaddon packages AnkiWeb serves, one row per addon branch; join on {SQL_VIEW}.id = "
                    f"{PACKAGES_VIEW}.addon_id; empty in snapshots before 2026-11-01"),
    AUTHORS_VIEW: (f"the AnkiWeb authors, one row per {SQL_VIEW}.author_id, most addons first; join on "
                   f"{SQL_VIEW}.author_id = {AUTHORS_VIEW}.author_id; empty in snapshots without it: those before "
                   "2026-11-01, and those built before dataset 2.3"),
}
SQL_TABLES = list(TABLE_INTROS)
SQL_EXAMPLES = [
    ("Authors with the most addons, with their GitHub owners",
     ("SELECT author_id, count(*) AS addons, sum(likes) AS likes, list(DISTINCT github_user) FILTER "
     "(github_user IS NOT NULL) AS github_users FROM addons WHERE author_id IS NOT NULL GROUP BY author_id "
     "ORDER BY addons DESC LIMIT 10")),
    ("Licenses of the addons updated since 2026",
     ("SELECT license, license_source, count(*) AS n FROM addons WHERE update_date >= '2026-01-01' "
     "GROUP BY ALL ORDER BY n DESC")),
    ("AI tags with their group, most used first",
     ("SELECT x.tag, t.\"group\", count(*) AS n FROM (SELECT unnest(ai_tags) AS tag FROM addons) x "
     "JOIN tags t ON t.name = x.tag GROUP BY ALL ORDER BY n DESC LIMIT 20")),
]


def _column_lines(table: str) -> list[str]:
    columns: dict[str, list[str]] = {
        SQL_VIEW: [f"- {name}: {desc}" for name, _, desc in FLAT_COLUMNS],
        TAGS_VIEW: [f"- {name}: {desc}" for name, desc in TAG_COLUMNS],
        ANKI_VERSIONS_VIEW: [f"- {name}: {desc}" for name, desc in ANKI_VERSION_COLUMNS],
        REVIEWS_VIEW: [f"- {name}: {desc}" for name, desc in REVIEW_COLUMNS],
        PACKAGES_VIEW: [f"- {name}: {desc}" for name, desc in PACKAGE_COLUMNS],
        AUTHORS_VIEW: [f"- {name}: {kind}, {desc}" for name, kind, desc in AUTHOR_COLUMNS],
    }
    return columns[table]


def schema_description(tables: list[str] | None = None) -> str:
    """The columns of the given tables (all when None), each table with its intro."""
    unknown = sorted(set(tables or []) - set(SQL_TABLES))
    if unknown:
        raise InvalidQuery(f"Unknown table(s) {', '.join(unknown)}; the tables are {', '.join(SQL_TABLES)}")
    chosen = [t for t in SQL_TABLES if tables is None or t in tables]
    return "\n\n".join(f"Table `{t}` ({TABLE_INTROS[t]}):\n" + "\n".join(_column_lines(t)) for t in chosen)


def sql_overview() -> str:
    tables = "\n".join(f"- `{t}`: {intro}" for t, intro in TABLE_INTROS.items())
    examples = "\n".join(f"- {title}:\n  {sql}" for title, sql in SQL_EXAMPLES)
    return f"Tables:\n{tables}\n\nExamples:\n{examples}"


def _walk(node: Any, ctes: set[str], tables: list[tuple[str, str, str]]) -> None:
    if isinstance(node, list):
        for item in node:
            _walk(item, ctes, tables)
        return
    if not isinstance(node, dict):
        return
    kind = node.get("type")
    if kind == "TABLE_FUNCTION":
        raise InvalidQuery("Table functions are not allowed in query_sql")
    if kind == "BASE_TABLE":
        tables.append((node.get("catalog_name", ""), node.get("schema_name", ""), node.get("table_name", "")))
    if node.get("class") == "FUNCTION" and str(node.get("function_name", "")).lower() in _DENIED_FUNCTIONS:
        raise InvalidQuery(f"Function {node['function_name']} is not allowed in query_sql")
    cte_map = node.get("cte_map")
    if isinstance(cte_map, dict):
        for entry in cte_map.get("map", []):
            ctes.add(str(entry.get("key", "")).lower())
    for value in node.values():
        _walk(value, ctes, tables)


def validate_readonly_select(con: duckdb.DuckDBPyConnection, sql: str, allowed_tables: set[str]) -> None:
    try:
        statements = con.extract_statements(sql)
    except duckdb.Error as e:
        raise InvalidQuery(f"SQL parse error: {e}") from e
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise InvalidQuery("Exactly one SELECT statement is allowed")
    row = con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()
    ast = json.loads(row[0]) if row else {"error": True, "error_message": "cannot parse"}
    if ast.get("error"):
        raise InvalidQuery(f"SQL rejected: {ast.get('error_message')}")
    ctes: set[str] = set()
    tables: list[tuple[str, str, str]] = []
    _walk(ast["statements"], ctes, tables)
    allowed = {t.lower() for t in allowed_tables} | ctes
    for catalog, schema, table in tables:
        if catalog or schema or table.lower() not in allowed:
            qualified = ".".join(p for p in (catalog, schema, table) if p)
            raise InvalidQuery(f"Unknown table '{qualified}'. Only {sorted(allowed_tables)} can be queried")


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return str(value)

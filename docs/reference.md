# Reference

Tools, resources and prompts of the server. Every tool is read-only, and every data tool takes an optional
`snapshot` (`YYYY-MM-DD` from `list_snapshots`, default `latest`). Clients receive the full parameter
descriptions from the server itself; to browse them, see
[Debug with the MCP Inspector](development.md#debug-with-the-mcp-inspector). For gaps and caveats of the data,
see [Dataset notes](dataset-notes.md).

## Tools

### Find addons

| Tool | Use it to |
|---|---|
| `search_addons` | Full-text search over titles, descriptions, AI summaries and tags, GitHub topics, ranked by relevance or by any `filter_addons` sort; accepts every filter of `filter_addons` |
| `filter_addons` | Structured query with [filters](#filters), sorted by rating (approval), likes, stars, update date, last commit, forum posts or `anki_version` |
| `find_similar_addons` | Find addons similar to a given one: shared wording, topics, AI tags, author, fork relation, copies or a shared GitHub repo |
| `list_addons_by_author` | List the addons of an AnkiWeb author by name (`author_name`), by `author_id` or by any of their addons (`addon_id`), with the [author summary](#authors); or the addons of a GitHub user's repositories (`github_user`) |
| `top_addons` | Leaderboard by rating, likes, stars, forum posts or recency, optionally within one AI tag |
| `top_authors` | Leaderboard of AnkiWeb authors by addon count (default), summed likes, approval of the summed votes (`rating`), items shared on AnkiWeb, newest update or the commits the owners of their GitHub repos made to Anki itself (`anki_contributions`); each with the addon ids, fork count, update date range and `anki_contributions`. Empty for snapshots without the dataset's `authors` table (see [Availability by snapshot](dataset-notes.md#availability-by-snapshot)) |

These tools return compact addon cards. A card's `primary_language` is the main programming language of the newest
package, else of the GitHub repo. A card's `ai_development` shows evidence of AI-assisted development: `tooling` lists
the AI coding tool traces found in the GitHub repo (e.g. `claude-code`, `agents-md`), `declaration` the AI-usage words
matched in the AnkiWeb description (e.g. `vibe-coded`); each appears only when found, and cards without evidence omit
`ai_development`. A card's `author_name` is the display name of its [AnkiWeb author](#authors).

### Rank groups of addons

| Tool | Use it to |
|---|---|
| `group_addons` | Answer questions about the whole catalog: group the addons that pass any [filters](#filters) by one field and rank the groups by a metric, each group with a readable label, its numbers and its best rated example addons |

`by` takes `author` (labeled with the [author's display name](#authors)), `github_owner`, `ai_tag`, `github_topic`,
`language` (every contained language), `primary_language` (the GitHub repo's), `package_language`,
`description_language`, `license`, `license_source`, `update_year`, `anki_version`, `anki_version_kind`,
`fork_status` (`fork`, `has_forks`, `standalone`), `copy_status` (`copy`, `has_copies`, `unique`),
`ai_declaration_marker` and `ai_tooling_marker`. An addon with several values (tags, languages, topics) counts in each
of its groups. `metric` takes `addons` (the default), `likes` (summed), `stars` (summed, each GitHub repo once),
`rating` (approval of the summed likes and dislikes) and `recently_updated` (newest update date). Each group carries
`addon_count`, `likes`, `dislikes`, `approval`, `stars`, `last_update` and up to 5 `examples`. The result gives
`matching_addons`, `total_groups` and `without_value` (matching addons without a value, a group only with
`include_none`); `note` says when only part of the groups is shown (`limit` up to 50, `offset` for more).

Examples: which author published the most addons: `by=author`; whose addons have the most likes:
`by=author, metric=likes`; the most common license among addons updated this year:
`by=license, updated_after=2026-01-01`.

### Authors

AnkiWeb publishes no author names. The dataset groups addons into derived AnkiWeb authors (`author_id`, see [Dataset
notes](dataset-notes.md#authors)), and the server gives each one a summary: `name`, `github_account` (the author's
own GitHub account, null when none is certain), `github_users` (the owners of their repos), `forum_users`,
`addon_count`, `likes` (summed) and `last_update`. It appears as `author` in `get_addon` and `list_addons_by_author`,
as `author_name` on cards, in `top_authors` and as the group label of `group_addons(by=author)`.

`list_addons_by_author(author_name=...)` finds authors by name: a name matches an author when it equals, ignoring
case, the author's whole `name`, their `github_account` or one of their `github_users` or `forum_users`. It lists the
addons of every matching author and returns those authors as `authors` (and as `author` when exactly one matches);
`authors` is empty when no author has the name. On a snapshot without author data it fails instead and points to
`github_user`.

### Inspect one addon

| Tool | Use it to |
|---|---|
| `get_addon` | Get the full record: AnkiWeb, GitHub (with activity, the addons sharing the repo and the owner's commits to Anki, `owner_anki_contributions`), forum topic (with the addons sharing it), newest package, license, AI summary and tags, fork relations, copies; long texts and the release list with `include` |
| `get_addon_readme` | Read the GitHub README as markdown |
| `get_addon_description` | Read the AnkiWeb description as plain text, or the author's HTML with `format=html` |
| `get_addon_reviews` | Read AnkiWeb reviews newest first, filtered by `vote`, `contains` text and `since` date, e.g. reports of breakage on a new Anki |
| `get_addon_packages` | See what the `.ankiaddon` packages ship, one per branch: sizes, file and Python line counts, languages, license, ClamAV scan result, download URL; raw `manifest.json`, `config.json` and the file list with `include` |

### Assess

| Tool | Use it to |
|---|---|
| `check_compatibility` | Check whether up to 100 addons support an Anki version: `supported`, `likely`, `unsupported` or `unknown`, separately for AnkiWeb and the GitHub manifest |
| `assess_maintenance` | Get maintenance signals (commits, issues, response time, tests, CI, forum) and a label `active`, `stale`, `abandoned` or `unknown` |
| `compare_forks` | Compare the whole fork family of an addon side by side, without picking a winner |

### History and statistics

| Tool | Use it to |
|---|---|
| `get_addon_history` | Follow one addon's rating, likes, stars, update date and Anki version across snapshots |
| `diff_snapshots` | See added, removed and updated addons and the biggest rating and star changes between two snapshots |
| `get_statistics` | Count addons (for rankings with filters, metrics and examples, see `group_addons`), optionally grouped by license (the resolved one, see [Licenses](dataset-notes.md#licenses)) or its source (`license_source`), every contained language (an addon counts once per language), the repo's or the package's main language, description language, AI tag, Anki version or its kind, update year, GitHub topic, AI markers, and every `by` of `group_addons` |

### Lookups

| Tool | Use it to |
|---|---|
| `list_snapshots` | List the available snapshots: monthly ones plus the daily latest, each with its `dataset_version` |
| `list_tags` | List the AI tag vocabulary with descriptions and addon counts |
| `list_anki_versions` | List the stable Anki releases of a snapshot, newest first, with release dates |

### SQL

| Tool | Use it to |
|---|---|
| `query_sql` | Run one sandboxed DuckDB `SELECT` over the tables `addons`, `tags`, `anki_versions`, `reviews`, `packages` and `authors`, for questions the other tools cannot answer |
| `get_sql_schema` | Get the columns of the `query_sql` tables, all or the ones named in `tables` |

`query_sql` and `get_sql_schema` are offered only by SQL-capable backends and can be turned off with `--no-sql`;
results are capped (200 rows and 10 s by default, see [Configuration](configuration.md)). The `query_sql`
description lists the tables and a few example queries; `get_sql_schema` gives their columns, and an error about an
unknown column points to it.

### Filters

`search_addons` and `filter_addons` share these filters, combined with AND:

| Filter | Matches addons |
|---|---|
| `min_rating`, `min_likes`, `min_stars` | with at least this many AnkiWeb votes, likes or GitHub stars |
| `has_github`, `has_tests`, `has_forum` | with a GitHub repo, tests or an Anki Forum topic |
| `language` | with all these languages anywhere in the GitHub repo or the package, bundled libraries and data formats included, case-insensitive, e.g. `["Python", "JavaScript"]` or one name |
| `primary_language` | mainly written in this language, as the cards' `primary_language` (the newest package's, else the GitHub repo's), case-insensitive, e.g. `Python` |
| `description_language` | whose description is in this language (ISO code) |
| `compatible_with_anki` | that support this Anki version |
| `anki_version_kind`, `anki_version_at_least` | by the newest supported Anki version: its [kind](#anki-versions) or a minimum |
| `updated_after`, `updated_before`, `archived` | by AnkiWeb update date or GitHub archived flag |
| `author_id` | of one AnkiWeb author |
| `is_fork`, `has_forks`, `fork_of` | by [fork relations](#forks) |
| `is_duplicate`, `has_duplicates`, `duplicate_of` | by [copies](#duplicates-shared-repos-and-shared-forum-topics); `is_duplicate=false` hides copies |
| `has_ai_declaration`, `has_ai_tooling` | whose description mentions AI use, or whose repo has AI coding tool traces |
| `tags`, `exclude_tags` | with all / none of these AI tags (`list_tags`) |

Sorting by rating (and `metric=rating` in `top_addons`) ranks by approval: the Wilson lower bound of likes vs.
dislikes, so disliked addons rank lower.

### Anki versions

Compatibility follows the parsed AnkiWeb branches: each has a minimum and a maximum point version, and the
maximum has a kind:
- `hard`: Anki disables the addon on newer versions
- `tested`: tested up to this version, newer Anki still runs it
- `open`: no upper limit
- `unknown`: no version data

The resource `anki-addons://dataset/anki-versions` explains the encoding and how verdicts are derived.

### Forks

`get_addon` shows `forked_from` (the one addon it was forked from, or null) with its evidence (`github_fork`,
`ai` or `override`), `forks` (any number) and `github.fork_source`; addon cards carry the ids.
`find_similar_addons` and `assess_maintenance` point to forks, e.g. a maintained fork of an abandoned addon.
`compare_forks` returns the family of an addon (the original, its forks and forks of forks; the same family from
any member) with each version's place in it, compatibility, maintenance label, votes, stars and status flags.

### Duplicates, shared repos and shared forum topics

`get_addon` shows `duplicate_of` (the addon this one is a copy of, with evidence `same_package` or `override`) and
`duplicates`; addon cards carry the ids. A copy is a listing whose newest package is byte-identical to another's;
the best rated of the group counts as the original. `github.shared_with` lists the other addons with the same GitHub
repo and `github.repo_sharing` says whether they share an author (`same_author`, `cross_author`). Repo-level data
(stars, commits, issues, releases) repeats across them. `find_similar_addons` lists copies and addons of the same
repo, and `assess_maintenance` says when its GitHub signals belong to a shared repo. In the same way,
`forum.shared_with` lists the other addons with the same Anki Forum topic, usually a support topic an author keeps for
several addons. Its posts count and last post repeat across them, and `assess_maintenance` says when its forum signals
belong to a shared topic.

## Resources

| URI | Content |
|---|---|
| `anki-addons://dataset/readme` | Dataset card: overview, tables, links to the field docs, license |
| `anki-addons://dataset/schema` | JSON Schema of the full addon record returned by `get_addon` |
| `anki-addons://dataset/anki-versions` | How Anki versions are encoded and how compatibility verdicts are derived |
| `anki-addons://snapshots` | Available snapshots with metadata |
| `anki-addons://snapshots/{snapshot}/metadata` | Metadata of one snapshot |
| `anki-addons://snapshots/{snapshot}/aggregation` | Addon counts of one snapshot |
| `anki-addons://addons/{addon_id}` | Full record of an addon |
| `anki-addons://addons/{addon_id}/readme` | GitHub README |
| `anki-addons://addons/{addon_id}/description` | AnkiWeb description as plain text |
| `anki-addons://addons/{addon_id}/description.html` | AnkiWeb description as the author's HTML (not sanitized) |
| `anki-addons://addons/{addon_id}/reviews` | The 50 newest AnkiWeb reviews |
| `anki-addons://addons/{addon_id}/packages` | Sizes, counts, licenses, ClamAV results and download URLs of the `.ankiaddon` packages |
| `anki-addons://addons/{addon_id}/history` | Rating, likes and stars across snapshots |
| `anki-addons://authors/{github_user}` | Addons of a GitHub user |
| `anki-addons://tags` | AI tag vocabulary with descriptions and addon counts |
| `anki-addons://tags/{tag}` | Addons with an AI tag |
| `anki-addons://anki-versions` | Stable Anki releases from 2.1.0 on, newest first |

Resources without `{snapshot}` read the latest snapshot.

## Prompts

| Prompt | Arguments | Use it to |
|---|---|---|
| `find_addon_for_task` | `task`, `anki_version` | Get addon recommendations for a task, checked for compatibility and maintenance |
| `compare_addons` | `addon_ids` | Compare addons side by side |
| `addon_health_report` | `addon_id` | Get a health report of one addon |
| `upgrade_readiness` | `addon_ids`, `target_anki_version` | Find which installed addons keep working after an Anki upgrade |
| `monthly_ecosystem_digest` | `from_snapshot`, `to_snapshot` | Get a narrative digest of what changed between snapshots |
| `before_you_build` | `idea` | As an addon developer, see what already exists for an idea |
| `author_portfolio` | `github_user` | Summarize a GitHub author's addons |
| `best_in_category` | `tag`, `anki_version` | Find the best addons in one category (AI tag) |
| `category_landscape` | | Map the addon ecosystem by category (AI tags) |
| `anki_release_readiness` | `anki_version` | See how ready the addon ecosystem is for an Anki release |

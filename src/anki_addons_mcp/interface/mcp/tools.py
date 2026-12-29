from datetime import date
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from anki_addons_mcp.application.catalog import AddonText, TopMetric
from anki_addons_mcp.application.compatibility import CompatibilityVerdict
from anki_addons_mcp.application.forks import ForkFamily
from anki_addons_mcp.application.history import AddonHistory, SnapshotDiff
from anki_addons_mcp.application.maintenance import MaintenanceReport
from anki_addons_mcp.application.services import Services
from anki_addons_mcp.application.similarity import SimilarAddon
from anki_addons_mcp.application.snapshots import parse_snapshot
from anki_addons_mcp.application.stats import Statistics
from anki_addons_mcp.application.tags import TagUsage
from anki_addons_mcp.domain.models import (
    AddonCard,
    AddonDetails,
    AddonPackage,
    AddonReviews,
    AnkiRelease,
    AuthorAddons,
    AuthorSummary,
    GroupedAddons,
    GroupField,
    GroupMetric,
    Page,
    ReviewVote,
    SnapshotInfo,
    SqlResult,
    TextKind,
    VersionKind,
)
from anki_addons_mcp.domain.query import (
    MAX_GROUP_EXAMPLES,
    MAX_GROUP_LIMIT,
    AddonFilters,
    AuthorSort,
    GroupQuery,
    ReviewQuery,
    SortField,
)
from anki_addons_mcp.interface.mcp.errors import tool_errors

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

Snapshot = Annotated[str, Field(description="Snapshot date YYYY-MM-DD from list_snapshots, or 'latest'")]
AddonId = Annotated[int, Field(description="AnkiWeb addon id, e.g. 1374772155")]
Limit = Annotated[int, Field(ge=1, le=100, description="Maximum number of results")]
Offset = Annotated[int, Field(ge=0, description="Number of results to skip, for paging")]
AnkiVersion = Annotated[str | None, Field(description="Anki version such as 25.02, 25.09.2, 2.1.66 or 26.05b1")]
MaxChars = Annotated[int, Field(ge=100, le=200_000, description="Truncate the text to this many characters")]
AddonInclude = Literal["description", "readme", "links", "releases"]
PackageInclude = Literal["manifest", "config", "files"]
Tags = Annotated[list[str] | None, Field(
    description="AI tags the addon must all have, e.g. ['statistics'] or ['cloze', 'mobile-compatible']; "
                "see list_tags for the vocabulary")]
ExcludeTags = Annotated[list[str] | None, Field(
    description="AI tags the addon must not have, e.g. ['obsolete', 'no-description', 'paid']")]
Language = Annotated[str | list[str] | None, Field(
    description="Languages the addon must all contain (AND), e.g. ['Python', 'JavaScript'], or one name such as "
                "'JavaScript'. A language counts when it is found anywhere in the GitHub repo or the AnkiWeb package, "
                "bundled libraries and data formats included; case-insensitive. Use primary_language for what the "
                "addon is mainly written in")]
PrimaryLanguage = Annotated[str | None, Field(
    description="Main programming language, as on the cards: of the newest package, else of the GitHub repo; "
                "case-insensitive, e.g. Python, JavaScript")]
DescriptionLanguage = Annotated[str | None, Field(description="ISO code of the description")]
AnkiVersionKind = Annotated[VersionKind | None, Field(
    description="Meaning of the addon's newest supported Anki version: hard (Anki disables it on newer "
                "versions), tested (tested up to it, newer still run it), open (no limit), unknown")]
AnkiVersionAtLeast = Annotated[str | None, Field(
    description="The addon's newest supported or tested Anki version is at least this, e.g. 25.09")]
HasAiDeclaration = Annotated[bool | None, Field(
    description="Description mentions AI use (e.g. 'vibe-coded', 'claude')")]
HasAiTooling = Annotated[bool | None, Field(
    description="Repository has AI coding tool traces (e.g. AGENTS.md, .cursor)")]
AuthorId = Annotated[int | None, Field(
    description="Derived AnkiWeb author id (author_id of an addon card); null in snapshots collected before "
                "authors were tracked")]
IsFork = Annotated[bool | None, Field(
    description="Addon was forked from another catalog addon (detection is incomplete; 'ai' evidence may be wrong)")]
HasForks = Annotated[bool | None, Field(description="Other catalog addons were forked from this addon")]
ForkOf = Annotated[int | None, Field(
    description="Only forks of this addon id, e.g. to find a maintained fork of an abandoned addon")]
IsDuplicate = Annotated[bool | None, Field(
    description="Addon is a copy of another catalog addon (identical package); false hides copies")]
HasDuplicates = Annotated[bool | None, Field(description="Other catalog addons are copies of this addon")]
DuplicateOf = Annotated[int | None, Field(description="Only copies of this addon id")]
DescriptionFormat = Literal["text", "html"]
SqlTable = Literal["addons", "tags", "anki_versions", "reviews", "packages", "authors"]
_CATALOG_HINT = (" For questions about the whole catalog (which author, license, AI tag or language has the most "
                 "addons or likes), use group_addons.")
_DESCRIPTION_KINDS = {"text": TextKind.DESCRIPTION, "html": TextKind.DESCRIPTION_HTML}


def _filters(arguments: dict[str, Any]) -> AddonFilters:
    """Filters from a tool's arguments: every parameter named like an AddonFilters field."""
    return AddonFilters(**{name: value for name, value in arguments.items() if name in AddonFilters.model_fields})


def register_tools(mcp: MCPServer, services: Services) -> None:
    catalog = services.catalog

    @mcp.tool(annotations=READ_ONLY, description=(
        "Full-text search over addon titles, AnkiWeb descriptions, AI summaries and tags, GitHub topics and "
        "repo descriptions. Returns compact addon cards and the total number of matches, ranked by relevance "
        "by default (sort_by=relevance). sort_by and descending take the same values as in filter_addons (rating, "
        "likes, stars, update_date, last_commit, forum_posts, anki_version), e.g. to list the matches by rating "
        "or newest first; each card keeps its relevance score. Accepts every filter of filter_addons; filters are "
        "combined with the query with AND."))
    def search_addons(
        query: Annotated[str, Field(description="Search words, e.g. 'image occlusion'")],  # NOSONAR - flat MCP tool parameters
        min_rating: int | None = None, min_likes: int | None = None, min_stars: int | None = None,
        has_github: bool | None = None, has_tests: bool | None = None, has_forum: bool | None = None,
        language: Language = None, primary_language: PrimaryLanguage = None,
        description_language: DescriptionLanguage = None,
        compatible_with_anki: AnkiVersion = None,
        anki_version_kind: AnkiVersionKind = None, anki_version_at_least: AnkiVersionAtLeast = None,
        updated_after: date | None = None, updated_before: date | None = None,
        archived: bool | None = None, author_id: AuthorId = None,
        is_fork: IsFork = None, has_forks: HasForks = None, fork_of: ForkOf = None,
        is_duplicate: IsDuplicate = None, has_duplicates: HasDuplicates = None, duplicate_of: DuplicateOf = None,
        has_ai_declaration: HasAiDeclaration = None, has_ai_tooling: HasAiTooling = None,
        tags: Tags = None, exclude_tags: ExcludeTags = None,
        sort_by: SortField = SortField.RELEVANCE, descending: bool = True,
        limit: Limit = 20, offset: Offset = 0, snapshot: Snapshot = "latest",
    ) -> Page[AddonCard]:
        with tool_errors():
            filters = _filters(locals())
            return catalog.search(query, limit, offset, filters, parse_snapshot(snapshot), sort_by, descending)

    @mcp.tool(annotations=READ_ONLY, description=(
        "Structured addon query. All filters are optional and combined with AND; the list filters language and "
        "tags also require all their values. Returns addon cards and the total number of matches. sort_by=rating (default) ranks by approval: "
        "the Wilson lower bound of likes vs. dislikes, so disliked addons rank lower. min_rating is a minimum "
        "number of AnkiWeb votes (likes + dislikes). sort_by=anki_version orders by the newest supported Anki version."))
    def filter_addons(
        min_rating: int | None = None, min_likes: int | None = None, min_stars: int | None = None,  # NOSONAR - flat MCP tool parameters
        has_github: bool | None = None, has_tests: bool | None = None, has_forum: bool | None = None,
        language: Language = None, primary_language: PrimaryLanguage = None,
        description_language: DescriptionLanguage = None,
        compatible_with_anki: AnkiVersion = None,
        anki_version_kind: AnkiVersionKind = None, anki_version_at_least: AnkiVersionAtLeast = None,
        updated_after: date | None = None, updated_before: date | None = None,
        archived: bool | None = None, author_id: AuthorId = None,
        is_fork: IsFork = None, has_forks: HasForks = None, fork_of: ForkOf = None,
        is_duplicate: IsDuplicate = None, has_duplicates: HasDuplicates = None, duplicate_of: DuplicateOf = None,
        has_ai_declaration: HasAiDeclaration = None, has_ai_tooling: HasAiTooling = None,
        tags: Tags = None, exclude_tags: ExcludeTags = None,
        sort_by: SortField = SortField.RATING, descending: bool = True,
        limit: Limit = 20, offset: Offset = 0, snapshot: Snapshot = "latest",
    ) -> Page[AddonCard]:
        with tool_errors():
            filters = _filters(locals())
            return catalog.filter(filters, sort_by, descending, limit, offset, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "Full record of one addon: AnkiWeb info and version branches, GitHub repository data, activity (commits, "
        "contributors, issues, pull requests, releases), manifest and the addons sharing the repo (shared_with), "
        "Anki Forum topic (topic_source says how it was found, created_by who opened it, shared_with the addons with "
        "the same topic), the newest package's sizes and languages, AI summary "
        "and tags, fork relations (forked_from, forks) and copies (duplicate_of, duplicates). Long texts, link lists "
        "and the GitHub release list are omitted unless requested in 'include'; github.release_count tells whether "
        "there are releases." + _CATALOG_HINT))
    def get_addon(addon_id: AddonId, include: list[AddonInclude] | None = None,
                  max_chars: MaxChars = 4000, snapshot: Snapshot = "latest") -> AddonDetails:
        parts = set(include or [])
        with tool_errors():
            return catalog.get(addon_id, parse_snapshot(snapshot), "description" in parts, "readme" in parts,
                               max_chars, "links" in parts, "releases" in parts)

    @mcp.tool(annotations=READ_ONLY, description="GitHub README of an addon as markdown text.")
    def get_addon_readme(addon_id: AddonId, max_chars: MaxChars = 20000, snapshot: Snapshot = "latest") -> AddonText:
        with tool_errors():
            return catalog.text(addon_id, TextKind.README, max_chars, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "AnkiWeb description of an addon as plain text (format=text) or as the author's HTML (format=html). "
        "The HTML is not sanitized; when anki_web.description_pre_wrap is true AnkiWeb renders it with "
        "preserved line breaks."))
    def get_addon_description(addon_id: AddonId, max_chars: MaxChars = 20000, format: DescriptionFormat = "text",
                              snapshot: Snapshot = "latest") -> AddonText:
        with tool_errors():
            return catalog.text(addon_id, _DESCRIPTION_KINDS[format], max_chars, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "AnkiWeb user reviews of an addon, newest first, with the like and dislike counts of all its listed "
        "reviews. Use vote='dislike' or contains (e.g. 'crash', '25.09') to find reported problems, and since "
        "for recent ones. Reviewers are anonymous; a review can carry the addon author's reply. The counts can "
        "differ slightly from the page-wide likes/dislikes of the addon card." + _CATALOG_HINT))
    def get_addon_reviews(
        addon_id: AddonId,
        vote: Annotated[ReviewVote | None, Field(description="Only likes or only dislikes")] = None,
        contains: Annotated[str | None, Field(
            description="Case-insensitive text the review or the author's reply must contain")] = None,
        since: Annotated[date | None, Field(description="Only reviews written on or after this date")] = None,
        limit: Limit = 20, offset: Offset = 0, snapshot: Snapshot = "latest",
    ) -> AddonReviews:
        with tool_errors():
            query = ReviewQuery(vote=vote, contains=contains, since=since, limit=limit, offset=offset)
            return catalog.reviews(addon_id, query, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "The .ankiaddon packages AnkiWeb serves for an addon, one per branch, by minimum Anki version: file name, "
        "date, size, file and Python line counts (bundled libraries included), bytes per detected language, the "
        "package's own license, ClamAV signatures matched (a match is not proof of malware, [] not proof of "
        "safety) and download URL. 'include' adds the "
        "raw manifest.json and config.json and the list of files. Use it to see what an addon really ships. Empty "
        "for snapshots before 2026-11-01, when packages were not collected. The files stay under their authors' "
        "licenses, not the dataset's CC0." + _CATALOG_HINT))
    def get_addon_packages(
        addon_id: AddonId, include: list[PackageInclude] | None = None,
        max_files: Annotated[int, Field(ge=1, le=20000, description=(
            "Maximum number of paths per package when 'files' is included; file_count gives the full number"))] = 200,
        snapshot: Snapshot = "latest",
    ) -> list[AddonPackage]:
        parts = set(include or [])
        with tool_errors():
            return catalog.packages(addon_id, parse_snapshot(snapshot), "manifest" in parts, "config" in parts,
                                    "files" in parts, max_files)

    @mcp.tool(annotations=READ_ONLY, description=(
        "Check whether addons support an Anki version, based on the parsed AnkiWeb branches (min and max "
        "point versions and the max version kind), with a separate verdict from the GitHub manifest. "
        "Verdicts: supported (a branch covers the version), likely (tested on an older version, newer Anki "
        "still runs it), unsupported (below the minimum, or above a hard limit: Anki disables the addon), "
        "unknown (no upper version given or no version data). list_anki_versions gives the real Anki versions. "
        "See anki-addons://dataset/anki-versions." + _CATALOG_HINT))
    def check_compatibility(addon_ids: Annotated[list[int], Field(min_length=1, max_length=100)],
                            anki_version: Annotated[str, Field(description="e.g. 25.02 or 2.1.66")],
                            snapshot: Snapshot = "latest") -> list[CompatibilityVerdict]:
        with tool_errors():
            return services.compatibility.check(addon_ids, anki_version, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "Maintenance health of an addon: last update/commit, archived flag, commits in the last year, issues and pull "
        "requests, how fast and how often maintainers respond, tests, CI and forum activity, plus a coarse label "
        "(active, stale, abandoned, unknown) with reasons. The label rests on dates and the archived flag only: a "
        "stable addon can go long without a commit and still answer its users, so read the signals too. For a stale or abandoned "
        "addon, the reasons name its forks; signals.forks holds their ids, and compare_forks compares the whole "
        "fork family." + _CATALOG_HINT))
    def assess_maintenance(addon_id: AddonId, snapshot: Snapshot = "latest") -> MaintenanceReport:
        with tool_errors():
            return services.maintenance.assess(addon_id, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "All versions of an addon side by side: the original, its forks and forks of forks. Any member gives the "
        "same family. Each version has its place (role, forked_from, evidence, depth), its compatibility "
        "with anki_version (default: the latest Anki), maintenance label and last activity, AnkiWeb votes "
        "and approval, GitHub stars, and the flags obsolete, beta, paid (AI tags) and github_archived. "
        "Order: the original first, then each version followed by its forks; forks of the same addon by "
        "approval. The tool picks no best version: forks can add features or do a different job. Fork "
        "detection is incomplete and 'ai' evidence may be wrong. A family of one member means no fork "
        "relations are known." + _CATALOG_HINT))
    def compare_forks(addon_id: AddonId, anki_version: AnkiVersion = None,
                      limit: Annotated[int, Field(ge=1, le=100, description="Maximum number of family members")] = 50,
                      snapshot: Snapshot = "latest") -> ForkFamily:
        with tool_errors():
            return services.forks.family(addon_id, anki_version, limit, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "Addons similar to a given one: overlapping wording in title, summary and topics, shared GitHub "
        "topics, shared AI function tags, the same author, or a fork relation (forks of the addon and the addon "
        "it was forked from). Addons without AnkiWeb votes are listed after voted ones." + _CATALOG_HINT))
    def find_similar_addons(addon_id: AddonId, limit: Limit = 10, snapshot: Snapshot = "latest") -> list[SimilarAddon]:
        with tool_errors():
            return services.similarity.similar(addon_id, limit, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "All addons of one author. Give exactly one of: author_name (an author's name: the author_name of addon "
        "cards, or an author's github_account or one of their github_users or forum_users), author_id (the derived "
        "AnkiWeb author of addon cards), addon_id (the AnkiWeb author of that addon), or github_user (addons whose "
        "GitHub repository the user owns). To find an author by a name, one seen in author_name, github_account, github_users or forum_users or "
        "one a user asks about, use author_name: it lists the addons of every author with that name, not loose "
        "text matches as search_addons does. Author names are GitHub or Anki Forum usernames; people's real names are not in "
        "the data. AnkiWeb authors are derived from AnkiWeb's 'shared by this author' lists, AnkiWeb "
        "accounts that name the same GitHub account counting as one author, and are missing in "
        "snapshots collected before authors were tracked; use github_user there." + _CATALOG_HINT))
    def list_addons_by_author(
        author_name: Annotated[str | None, Field(
            description="Name of an AnkiWeb author: the author_name of a card, or the author's github_account or "
                        "one of their github_users or forum_users, e.g. 'dae'. Case-insensitive, whole-name match; lists "
                        "the addons of every author with that name (authors gives them)")] = None,
        author_id: AuthorId = None,
        addon_id: Annotated[int | None, Field(description="Any addon of the author")] = None,
        github_user: Annotated[str | None, Field(
            description="Addons whose GitHub repository this user owns, e.g. 'glutanimate'; to find an author by "
                        "name, use author_name")] = None,
        snapshot: Snapshot = "latest",
    ) -> AuthorAddons:
        with tool_errors():
            return catalog.by_author(github_user, parse_snapshot(snapshot), author_id, addon_id, author_name)

    @mcp.tool(annotations=READ_ONLY, description=(
        "One addon across snapshots (monthly, plus the daily latest): rating, likes, GitHub stars, update date and Anki version, "
        "and whether it was listed. Loading old snapshots for the first time can take a while." + _CATALOG_HINT))
    def get_addon_history(addon_id: AddonId, from_date: date | None = None,
                          to_date: date | None = None) -> AddonHistory:
        with tool_errors():
            return services.history.history(addon_id, from_date, to_date)

    @mcp.tool(annotations=READ_ONLY, description=(
        "What changed between two snapshots: added and removed addons, updated addons, and the biggest "
        "rating and GitHub star changes. Defaults compare the latest snapshot with the one before it."))
    def diff_snapshots(from_snapshot: Annotated[str | None, Field(
                           description="Earlier snapshot date; default is the one before 'to_snapshot'")] = None,
                       to_snapshot: Snapshot = "latest", limit: Limit = 20) -> SnapshotDiff:
        with tool_errors():
            to = parse_snapshot(to_snapshot)
            from_ = parse_snapshot(from_snapshot) if from_snapshot else None
            return services.history.diff(from_, to, limit)

    @mcp.tool(annotations=READ_ONLY, description=(
        "Dataset statistics: addon counts (total, with GitHub, with forum topic, with tests), the number of "
        "AnkiWeb authors, and optional group-by counts (to rank groups by likes, stars, approval or recency, with "
        "filters and example addons, use group_addons), e.g. by license (the addon's resolved license; its AGPL-3.0 "
        "includes the one assumed by the AnkiWeb terms when no source names a license, which "
        "license_source='ankiweb_terms' counts), language, "
        "AI tag (ai_tag) or Anki version kind (anki_version_kind). Three language groups: language counts an addon "
        "once for every language it contains, in the GitHub repo or the AnkiWeb package, data formats included, so "
        "the counts add up to more than the addon total; a count equals the matches of the language filter of "
        "filter_addons. primary_language (the GitHub repo's main language) and package_language (the main language "
        "of the AnkiWeb package, which covers far more addons) count each addon once, under its main language only. "
        "'(none)' counts addons without a value. distinct_values gives the number of groups; raise top_values to "
        "list them all."))
    def get_statistics(group_by: list[GroupField] | None = None,
                       top_values: Annotated[int, Field(ge=1, le=200)] = 20,
                       snapshot: Snapshot = "latest") -> Statistics:
        with tool_errors():
            return services.stats.statistics(parse_snapshot(snapshot), group_by, top_values)

    @mcp.tool(annotations=READ_ONLY, description=(
        "Leaderboard of addons by rating, likes, stars, forum posts or recency, optionally within one AI tag. "
        "metric=rating ranks by approval (Wilson lower bound of likes vs. dislikes)." + _CATALOG_HINT))
    def top_addons(metric: TopMetric = TopMetric.RATING, limit: Limit = 10,
                   tag: Annotated[str | None, Field(description="Only addons with this AI tag, e.g. 'fsrs'")] = None,
                   snapshot: Snapshot = "latest") -> Page[AddonCard]:
        with tool_errors():
            return catalog.top(metric, limit, parse_snapshot(snapshot), tag)

    @mcp.tool(annotations=READ_ONLY, description=(
        "Ranks groups of addons: answers questions about the whole catalog such as which author published the most "
        "addons (by=author), whose addons have the most likes (by=author, metric=likes), which license is most "
        "common among addons updated this year (by=license, updated_after=2026-01-01) or which AI tags have the best "
        "rated addons (by=ai_tag, metric=rating). Accepts every filter of filter_addons; they select the addons "
        "before grouping. by: author (the AnkiWeb author, labeled with a display name), github_owner, ai_tag, "
        "github_topic, language (every contained language), primary_language (the GitHub repo's), package_language, "
        "description_language, license, license_source, update_year, anki_version, anki_version_kind, fork_status "
        "(fork/has_forks/standalone), copy_status (copy/has_copies/unique), ai_declaration_marker, "
        "ai_tooling_marker. An addon with several values (tags, languages, topics) counts in each of its groups. "
        "metric: addons (count, default), likes (summed), stars (summed, each GitHub repo once), rating (approval "
        "of the summed likes and dislikes, the Wilson lower bound), recently_updated (newest update). Each group "
        "has a label, its numbers and its best rated example addons; total_groups and note tell when only part of "
        "the groups is shown. Addons without a value form a group only with include_none."))
    def group_addons(
        by: GroupField,  # NOSONAR - flat MCP tool parameters
        metric: GroupMetric = GroupMetric.ADDONS,
        min_rating: int | None = None, min_likes: int | None = None, min_stars: int | None = None,
        has_github: bool | None = None, has_tests: bool | None = None, has_forum: bool | None = None,
        language: Language = None, primary_language: PrimaryLanguage = None,
        description_language: DescriptionLanguage = None,
        compatible_with_anki: AnkiVersion = None,
        anki_version_kind: AnkiVersionKind = None, anki_version_at_least: AnkiVersionAtLeast = None,
        updated_after: date | None = None, updated_before: date | None = None,
        archived: bool | None = None, author_id: AuthorId = None,
        is_fork: IsFork = None, has_forks: HasForks = None, fork_of: ForkOf = None,
        is_duplicate: IsDuplicate = None, has_duplicates: HasDuplicates = None, duplicate_of: DuplicateOf = None,
        has_ai_declaration: HasAiDeclaration = None, has_ai_tooling: HasAiTooling = None,
        tags: Tags = None, exclude_tags: ExcludeTags = None,
        include_none: Annotated[bool, Field(description="Also list the addons without a value as one group")] = False,
        examples: Annotated[int, Field(ge=0, le=MAX_GROUP_EXAMPLES, description="Example addons per group")] = 3,
        limit: Annotated[int, Field(ge=1, le=MAX_GROUP_LIMIT, description="Maximum number of groups")] = 10,
        offset: Offset = 0, snapshot: Snapshot = "latest",
    ) -> GroupedAddons:
        with tool_errors():
            filters = _filters(locals())
            query = GroupQuery(by=by, metric=metric, filters=filters, limit=limit, offset=offset, examples=examples,
                               include_none=include_none)
            return catalog.group(query, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "Leaderboard of AnkiWeb authors by their number of addons (addons), the likes of their addons summed "
        "(likes), approval of those summed votes (rating, the Wilson lower bound as in top_addons), everything they "
        "shared on AnkiWeb with shared decks (shared_items), their newest addon update (recently_updated) or the "
        "commits the owners of their GitHub repos made to Anki itself (anki_contributions). Each author comes with "
        "the addon ids, fork count and update date range; list_addons_by_author(author_id) gives the addon cards. "
        "Authors are derived from AnkiWeb's 'shared by this author' lists, AnkiWeb accounts that name the same GitHub "
        "account counting as one author, and author_id is an anonymous label. "
        "Empty for snapshots without the authors table: those before 2026-11-01, and those built before dataset "
        "2.3." + _CATALOG_HINT))
    def top_authors(metric: AuthorSort = AuthorSort.ADDONS, limit: Limit = 10,
                    snapshot: Snapshot = "latest") -> list[AuthorSummary]:
        with tool_errors():
            return catalog.top_authors(metric, limit, parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "Vocabulary of AI tags that classify addons: 'function' tags say what an addon does (e.g. statistics, "
        "cloze, fsrs), 'status' tags flag its state (e.g. obsolete, paid, beta). Each tag has a description "
        "and the number of addons that carry it. Use the names in the tags/exclude_tags filters."))
    def list_tags(snapshot: Snapshot = "latest") -> list[TagUsage]:
        with tool_errors():
            return services.tags.vocabulary(parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description=(
        "Stable Anki releases from 2.1.0 on as known when the snapshot was collected, newest first (the first is "
        "the latest Anki), each with its point version and release date (null for most versions before 2.1.22 and "
        "in snapshots before 2026-11-01). Use it to check a version a user mentions or to find the latest Anki. "
        "Empty for snapshots collected before the dataset published the list."))
    def list_anki_versions(snapshot: Snapshot = "latest") -> list[AnkiRelease]:
        with tool_errors():
            return services.repository.list_anki_versions(parse_snapshot(snapshot))

    @mcp.tool(annotations=READ_ONLY, description="Available dataset snapshots (monthly, plus the daily latest) with their metadata.")
    def list_snapshots() -> list[SnapshotInfo]:
        with tool_errors():
            return services.snapshots.list()

    sql = services.sql
    if sql is None:
        return
    limits = services.sql_limits

    @mcp.tool(annotations=READ_ONLY, description=(
        "Run one read-only DuckDB SELECT for questions the other tools cannot answer; prefer group_addons for "
        "rankings of authors, licenses, tags and other groups. "
        f"Results are capped at {limits.max_rows} rows and {limits.timeout_seconds:g}s. Call get_sql_schema for the "
        "columns before writing a query.\n\n" + sql.sql_overview()))
    def query_sql(sql_query: Annotated[str, Field(description="A single SELECT over the tables below")],
                  snapshot: Snapshot = "latest") -> SqlResult:
        with tool_errors():
            return sql.execute_readonly(sql_query, parse_snapshot(snapshot), limits.max_rows, limits.timeout_seconds)

    @mcp.tool(annotations=READ_ONLY, description=(
        "Columns of the query_sql tables with their types and meaning; all tables by default."))
    def get_sql_schema(tables: Annotated[list[SqlTable] | None, Field(
            description="Only these tables, e.g. ['addons']")] = None) -> str:
        with tool_errors():
            return sql.sql_schema(list(tables) if tables else None)

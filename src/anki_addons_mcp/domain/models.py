import math
from datetime import date
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, Field, WithJsonSchema, computed_field, field_validator

AI_PROVENANCE = "LLM-generated summary and tags; may contain mistakes. Verify against the description or README."
APPROVAL_DESCRIPTION = ("Share of likes among AnkiWeb votes, as the 95% Wilson lower bound (0..1): "
                        "dislikes and few votes lower it. Ranking by 'rating' sorts by this value.")
AUTHOR_ID_DESCRIPTION = ("Derived AnkiWeb author: the smallest addon id among the addons the author shared, from "
                         "several AnkiWeb accounts when they name the same GitHub account. "
                         "An anonymous label, not an AnkiWeb id; null in snapshots collected before authors "
                         "were tracked.")
FORK_DESCRIPTION = ("Fork relations: detection is incomplete (a fork that neither uses a GitHub fork nor links the "
                    "original from its description is missed), and 'ai' evidence may be inaccurate.")
DUPLICATE_DESCRIPTION = ("Duplicates: listings whose newest packages are byte-identical; of such a group the best rated "
                         "addon counts as the original. None in snapshots before 2026-11-01, which have no packages.")
SHARED_REPO_DESCRIPTION = ("All repo-level fields (stars, issues, commits, releases, ...) repeat across these addons: "
                           "count each repo once before summing them.")
SHARED_TOPIC_DESCRIPTION = ("All topic-level fields (posts_count, last_posted_at, created_by) repeat across these "
                            "addons: count each topic once before summing them.")
ANKI_CONTRIBUTIONS_DESCRIPTION = ("commits made to Anki itself (ankitects/anki), counting only commits made with a "
                                  "GitHub account: a sign of knowing Anki's internals")
GITHUB_ACTIVITY_NULL = "Null in snapshots before 2026-11-01 and when GitHub gave no answer at collection time."
LICENSE_DESCRIPTION = ("The addon's license as an SPDX id (MIT, GPL-3.0, ...), from the first source that names one; "
                       "AGPL-3.0 with source 'ankiweb_terms' when none does, as the AnkiWeb terms assume it; null "
                       "there in snapshots built before that rule, which is not proof that the addon has no license")
LICENSE_SOURCE_DESCRIPTION = (
    "Where the license comes from, strongest first: 'package_file' (license file in the package), 'github' (the "
    "repo's license), 'package_header' (license headers of the package's .py files; many copy Anki's AGPL header), "
    "'readme' (License section of the README), 'description' (named in the AnkiWeb description, possibly a library's), "
    "'ankiweb_terms' (no source names a license, so AGPL-3.0 as the AnkiWeb terms assume; the addon may state "
    "another one where these sources do not look). Snapshots before 2026-11-01 have no package sources")
PACKAGE_LICENSE_DESCRIPTION = ("The package's own license as an SPDX id; may differ from the GitHub repo's, as the repo "
                               "and the uploaded package are separate")
PACKAGE_LICENSE_SOURCE_DESCRIPTION = ("'file' (license file at the package root) or 'header' (license most root .py "
                                      "files declare; weaker: many copy Anki's AGPL header)")
CLAMAV_DESCRIPTION = ("ClamAV signatures the package matched: [] when clean, null when not scanned. A match is not "
                      "proof of malware, and ClamAV rarely detects malicious Python, so [] does not mean the code is "
                      "safe")
_Z = 1.96


def approval_score(likes: int, dislikes: int) -> float:
    """95% Wilson score lower bound of the like ratio; 0 without votes."""
    n = likes + dislikes
    if n <= 0:
        return 0.0
    p = likes / n
    return (p + _Z * _Z / (2 * n) - _Z * math.sqrt(p * (1 - p) / n + _Z * _Z / (4 * n * n))) / (1 + _Z * _Z / n)


class VersionKind(StrEnum):
    HARD = "hard"
    TESTED = "tested"
    OPEN = "open"
    UNKNOWN = "unknown"


Kind = Annotated[VersionKind, BeforeValidator(lambda value: value or VersionKind.UNKNOWN)]


class Branch(BaseModel):
    min_version: str | None = None
    max_version: str | None = None
    updated: str | None = None
    min_point_version: int | None = None
    max_point_version: int | None = None
    max_version_kind: Kind = VersionKind.UNKNOWN


class AnkiWebLink(BaseModel):
    url: str
    section: str | None = None
    count: int = 0
    texts: list[str] = Field(default_factory=list)


class AnkiWebInfo(BaseModel):
    title: str
    addon_page_url: str
    contact_author_url: str | None = None
    rating: int = 0
    update_date: str | None = None
    anki_version: str | None = None
    anki_point_version: int | None = None
    anki_version_kind: Kind = VersionKind.UNKNOWN
    branches: list[Branch] = Field(default_factory=list)
    links: list[AnkiWebLink] = Field(default_factory=list)
    likes: int = 0
    dislikes: int = 0
    ai_declaration_markers: list[str] = Field(default_factory=list)
    description_language: str | None = None
    description_language_confidence: float | None = None
    description_pre_wrap: bool = False
    other_items_count: int | None = Field(
        default=None, description="Other items the author shared on AnkiWeb, shared decks included")
    package_size_kb: int | None = Field(
        default=None, description="Package size shown on AnkiWeb in kB, rounded to 10 kB: 0 means under 10 kB, null "
                                  "means the page showed no size")

    @field_validator("update_date", "anki_version", "contact_author_url", "description_language", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        return value or None


class ForkEvidence(StrEnum):
    GITHUB_FORK = "github_fork"
    AI = "ai"
    OVERRIDE = "override"


class ForkRelation(BaseModel):
    id: int = Field(description="AnkiWeb id of the addon this one was forked from")
    evidence: ForkEvidence = Field(
        description="'github_fork' (the repo is a GitHub fork of the parent's repo), 'ai' (an LLM read the "
                    "description; may be inaccurate) or 'override' (set by hand)")


class DuplicateEvidence(StrEnum):
    SAME_PACKAGE = "same_package"
    OVERRIDE = "override"


class DuplicateRelation(BaseModel):
    id: int = Field(description="AnkiWeb id of the addon this one is a copy of")
    evidence: DuplicateEvidence = Field(
        description="'same_package' (the newest packages are byte-identical) or 'override' (set by hand)")


class RepoSharing(StrEnum):
    SAME_AUTHOR = "same_author"
    CROSS_AUTHOR = "cross_author"


class GithubLink(BaseModel):
    url: str
    user: str | None = None
    repo: str | None = None


class LanguageBytes(BaseModel):
    name: str
    bytes: int


class Manifest(BaseModel):
    package: str | None = None
    name: str | None = None
    conflicts: list[str] = Field(default_factory=list)
    min_point_version: int | None = None
    max_point_version: int | None = None
    homepage: str | None = None
    mod: int | None = None
    min_version: str | None = None
    max_version: str | None = None
    max_version_kind: Kind = VersionKind.UNKNOWN


class ReleaseAsset(BaseModel):
    name: str | None = None
    size: int | None = None
    download_count: int | None = None


class GithubRelease(BaseModel):
    tag_name: str | None = None
    name: str | None = None
    published_at: str | None = None
    prerelease: bool = False
    assets: list[ReleaseAsset] = Field(default_factory=list)


class GithubContributor(BaseModel):
    login: str | None = None
    contributions: int | None = None


class GithubInfo(BaseModel):
    user: str | None = None
    repo: str | None = None
    repo_source: str | None = None
    stars: int = 0
    last_commit: str | None = None
    links: list[GithubLink] = Field(default_factory=list)
    action_count: int | None = None
    tests_count: int | None = None
    license: str | None = Field(
        default=None, description="SPDX id GitHub detects in the repo; 'NOASSERTION' when the repo has a license file "
                                  "GitHub cannot identify; null without one. The addon's license is the top-level "
                                  "license")
    fork_count: int | None = Field(default=None, description="GitHub fork count of the repo; unrelated to forks and "
                                                             "forked_from")
    open_issues: int | None = Field(
        default=None, description="Open issues and open pull requests together; open_issue_count and open_pr_count "
                                  "separate them")
    size_kb: int | None = None
    topics: list[str] = Field(default_factory=list)
    repo_description: str | None = None
    homepage: str | None = None
    archived: bool | None = None
    pushed_at: str | None = None
    created_at: str | None = None
    primary_language: str | None = None
    language_bytes: list[LanguageBytes] = Field(
        default_factory=list, description="Bytes per language in the repo, most first; GitHub Linguist names")
    manifest: Manifest | None = Field(
        default=None, description="The addon's own manifest.json in the repo, at manifest_path; null when the repo "
                                  "has several and none is clearly this addon's")
    manifest_path: str | None = Field(default=None, description="Path of the addon's manifest.json in the repo")
    shared_with: list[int] = Field(
        default_factory=list, description="Other addons with the same repo (a repo of many addons, the same addon "
                                          "listed twice, or a fork that links its original); empty when not shared. "
                                          + SHARED_REPO_DESCRIPTION)
    repo_sharing: RepoSharing | None = Field(
        default=None, description="'same_author' or 'cross_author' when the repo is shared; null otherwise or when "
                                  "an author is unknown (always in snapshots before 2026-11-01)")
    owner_anki_contributions: int | None = Field(
        default=None, description=f"The repo owner's {ANKI_CONTRIBUTIONS_DESCRIPTION}; 0 for an owner who made none, "
                                  "an organization included. A renamed or transferred repo counts its current owner. "
                                  "Null in snapshots before 2026-12-29")
    dependencies: list[str] = Field(default_factory=list)
    ai_tooling_markers: list[str] = Field(default_factory=list)
    fork_source: str | None = Field(
        default=None, description="Root repo (owner/repo) of the GitHub fork network when the repo is a fork")
    releases: list[GithubRelease] | None = Field(
        default=None, description="The newest 100 GitHub releases, drafts excluded. get_addon omits them unless "
                                  f"requested. {GITHUB_ACTIVITY_NULL}")
    release_count: int | None = Field(default=None, description=f"Length of releases. {GITHUB_ACTIVITY_NULL}")
    latest_release_tag: str | None = Field(default=None, description="Newest release that is not a prerelease")
    latest_release_at: str | None = Field(default=None, description="Newest release that is not a prerelease")
    release_downloads: int | None = Field(
        default=None, description="Asset downloads over the listed releases: real install numbers, but only for "
                                  f"addons distributed through GitHub releases. {GITHUB_ACTIVITY_NULL}")
    contributors: list[GithubContributor] | None = Field(
        default=None, description="Most active first, at most 100; commits made without a GitHub account are not "
                                  f"counted. {GITHUB_ACTIVITY_NULL}")
    contributor_count: int | None = Field(default=None, description=f"Length of contributors. {GITHUB_ACTIVITY_NULL}")
    weekly_commits: list[int] | None = Field(
        default=None, description="Commits to the default branch in each of the last 52 weeks, oldest first; also "
                                  f"null when GitHub was still computing them. {GITHUB_ACTIVITY_NULL}")
    commits_last_year: int | None = Field(default=None, description=f"Sum of weekly_commits. {GITHUB_ACTIVITY_NULL}")
    open_issue_count: int | None = Field(default=None, description=GITHUB_ACTIVITY_NULL)
    closed_issue_count: int | None = Field(default=None, description=GITHUB_ACTIVITY_NULL)
    open_pr_count: int | None = Field(default=None, description=GITHUB_ACTIVITY_NULL)
    closed_pr_count: int | None = Field(
        default=None, description=f"Pull requests closed without merging. {GITHUB_ACTIVITY_NULL}")
    merged_pr_count: int | None = Field(default=None, description=GITHUB_ACTIVITY_NULL)
    has_issues_enabled: bool | None = Field(
        default=None, description=f"False means issues are turned off, not that there are none. {GITHUB_ACTIVITY_NULL}")
    last_issue_closed_at: str | None = Field(
        default=None, description="Latest close among the 20 most recently updated closed issues")
    median_first_response_hours: float | None = Field(
        default=None, description="Median wait for a first response over the newest 100 issues and 100 pull requests. "
                                  "Items nobody answered are left out, so a low median can hide many ignored issues; "
                                  "first_response_sample says how many items it rests on")
    first_response_sample: int | None = Field(
        default=None, description=f"Items behind median_first_response_hours. {GITHUB_ACTIVITY_NULL}")
    outside_pr_merge_share: float | None = Field(
        default=None, description="outside_prs_merged / outside_prs_decided, null when none were decided. A private "
                                  "organization member can look like an outside author")
    outside_prs_decided: int | None = Field(
        default=None, description="Among the newest 100 pull requests, those merged or closed that were opened by "
                                  "neither a bot nor an owner, organization member or collaborator")
    outside_prs_merged: int | None = Field(default=None, description="How many of outside_prs_decided were merged")

    @computed_field
    def url(self) -> str | None:
        if self.user and self.repo:
            return f"https://github.com/{self.user}/{self.repo}"
        return None


class ForumInfo(BaseModel):
    anki_forum_url: str | None = None
    topic_slug: str | None = None
    topic_id: int | None = None
    last_posted_at: str | None = None
    posts_count: int | None = None
    topic_source: str | None = Field(
        default=None, description="How the topic was found: 'override' (set by hand), 'contact_author' (the "
                                  "AnkiWeb Contact Author link), 'ai' (a description link an LLM confirmed as the "
                                  "addon's own topic), 'most_linked' (an unverified description link), "
                                  "'title_match' (a forum Add-ons topic the page doesn't link, matched by title and "
                                  "confirmed by an LLM), 'topic_link' (such a topic whose first post links the "
                                  "addon's AnkiWeb page, by its author or confirmed by an LLM; it wins over "
                                  "'title_match'), 'package_link' (such a topic a file of the newest package "
                                  "links, confirmed by an LLM) or 'topic_code' (such a topic whose first post names the "
                                  "addon's AnkiWeb code without linking it, by its author or confirmed by an LLM)")
    created_by: str | None = Field(
        default=None, description="Anki Forum username of the user who opened the topic: often the addon's author, "
                                  "but not always (e.g. a user who reported a problem); null in snapshots built "
                                  "before dataset 2.4")
    shared_with: list[int] | None = Field(
        default=None, description="Other addons with the same topic, usually a support topic an author keeps for "
                                  "several addons; empty when not shared, null in snapshots built before dataset 2.5. "
                                  + SHARED_TOPIC_DESCRIPTION)


class AiInfo(BaseModel):
    summary: str | None = None
    model: str | None = None
    tags: list[str] = Field(default_factory=list)

    @computed_field
    def provenance(self) -> str:
        return AI_PROVENANCE


AUTHOR_NAME_DESCRIPTION = (
    "Display name of the derived AnkiWeb author (AnkiWeb shows no author names): the author's GitHub account "
    "(github_account), else the GitHub owners of their addons (github_users), else the Anki Forum users "
    "who opened the author's support topics (forum_users), else "
    "'author of <title of the author's most-liked addon>'. To find the author's addons by this name or by one of the "
    "users in it, pass it as author_name to list_addons_by_author")


class AuthorInfo(BaseModel):
    id: int = Field(description=AUTHOR_ID_DESCRIPTION)
    name: str | None = Field(default=None, description=AUTHOR_NAME_DESCRIPTION)
    github_account: str | None = Field(
        default=None, description="The author's own GitHub account, from the AnkiWeb Contact Author links of their "
                                  "addons; null when none is certain, and in snapshots built before dataset 2.7. Can "
                                  "differ from github_users: repos can belong to organizations or renamed accounts")
    github_users: list[str] = Field(
        default_factory=list, description="GitHub owners of the author's addons, most addons first (at most 3); a "
                                          "repo shared with another author's addon does not count")
    forum_users: list[str] = Field(
        default_factory=list, description="Anki Forum users who opened the support topics of the author's addons, "
                                          "most addons first (at most 3); only topics from the AnkiWeb Contact "
                                          "Author link or set by hand count. Not GitHub logins: to find the author "
                                          "by one, pass it as author_name to list_addons_by_author")
    addon_count: int = Field(description="Number of the author's addons in the snapshot")
    likes: int = Field(default=0, description="AnkiWeb likes of the author's addons, summed")
    last_update: str | None = Field(default=None, description="Newest AnkiWeb update date of the author's addons")


class AuthorSummary(AuthorInfo):
    addon_ids: list[int] = Field(description="The author's addons; list_addons_by_author(author_id) gives their cards")
    forked_addon_count: int = Field(description="How many of the author's addons are forks of another addon")
    shared_item_count: int = Field(description="Everything the author shared on AnkiWeb, shared decks included; at "
                                               "least addon_count")
    dislikes: int = Field(description="AnkiWeb dislikes of the author's addons, summed")
    first_update: str | None = Field(default=None, description="Oldest AnkiWeb update date of the author's addons")
    anki_contributions: int | None = Field(
        default=None, description="The largest github.owner_anki_contributions among the author's addons: the "
                                  f"{ANKI_CONTRIBUTIONS_DESCRIPTION} by the owner of one of their repos; null when "
                                  "none of them has a GitHub repo, and in snapshots before 2026-12-29. "
                                  "top_authors metric=anki_contributions sorts by it")

    @field_validator("first_update", "last_update", mode="before")
    @classmethod
    def _iso_date(cls, value: Any) -> Any:
        return value.isoformat() if isinstance(value, date) else value

    @computed_field(description=("Share of likes among the summed votes, as the 95% Wilson lower bound (0..1); "
                                 "top_authors metric=rating sorts by it"))
    def approval(self) -> float:
        return round(approval_score(self.likes, self.dislikes), 4)


class AddonLicense(BaseModel):
    spdx_id: str = Field(description="SPDX id as GitHub names it, e.g. MIT, GPL-3.0, AGPL-3.0")
    source: str | None = Field(
        default=None, description=LICENSE_SOURCE_DESCRIPTION)


class PackageSummary(BaseModel):
    file_name: str
    updated: str | None = None
    size_bytes: int | None = None
    file_count: int | None = Field(default=None, description="Files in the package, bundled libraries included")
    uncompressed_bytes: int | None = None
    python_file_count: int | None = None
    python_lines: int | None = Field(
        default=None, description="Lines of .py files up to 5 MB, comments and blank lines included")
    primary_language: str | None = Field(
        default=None, description="The language with the most bytes, ignoring data formats such as JSON, CSV or YAML")
    language_bytes: list[LanguageBytes] = Field(
        default_factory=list, description="Bytes per language detected in the package, most first; "
                                          "GitHub Linguist names such as Python")
    clamav_signatures: list[str] | None = Field(default=None, description=CLAMAV_DESCRIPTION)
    license: str | None = Field(default=None, description=PACKAGE_LICENSE_DESCRIPTION)
    license_source: str | None = Field(default=None, description=PACKAGE_LICENSE_SOURCE_DESCRIPTION)


class AddonPackage(BaseModel):
    file_name: str
    min_point_version: int | None = Field(default=None, description="The branch's minimum Anki point version")
    updated: date | None = Field(default=None, description="The branch's date on the addon page")
    size_bytes: int | None = None
    manifest_json: str | None = Field(
        default=None, description="Raw manifest.json at the package root; null when absent, over 64 kB or not requested")
    config_json: str | None = Field(
        default=None, description="Raw config.json at the package root; null when absent, over 64 kB or not requested")
    file_count: int | None = Field(default=None, description="Files in the package, bundled libraries included")
    uncompressed_bytes: int | None = None
    python_file_count: int | None = None
    python_lines: int | None = Field(
        default=None, description="Lines of .py files up to 5 MB, comments and blank lines included")
    files: list[str] = Field(default_factory=list, description="Paths in the package, if requested; compare "
                                                               "with file_count to see whether the list was cut")
    language_bytes: list[LanguageBytes] = Field(
        default_factory=list, description="Bytes per language detected in the package, most first; "
                                          "GitHub Linguist names such as Python")
    clamav_signatures: list[str] | None = Field(default=None, description=CLAMAV_DESCRIPTION)
    clamav_database_version: int | None = Field(default=None, description="ClamAV signature database version of the "
                                                                          "scan; null when not scanned")
    license: str | None = Field(default=None, description=PACKAGE_LICENSE_DESCRIPTION)
    license_source: str | None = Field(default=None, description=PACKAGE_LICENSE_SOURCE_DESCRIPTION)
    license_file: str | None = Field(
        default=None, description="License file at the package root, also when its text is not recognized "
                                  "(a proprietary or uncommon license)")
    download_url: str | None = Field(
        default=None, description="Where the .ankiaddon file can be downloaded; null when the server reads a local "
                                  "dataset. The file stays under its author's license, not the dataset's CC0")


class AddonDetails(BaseModel):
    id: int
    anki_web: AnkiWebInfo
    github: GithubInfo | None = None
    forum: ForumInfo | None = None
    ai: AiInfo | None = None
    author: AuthorInfo | None = None
    forked_from: ForkRelation | None = Field(
        default=None, description="The addon this one was forked from; an addon has at most one. " + FORK_DESCRIPTION)
    forks: list[int] = Field(default_factory=list, description="Addons forked from this one. " + FORK_DESCRIPTION)
    duplicate_of: DuplicateRelation | None = Field(
        default=None, description="The addon this one is a copy of. " + DUPLICATE_DESCRIPTION)
    duplicates: list[int] = Field(default_factory=list,
                                  description="Copies of this addon. " + DUPLICATE_DESCRIPTION)
    package: PackageSummary | None = Field(
        default=None, description="The package of the branch with the highest minimum Anki version; "
                                  "get_addon_packages lists all branches. Null when the snapshot holds no package of "
                                  "the addon, always in snapshots before 2026-11-01")
    license: AddonLicense | None = Field(default=None, description=LICENSE_DESCRIPTION)
    description: str | None = None
    description_html: str | None = None
    readme: str | None = None

    def primary_language(self) -> str | None:
        """Main programming language: of the newest package, else of the GitHub repo."""
        return (self.package.primary_language if self.package else None) or (
            self.github.primary_language if self.github else None)

    def languages(self) -> list[str]:
        """Every language found in the GitHub repo or the newest package, each once, data formats included."""
        names: list[str | None] = []
        if self.github:
            names += [lb.name for lb in self.github.language_bytes] + [self.github.primary_language]
        if self.package:
            names += [lb.name for lb in self.package.language_bytes]
        return list(dict.fromkeys(name for name in names if name))

    def without_texts(self) -> "AddonDetails":
        return self.model_copy(update={"description": None, "description_html": None, "readme": None})


class AiDevelopment(BaseModel):
    tooling: list[str] = Field(
        default_factory=list, exclude_if=lambda v: not v,
        description="AI coding tool traces found in the GitHub repo, e.g. claude-code, agents-md, cursor")
    declaration: list[str] = Field(
        default_factory=list, exclude_if=lambda v: not v,
        description="AI-usage words matched in the AnkiWeb description, e.g. vibe-coded, claude")

    @classmethod
    def of(cls, tooling: list[str], declaration: list[str]) -> "AiDevelopment | None":
        """None without evidence, so cards of such addons keep their old shape."""
        if not tooling and not declaration:
            return None
        return cls(tooling=tooling, declaration=declaration)


class AddonCard(BaseModel):
    id: int
    title: str
    url: str
    rating: int
    likes: int
    dislikes: int
    update_date: str | None = None
    anki_version: str | None = None
    anki_point_version: int | None = None
    anki_version_kind: Kind = VersionKind.UNKNOWN
    ai_summary: str | None = Field(default=None, description=AI_PROVENANCE)
    github_user: str | None = None
    github_repo: str | None = None
    github_stars: int | None = None
    github_last_commit: str | None = None
    github_archived: bool | None = None
    license: str | None = Field(default=None, description=LICENSE_DESCRIPTION)
    license_source: str | None = Field(default=None, description=LICENSE_SOURCE_DESCRIPTION)
    primary_language: str | None = Field(
        default=None, description="Main programming language: of the newest package (data formats such as JSON "
                                  "excluded), else of the GitHub repo; GitHub Linguist names such as Python")
    forum_posts_count: int | None = None
    ai_tags: list[str] = Field(default_factory=list, description=AI_PROVENANCE)
    ai_development: AiDevelopment | None = Field(
        default=None, exclude_if=lambda v: v is None,
        description="Evidence of AI-assisted development: the signals found (tooling in the GitHub repo, "
                    "declaration in the AnkiWeb description) with the matched tools or words; pattern matches, "
                    "not proof. Omitted without evidence")
    author_id: int | None = Field(default=None, description=AUTHOR_ID_DESCRIPTION)
    author_name: str | None = Field(default=None, description=AUTHOR_NAME_DESCRIPTION)
    forked_from: int | None = Field(default=None, description="Addon this one was forked from")
    forks: list[int] = Field(default_factory=list, description="Addons forked from this one")
    duplicate_of: int | None = Field(default=None, description="Addon this one is a copy of (identical package)")
    duplicates: list[int] = Field(default_factory=list, description="Copies of this addon (identical packages)")
    score: float | None = None

    @computed_field(description=APPROVAL_DESCRIPTION)
    def approval(self) -> float:
        return round(approval_score(self.likes, self.dislikes), 4)

    @classmethod
    def from_details(cls, details: AddonDetails, score: float | None = None) -> "AddonCard":
        github = details.github
        return cls(
            id=details.id,
            title=details.anki_web.title,
            url=details.anki_web.addon_page_url,
            rating=details.anki_web.rating,
            likes=details.anki_web.likes,
            dislikes=details.anki_web.dislikes,
            update_date=details.anki_web.update_date,
            anki_version=details.anki_web.anki_version,
            anki_point_version=details.anki_web.anki_point_version,
            anki_version_kind=details.anki_web.anki_version_kind,
            ai_summary=details.ai.summary if details.ai else None,
            github_user=github.user if github else None,
            github_repo=github.repo if github else None,
            github_stars=github.stars if github else None,
            github_last_commit=github.last_commit if github else None,
            github_archived=github.archived if github else None,
            license=details.license.spdx_id if details.license else None,
            license_source=details.license.source if details.license else None,
            primary_language=details.primary_language(),
            forum_posts_count=details.forum.posts_count if details.forum else None,
            ai_tags=list(details.ai.tags) if details.ai else [],
            ai_development=AiDevelopment.of(list(github.ai_tooling_markers) if github else [],
                                            list(details.anki_web.ai_declaration_markers)),
            author_id=details.author.id if details.author else None,
            author_name=details.author.name if details.author else None,
            forked_from=details.forked_from.id if details.forked_from else None,
            forks=list(details.forks),
            duplicate_of=details.duplicate_of.id if details.duplicate_of else None,
            duplicates=list(details.duplicates),
            score=score,
        )


class Tag(BaseModel):
    name: str
    group: str
    description: str | None = None


class AnkiRelease(BaseModel):
    version: str = Field(description="The version as Anki writes it, e.g. 25.09.2 or 2.1.66")
    point_version: int = Field(description="Anki's sortable integer encoding: 2.1.x -> x, YY.MM.PP -> YYMMPP")
    release_date: date | None = Field(
        default=None, description="When the version was published as a GitHub release (UTC); null for a version "
                                  "without one, which covers most before 2.1.22, and in snapshots before 2026-11-01. "
                                  "2.1.15 and 2.1.20 were published late, so their dates are later than the releases")


class ReviewVote(StrEnum):
    LIKE = "like"
    DISLIKE = "dislike"


class AddonReview(BaseModel):
    date: date
    vote: ReviewVote
    text: str = Field(description="Review text; empty for a review left without text")
    author_reply: str | None = Field(default=None, description="The addon author's comment on the review")


class AddonReviews(BaseModel):
    addon_id: int
    total: int = Field(description="Reviews matching the filters")
    likes: int = Field(description="Like votes among all listed reviews of the addon, filters ignored; can differ "
                                   "slightly from the page-wide anki_web.likes")
    dislikes: int = Field(description="Dislike votes among all listed reviews of the addon, filters ignored")
    offset: int
    limit: int
    items: list[AddonReview] = Field(description="Newest first; AnkiWeb does not show who wrote a review")


class Page[T](BaseModel):
    items: list[T]
    total: int
    offset: int
    limit: int | None


class AuthorAddons(Page[AddonCard]):
    author: AuthorInfo | None = Field(
        default=None, description="The AnkiWeb author, when asked by author_id or addon_id, or when author_name "
                                  "matched exactly one author")
    authors: list[AuthorInfo] = Field(
        default_factory=list, description="The AnkiWeb authors that author_name matched, most addons first; empty "
                                          "when no author has that name or author_name was not given")


class SnapshotInfo(BaseModel):
    date: date
    latest: bool
    report_generation_date: str | None = Field(
        default=None, description="ISO timestamp as the dataset writes it, with no timezone")
    script_version: str | None = None
    dataset_version: str | None = Field(
        default=None, description="Schema version of the snapshot's data. A daily latest snapshot can be newer than the "
                                  "monthly ones until the next monthly release rebuilds them")


class Aggregation(BaseModel):
    addon_number: int
    addon_with_github_number: int
    addon_with_anki_forum_page_number: int
    addon_with_unit_tests_number: int
    author_number: int


class AddonHistoryPoint(BaseModel):
    snapshot: date
    present: bool
    title: str | None = None
    rating: int | None = None
    likes: int | None = None
    dislikes: int | None = None
    github_stars: int | None = None
    update_date: str | None = None
    anki_version: str | None = None
    anki_version_kind: VersionKind | None = None


class TextKind(StrEnum):
    DESCRIPTION = "description"
    DESCRIPTION_HTML = "description_html"
    README = "readme"


class GroupField(StrEnum):
    LICENSE = "license"
    LICENSE_SOURCE = "license_source"
    LANGUAGE = "language"
    PRIMARY_LANGUAGE = "primary_language"
    PACKAGE_LANGUAGE = "package_language"
    DESCRIPTION_LANGUAGE = "description_language"
    ANKI_VERSION = "anki_version"
    ANKI_VERSION_KIND = "anki_version_kind"
    UPDATE_YEAR = "update_year"
    GITHUB_TOPIC = "github_topic"
    AI_DECLARATION_MARKER = "ai_declaration_marker"
    AI_TOOLING_MARKER = "ai_tooling_marker"
    AI_TAG = "ai_tag"
    AUTHOR = "author"
    GITHUB_OWNER = "github_owner"
    FORK_STATUS = "fork_status"
    COPY_STATUS = "copy_status"


class GroupMetric(StrEnum):
    ADDONS = "addons"
    LIKES = "likes"
    STARS = "stars"
    RATING = "rating"
    RECENTLY_UPDATED = "recently_updated"


NONE_GROUP = "(none)"
# Values of fork_status and copy_status, and the labels group_addons shows for them.
STATUS_LABELS = {
    "fork": "Fork of another addon",
    "has_forks": "Not a fork, has forks",
    "standalone": "No fork relation",
    "copy": "Copy of another addon",
    "has_copies": "Original with copies",
    "unique": "No copies",
}


def fork_status(is_fork: bool, has_forks: bool) -> str:
    if is_fork:
        return "fork"
    return "has_forks" if has_forks else "standalone"


def copy_status(is_copy: bool, has_copies: bool) -> str:
    if is_copy:
        return "copy"
    return "has_copies" if has_copies else "unique"


class GroupExample(BaseModel):
    id: int
    title: str


class AddonGroup(BaseModel):
    key: str | None = Field(description="The group's value: an author id, a license, a tag, ...; null for the addons "
                                        "without a value")
    label: str = Field(description="Readable name of the group, e.g. the author's display name")
    addon_count: int
    likes: int = Field(description="AnkiWeb likes of the group's addons, summed")
    dislikes: int
    stars: int = Field(description="GitHub stars of the group's repos, each repo counted once")
    last_update: str | None = Field(default=None, description="Newest AnkiWeb update date in the group")
    examples: list[GroupExample] = Field(default_factory=list, description="Best rated addons of the group")

    @computed_field(description="Share of likes among the group's summed votes, as the 95% Wilson lower bound (0..1)")
    def approval(self) -> float:
        return round(approval_score(self.likes, self.dislikes), 4)


class GroupedAddons(BaseModel):
    by: GroupField
    metric: GroupMetric
    snapshot: date
    matching_addons: int = Field(description="Addons that pass the filters")
    without_value: int = Field(description="Matching addons without a value for 'by' (no group unless include_none)")
    total_groups: int
    offset: int
    limit: int
    groups: list[AddonGroup]
    note: str | None = Field(default=None, description="Says when only part of the groups is shown")


# A bare {} schema accepts anything and strict clients warn about it, so the cell's JSON types are spelled out.
SqlCell = Annotated[Any, WithJsonSchema({
    "anyOf": [{"type": t} for t in ("string", "number", "boolean", "null", "array", "object")],
    "description": "A column value: arrays for LIST and objects for STRUCT columns, dates as ISO strings",
})]


class SqlResult(BaseModel):
    columns: list[str]
    rows: list[list[SqlCell]]
    row_count: int
    truncated: bool

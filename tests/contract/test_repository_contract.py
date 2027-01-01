from datetime import date

import pytest

from anki_addons_mcp.adapters.hf_parquet.repository import DuckDbAddonRepository
from anki_addons_mcp.adapters.memory.repository import InMemoryAddonRepository
from anki_addons_mcp.domain.errors import InvalidQuery, SnapshotNotFound
from anki_addons_mcp.domain.models import (
    NONE_GROUP,
    AddonLicense,
    AiDevelopment,
    AuthorInfo,
    AuthorSummary,
    DuplicateEvidence,
    ForkEvidence,
    GroupField,
    GroupMetric,
    RepoSharing,
    ReviewVote,
    TextKind,
    VersionKind,
)
from anki_addons_mcp.domain.ports import AddonRepository
from anki_addons_mcp.domain.query import AddonFilters, AddonQuery, AuthorSort, GroupQuery, ReviewQuery, SortField
from tests.fixtures.dataset import (
    ALICE_ADDONS,
    ANKI_VERSIONS,
    HEATMAP,
    KANJI,
    LATEST,
    LATEST_PACKAGES,
    LATEST_REVIEWS,
    LEGACY,
    NEW_ADDON,
    NO_GITHUB,
    OCCLUSION,
    OLD,
    REMOVED,
    SAME_AUTHOR,
    VIBE,
)


def ids(repository: AddonRepository, query: AddonQuery, snapshot: date | None = None) -> list[int]:
    return [card.id for card in repository.find(query, snapshot).items]


def test_list_snapshots(repository: AddonRepository) -> None:
    snapshots = repository.list_snapshots()
    assert [s.date for s in snapshots] == [OLD, LATEST]
    assert [s.latest for s in snapshots] == [False, True]
    assert snapshots[1].script_version == "9.9.9"
    assert snapshots[1].report_generation_date == "2026-10-01T09:30:27"
    assert [s.dataset_version for s in snapshots] == ["3.0", "3.1"]


def test_get_addon(repository: AddonRepository) -> None:
    details = repository.get_addon(OCCLUSION)
    assert details is not None
    assert details.anki_web.title == "Image Occlusion Plus"
    assert details.github is not None
    assert details.github.stars == 500
    assert details.github.manifest is not None
    assert details.github.manifest.max_point_version == -250900
    assert details.github.url == "https://github.com/bob/image-occlusion"
    assert details.forum is not None
    assert details.forum.posts_count == 120
    assert details.ai is not None
    assert details.ai.summary == "Creates image occlusion cards."
    assert details.description is None
    assert details.readme is None


def test_links_and_repo_source_in_details(repository: AddonRepository) -> None:
    details = repository.get_addon(VIBE)
    assert details is not None
    [link] = details.anki_web.links
    assert (link.url, link.section, link.count, link.texts) == (f"https://example.com/{VIBE}", "description", 1, ["site"])
    assert details.github is not None
    assert details.github.repo_source == "ai"
    other = repository.get_addon(KANJI)
    assert other is not None
    assert other.github is not None
    assert other.github.repo_source == "self_reference"


def test_forum_topic_source_in_details(repository: AddonRepository) -> None:
    kanji, occlusion = repository.get_addons([KANJI, OCCLUSION])
    assert kanji.forum is not None
    assert kanji.forum.topic_source == "contact_author"
    assert occlusion.forum is not None
    assert occlusion.forum.topic_source == "ai"
    new_addon = repository.get_addon(NEW_ADDON)
    assert new_addon is not None
    assert new_addon.forum is not None
    assert new_addon.forum.topic_source == "topic_link"


def test_forum_created_by_in_details(repository: AddonRepository) -> None:
    kanji, occlusion = repository.get_addons([KANJI, OCCLUSION])
    assert kanji.forum is not None
    assert kanji.forum.created_by == "alice"
    assert occlusion.forum is not None
    assert occlusion.forum.created_by == "reporter"
    # Snapshots built before dataset 2.4 lack the field.
    old = repository.get_addon(KANJI, OLD)
    assert old is not None
    assert old.forum is not None
    assert old.forum.topic_source == "contact_author"
    assert old.forum.created_by is None


def test_forum_shared_with_in_details(repository: AddonRepository) -> None:
    kanji, occlusion, same_author = repository.get_addons([KANJI, OCCLUSION, SAME_AUTHOR])
    assert kanji.forum is not None
    assert kanji.forum.shared_with == [SAME_AUTHOR]
    assert same_author.forum is not None
    assert same_author.forum.shared_with == [KANJI]
    assert occlusion.forum is not None
    assert occlusion.forum.shared_with == []
    # Snapshots built before dataset 2.5 lack the field: unknown, not unshared.
    old = repository.get_addon(KANJI, OLD)
    assert old is not None
    assert old.forum is not None
    assert old.forum.shared_with is None


def test_owner_anki_contributions_in_details(repository: AddonRepository) -> None:
    kanji, occlusion, legacy, heatmap = repository.get_addons([KANJI, OCCLUSION, LEGACY, HEATMAP])
    assert [d.github.owner_anki_contributions if d.github else "-" for d in (kanji, occlusion, legacy, heatmap)] == [
        3, 120, 0, None]
    # Snapshots built before dataset 2.6 lack the field.
    old = repository.get_addon(OCCLUSION, OLD)
    assert old is not None
    assert old.github is not None
    assert old.github.owner_anki_contributions is None


def test_list_reviews_newest_first_with_counts(repository: AddonRepository) -> None:
    reviews = repository.list_reviews(KANJI, ReviewQuery())
    assert reviews.items == LATEST_REVIEWS[KANJI]
    assert (reviews.total, reviews.likes, reviews.dislikes) == (5, 3, 2)
    assert reviews.items[2].text == ""


def test_list_reviews_filters_keep_unfiltered_counts(repository: AddonRepository) -> None:
    disliked = repository.list_reviews(KANJI, ReviewQuery(vote=ReviewVote.DISLIKE))
    assert [r.text for r in disliked.items] == ["Crashes on Anki 25.09 when reviewing.", "Too slow."]
    assert (disliked.total, disliked.likes, disliked.dislikes) == (2, 3, 2)
    recent = repository.list_reviews(KANJI, ReviewQuery(since=date(2026, 3, 1)))
    assert recent.total == 4


@pytest.mark.parametrize("contains", ["25.09", "CRASHES", "next version", "  slow "])
def test_list_reviews_contains_text_or_reply(repository: AddonRepository, contains: str) -> None:
    found = repository.list_reviews(KANJI, ReviewQuery(contains=contains))
    assert found.total == 1


def test_list_reviews_paging(repository: AddonRepository) -> None:
    page = repository.list_reviews(KANJI, ReviewQuery(limit=2, offset=1))
    assert page.items == LATEST_REVIEWS[KANJI][1:3]
    assert (page.total, page.offset, page.limit) == (5, 1, 2)


def test_list_reviews_by_snapshot(repository: AddonRepository) -> None:
    assert repository.list_reviews(KANJI, ReviewQuery(), OLD).total == 2
    empty = repository.list_reviews(HEATMAP, ReviewQuery())
    assert (empty.items, empty.total, empty.likes, empty.dislikes) == ([], 0, 0, 0)
    query, unknown = ReviewQuery(), date(2000, 1, 1)
    with pytest.raises(SnapshotNotFound):
        repository.list_reviews(KANJI, query, unknown)


def test_github_activity_in_details(repository: AddonRepository) -> None:
    details = repository.get_addon(KANJI)
    assert details is not None
    github = details.github
    assert github is not None
    assert github.releases is not None
    assert [r.tag_name for r in github.releases] == ["v3.0b1", "v2.0"]
    assert (github.releases[0].name, github.releases[0].prerelease, github.releases[0].assets) == (None, True, [])
    assert github.releases[1].assets[0].download_count == 75
    assert (github.release_count, github.latest_release_tag, github.release_downloads) == (2, "v2.0", 75)
    assert github.contributors is not None
    assert [(c.login, c.contributions) for c in github.contributors] == [("alice", 40), ("bob", 2)]
    assert github.weekly_commits == [0] * 51 + [3]
    assert (github.commits_last_year, github.contributor_count) == (3, 2)
    assert (github.open_issues, github.open_issue_count, github.open_pr_count) == (2, 1, 1)
    assert (github.closed_issue_count, github.closed_pr_count, github.merged_pr_count) == (6, 1, 4)
    assert (github.has_issues_enabled, github.last_issue_closed_at) == (True, "2026-09-10T08:00:00")
    assert (github.median_first_response_hours, github.first_response_sample) == (12.5, 8)
    assert (github.outside_pr_merge_share, github.outside_prs_decided, github.outside_prs_merged) == (0.75, 4, 3)


def test_github_activity_keeps_null_apart_from_empty(repository: AddonRepository) -> None:
    unknown, no_releases = repository.get_addons([HEATMAP, VIBE])
    assert unknown.github is not None
    assert (unknown.github.releases, unknown.github.contributors, unknown.github.weekly_commits) == (None, None, None)
    assert (unknown.github.open_issue_count, unknown.github.has_issues_enabled) == (None, None)
    assert no_releases.github is not None
    assert no_releases.github.releases == []
    assert no_releases.github.has_issues_enabled is False


def test_new_fields_in_old_snapshot_with_drifted_schema(repository: AddonRepository) -> None:
    details = repository.get_addon(KANJI, OLD)
    assert details is not None
    assert details.package is None
    assert details.anki_web.package_size_kb == 10
    assert details.github is not None
    assert (details.github.releases, details.github.contributors, details.github.weekly_commits) == (None, None, None)
    assert (details.github.commits_last_year, details.github.median_first_response_hours) == (None, None)
    assert details.github.open_issues == 2


def test_package_summary_is_the_newest_branch(repository: AddonRepository) -> None:
    kanji, no_package = repository.get_addons([KANJI, HEATMAP])
    assert kanji.package is not None
    newest = LATEST_PACKAGES[KANJI][-1]
    assert (kanji.package.file_name, kanji.package.size_bytes) == (newest.file_name, newest.size_bytes)
    assert kanji.package.updated == "2026-09-20"
    assert kanji.package.primary_language == "Python"
    assert kanji.package.language_bytes == newest.language_bytes
    assert (kanji.package.clamav_signatures, kanji.package.license, kanji.package.license_source) == ([], "MIT",
                                                                                                     "file")
    assert no_package.package is None
    assert no_package.anki_web.package_size_kb == 10
    without_size = repository.get_addon(NO_GITHUB)
    assert without_size is not None
    assert without_size.anki_web.package_size_kb is None


def test_list_packages(repository: AddonRepository) -> None:
    assert repository.list_packages(KANJI) == LATEST_PACKAGES[KANJI]
    assert repository.list_packages(HEATMAP) == []
    assert repository.list_packages(KANJI, OLD) == []
    unknown = date(2000, 1, 1)
    with pytest.raises(SnapshotNotFound):
        repository.list_packages(KANJI, unknown)


def test_anki_release_dates(repository: AddonRepository) -> None:
    assert repository.list_anki_versions() == ANKI_VERSIONS
    assert repository.list_anki_versions()[-1].release_date is None


def test_addon_license(repository: AddonRepository) -> None:
    kanji, occlusion, legacy = repository.get_addons([KANJI, OCCLUSION, LEGACY])
    assert kanji.license == AddonLicense(spdx_id="MIT", source="package_file")
    assert kanji.github is not None
    assert kanji.github.license == "NOASSERTION"
    assert occlusion.license == AddonLicense(spdx_id="GPL-3.0", source="github")
    assert legacy.license == AddonLicense(spdx_id="AGPL-3.0", source="ankiweb_terms")
    old_kanji, old_legacy = repository.get_addons([KANJI, LEGACY], OLD)
    assert old_kanji.license == AddonLicense(spdx_id="MIT", source="readme")
    # Built before dataset 2.2, which assumes the AnkiWeb terms' AGPL-3.0.
    assert old_legacy.license is None


def test_get_addon_missing(repository: AddonRepository) -> None:
    assert repository.get_addon(424242) is None


def test_get_addon_in_old_snapshot_with_drifted_schema(repository: AddonRepository) -> None:
    details = repository.get_addon(KANJI, OLD)
    assert details is not None
    assert details.anki_web.rating == 100
    assert details.github is not None
    assert details.github.manifest is None
    assert repository.get_text(KANJI, TextKind.README, OLD) is None


def test_unknown_snapshot(repository: AddonRepository) -> None:
    unknown = date(2000, 1, 1)
    with pytest.raises(SnapshotNotFound):
        repository.get_addon(KANJI, unknown)


def test_get_addons_keeps_order_and_skips_missing(repository: AddonRepository) -> None:
    assert [d.id for d in repository.get_addons([HEATMAP, 424242, KANJI, HEATMAP])] == [HEATMAP, KANJI]


def test_author_in_details(repository: AddonRepository) -> None:
    details = repository.get_addon(SAME_AUTHOR)
    assert details is not None
    assert details.author is not None
    assert (details.author.id, details.author.addon_count) == (KANJI, 3)


def test_author_on_cards(repository: AddonRepository) -> None:
    card = repository.find(AddonQuery(filters=AddonFilters(addon_ids=[NO_GITHUB]))).items[0]
    assert (card.author_id, card.author_name) == (KANJI, "Alice")
    assert repository.find(AddonQuery(filters=AddonFilters(addon_ids=[KANJI]), text="kanji")).items[0].author_name \
        == "Alice"
    assert repository.find(AddonQuery(filters=AddonFilters(addon_ids=[KANJI])), OLD).items[0].author_name is None


# KANJI's contact_author topic names alice on the forum; GitHub names her first.
ALICE = AuthorInfo(id=KANJI, name="Alice", github_account="Alice", github_users=["Alice"], forum_users=["alice"],
                   addon_count=3, likes=181, last_update="2026-09-20")


def test_author_summary(repository: AddonRepository) -> None:
    # alice and Alice are one owner, spelled as the lexicographically smaller of the tied spellings.
    assert repository.get_author(KANJI) == ALICE
    details = repository.get_addon(SAME_AUTHOR)
    assert details is not None
    assert details.author == ALICE
    assert repository.get_author(OCCLUSION) == AuthorInfo(id=OCCLUSION, name="bob", github_users=["bob"],
                                                          addon_count=1, likes=310, last_update="2026-08-01")
    assert repository.get_author(KANJI, OLD) is None
    assert repository.get_author(12345) is None


def test_author_name_without_github_owner(repository: AddonRepository) -> None:
    # VIBE's repo is shared with another author's addon, so its owner does not name VIBE's author: the forum user
    # who opened its topic, set by hand, does.
    vibe = repository.get_author(VIBE)
    assert vibe is not None
    assert (vibe.name, vibe.github_users, vibe.forum_users) == ("VibeDev", [], ["VibeDev"])
    details = repository.get_addon(VIBE)
    assert details is not None
    assert details.author == vibe


def test_github_account_names_the_author(repository: AddonRepository) -> None:
    # The repo of LEGACY still names the old owner: the account wins as the name, and both find the author.
    legacy = repository.get_author(LEGACY)
    assert legacy is not None
    assert (legacy.name, legacy.github_account, legacy.github_users) == ("Dave-New", "Dave-New", ["dave"])
    details = repository.get_addon(LEGACY)
    assert details is not None
    assert details.author == legacy
    assert repository.find_authors("dave-new") == repository.find_authors("DAVE") == [legacy]
    card = repository.find(AddonQuery(filters=AddonFilters(addon_ids=[LEGACY]))).items[0]
    assert card.author_name == "Dave-New"
    listed = {a.id: a for a in repository.list_authors(AuthorSort.ADDONS, 100)}
    assert (listed[LEGACY].name, listed[LEGACY].github_account) == ("Dave-New", "Dave-New")
    assert (listed[OCCLUSION].name, listed[OCCLUSION].github_account) == ("bob", None)


def test_forum_users_only_from_reliable_topics(repository: AddonRepository) -> None:
    # OCCLUSION's topic was found by an LLM ('ai') and opened by a reporter, NEW_ADDON's by its first post
    # ('topic_link'): neither names the author.
    occlusion, new_addon = repository.get_author(OCCLUSION), repository.get_author(NEW_ADDON)
    assert occlusion is not None
    assert new_addon is not None
    assert (occlusion.name, occlusion.forum_users) == ("bob", [])
    assert (new_addon.name, new_addon.forum_users) == ("frank", [])


def test_find_authors(repository: AddonRepository) -> None:
    assert repository.find_authors(" ALICE ") == [ALICE]
    vibe = repository.get_author(VIBE)
    # By a forum user only: VIBE's author has no GitHub user.
    assert repository.find_authors("vibedev") == [vibe]
    assert repository.find_authors("erin") == []
    assert repository.find_authors("ali") == []
    assert repository.find_authors("alice", OLD) == []


def test_filter_by_author_ids(repository: AddonRepository) -> None:
    query = AddonQuery(filters=AddonFilters(author_ids=[KANJI, VIBE]), sort=SortField.RATING)
    assert sorted(ids(repository, query)) == sorted([*ALICE_ADDONS, VIBE])
    assert ids(repository, AddonQuery(filters=AddonFilters(author_ids=[]))) == []


def test_author_missing_in_snapshot_without_authors(repository: AddonRepository) -> None:
    details = repository.get_addon(KANJI, OLD)
    assert details is not None
    assert details.author is None


def test_author_filter_in_snapshot_without_authors(repository: AddonRepository) -> None:
    assert ids(repository, AddonQuery(filters=AddonFilters(author_id=KANJI)), OLD) == []


def test_forks_in_details(repository: AddonRepository) -> None:
    fork = repository.get_addon(NEW_ADDON)
    assert fork is not None
    assert fork.forked_from is not None
    assert (fork.forked_from.id, fork.forked_from.evidence) == (KANJI, ForkEvidence.GITHUB_FORK)
    assert fork.github is not None
    assert fork.github.fork_source == "alice/kanji-helper"
    parent = repository.get_addon(KANJI)
    assert parent is not None
    assert (parent.forked_from, parent.forks) == (None, [NO_GITHUB, NEW_ADDON])


def test_forks_on_cards(repository: AddonRepository) -> None:
    cards = {c.id: c for c in repository.find(AddonQuery(filters=AddonFilters(addon_ids=[VIBE, LEGACY]))).items}
    assert (cards[VIBE].forked_from, cards[VIBE].forks) == (LEGACY, [])
    assert (cards[LEGACY].forked_from, cards[LEGACY].forks) == (None, [VIBE])


def test_forks_in_old_snapshot(repository: AddonRepository) -> None:
    kanji = repository.get_addon(KANJI, OLD)
    assert kanji is not None
    assert kanji.forks == [NO_GITHUB]
    assert ids(repository, AddonQuery(filters=AddonFilters(fork_of=LEGACY)), OLD) == [VIBE]


def test_duplicates_in_details_and_cards(repository: AddonRepository) -> None:
    copy = repository.get_addon(NO_GITHUB)
    assert copy is not None
    assert copy.duplicate_of is not None
    assert (copy.duplicate_of.id, copy.duplicate_of.evidence) == (KANJI, DuplicateEvidence.SAME_PACKAGE)
    cards = {c.id: c for c in repository.find(AddonQuery(filters=AddonFilters(addon_ids=[KANJI, NO_GITHUB]))).items}
    assert (cards[NO_GITHUB].duplicate_of, cards[NO_GITHUB].duplicates) == (KANJI, [])
    assert (cards[KANJI].duplicate_of, cards[KANJI].duplicates) == (None, [NO_GITHUB])


def test_shared_repo_and_manifest_path_in_details(repository: AddonRepository) -> None:
    kanji = repository.get_addon(KANJI)
    assert kanji is not None
    assert kanji.github is not None
    assert (kanji.github.shared_with, kanji.github.repo_sharing) == ([SAME_AUTHOR], RepoSharing.SAME_AUTHOR)
    assert kanji.github.manifest_path == "manifest.json"
    heatmap = repository.get_addon(HEATMAP)
    assert heatmap is not None
    assert heatmap.github is not None
    assert (heatmap.github.shared_with, heatmap.github.repo_sharing, heatmap.github.manifest_path) == ([], None, None)


def test_duplicates_and_sharing_in_old_snapshot(repository: AddonRepository) -> None:
    kanji = repository.get_addon(KANJI, OLD)
    assert kanji is not None
    assert kanji.github is not None
    assert (kanji.duplicates, kanji.github.shared_with, kanji.github.repo_sharing) == ([], [SAME_AUTHOR], None)
    assert kanji.github.manifest_path == "manifest.json"
    assert ids(repository, AddonQuery(filters=AddonFilters(is_duplicate=True)), OLD) == []
    assert ids(repository, AddonQuery(filters=AddonFilters(duplicate_of=KANJI)), OLD) == []


def test_description_details(repository: AddonRepository) -> None:
    details = repository.get_addon(LEGACY)
    assert details is not None
    assert (details.anki_web.description_pre_wrap, details.anki_web.other_items_count) == (True, 0)
    assert details.description_html is None


def test_get_text_html(repository: AddonRepository) -> None:
    assert repository.get_text(KANJI, TextKind.DESCRIPTION_HTML) == (
        "<p>Look up kanji stroke order and readings while reviewing japanese vocabulary.</p>")


def test_get_text(repository: AddonRepository) -> None:
    assert repository.get_text(KANJI, TextKind.README) == "# Kanji Helper\nStroke order for kanji."
    assert "stroke order" in (repository.get_text(KANJI, TextKind.DESCRIPTION) or "")
    assert repository.get_text(NO_GITHUB, TextKind.README) is None


def test_find_default_sort_is_rating(repository: AddonRepository) -> None:
    page = repository.find(AddonQuery(limit=3))
    assert [c.id for c in page.items] == [OCCLUSION, HEATMAP, KANJI]
    assert page.total == 8


def test_rating_sort_ranks_disliked_addons_low(repository: AddonRepository) -> None:
    ranked = ids(repository, AddonQuery(sort=SortField.RATING, limit=None))
    assert repository.get_addon(LEGACY).anki_web.rating == 350
    assert ranked.index(LEGACY) > ranked.index(NEW_ADDON)


def test_find_paging(repository: AddonRepository) -> None:
    page = repository.find(AddonQuery(limit=2, offset=6))
    assert [c.id for c in page.items] == [LEGACY, VIBE]
    assert page.total == 8
    assert repository.find(AddonQuery(limit=5, offset=50)).items == []


def test_find_text(repository: AddonRepository) -> None:
    found = ids(repository, AddonQuery(text="kanji", limit=10))
    assert set(found) == {KANJI, NEW_ADDON}
    assert all(c.score is not None for c in repository.find(AddonQuery(text="kanji")).items)


def test_find_text_in_old_snapshot(repository: AddonRepository) -> None:
    assert set(ids(repository, AddonQuery(text="kanji"), OLD)) == {KANJI}


def test_find_text_no_match(repository: AddonRepository) -> None:
    assert repository.find(AddonQuery(text="xylophone")).total == 0


@pytest.mark.parametrize(("filters", "expected"), [
    (AddonFilters(min_rating=80), {OCCLUSION, KANJI, HEATMAP, LEGACY}),
    (AddonFilters(min_stars=100), {OCCLUSION, HEATMAP}),
    (AddonFilters(has_github=False), {NO_GITHUB}),
    (AddonFilters(has_tests=True), {KANJI, OCCLUSION}),
    (AddonFilters(has_forum=True), {KANJI, OCCLUSION, VIBE, NEW_ADDON, SAME_AUTHOR}),
    (AddonFilters(language="javascript"), {OCCLUSION}),
    (AddonFilters(language="HANDLEBARS"), {KANJI}),
    # Several languages must all be found, in the repo or the package.
    (AddonFilters(language=["python", "JAVASCRIPT"]), {OCCLUSION}),
    (AddonFilters(language=["Python", "Handlebars", "json"]), {KANJI}),
    (AddonFilters(language=["JavaScript", "Handlebars"]), set()),
    # OCCLUSION's repo lists JavaScript, but its package is mainly Python.
    (AddonFilters(primary_language="JAVASCRIPT"), set()),
    (AddonFilters(primary_language="python"), {KANJI, OCCLUSION, HEATMAP, LEGACY, VIBE, NEW_ADDON, SAME_AUTHOR}),
    (AddonFilters(description_language="DE"), {NO_GITHUB}),
    (AddonFilters(github_user="alice"), {KANJI, SAME_AUTHOR}),
    (AddonFilters(author_id=KANJI), set(ALICE_ADDONS)),
    (AddonFilters(is_fork=True), {VIBE, NEW_ADDON, NO_GITHUB, SAME_AUTHOR}),
    (AddonFilters(has_forks=True), {KANJI, LEGACY, NEW_ADDON}),
    (AddonFilters(is_fork=False, has_forks=False), {OCCLUSION, HEATMAP}),
    (AddonFilters(fork_of=KANJI), {NEW_ADDON, NO_GITHUB}),
    (AddonFilters(fork_of=OCCLUSION), set()),
    (AddonFilters(is_duplicate=True), {NO_GITHUB}),
    (AddonFilters(is_duplicate=False), {KANJI, OCCLUSION, HEATMAP, LEGACY, VIBE, NEW_ADDON, SAME_AUTHOR}),
    (AddonFilters(has_duplicates=True), {KANJI}),
    (AddonFilters(duplicate_of=KANJI), {NO_GITHUB}),
    (AddonFilters(duplicate_of=OCCLUSION), set()),
    (AddonFilters(updated_after=date(2026, 9, 1)), {KANJI, VIBE, NEW_ADDON}),
    (AddonFilters(updated_before=date(2020, 1, 1)), {LEGACY}),
    (AddonFilters(archived=True), {LEGACY}),
    (AddonFilters(has_ai_declaration=True), {VIBE}),
    (AddonFilters(has_ai_tooling=True), {VIBE}),
    (AddonFilters(compatible_with_anki="25.02"), {KANJI, OCCLUSION, NO_GITHUB, NEW_ADDON, SAME_AUTHOR}),
    (AddonFilters(compatible_with_anki="2.1.0"), {KANJI, LEGACY}),
    (AddonFilters(compatible_with_anki="2.1.54"), {HEATMAP, NO_GITHUB}),
    (AddonFilters(compatible_with_anki="26.05b1"), {KANJI, OCCLUSION, NO_GITHUB, VIBE, NEW_ADDON, SAME_AUTHOR}),
    (AddonFilters(anki_version_kind=VersionKind.HARD), {HEATMAP}),
    (AddonFilters(anki_version_kind=VersionKind.UNKNOWN), {NO_GITHUB}),
    (AddonFilters(anki_version_at_least="25.02"), {KANJI, VIBE, NEW_ADDON}),
    (AddonFilters(addon_ids=[KANJI, LEGACY, 424242]), {KANJI, LEGACY}),
    (AddonFilters(has_github=True, min_rating=50, has_tests=False), {HEATMAP, LEGACY}),
])
def test_find_filters(repository: AddonRepository, filters: AddonFilters, expected: set[int]) -> None:
    page = repository.find(AddonQuery(filters=filters, limit=None))
    assert {c.id for c in page.items} == expected
    assert page.total == len(expected)


def test_find_text_and_filter(repository: AddonRepository) -> None:
    assert ids(repository, AddonQuery(text="kanji", filters=AddonFilters(min_rating=50))) == [KANJI]


def test_find_text_sorted_by_other_field(repository: AddonRepository) -> None:
    newest = AddonQuery(text="kanji", sort=SortField.UPDATE_DATE, limit=None)
    assert ids(repository, newest) == [NEW_ADDON, KANJI]
    assert ids(repository, newest.model_copy(update={"descending": False})) == [KANJI, NEW_ADDON]
    assert all(c.score is not None for c in repository.find(newest).items)


def test_find_text_sorted_paging(repository: AddonRepository) -> None:
    pages = [repository.find(AddonQuery(text="kanji", sort=SortField.UPDATE_DATE, limit=1, offset=offset))
             for offset in (0, 1)]
    assert [c.id for page in pages for c in page.items] == [NEW_ADDON, KANJI]
    assert [page.total for page in pages] == [2, 2]


@pytest.mark.parametrize(("sort", "first"), [
    (SortField.STARS, OCCLUSION),
    (SortField.LIKES, OCCLUSION),
    (SortField.UPDATE_DATE, VIBE),
    (SortField.LAST_COMMIT, VIBE),
    (SortField.FORUM_POSTS, OCCLUSION),
    (SortField.ANKI_VERSION, VIBE),
])
def test_find_sort(repository: AddonRepository, sort: SortField, first: int) -> None:
    assert ids(repository, AddonQuery(sort=sort, limit=1)) == [first]


def test_find_sort_puts_nulls_last_in_both_directions(repository: AddonRepository) -> None:
    ascending = ids(repository, AddonQuery(sort=SortField.STARS, descending=False, limit=None))
    assert ascending[0] == VIBE
    assert ascending[-1] == NO_GITHUB


def test_card_fields(repository: AddonRepository) -> None:
    card = repository.find(AddonQuery(filters=AddonFilters(addon_ids=[KANJI]))).items[0]
    assert card.title == "Kanji Helper"
    assert card.github_user == "alice"
    assert card.github_stars == 50
    assert (card.license, card.license_source) == ("MIT", "package_file")
    assert card.forum_posts_count == 30
    assert "ai_model" not in card.model_dump()
    assert card.ai_development is None
    no_github = repository.find(AddonQuery(filters=AddonFilters(addon_ids=[NO_GITHUB]))).items[0]
    assert no_github.anki_version is None
    assert no_github.github_stars is None
    assert no_github.anki_point_version is None
    assert no_github.anki_version_kind == VersionKind.UNKNOWN
    assert (card.anki_point_version, card.anki_version_kind) == (250200, VersionKind.TESTED)
    vibe = repository.find(AddonQuery(filters=AddonFilters(addon_ids=[VIBE]))).items[0]
    assert vibe.ai_development == AiDevelopment(tooling=["claude-code", "agents-md"],
                                                declaration=["claude", "vibe-coded"])


def test_parsed_versions_in_details(repository: AddonRepository) -> None:
    details = repository.get_addon(OCCLUSION)
    assert details is not None
    assert details.github is not None
    assert details.github.manifest is not None
    branch = details.anki_web.branches[0]
    assert (branch.min_point_version, branch.max_point_version, branch.max_version_kind) == (
        66, 250900, VersionKind.TESTED)
    manifest = details.github.manifest
    assert (manifest.min_version, manifest.max_version, manifest.max_version_kind) == (
        "2.1.66", "25.09", VersionKind.HARD)
    assert manifest.max_point_version == -250900


def test_invalid_anki_version_filter(repository: AddonRepository) -> None:
    query = AddonQuery(filters=AddonFilters(compatible_with_anki="latest"))
    with pytest.raises(InvalidQuery):
        repository.find(query)


def test_history(repository: AddonRepository) -> None:
    points = repository.get_history(KANJI)
    assert [(p.snapshot, p.rating, p.github_stars) for p in points] == [(OLD, 100, 40), (LATEST, 130, 50)]
    added = repository.get_history(NEW_ADDON)
    assert [p.present for p in added] == [False, True]
    assert [p.snapshot for p in repository.get_history(KANJI, from_=LATEST)] == [LATEST]
    assert [p.present for p in repository.get_history(REMOVED)] == [True, False]
    assert [p.anki_version_kind for p in repository.get_history(HEATMAP)] == [VersionKind.HARD] * 2


def test_aggregation(repository: AddonRepository) -> None:
    aggregation = repository.get_aggregation()
    assert aggregation.addon_number == 8
    assert aggregation.addon_with_github_number == 7
    assert aggregation.addon_with_anki_forum_page_number == 5
    assert aggregation.addon_with_unit_tests_number == 2
    assert repository.get_aggregation(OLD).addon_number == 8


@pytest.mark.parametrize(("snapshot", "authors"), [(LATEST, 6), (OLD, 0)])
def test_aggregation_author_number(repository: AddonRepository, snapshot: date, authors: int) -> None:
    assert repository.get_aggregation(snapshot).author_number == authors


def test_github_languages_only_with_bytes(repository: AddonRepository) -> None:
    details = repository.get_addon(OCCLUSION)
    assert details is not None
    assert details.github is not None
    assert "languages" not in details.github.model_dump()
    assert [lb.name for lb in details.github.language_bytes] == ["JavaScript", "Python"]


def test_card_primary_language(repository: AddonRepository) -> None:
    def language(addon_id: int, snapshot: date | None = None) -> str | None:
        query = AddonQuery(filters=AddonFilters(addon_ids=[addon_id]))
        return repository.find(query, snapshot).items[0].primary_language

    assert language(OCCLUSION) == "Python"  # the package's, over the GitHub repo's JavaScript
    assert language(HEATMAP) == "Python"  # no package: the GitHub repo's
    assert language(NO_GITHUB) is None
    assert language(KANJI, OLD) == "Python"  # no packages before 2026-11-01


def test_primary_language_filter_falls_back_to_github(repository: AddonRepository) -> None:
    query = AddonQuery(filters=AddonFilters(primary_language="javascript"))
    assert [card.id for card in repository.find(query, OLD).items] == [OCCLUSION]  # no packages before 2026-11-01


def test_group_counts(repository: AddonRepository) -> None:
    assert repository.group_counts(GroupField.LICENSE) == {"MIT": 5, "GPL-3.0": 1, "AGPL-3.0": 2}
    assert repository.group_counts(GroupField.LICENSE_SOURCE) == {
        "github": 5, "package_file": 1, "description": 1, "ankiweb_terms": 1}
    assert repository.group_counts(GroupField.LICENSE_SOURCE, OLD) == {
        "github": 4, "readme": 1, "description": 1, NONE_GROUP: 2}
    topics = repository.group_counts(GroupField.GITHUB_TOPIC)
    assert topics["kanji"] == 2
    assert topics[NONE_GROUP] == 2
    assert repository.group_counts(GroupField.AI_TOOLING_MARKER) == {
        "claude-code": 1, "agents-md": 1, NONE_GROUP: 7}
    assert repository.group_counts(GroupField.UPDATE_YEAR)["2026"] == 5
    assert repository.group_counts(GroupField.ANKI_VERSION)[NONE_GROUP] == 1
    assert repository.group_counts(GroupField.ANKI_VERSION_KIND) == {"tested": 6, "hard": 1, "unknown": 1}
    assert repository.group_counts(GroupField.PACKAGE_LANGUAGE) == {"Python": 2, NONE_GROUP: 6}


def test_group_counts_by_language(repository: AddonRepository) -> None:
    # Each addon counts once per language it contains: KANJI under three, OCCLUSION under two.
    assert repository.group_counts(GroupField.LANGUAGE) == {
        "Python": 7, "JavaScript": 1, "JSON": 1, "Handlebars": 1, NONE_GROUP: 1}
    assert repository.group_counts(GroupField.LANGUAGE, OLD) == {"Python": 6, "JavaScript": 1, NONE_GROUP: 2}


@pytest.mark.parametrize("snapshot", [LATEST, OLD])
def test_language_group_counts_match_language_filter(repository: AddonRepository, snapshot: date) -> None:
    counts = repository.group_counts(GroupField.LANGUAGE, snapshot)
    for language, count in counts.items():
        if language != NONE_GROUP:
            query = AddonQuery(filters=AddonFilters(language=[language]), limit=None)
            assert repository.find(query, snapshot).total == count, language


def test_documentation(repository: AddonRepository) -> None:
    assert "Test dataset card" in repository.get_documentation()


@pytest.mark.parametrize("snapshot", [OLD, LATEST])
def test_adapters_return_identical_records(memory_repository: InMemoryAddonRepository,
                                           duckdb_repository: DuckDbAddonRepository, snapshot: date) -> None:
    all_ids = ids(memory_repository, AddonQuery(limit=None), snapshot)
    assert ids(duckdb_repository, AddonQuery(limit=None), snapshot) == all_ids
    assert duckdb_repository.get_addons(all_ids, snapshot) == memory_repository.get_addons(all_ids, snapshot)
    duck_cards = duckdb_repository.find(AddonQuery(limit=None), snapshot).items
    assert duck_cards == memory_repository.find(AddonQuery(limit=None), snapshot).items


def test_list_tags(repository: AddonRepository) -> None:
    tags = repository.list_tags()
    assert [t.name for t in tags][:2] == ["card-creation", "card-templates"]
    assert {t.group for t in tags} == {"function", "status"}
    assert [t.name for t in repository.list_tags(OLD)] == [t.name for t in tags]
    unknown = date(2000, 1, 1)
    with pytest.raises(SnapshotNotFound):
        repository.list_tags(unknown)


def test_list_anki_versions(repository: AddonRepository) -> None:
    assert repository.list_anki_versions() == ANKI_VERSIONS
    assert repository.list_anki_versions(LATEST) == ANKI_VERSIONS
    assert repository.list_anki_versions(OLD) == []
    unknown = date(2000, 1, 1)
    with pytest.raises(SnapshotNotFound):
        repository.list_anki_versions(unknown)


def test_list_authors(repository: AddonRepository) -> None:
    alice = repository.list_authors(AuthorSort.ADDONS, 1)[0]
    assert alice == AuthorSummary(id=KANJI, name="Alice", github_account="Alice", github_users=["Alice"],
                                  forum_users=["alice"], addon_count=3, addon_ids=ALICE_ADDONS, forked_addon_count=2,
                                  shared_item_count=3, likes=181,
                                  dislikes=6, first_update="2025-11-11", last_update="2026-09-20",
                                  anki_contributions=3)
    assert alice.approval == 0.9318


@pytest.mark.parametrize(("sort", "expected"), [
    (AuthorSort.ADDONS, [KANJI, OCCLUSION, HEATMAP, LEGACY, VIBE, NEW_ADDON]),
    (AuthorSort.LIKES, [OCCLUSION, LEGACY, KANJI, HEATMAP, NEW_ADDON, VIBE]),
    (AuthorSort.RATING, [OCCLUSION, KANJI, HEATMAP, NEW_ADDON, LEGACY, VIBE]),
    (AuthorSort.SHARED_ITEMS, [KANJI, OCCLUSION, HEATMAP, LEGACY, VIBE, NEW_ADDON]),
    (AuthorSort.RECENTLY_UPDATED, [VIBE, NEW_ADDON, KANJI, OCCLUSION, HEATMAP, LEGACY]),
    # HEATMAP's owner has no known count (GitHub gave no answer): last.
    (AuthorSort.ANKI_CONTRIBUTIONS, [OCCLUSION, KANJI, LEGACY, VIBE, NEW_ADDON, HEATMAP]),
])
def test_list_authors_sorted(repository: AddonRepository, sort: AuthorSort, expected: list[int]) -> None:
    assert [a.id for a in repository.list_authors(sort, 10)] == expected
    assert [a.id for a in repository.list_authors(sort, 2, LATEST)] == expected[:2]


def test_list_authors_without_table(repository: AddonRepository) -> None:
    assert repository.list_authors(AuthorSort.ADDONS, 10, OLD) == []
    with pytest.raises(SnapshotNotFound):
        repository.list_authors(AuthorSort.ADDONS, 10, date(2000, 1, 1))


def test_adapters_return_identical_authors(memory_repository: InMemoryAddonRepository,
                                           duckdb_repository: DuckDbAddonRepository) -> None:
    for sort in AuthorSort:
        assert duckdb_repository.list_authors(sort, 100) == memory_repository.list_authors(sort, 100)


def test_ai_tags_on_cards_and_details(repository: AddonRepository) -> None:
    details = repository.get_addon(HEATMAP)
    assert details is not None
    assert details.ai is not None
    assert details.ai.summary is None
    assert details.ai.tags == ["statistics", "progress-tracking"]
    card = repository.find(AddonQuery(filters=AddonFilters(addon_ids=[KANJI]))).items[0]
    assert card.ai_tags == ["dictionary", "card-templates", "mobile-compatible"]
    no_tags = repository.get_addon(SAME_AUTHOR)
    assert no_tags is not None
    assert no_tags.ai is None


def test_filter_by_tags(repository: AddonRepository) -> None:
    assert set(ids(repository, AddonQuery(filters=AddonFilters(tags=["dictionary"])))) == {KANJI, NEW_ADDON}
    assert ids(repository, AddonQuery(filters=AddonFilters(tags=["Dictionary", "QUIZ"]))) == [NEW_ADDON]
    assert ids(repository, AddonQuery(filters=AddonFilters(tags=["dictionary", "statistics"]))) == []


def test_exclude_tags(repository: AddonRepository) -> None:
    found = set(ids(repository, AddonQuery(filters=AddonFilters(exclude_tags=["obsolete", "beta"]), limit=None)))
    assert found == {KANJI, OCCLUSION, HEATMAP, NO_GITHUB, NEW_ADDON, SAME_AUTHOR}


def test_group_counts_by_ai_tag(repository: AddonRepository) -> None:
    counts = repository.group_counts(GroupField.AI_TAG)
    assert counts["dictionary"] == 2
    assert counts["statistics"] == 1
    assert counts[NONE_GROUP] == 1
    assert "paid" not in counts


def test_search_matches_tags(repository: AddonRepository) -> None:
    assert ids(repository, AddonQuery(text="statistics")) == [HEATMAP]


@pytest.mark.parametrize(("by", "metric", "expected"), [
    (GroupField.AUTHOR, GroupMetric.ADDONS, ["1001", "1002", "1003", "1004", "1006", "1007"]),
    (GroupField.AUTHOR, GroupMetric.LIKES, ["1002", "1004", "1001", "1003", "1007", "1006"]),
    (GroupField.AUTHOR, GroupMetric.STARS, ["1002", "1003", "1001", "1007", "1004", "1006"]),
    (GroupField.AUTHOR, GroupMetric.RATING, ["1002", "1001", "1003", "1007", "1004", "1006"]),
    (GroupField.AUTHOR, GroupMetric.RECENTLY_UPDATED, ["1006", "1007", "1001", "1002", "1003", "1004"]),
    (GroupField.LICENSE, GroupMetric.ADDONS, ["MIT", "AGPL-3.0", "GPL-3.0"]),
    (GroupField.FORK_STATUS, GroupMetric.ADDONS, ["fork", "has_forks", "standalone"]),
    (GroupField.COPY_STATUS, GroupMetric.ADDONS, ["unique", "copy", "has_copies"]),
    (GroupField.GITHUB_OWNER, GroupMetric.ADDONS, ["alice", "bob", "carol", "dave", "erin", "frank"]),
])
def test_group_addons_ranking(repository: AddonRepository, by: GroupField, metric: GroupMetric,
                              expected: list[str]) -> None:
    result = repository.group_addons(GroupQuery(by=by, metric=metric, limit=50))
    assert [g.key for g in result.groups] == expected
    assert (result.matching_addons, result.total_groups, result.snapshot) == (8, len(expected), LATEST)


def test_group_addons_by_author(repository: AddonRepository) -> None:
    alice = repository.group_addons(GroupQuery(by=GroupField.AUTHOR, limit=1)).groups[0]
    # KANJI and SAME_AUTHOR share one repo: its stars count once.
    assert (alice.label, alice.addon_count, alice.likes, alice.dislikes, alice.stars, alice.last_update) == (
        "Alice", 3, 181, 6, 50, "2026-09-20")
    assert [e.id for e in alice.examples] == [KANJI, SAME_AUTHOR, NO_GITHUB]
    assert alice.approval == 0.9318
    labels = {g.key: g.label for g in repository.group_addons(GroupQuery(by=GroupField.AUTHOR)).groups}
    assert labels["1006"] == "VibeDev"


def test_group_addons_labels(repository: AddonRepository) -> None:
    owners = repository.group_addons(GroupQuery(by=GroupField.GITHUB_OWNER, limit=1)).groups[0]
    assert (owners.key, owners.label, owners.addon_count) == ("alice", "Alice", 2)
    forks = repository.group_addons(GroupQuery(by=GroupField.FORK_STATUS, limit=1)).groups[0]
    assert (forks.key, forks.label) == ("fork", "Fork of another addon")


def test_group_addons_filters_and_values(repository: AddonRepository) -> None:
    result = repository.group_addons(GroupQuery(by=GroupField.GITHUB_TOPIC, filters=AddonFilters(has_github=True),
                                                examples=1))
    assert result.matching_addons == 7
    assert result.without_value == 1
    kanji = result.groups[0]
    assert (kanji.key, kanji.addon_count, [e.id for e in kanji.examples]) == ("kanji", 2, [KANJI])
    assert all(g.key is not None for g in result.groups)
    with_none = repository.group_addons(GroupQuery(by=GroupField.GITHUB_TOPIC, include_none=True, limit=50))
    none = next(g for g in with_none.groups if g.key is None)
    assert (none.label, none.addon_count, with_none.without_value) == (NONE_GROUP, 2, 2)


def test_group_addons_paging(repository: AddonRepository) -> None:
    page = repository.group_addons(GroupQuery(by=GroupField.AUTHOR, limit=2, offset=2, examples=0))
    assert [g.key for g in page.groups] == ["1003", "1004"]
    assert (page.total_groups, page.offset, page.limit, page.note) == (6, 2, 2, None)
    assert all(g.examples == [] for g in page.groups)


def test_group_addons_without_authors(repository: AddonRepository) -> None:
    result = repository.group_addons(GroupQuery(by=GroupField.AUTHOR), OLD)
    assert (result.groups, result.without_value, result.matching_addons, result.snapshot) == ([], 8, 8, OLD)
    with pytest.raises(SnapshotNotFound):
        repository.group_addons(GroupQuery(by=GroupField.AUTHOR), date(2000, 1, 1))


@pytest.mark.parametrize("snapshot", [LATEST, OLD])
def test_adapters_return_identical_groups(memory_repository: InMemoryAddonRepository,
                                          duckdb_repository: DuckDbAddonRepository, snapshot: date) -> None:
    # Every field with and without filters and the none group, and every metric over a list and a scalar field.
    filtered = AddonFilters(has_github=True, updated_after=date(2024, 1, 1))
    queries = [GroupQuery(by=by, filters=filtered if i % 2 else AddonFilters(), include_none=bool(i % 3), limit=50)
               for i, by in enumerate(GroupField)]
    queries += [GroupQuery(by=by, metric=metric, include_none=True, limit=50)
                for by in (GroupField.AI_TAG, GroupField.AUTHOR) for metric in GroupMetric]
    for query in queries:
        assert duckdb_repository.group_addons(query, snapshot) == memory_repository.group_addons(query, snapshot), \
            query

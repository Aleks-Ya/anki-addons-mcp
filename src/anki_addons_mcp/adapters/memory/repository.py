import re
from collections import Counter
from collections.abc import Callable
from datetime import date
from typing import Any

from anki_addons_mcp.domain.authors import author_infos
from anki_addons_mcp.domain.compatibility import is_compatible, require_point
from anki_addons_mcp.domain.errors import SnapshotNotFound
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
    AnkiWebInfo,
    AuthorInfo,
    AuthorSummary,
    GithubInfo,
    GroupedAddons,
    GroupExample,
    GroupField,
    GroupMetric,
    Page,
    ReviewVote,
    SnapshotInfo,
    Tag,
    TextKind,
    approval_score,
    copy_status,
    fork_status,
)
from anki_addons_mcp.domain.ports import AddonRepository
from anki_addons_mcp.domain.query import AddonFilters, AddonQuery, AuthorSort, GroupQuery, ReviewQuery, SortField

_WORD = re.compile(r"\w+")


def _lower(value: str | None) -> str | None:
    return value.lower() if value else None


def _anki_web_checks(d: AddonDetails, f: AddonFilters) -> list[bool]:
    aw = d.anki_web
    checks: list[bool] = []
    if f.addon_ids is not None:
        checks.append(d.id in f.addon_ids)
    if f.min_rating is not None:
        checks.append(aw.rating >= f.min_rating)
    if f.min_likes is not None:
        checks.append(aw.likes >= f.min_likes)
    if f.has_forum is not None:
        checks.append(bool(d.forum and d.forum.anki_forum_url) == f.has_forum)
    if f.description_language is not None:
        checks.append(_lower(aw.description_language) == f.description_language.lower())
    if f.updated_after is not None:
        checks.append(bool(aw.update_date) and (aw.update_date or "") >= f.updated_after.isoformat())
    if f.updated_before is not None:
        checks.append(bool(aw.update_date) and (aw.update_date or "") <= f.updated_before.isoformat())
    if f.has_ai_declaration is not None:
        checks.append(bool(aw.ai_declaration_markers) == f.has_ai_declaration)
    return checks


def _author_checks(d: AddonDetails, f: AddonFilters) -> list[bool]:
    author_id = d.author.id if d.author else None
    checks: list[bool] = []
    if f.author_id is not None:
        checks.append(author_id == f.author_id)
    if f.author_ids is not None:
        checks.append(author_id in f.author_ids)
    return checks


def _relation_checks(d: AddonDetails, f: AddonFilters) -> list[bool]:
    checks: list[bool] = []
    if f.is_fork is not None:
        checks.append((d.forked_from is not None) == f.is_fork)
    if f.has_forks is not None:
        checks.append(bool(d.forks) == f.has_forks)
    if f.fork_of is not None:
        checks.append(d.forked_from is not None and d.forked_from.id == f.fork_of)
    if f.is_duplicate is not None:
        checks.append((d.duplicate_of is not None) == f.is_duplicate)
    if f.has_duplicates is not None:
        checks.append(bool(d.duplicates) == f.has_duplicates)
    if f.duplicate_of is not None:
        checks.append(d.duplicate_of is not None and d.duplicate_of.id == f.duplicate_of)
    return checks


def _github_checks(gh: GithubInfo | None, f: AddonFilters) -> list[bool]:
    checks: list[bool] = []
    if f.min_stars is not None:
        checks.append(gh is not None and gh.stars >= f.min_stars)
    if f.has_github is not None:
        checks.append((gh is not None) == f.has_github)
    if f.has_tests is not None:
        checks.append(bool(gh and gh.tests_count) == f.has_tests)
    if f.github_user is not None:
        checks.append(gh is not None and _lower(gh.user) == f.github_user.lower())
    if f.archived is not None:
        checks.append(bool(gh and gh.archived) == f.archived)
    if f.has_ai_tooling is not None:
        checks.append(bool(gh and gh.ai_tooling_markers) == f.has_ai_tooling)
    return checks


def _language_checks(d: AddonDetails, f: AddonFilters) -> list[bool]:
    checks: list[bool] = []
    if f.language:
        checks.append({x.lower() for x in f.language} <= {x.lower() for x in d.languages()})
    if f.primary_language is not None:
        checks.append(_lower(d.primary_language()) == f.primary_language.lower())
    return checks


def _version_checks(aw: AnkiWebInfo, f: AddonFilters) -> list[bool]:
    checks: list[bool] = []
    if f.compatible_with_anki is not None:
        checks.append(is_compatible(aw.branches, require_point(f.compatible_with_anki)))
    if f.anki_version_kind is not None:
        checks.append(aw.anki_version_kind == f.anki_version_kind)
    if f.anki_version_at_least is not None:
        minimum = require_point(f.anki_version_at_least)
        checks.append(aw.anki_point_version is not None and aw.anki_point_version >= minimum)
    return checks


def _tag_checks(d: AddonDetails, f: AddonFilters) -> list[bool]:
    tags = {t.lower() for t in d.ai.tags} if d.ai else set()
    checks: list[bool] = []
    if f.tags:
        checks.append({t.lower() for t in f.tags} <= tags)
    if f.exclude_tags:
        checks.append(not ({t.lower() for t in f.exclude_tags} & tags))
    return checks


def _matches(d: AddonDetails, f: AddonFilters) -> bool:
    return all(_anki_web_checks(d, f) + _author_checks(d, f) + _relation_checks(d, f) + _github_checks(d.github, f)
               + _language_checks(d, f) + _version_checks(d.anki_web, f) + _tag_checks(d, f))


def _score(d: AddonDetails, terms: list[str]) -> float:
    title = Counter(_WORD.findall(d.anki_web.title.lower()))
    body = Counter(_WORD.findall(" ".join(filter(None, [
        d.description,
        d.ai.summary if d.ai else None,
        " ".join(d.ai.tags) if d.ai else None,
        " ".join(d.github.topics) if d.github else None,
        d.github.repo_description if d.github else None,
    ])).lower()))
    return float(sum(2 * title[t] + body[t] for t in terms))


def _sort_value(d: AddonDetails, field: SortField, score: float | None) -> Any:
    gh = d.github
    match field:
        case SortField.RELEVANCE:
            return score
        case SortField.RATING:
            return approval_score(d.anki_web.likes, d.anki_web.dislikes)
        case SortField.LIKES:
            return d.anki_web.likes
        case SortField.STARS:
            return gh.stars if gh else None
        case SortField.UPDATE_DATE:
            return d.anki_web.update_date or None
        case SortField.LAST_COMMIT:
            return gh.last_commit if gh else None
        case SortField.FORUM_POSTS:
            return d.forum.posts_count if d.forum else None
        case SortField.ANKI_VERSION:
            return d.anki_web.anki_point_version


_GROUP_VALUES: dict[GroupField, Callable[[AddonDetails], list[str | None]]] = {
    GroupField.LICENSE: lambda d: [d.license.spdx_id if d.license else None],
    GroupField.LICENSE_SOURCE: lambda d: [d.license.source if d.license else None],
    GroupField.LANGUAGE: lambda d: list(d.languages()) or [None],
    GroupField.PRIMARY_LANGUAGE: lambda d: [d.github.primary_language if d.github else None],
    GroupField.PACKAGE_LANGUAGE: lambda d: [d.package.primary_language if d.package else None],
    GroupField.DESCRIPTION_LANGUAGE: lambda d: [d.anki_web.description_language],
    GroupField.ANKI_VERSION: lambda d: [d.anki_web.anki_version],
    GroupField.ANKI_VERSION_KIND: lambda d: [d.anki_web.anki_version_kind.value],
    GroupField.UPDATE_YEAR: lambda d: [d.anki_web.update_date[:4] if d.anki_web.update_date else None],
    GroupField.GITHUB_TOPIC: lambda d: list(d.github.topics) if d.github and d.github.topics else [None],
    GroupField.AI_DECLARATION_MARKER: lambda d: list(d.anki_web.ai_declaration_markers) or [None],
    GroupField.AI_TOOLING_MARKER:
        lambda d: list(d.github.ai_tooling_markers) if d.github and d.github.ai_tooling_markers else [None],
    GroupField.AI_TAG: lambda d: list(d.ai.tags) if d.ai and d.ai.tags else [None],
    GroupField.AUTHOR: lambda d: [str(d.author.id) if d.author else None],
    GroupField.GITHUB_OWNER: lambda d: [d.github.user.lower() if d.github and d.github.user else None],
    GroupField.FORK_STATUS: lambda d: [fork_status(d.forked_from is not None, bool(d.forks))],
    GroupField.COPY_STATUS: lambda d: [copy_status(d.duplicate_of is not None, bool(d.duplicates))],
}


def _repo_key(d: AddonDetails) -> int | None:
    """One key per GitHub repo: addons sharing a repo list each other in shared_with."""
    if d.github is None:
        return None
    return min([d.id, *d.github.shared_with])


def _group_stars(addons: list[AddonDetails]) -> int:
    stars: dict[int, int] = {}
    for d in addons:
        key = _repo_key(d)
        if key is not None and d.github is not None:
            stars[key] = max(stars.get(key, 0), d.github.stars or 0)
    return sum(stars.values())


def _owner_spelling(addons: list[AddonDetails]) -> str:
    spellings = Counter(d.github.user for d in addons if d.github and d.github.user)
    return min(spellings, key=lambda s: (-spellings[s], s))


_GROUP_METRIC: dict[GroupMetric, Callable[[AddonGroup], Any]] = {
    GroupMetric.ADDONS: lambda g: g.addon_count,
    GroupMetric.LIKES: lambda g: g.likes,
    GroupMetric.STARS: lambda g: g.stars,
    GroupMetric.RATING: lambda g: approval_score(g.likes, g.dislikes),
    GroupMetric.RECENTLY_UPDATED: lambda g: g.last_update,
}

_AUTHOR_SORT: dict[AuthorSort, Callable[[AuthorSummary], Any]] = {
    AuthorSort.ADDONS: lambda a: a.addon_count,
    AuthorSort.LIKES: lambda a: a.likes,
    AuthorSort.RATING: lambda a: approval_score(a.likes, a.dislikes),
    AuthorSort.SHARED_ITEMS: lambda a: a.shared_item_count,
    AuthorSort.RECENTLY_UPDATED: lambda a: a.last_update,
    AuthorSort.ANKI_CONTRIBUTIONS: lambda a: a.anki_contributions,
}


class InMemoryAddonRepository(AddonRepository):
    def __init__(self, snapshots: dict[date, list[AddonDetails]], infos: dict[date, SnapshotInfo] | None = None,
                 documentation: str = "In-memory Anki addons dataset.", tags: dict[date, list[Tag]] | None = None,
                 anki_versions: dict[date, list[AnkiRelease]] | None = None,
                 reviews: dict[date, dict[int, list[AddonReview]]] | None = None,
                 packages: dict[date, dict[int, list[AddonPackage]]] | None = None,
                 authors: dict[date, list[AuthorSummary]] | None = None):
        if not snapshots:
            raise ValueError("At least one snapshot is required")
        self._authors = authors or {}
        self._authors_info = {d: author_infos(addons, {a.id: a.github_account for a in self._authors.get(d, [])})
                              for d, addons in snapshots.items()}
        self._snapshots = {d: {a.id: self._with_author(a, self._authors_info[d]) for a in addons}
                           for d, addons in snapshots.items()}
        self._latest = max(snapshots)
        self._infos = infos or {}
        self._documentation = documentation
        self._tags = tags or {}
        self._anki_versions = anki_versions or {}
        self._reviews = reviews or {}
        self._packages = packages or {}

    @staticmethod
    def _with_author(details: AddonDetails, infos: dict[int, AuthorInfo]) -> AddonDetails:
        if details.author is None:
            return details
        return details.model_copy(update={"author": infos[details.author.id]})

    def _data(self, snapshot: date | None) -> dict[int, AddonDetails]:
        key = snapshot or self._latest
        if key not in self._snapshots:
            raise SnapshotNotFound(key)
        return self._snapshots[key]

    def list_snapshots(self) -> list[SnapshotInfo]:
        result = []
        for d in sorted(self._snapshots):
            info = self._infos.get(d) or SnapshotInfo(date=d, latest=False)
            result.append(info.model_copy(update={"date": d, "latest": d == self._latest}))
        return result

    def get_addon(self, addon_id: int, snapshot: date | None = None) -> AddonDetails | None:
        details = self._data(snapshot).get(addon_id)
        return details.without_texts() if details else None

    def get_addons(self, addon_ids: list[int], snapshot: date | None = None) -> list[AddonDetails]:
        data = self._data(snapshot)
        return [data[i].without_texts() for i in dict.fromkeys(addon_ids) if i in data]

    def find(self, query: AddonQuery, snapshot: date | None = None) -> Page[AddonCard]:
        terms = list(_WORD.findall((query.text or "").lower()))
        rows: list[tuple[AddonDetails, float | None]] = []
        for details in self._data(snapshot).values():
            if not _matches(details, query.filters):
                continue
            score = _score(details, terms) if query.has_text() else None
            if score is not None and score <= 0:
                continue
            rows.append((details, score))
        field = query.effective_sort()
        rows.sort(key=lambda r: r[0].id)
        present = [r for r in rows if _sort_value(r[0], field, r[1]) is not None]
        missing = [r for r in rows if _sort_value(r[0], field, r[1]) is None]
        present.sort(key=lambda r: _sort_value(r[0], field, r[1]), reverse=query.descending)
        ordered = present + missing
        end = None if query.limit is None else query.offset + query.limit
        items = [AddonCard.from_details(d, s) for d, s in ordered[query.offset:end]]
        return Page[AddonCard](items=items, total=len(ordered), offset=query.offset, limit=query.limit)

    def get_text(self, addon_id: int, kind: TextKind, snapshot: date | None = None) -> str | None:
        details = self._data(snapshot).get(addon_id)
        if details is None:
            return None
        texts = {
            TextKind.DESCRIPTION: details.description,
            TextKind.DESCRIPTION_HTML: details.description_html,
            TextKind.README: details.readme,
        }
        return texts[kind] or None

    def get_history(self, addon_id: int, from_: date | None = None, to: date | None = None) -> list[AddonHistoryPoint]:
        points = []
        for d in sorted(self._snapshots):
            if (from_ and d < from_) or (to and d > to):
                continue
            details = self._snapshots[d].get(addon_id)
            if details is None:
                points.append(AddonHistoryPoint(snapshot=d, present=False))
                continue
            aw = details.anki_web
            points.append(AddonHistoryPoint(
                snapshot=d, present=True, title=aw.title, rating=aw.rating, likes=aw.likes, dislikes=aw.dislikes,
                github_stars=details.github.stars if details.github else None, update_date=aw.update_date,
                anki_version=aw.anki_version, anki_version_kind=aw.anki_version_kind,
            ))
        return points

    def list_reviews(self, addon_id: int, query: ReviewQuery, snapshot: date | None = None) -> AddonReviews:
        key = snapshot or self._latest
        self._data(key)
        reviews = self._reviews.get(key, {}).get(addon_id, [])
        contains = query.contains_text()
        matching = [
            r for r in reviews
            if (query.vote is None or r.vote == query.vote) and (query.since is None or r.date >= query.since)
            and (contains is None or contains in f"{r.text} {r.author_reply or ''}".lower())
        ]
        matching.sort(key=lambda r: r.date, reverse=True)
        return AddonReviews(
            addon_id=addon_id, total=len(matching),
            likes=sum(1 for r in reviews if r.vote == ReviewVote.LIKE),
            dislikes=sum(1 for r in reviews if r.vote == ReviewVote.DISLIKE),
            offset=query.offset, limit=query.limit, items=matching[query.offset:query.offset + query.limit],
        )

    def list_packages(self, addon_id: int, snapshot: date | None = None) -> list[AddonPackage]:
        key = snapshot or self._latest
        self._data(key)
        return sorted(self._packages.get(key, {}).get(addon_id, []), key=lambda p: p.min_point_version or 0)

    def get_aggregation(self, snapshot: date | None = None) -> Aggregation:
        addons = list(self._data(snapshot).values())
        return Aggregation(
            addon_number=len(addons),
            addon_with_github_number=sum(1 for a in addons if a.github is not None),
            addon_with_anki_forum_page_number=sum(1 for a in addons if a.forum and a.forum.anki_forum_url),
            addon_with_unit_tests_number=sum(1 for a in addons if a.github and a.github.tests_count),
            author_number=len({a.author.id for a in addons if a.author}),
        )

    def group_counts(self, field: GroupField, snapshot: date | None = None) -> dict[str, int]:
        counter: Counter[str] = Counter()
        for details in self._data(snapshot).values():
            for value in _GROUP_VALUES[field](details):
                counter[value or NONE_GROUP] += 1
        return dict(counter)

    def list_tags(self, snapshot: date | None = None) -> list[Tag]:
        key = snapshot or self._latest
        self._data(key)
        return sorted(self._tags.get(key, []), key=lambda t: (t.group, t.name))

    def list_anki_versions(self, snapshot: date | None = None) -> list[AnkiRelease]:
        key = snapshot or self._latest
        self._data(key)
        return sorted(self._anki_versions.get(key, []), key=lambda r: -r.point_version)

    def get_author(self, author_id: int, snapshot: date | None = None) -> AuthorInfo | None:
        key = snapshot or self._latest
        self._data(key)
        return self._authors_info[key].get(author_id)

    def find_authors(self, name: str, snapshot: date | None = None) -> list[AuthorInfo]:
        key = snapshot or self._latest
        self._data(key)
        wanted = name.strip().lower()
        found = [a for a in self._authors_info[key].values()
                 if wanted in {u.lower() for u in [a.name or "", a.github_account or "", *a.github_users,
                                                *a.forum_users]}]
        return sorted(found, key=lambda a: (-a.addon_count, a.id))

    def group_addons(self, query: GroupQuery, snapshot: date | None = None) -> GroupedAddons:
        key = snapshot or self._latest
        matching = sorted((d for d in self._data(key).values() if _matches(d, query.filters)), key=lambda d: d.id)
        members: dict[str | None, list[AddonDetails]] = {}
        without_value = 0
        for details in matching:
            values: list[str | None] = [v for v in dict.fromkeys(_GROUP_VALUES[query.by](details)) if v]
            if not values:
                without_value += 1
                values = [None] if query.include_none else []
            for value in values:
                members.setdefault(value, []).append(details)
        groups = [self._group(query, value, addons, key) for value, addons in members.items()]
        groups.sort(key=lambda g: (g.key is None, g.key or ""))
        metric = _GROUP_METRIC[query.metric]
        known = sorted((g for g in groups if metric(g) is not None), key=metric, reverse=True)
        ordered = known + [g for g in groups if metric(g) is None]
        return GroupedAddons(by=query.by, metric=query.metric, snapshot=key, matching_addons=len(matching),
                             without_value=without_value, total_groups=len(ordered), offset=query.offset,
                             limit=query.limit, groups=ordered[query.offset:query.offset + query.limit])

    def _group(self, query: GroupQuery, value: str | None, addons: list[AddonDetails], snapshot: date) -> AddonGroup:
        best = sorted(addons, key=lambda d: (-approval_score(d.anki_web.likes, d.anki_web.dislikes), d.id))
        updates = [d.anki_web.update_date for d in addons if d.anki_web.update_date]
        return AddonGroup(
            key=value, label=self._label(query.by, value, addons, snapshot), addon_count=len(addons),
            likes=sum(d.anki_web.likes for d in addons), dislikes=sum(d.anki_web.dislikes for d in addons),
            stars=_group_stars(addons), last_update=max(updates, default=None),
            examples=[GroupExample(id=d.id, title=d.anki_web.title) for d in best[:query.examples]])

    def _label(self, by: GroupField, value: str | None, addons: list[AddonDetails], snapshot: date) -> str:
        if value is None:
            return NONE_GROUP
        if by == GroupField.AUTHOR:
            info = self._authors_info[snapshot].get(int(value))
            return info.name if info and info.name else value
        if by == GroupField.GITHUB_OWNER:
            return _owner_spelling(addons)
        return STATUS_LABELS.get(value, value) if by in (GroupField.FORK_STATUS, GroupField.COPY_STATUS) else value

    def list_authors(self, sort: AuthorSort, limit: int, snapshot: date | None = None) -> list[AuthorSummary]:
        key = snapshot or self._latest
        self._data(key)
        metric = _AUTHOR_SORT[sort]
        infos = self._authors_info[key]
        summaries = [a.model_copy(update={"name": infos[a.id].name, "github_users": infos[a.id].github_users,
                                           "forum_users": infos[a.id].forum_users})
                     if a.id in infos else a for a in self._authors.get(key, [])]
        by_id = sorted(summaries, key=lambda a: a.id)
        known = sorted((a for a in by_id if metric(a) is not None), key=metric, reverse=True)
        return (known + [a for a in by_id if metric(a) is None])[:limit]

    def get_documentation(self) -> str:
        return self._documentation

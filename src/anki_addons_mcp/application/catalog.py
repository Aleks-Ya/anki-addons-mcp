from datetime import date
from enum import StrEnum

from pydantic import BaseModel

from anki_addons_mcp.application.tags import TagService
from anki_addons_mcp.domain.errors import AddonNotFound, InvalidQuery
from anki_addons_mcp.domain.models import (
    AddonCard,
    AddonDetails,
    AddonPackage,
    AddonReviews,
    AuthorAddons,
    AuthorSummary,
    GroupedAddons,
    Page,
    TextKind,
)
from anki_addons_mcp.domain.ports import AddonRepository
from anki_addons_mcp.domain.query import AddonFilters, AddonQuery, AuthorSort, GroupQuery, ReviewQuery, SortField

MAX_LIMIT = 100


class TopMetric(StrEnum):
    RATING = "rating"
    LIKES = "likes"
    STARS = "stars"
    FORUM_POSTS = "forum_posts"
    RECENTLY_UPDATED = "recently_updated"


_TOP_SORT = {
    TopMetric.RATING: SortField.RATING,
    TopMetric.LIKES: SortField.LIKES,
    TopMetric.STARS: SortField.STARS,
    TopMetric.FORUM_POSTS: SortField.FORUM_POSTS,
    TopMetric.RECENTLY_UPDATED: SortField.UPDATE_DATE,
}

_NO_AUTHOR_DATA = "(snapshots collected before authors were tracked have none); try github_user"


class AddonText(BaseModel):
    addon_id: int
    kind: TextKind
    text: str | None
    total_chars: int
    truncated: bool


def _without_links(details: AddonDetails) -> AddonDetails:
    anki_web = details.anki_web.model_copy(update={"links": []})
    github = details.github.model_copy(update={"links": []}) if details.github else None
    return details.model_copy(update={"anki_web": anki_web, "github": github})


def _without_releases(details: AddonDetails) -> AddonDetails:
    if details.github is None:
        return details
    return details.model_copy(update={"github": details.github.model_copy(update={"releases": None})})


def check_limit(limit: int) -> int:
    if limit < 1 or limit > MAX_LIMIT:
        raise InvalidQuery(f"limit must be between 1 and {MAX_LIMIT}")
    return limit


class CatalogService:
    def __init__(self, repository: AddonRepository, tags: TagService):
        self._repository = repository
        self._tags = tags

    def search(
        self, text: str, limit: int = 20, offset: int = 0, filters: AddonFilters | None = None,
        snapshot: date | None = None, sort: SortField = SortField.RELEVANCE, descending: bool = True,
    ) -> Page[AddonCard]:
        if not text.strip():
            raise InvalidQuery("query must not be empty")
        filters = filters or AddonFilters()
        self._tags.validate_filters(filters, snapshot)
        query = AddonQuery(text=text, filters=filters, sort=sort, descending=descending,
                           offset=offset, limit=check_limit(limit))
        return self._repository.find(query, snapshot)

    def filter(
        self, filters: AddonFilters, sort: SortField = SortField.RATING, descending: bool = True,
        limit: int = 20, offset: int = 0, snapshot: date | None = None,
    ) -> Page[AddonCard]:
        self._tags.validate_filters(filters, snapshot)
        query = AddonQuery(filters=filters, sort=sort, descending=descending, offset=offset,
                           limit=check_limit(limit))
        return self._repository.find(query, snapshot)

    def top(self, metric: TopMetric, limit: int = 10, snapshot: date | None = None,
            tag: str | None = None) -> Page[AddonCard]:
        filters = AddonFilters(has_github=True) if metric == TopMetric.STARS else AddonFilters()
        if metric == TopMetric.FORUM_POSTS:
            filters = AddonFilters(has_forum=True)
        if tag:
            filters.tags = [tag]
        return self.filter(filters, _TOP_SORT[metric], True, limit, 0, snapshot)

    def top_authors(self, metric: AuthorSort = AuthorSort.ADDONS, limit: int = 10,
                    snapshot: date | None = None) -> list[AuthorSummary]:
        return self._repository.list_authors(metric, check_limit(limit), snapshot)

    def group(self, query: GroupQuery, snapshot: date | None = None) -> GroupedAddons:
        self._tags.validate_filters(query.filters, snapshot)
        result = self._repository.group_addons(query, snapshot)
        shown = len(result.groups)
        if shown < result.total_groups:
            first, last = query.offset + 1, query.offset + shown
            span = f"groups {first}-{last}" if shown else "no groups"
            result.note = (f"Showing {span} of {result.total_groups}, ranked by {query.metric}; use offset or "
                           "limit for more.")
        return result

    def by_author(self, github_user: str | None = None, snapshot: date | None = None, author_id: int | None = None,
                  addon_id: int | None = None, author_name: str | None = None) -> AuthorAddons:
        given = [v for v in (github_user, author_id, addon_id, author_name) if v is not None]
        if len(given) != 1:
            raise InvalidQuery("Give exactly one of github_user, author_id, addon_id or author_name")
        if author_name is not None:
            return self._by_author_name(author_name, snapshot)
        if addon_id is not None:
            author_id = self._author_of(addon_id, snapshot)
        filters = AddonFilters(github_user=github_user, author_id=author_id)
        page = self._repository.find(AddonQuery(filters=filters, sort=SortField.RATING, limit=None), snapshot)
        author = self._repository.get_author(author_id, snapshot) if author_id is not None else None
        return AuthorAddons(**dict(page), author=author)

    def _by_author_name(self, author_name: str, snapshot: date | None) -> AuthorAddons:
        if not author_name.strip():
            raise InvalidQuery("author_name must not be blank")
        authors = self._repository.find_authors(author_name, snapshot)
        if not authors:
            if self._repository.get_aggregation(snapshot).author_number == 0:
                raise InvalidQuery(f"This snapshot has no AnkiWeb author data {_NO_AUTHOR_DATA}")
            return AuthorAddons(items=[], total=0, offset=0, limit=None)
        filters = AddonFilters(author_ids=[a.id for a in authors])
        page = self._repository.find(AddonQuery(filters=filters, sort=SortField.RATING, limit=None), snapshot)
        return AuthorAddons(**dict(page), author=authors[0] if len(authors) == 1 else None, authors=authors)

    def _author_of(self, addon_id: int, snapshot: date | None) -> int:
        details = self._repository.get_addon(addon_id, snapshot)
        if details is None:
            raise AddonNotFound(addon_id, snapshot)
        if details.author is None:
            raise InvalidQuery(f"Addon {addon_id} has no AnkiWeb author data in this snapshot {_NO_AUTHOR_DATA}")
        return details.author.id

    def by_tag(self, tag: str, snapshot: date | None = None) -> Page[AddonCard]:
        filters = AddonFilters(tags=[tag])
        self._tags.validate_filters(filters, snapshot)
        return self._repository.find(AddonQuery(filters=filters, sort=SortField.RATING, limit=None), snapshot)

    def get(
        self, addon_id: int, snapshot: date | None = None, include_description: bool = False,
        include_readme: bool = False, max_chars: int | None = None, include_links: bool = True,
        include_releases: bool = True,
    ) -> AddonDetails:
        details = self._repository.get_addon(addon_id, snapshot)
        if details is None:
            raise AddonNotFound(addon_id, snapshot)
        if not include_links:
            details = _without_links(details)
        if not include_releases:
            details = _without_releases(details)
        update: dict[str, str | None] = {}
        if include_description:
            update["description"] = self.text(addon_id, TextKind.DESCRIPTION, max_chars, snapshot).text
        if include_readme:
            update["readme"] = self.text(addon_id, TextKind.README, max_chars, snapshot).text
        return details.model_copy(update=update) if update else details

    def get_many(self, addon_ids: list[int], snapshot: date | None = None) -> list[AddonDetails]:
        found = {details.id: details for details in self._repository.get_addons(addon_ids, snapshot)}
        missing = [addon_id for addon_id in addon_ids if addon_id not in found]
        if missing:
            raise AddonNotFound(missing[0], snapshot)
        return [found[addon_id] for addon_id in addon_ids]

    def reviews(self, addon_id: int, query: ReviewQuery, snapshot: date | None = None) -> AddonReviews:
        check_limit(query.limit)
        if self._repository.get_addon(addon_id, snapshot) is None:
            raise AddonNotFound(addon_id, snapshot)
        return self._repository.list_reviews(addon_id, query, snapshot)

    def packages(
        self, addon_id: int, snapshot: date | None = None, include_manifest: bool = True, include_config: bool = True,
        include_files: bool = True, max_files: int | None = None,
    ) -> list[AddonPackage]:
        if self._repository.get_addon(addon_id, snapshot) is None:
            raise AddonNotFound(addon_id, snapshot)
        return [package.model_copy(update={
            "manifest_json": package.manifest_json if include_manifest else None,
            "config_json": package.config_json if include_config else None,
            "files": package.files[:max_files] if include_files else [],
        }) for package in self._repository.list_packages(addon_id, snapshot)]

    def text(
        self, addon_id: int, kind: TextKind, max_chars: int | None = None, snapshot: date | None = None
    ) -> AddonText:
        if self._repository.get_addon(addon_id, snapshot) is None:
            raise AddonNotFound(addon_id, snapshot)
        text = self._repository.get_text(addon_id, kind, snapshot)
        total = len(text) if text else 0
        truncated = bool(text and max_chars is not None and total > max_chars)
        if text and truncated and max_chars is not None:
            text = text[:max_chars]
        return AddonText(addon_id=addon_id, kind=kind, text=text, total_chars=total, truncated=truncated)

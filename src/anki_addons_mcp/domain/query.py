from datetime import date
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator

from anki_addons_mcp.domain.models import GroupField, GroupMetric, ReviewVote, VersionKind


class SortField(StrEnum):
    RELEVANCE = "relevance"
    RATING = "rating"
    LIKES = "likes"
    STARS = "stars"
    UPDATE_DATE = "update_date"
    LAST_COMMIT = "last_commit"
    FORUM_POSTS = "forum_posts"
    ANKI_VERSION = "anki_version"


class AuthorSort(StrEnum):
    ADDONS = "addons"
    LIKES = "likes"
    RATING = "rating"
    SHARED_ITEMS = "shared_items"
    RECENTLY_UPDATED = "recently_updated"
    ANKI_CONTRIBUTIONS = "anki_contributions"


class AddonFilters(BaseModel):
    addon_ids: list[int] | None = None
    min_rating: int | None = None
    min_likes: int | None = None
    min_stars: int | None = None
    has_github: bool | None = None
    has_tests: bool | None = None
    has_forum: bool | None = None
    language: list[str] | None = None
    primary_language: str | None = None
    description_language: str | None = None
    github_user: str | None = None
    author_id: int | None = None
    author_ids: list[int] | None = None
    is_fork: bool | None = None
    has_forks: bool | None = None
    fork_of: int | None = None
    is_duplicate: bool | None = None
    has_duplicates: bool | None = None
    duplicate_of: int | None = None
    updated_after: date | None = None
    updated_before: date | None = None
    archived: bool | None = None
    has_ai_declaration: bool | None = None
    has_ai_tooling: bool | None = None
    compatible_with_anki: str | None = None
    anki_version_kind: VersionKind | None = None
    anki_version_at_least: str | None = None
    tags: list[str] | None = None
    exclude_tags: list[str] | None = None

    @field_validator("language", mode="before")
    @classmethod
    def _one_language_as_list(cls, value: object) -> object:
        return [value] if isinstance(value, str) else value


class AddonQuery(BaseModel):
    text: str | None = None
    filters: AddonFilters = Field(default_factory=AddonFilters)
    sort: SortField = SortField.RELEVANCE
    descending: bool = True
    offset: int = Field(default=0, ge=0)
    limit: int | None = Field(default=20, ge=1)

    def effective_sort(self) -> SortField:
        if self.sort == SortField.RELEVANCE and not self.has_text():
            return SortField.RATING
        return self.sort

    def has_text(self) -> bool:
        return bool(self.text and self.text.strip())


class ReviewQuery(BaseModel):
    vote: ReviewVote | None = None
    contains: str | None = None
    since: date | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1)

    def contains_text(self) -> str | None:
        return self.contains.strip().lower() if self.contains and self.contains.strip() else None


MAX_GROUP_LIMIT = 50
MAX_GROUP_EXAMPLES = 5


class GroupQuery(BaseModel):
    by: GroupField
    metric: GroupMetric = GroupMetric.ADDONS
    filters: AddonFilters = Field(default_factory=AddonFilters)
    limit: int = Field(default=10, ge=1, le=MAX_GROUP_LIMIT)
    offset: int = Field(default=0, ge=0)
    examples: int = Field(default=3, ge=0, le=MAX_GROUP_EXAMPLES)
    include_none: bool = False

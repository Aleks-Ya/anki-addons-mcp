from typing import Any

import pytest

from anki_addons_mcp.domain.authors import author_infos
from tests.fixtures.dataset import addon, forum, github, to_details

AUTHOR = [1, 2, 3, 4, 5]


def _addon(addon_id: int, likes: int = 0, user: str | None = None, opener: str | None = None,
           topic_source: str = "contact_author", **github_args: Any) -> dict[str, Any]:
    return addon(addon_id, f"Addon {addon_id}", likes=likes, author_addons=AUTHOR,
                 github=github(user, f"repo{addon_id}", **github_args) if user else None,
                 forum=forum(addon_id, 1, topic_source=topic_source, created_by=opener) if opener else None)


def _author(*records: dict[str, Any]) -> tuple[str | None, list[str], list[str]]:
    info = author_infos(to_details(r) for r in records)[1]
    return info.name, info.github_users, info.forum_users


def test_github_users_win_over_forum_users() -> None:
    assert _author(_addon(1, user="gh", opener="fo")) == ("gh", ["gh"], ["fo"])


def test_github_account_wins_over_all_users() -> None:
    records = [to_details(_addon(1, user="org", opener="fo"))]
    info = author_infos(records, {1: "me"})[1]
    assert (info.name, info.github_account, info.github_users, info.forum_users) == ("me", "me", ["org"], ["fo"])
    unknown = author_infos(records, {1: None})[1]
    assert (unknown.name, unknown.github_account) == ("org", None)


@pytest.mark.parametrize("topic_source", ["contact_author", "override"])
def test_reliable_topic_names_an_author_without_github(topic_source: str) -> None:
    assert _author(_addon(1, opener="fo", topic_source=topic_source)) == ("fo", [], ["fo"])


@pytest.mark.parametrize("topic_source", ["ai", "most_linked", "title_match", "topic_link", "package_link"])
def test_other_topics_do_not_name_the_author(topic_source: str) -> None:
    records = [_addon(1, likes=5, opener="fo", topic_source=topic_source), _addon(2)]
    assert _author(*records) == ("author of Addon 1", [], [])


def test_cross_author_repo_falls_back_to_the_forum_user() -> None:
    assert _author(_addon(1, user="gh", opener="fo", repo_sharing="cross_author")) == ("fo", [], ["fo"])


def test_forum_users_merge_case_rank_and_cap() -> None:
    records = [_addon(1, opener="Zed"), _addon(2, opener="zed"), _addon(3, opener="zed"), _addon(4, opener="amy"),
               _addon(5, opener="bob")]
    records.append(addon(6, "Addon 6", author_addons=AUTHOR, forum=forum(6, 1, created_by="cat")))
    # zed (3 addons) first, spelled as most spell it; then the ties by name; at most 3.
    assert _author(*records) == ("zed, amy, bob", [], ["zed", "amy", "bob"])


def test_title_fallback_without_github_and_forum() -> None:
    assert _author(_addon(1, likes=1), _addon(2, likes=9)) == ("author of Addon 2", [], [])

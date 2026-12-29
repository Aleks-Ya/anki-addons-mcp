"""Display names of the derived AnkiWeb authors; the DuckDB adapter mirrors these rules in SQL (_AUTHOR_INFO)."""
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping

from anki_addons_mcp.domain.models import AddonDetails, AuthorInfo, RepoSharing

MAX_USERS = 3
FALLBACK_PREFIX = "author of "
# Topic sources that make the topic the author's own: the AnkiWeb Contact Author link, or set by hand.
RELIABLE_TOPIC_SOURCES = frozenset({"contact_author", "override"})


def _spelling(counts: Counter[str]) -> str:
    """The spelling most addons use; ties go to the lexicographically smaller one."""
    return min(counts, key=lambda s: (-counts[s], s))


def _ranked(users: Iterable[str]) -> list[str]:
    """Users by the number of addons, most first, at most MAX_USERS. Users differing in case are one user, spelled as
    most of their addons spell it."""
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for user in users:
        spellings[user.lower()][user] += 1
    ranked = [(sum(c.values()), _spelling(c)) for c in spellings.values()]
    return [spelling for _, spelling in sorted(ranked, key=lambda r: (-r[0], r[1]))][:MAX_USERS]


def _github_users(addons: list[AddonDetails]) -> list[str]:
    """GitHub owners of the author's addons. A repo shared with another author's addon is left out: its owner may be
    that author."""
    return _ranked(d.github.user for d in addons
                   if d.github and d.github.user and d.github.repo_sharing != RepoSharing.CROSS_AUTHOR)


def _forum_users(addons: list[AddonDetails]) -> list[str]:
    """Anki Forum users who opened the author's support topics. Only reliable topics count: others may have been
    opened by a user, e.g. to report a problem."""
    return _ranked(d.forum.created_by for d in addons
                   if d.forum and d.forum.created_by and d.forum.topic_source in RELIABLE_TOPIC_SOURCES)


def author_infos(addons: Iterable[AddonDetails],
                 accounts: Mapping[int, str | None] | None = None) -> dict[int, AuthorInfo]:
    """The author summary of every author of a snapshot, by author id; accounts are the known GitHub accounts."""
    accounts = accounts or {}
    groups: dict[int, list[AddonDetails]] = defaultdict(list)
    for details in addons:
        if details.author is not None:
            groups[details.author.id].append(details)
    result = {}
    for author_id, group in groups.items():
        github_users = _github_users(group)
        forum_users = _forum_users(group)
        account = accounts.get(author_id)
        best = min(group, key=lambda d: (-d.anki_web.likes, d.id))
        updates = [d.anki_web.update_date for d in group if d.anki_web.update_date]
        result[author_id] = AuthorInfo(
            id=author_id, addon_count=len(group),
            name=account or ", ".join(github_users or forum_users) or FALLBACK_PREFIX + best.anki_web.title,
            github_account=account, github_users=github_users, forum_users=forum_users,
            likes=sum(d.anki_web.likes for d in group), last_update=max(updates, default=None))
    return result

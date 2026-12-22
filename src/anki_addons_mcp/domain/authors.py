"""Display names of the derived AnkiWeb authors; the DuckDB adapter mirrors these rules in SQL (_AUTHOR_INFO)."""
from collections import Counter, defaultdict
from collections.abc import Iterable

from anki_addons_mcp.domain.models import AddonDetails, AuthorInfo, RepoSharing

MAX_GITHUB_USERS = 3
FALLBACK_PREFIX = "author of "


def _spelling(counts: Counter[str]) -> str:
    """The spelling most addons use; ties go to the lexicographically smaller one."""
    return min(counts, key=lambda s: (-counts[s], s))


def _github_users(addons: list[AddonDetails]) -> list[str]:
    """GitHub owners of the author's addons, most addons first, at most MAX_GITHUB_USERS. A repo shared with another
    author's addon is left out: its owner may be that author. Owners differing in case are one owner, spelled as
    most of its addons spell it."""
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for details in addons:
        github = details.github
        if github and github.user and github.repo_sharing != RepoSharing.CROSS_AUTHOR:
            spellings[github.user.lower()][github.user] += 1
    owners = [(sum(c.values()), _spelling(c)) for c in spellings.values()]
    return [spelling for _, spelling in sorted(owners, key=lambda o: (-o[0], o[1]))][:MAX_GITHUB_USERS]


def author_infos(addons: Iterable[AddonDetails]) -> dict[int, AuthorInfo]:
    """The author summary of every author of a snapshot, by author id."""
    groups: dict[int, list[AddonDetails]] = defaultdict(list)
    for details in addons:
        if details.author is not None:
            groups[details.author.id].append(details)
    result = {}
    for author_id, group in groups.items():
        users = _github_users(group)
        best = min(group, key=lambda d: (-d.anki_web.likes, d.id))
        updates = [d.anki_web.update_date for d in group if d.anki_web.update_date]
        result[author_id] = AuthorInfo(
            id=author_id, addon_count=len(group),
            name=", ".join(users) if users else FALLBACK_PREFIX + best.anki_web.title,
            github_users=users, likes=sum(d.anki_web.likes for d in group), last_update=max(updates, default=None))
    return result

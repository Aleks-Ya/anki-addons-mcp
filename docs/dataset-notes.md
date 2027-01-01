# Dataset notes

What the [Anki Addons dataset](https://huggingface.co/datasets/Ya-Alex/anki-addons) can and cannot tell, and
how the server reflects it. The dataset card is also available to clients as the resource
`anki-addons://dataset/readme`, and the full record schema as `anki-addons://dataset/schema`.

## AI-generated data

Some fields are produced by an LLM and may be wrong; the server labels them as such:
- `ai_summary` and `ai_tags` of every addon. Tags come from a fixed vocabulary (`list_tags`): function tags
  say what an addon does, status tags flag its state (`obsolete`, `paid`, `beta`, ...).
- Fork relations with evidence `ai` (other evidence kinds: `github_fork`, `override`).
- Anki Forum topics found with source `ai`.

## Incomplete data

- **Forks.** Fork detection is incomplete: an addon without `forked_from` may still be a fork, and a fork
  family of one member only means no relations are known.
- **Shared repos.** Addons in `github.shared_with` have the same repo, so stars, commits, issues and releases
  repeat across them: count each repo once before summing in `query_sql`. `github.manifest` is the addon's own
  manifest in such a repo, and null when none is clearly its own.
- **Shared forum topics.** Addons in `forum.shared_with` have the same Anki Forum topic, usually a support topic an
  author keeps for several addons, so its posts count, last post and opener repeat across them: count each topic
  once before summing in `query_sql`. `assess_maintenance` says when the forum signals belong to a shared topic.
- **Forum topics.** `forum.topic_source` in `get_addon` tells how the topic was matched: `override`,
  `contact_author`, `ai`, `most_linked`, `title_match`, `topic_link` (the topic's first post links the addon's AnkiWeb
  page; it wins over `title_match`), `package_link` (a file of the newest package links the topic) or `topic_code`
  (the topic's first post names the addon's AnkiWeb code without linking it).
  `forum.created_by` is the forum user who opened the topic: often the addon's author, but not always, e.g. a user
  who opened it to report a problem.
- **Maintenance label.** `assess_maintenance` labels an addon by dates and the archived flag only; a stable addon
  can go long without a commit and still answer its users, so read its signals too.

## Contributions to Anki

`github.owner_anki_contributions` in `get_addon` is the number of commits the owner of the addon's GitHub repo made
to Anki itself (`ankitects/anki`), counting only commits made with a GitHub account: a sign the owner knows Anki's
internals. It is 0 for an owner who made none, an organization included, and a renamed or transferred repo counts its
current owner. It is null in the snapshots before 2026-12-29, collected before these counts were. `top_authors` shows
the largest count among an author's addons as `anki_contributions` and ranks by it with `metric=anki_contributions`.

## Authors

AnkiWeb shows no author names or ids. The dataset groups addons into authors through the "The author has shared N
other item(s)" lists of the addon pages: `author_id` is the smallest addon id of the group, an anonymous label that
can change between snapshots. One person can publish from several AnkiWeb accounts: since dataset 2.7, groups whose
Contact Author links name the same GitHub user account are one author.

`github_account` is that account, null when none is certain (over half the authors). The server names an author by it.
It can differ from the owners of the author's repos (`github_users`), e.g. when a repo belongs to an organization or
its link has the account's old name. An author without a known account is named by the GitHub owners of their addons,
most addons first (at most 3; owners differing only in case are one). A repo shared with another author's addon does
not count, as its owner may be that author. An author without such a repo either is named by the Anki Forum users who
opened the support topics of their addons (`forum_users`, ranked the same way), counting only topics found through
the AnkiWeb Contact Author link or set by hand: other topics may have been opened by a user, e.g. to report a
problem. This names about 40 more authors. The rest are named `author of <title of their most-liked addon>`. A GitHub
owner can be an organization, and an author's repos can belong to someone else, so the name is a pointer rather than
an identity.

## Availability by snapshot

Snapshots are monthly (`history/`). On a branch revision (`v3`, the default, or `main`) the latest snapshot is the
daily `latest/` instead: its date changes every day and is not kept in history, so `diff_snapshots` and the
`monthly_ecosystem_digest` prompt without `from_snapshot` compare the newest monthly snapshot with a partial month.
Older snapshots lack data that was added to the dataset later. A daily update rebuilds only `latest/`, so the
monthly snapshots stay on the dataset version they were last built with until a monthly release or a reprocess of the
history rebuilds them all; `list_snapshots` gives each snapshot's `dataset_version`. Today the monthly snapshots are on
dataset 3.0, like the latest one.

| Data | Missing in | Affects |
|---|---|---|
| `.ankiaddon` packages | snapshots before 2026-11-01 | `get_addon_packages` (empty), package languages; card `primary_language` falls back to the GitHub repo's |
| GitHub activity (commits per week, contributors, issue and PR counts, response time, releases) | snapshots before 2026-11-01 | `get_addon`, `assess_maintenance` signals |
| Anki release dates | snapshots before 2026-11-01, most versions before 2.1.22 | `list_anki_versions` |
| Anki releases list | snapshots collected before the dataset published it | `list_anki_versions` (empty) |
| Duplicates (`duplicate_of`, `duplicates`) | snapshots before 2026-11-01 (they need packages) | `get_addon`, `is_duplicate`/`has_duplicates`/`duplicate_of` filters |
| Repo sharing kind (`github.repo_sharing`) | snapshots before 2026-11-01 (it needs authors); `shared_with` is present | `get_addon`, `find_similar_addons` reasons |
| Package license, ClamAV scan | snapshots before 2026-11-01 (they need packages) | `get_addon_packages`, `get_addon` package |
| Addon license from the package (`package_file`, `package_header`) | snapshots before 2026-11-01: the license comes from GitHub, the README or the description only | `license` on cards and in `get_addon` |
| AnkiWeb authors | snapshots collected before authors were tracked | `list_addons_by_author` by `author_name`/`author_id`/`addon_id`, `author_id` filter; use `github_user` instead |
| Forum topics found by `topic_link`/`package_link` | snapshots built before dataset 2.1, which also have fewer forum topics | `get_addon` `forum` |
| Assumed license (`ankiweb_terms`) | snapshots built before dataset 2.2: `license` is null where no source names one | `license` on cards and in `get_addon`, `get_statistics` |
| Authors table | snapshots built before dataset 2.3; it would be empty before 2026-11-01 anyway, as those have no authors | `top_authors` (empty), `query_sql` `authors` (empty) |
| Forum topic opener (`forum.created_by`) | snapshots built before dataset 2.4 | `get_addon` `forum`, `query_sql` `forum_created_by` (null), author `forum_users` (empty) and names |
| Forum topics found by `topic_code`; shared topics (`forum.shared_with`) | snapshots built before dataset 2.5; `topic_code` topics also in snapshots before 2026-11-01 | `get_addon` `forum` (`shared_with` null), `query_sql` `forum_shared_with` (null), the `assess_maintenance` shared topic note |
| Contributions to Anki (`github.owner_anki_contributions`, the authors' `anki_contributions`) | snapshots before 2026-12-29 (collected before the counts were) | `get_addon` `github`, `top_authors` (null, ranked last by `anki_contributions`), `query_sql` `github_owner_anki_contributions` and `authors.anki_contributions` (null) |
| The author's GitHub account (`github_account`), AnkiWeb accounts of one GitHub user merged | snapshots built before dataset 2.7; there are no authors before 2026-11-01 anyway | author summaries and names (named by `github_users`), `list_addons_by_author` by `author_name`, `query_sql` `authors.github_account` (null) |

History tools (`get_addon_history`, `diff_snapshots`) download older snapshots on first use, which can take a
minute.

## Licenses

The dataset's own data is CC0: the tables, the derived columns, the AI summaries and tags. The texts it republishes
stay under their authors' rights: the AnkiWeb descriptions, the GitHub READMEs, the review texts and the author
replies. So do the `.ankiaddon` packages listed by `get_addon_packages`, under their authors' licenses.

`license` on addon cards and in `get_addon` (and `get_statistics` `group_by=license`) is the addon's license as an
SPDX id, from the first source that names one, strongest first (`license_source`):
`package_file` (the license file in the package), `github` (the repo's license), `package_header` (the license most
`.py` files of the package declare; many copy Anki's AGPL header), `readme`, `description` (possibly a bundled
library's). For about half the addons none of these sources names a license: they get `AGPL-3.0` with the source
`ankiweb_terms`, because the [AnkiWeb terms](https://ankiweb.net/account/terms) require add-ons to be AGPL-3.0 or
compatible and assume AGPL-3.0 when none is stated. That is the weakest source: the addon may state a license
somewhere these sources do not look. `get_statistics` `group_by=license` counts it under `AGPL-3.0`; `license_source`
tells the two apart. Snapshots built before dataset 2.2 have `license` null there instead, which is not proof that
the addon has no license. `github.license` is what GitHub detects in the repo, `NOASSERTION` for a license file GitHub
cannot identify. `get_addon_packages` shows each package's own license, which can differ from the repo's.

## Malware scan

`get_addon_packages` and the package in `get_addon` show the ClamAV signatures a package matched (`[]` when clean,
null when not scanned). A match is not proof of malware (it can be a heuristic or a bundled tool), and ClamAV rarely
detects malicious Python, so `[]` does not mean the code is safe.

## Raw content

`get_addon_description` with `format=html` (and the resource `anki-addons://addons/{addon_id}/description.html`)
returns the author's HTML as published on AnkiWeb, without sanitizing.

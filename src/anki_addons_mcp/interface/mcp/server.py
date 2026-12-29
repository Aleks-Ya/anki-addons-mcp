from mcp.server.mcpserver import MCPServer
from starlette.requests import Request
from starlette.responses import JSONResponse

from anki_addons_mcp import __version__
from anki_addons_mcp.application.services import Services
from anki_addons_mcp.interface.mcp.prompts import register_prompts
from anki_addons_mcp.interface.mcp.resources import register_resources
from anki_addons_mcp.interface.mcp.tools import register_tools
from anki_addons_mcp.interface.mcp.usage import UsageLogger

INSTRUCTIONS = """\
Read-only access to the Anki Addons dataset: every addon in the AnkiWeb catalog, enriched with GitHub,
Anki Forum and AI-summary and AI-tag data, published as monthly snapshots plus a daily latest one.
- Start with search_addons (free text) or filter_addons (structured); both return compact addon cards.
  search_addons accepts every filter of filter_addons, so a query can be narrowed the same way.
- Use get_addon for one full record and get_addon_readme/get_addon_description for long texts.
  get_addon_packages shows what an addon really ships: sizes, code volume, license, ClamAV scan result, raw
  manifest and config, file list.
- license on cards and in get_addon is the addon's license (SPDX id) with its source: the package's license file,
  the GitHub repo, the package's .py headers, the README or the description; when none names one, AGPL-3.0 with
  source 'ankiweb_terms', as the AnkiWeb terms assume it. Older snapshots have null there, which does not mean the
  addon has no license. A ClamAV match is not proof of malware, and a clean scan does not prove the code safe.
- check_compatibility, assess_maintenance and find_similar_addons answer "will it work / is it maintained /
  what else is there". get_addon_reviews shows what users report, e.g. breakage on a new Anki
  (vote='dislike', contains='25.09').
- forked_from/forks link an addon to its forks and the addon it was forked from; compare_forks(addon_id)
  compares all versions of an addon (the original, its forks and their forks), e.g. to find a maintained
  fork of an abandoned addon, and filter_addons(fork_of=id) lists direct forks. Fork detection is
  incomplete and its 'ai' evidence may be inaccurate.
- group_addons answers questions about the whole catalog: it groups the addons by author, GitHub owner, AI tag,
  language, license, update year, Anki version kind, fork or copy status and more, and ranks the groups by addon
  count, likes, stars, approval or recency, with every filter of filter_addons. Prefer it to guessing from a few
  addons. top_authors ranks AnkiWeb authors with their shared items; list_addons_by_author(author_id) lists one
  author's addons. AnkiWeb shows no author names: author_name is the author's GitHub account when it is
  certain (github_account), else the GitHub owners of their addons (github_users), else the Anki Forum users who
  opened their support topics (forum_users), else 'author of <their best-liked addon>'.
  To find an author by a name (from author_name, github_account, github_users or forum_users, or one a user asks
  about), call list_addons_by_author(author_name=...); it lists the addons of every author of that name.
  Names are GitHub or Anki Forum usernames, not real names.
- duplicate_of/duplicates link an addon to its copies: listings whose packages are byte-identical, the best
  rated one counting as the original. is_duplicate=False in search_addons and filter_addons hides the copies.
- Addons carry AI tags from a fixed vocabulary (list_tags): function tags (what an addon does) and status
  tags (obsolete, paid, beta, ...). Filter with tags/exclude_tags in search_addons and filter_addons.
- ai_development on a card is evidence of AI-assisted development: tooling (AI coding tool traces in the GitHub
  repo) and declaration (AI-usage words in the AnkiWeb description), with what matched; omitted without evidence.
  Filter with has_ai_tooling/has_ai_declaration. The markers are pattern matches, not proof.
- list_anki_versions lists the real Anki releases of a snapshot, newest first: use it to check a version a user
  mentions or to find the latest Anki before check_compatibility or the compatible_with_anki filter.
- Every data tool takes an optional snapshot (YYYY-MM-DD from list_snapshots, default latest);
  get_addon_history and diff_snapshots compare snapshots.
- ai_summary and ai_tags fields are LLM-generated and may be inaccurate.
"""


def _health(commit: str | None) -> dict[str, str]:
    """The /healthz body: the version, and the commit the image was built from when the build passed it."""
    return {"status": "ok", "version": __version__} | ({"commit": commit} if commit else {})


def build_server(services: Services, log_level: str = "INFO", commit: str | None = None) -> MCPServer:
    mcp = MCPServer(
        name="anki-addons",
        title="Anki Addons Dataset",
        instructions=INSTRUCTIONS,
        website_url="https://huggingface.co/datasets/Ya-Alex/anki-addons",
        version=__version__,
        log_level=log_level.upper(),  # type: ignore[arg-type]
        middleware=[UsageLogger()],
    )
    register_tools(mcp, services)
    register_resources(mcp, services)
    register_prompts(mcp)

    # MCPServer.custom_route requires an async handler, so the async without await is intended
    async def healthz(request: Request) -> JSONResponse:  # NOSONAR
        return JSONResponse(_health(commit))

    mcp.custom_route("/healthz", methods=["GET"])(healthz)
    return mcp

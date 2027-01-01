import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from mcp import Client
from starlette.testclient import TestClient

from anki_addons_mcp import __version__
from anki_addons_mcp.application.services import build_services
from anki_addons_mcp.domain.models import AiDevelopment
from anki_addons_mcp.domain.ports import AddonRepository
from anki_addons_mcp.interface.mcp.server import INSTRUCTIONS, build_server
from tests.fixtures.dataset import HEATMAP, KANJI, NEW_ADDON, NO_GITHUB, OCCLUSION, OLD, SAME_AUTHOR, VIBE

pytestmark = pytest.mark.anyio

EXPECTED_TOOLS = {
    "search_addons", "filter_addons", "get_addon", "get_addon_readme", "get_addon_description",
    "check_compatibility", "assess_maintenance", "compare_forks", "find_similar_addons", "list_addons_by_author",
    "get_addon_history", "diff_snapshots", "get_statistics", "top_addons", "top_authors", "group_addons", "list_snapshots",
    "list_tags", "list_anki_versions", "get_addon_reviews", "get_addon_packages",
}
EXPECTED_PROMPTS = {
    "find_addon_for_task", "compare_addons", "addon_health_report", "upgrade_readiness",
    "monthly_ecosystem_digest", "before_you_build", "author_portfolio", "best_in_category",
    "category_landscape", "anki_release_readiness",
}


@pytest.fixture
async def client(repository: AddonRepository) -> AsyncIterator[Client]:
    async with Client(build_server(build_services(repository))) as connected:
        yield connected


async def call(client: Client, tool: str, **arguments: Any) -> Any:
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content
    return result.structured_content


async def test_lists_tools_with_read_only_annotations(client: Client, repository: AddonRepository) -> None:
    tools = (await client.list_tools()).tools
    names = {t.name for t in tools}
    sql_expected = {"query_sql", "get_sql_schema"} if type(repository).__name__.startswith("DuckDb") else set()
    assert names == EXPECTED_TOOLS | sql_expected
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint
        assert tool.description


async def test_output_schemas_have_no_date_time_format(client: Client) -> None:
    # The format requires a timezone and the dataset's timestamps have none, so strict clients would reject the result.
    offending = [tool.name for tool in (await client.list_tools()).tools
                 if '"format": "date-time"' in json.dumps(tool.output_schema)]
    assert offending == []


def _unportable_subschemas(schema: Any, path: str) -> list[str]:
    """Paths of subschemas strict clients warn about: {} accepts any value, and a list of types doesn't map onto
    single-type schema dialects."""
    if not isinstance(schema, dict):
        return []
    if not schema or isinstance(schema.get("type"), list):
        return [path]
    found = []
    for key in ("properties", "$defs"):
        for name, sub in schema.get(key, {}).items():
            found += _unportable_subschemas(sub, f"{path}.{key}.{name}")
    for key in ("items", "additionalProperties"):
        found += _unportable_subschemas(schema.get(key), f"{path}.{key}")
    for key in ("anyOf", "oneOf", "allOf"):
        for i, sub in enumerate(schema.get(key, [])):
            found += _unportable_subschemas(sub, f"{path}.{key}[{i}]")
    return found


async def test_output_schemas_are_portable(client: Client) -> None:
    offending = [path for tool in (await client.list_tools()).tools
                 for path in _unportable_subschemas(tool.output_schema, tool.name)]
    assert offending == []


async def test_list_snapshots_keeps_the_timestamp_as_published(client: Client) -> None:
    snapshots = (await call(client, "list_snapshots"))["result"]
    assert snapshots[1]["report_generation_date"] == "2026-10-01T09:30:27"
    assert [s["dataset_version"] for s in snapshots] == ["3.0", "3.1"]


async def test_lists_prompts_and_resources(client: Client) -> None:
    assert {p.name for p in (await client.list_prompts()).prompts} == EXPECTED_PROMPTS
    assert {str(r.uri) for r in (await client.list_resources()).resources} == {
        "anki-addons://dataset/readme", "anki-addons://dataset/schema", "anki-addons://dataset/anki-versions",
        "anki-addons://snapshots", "anki-addons://tags", "anki-addons://anki-versions"}
    templates = {t.uri_template for t in (await client.list_resource_templates()).resource_templates}
    assert "anki-addons://addons/{addon_id}" in templates
    assert "anki-addons://tags/{tag}" in templates
    assert "anki-addons://addons/{addon_id}/reviews" in templates
    assert "anki-addons://addons/{addon_id}/packages" in templates
    assert len(templates) == 11


async def test_search(client: Client) -> None:
    page = await call(client, "search_addons", query="kanji", limit=5)
    assert {item["id"] for item in page["items"]} == {KANJI, NEW_ADDON}


async def test_search_sorted(client: Client) -> None:
    newest = await call(client, "search_addons", query="kanji", sort_by="update_date")
    assert [item["id"] for item in newest["items"]] == [NEW_ADDON, KANJI]
    oldest = await call(client, "search_addons", query="kanji", sort_by="update_date", descending=False, limit=1)
    assert [item["id"] for item in oldest["items"]] == [KANJI]
    assert oldest["total"] == 2


async def test_search_with_filters(client: Client) -> None:
    tested = await call(client, "search_addons", query="kanji", has_tests=True)
    assert [item["id"] for item in tested["items"]] == [KANJI]
    recent = await call(client, "search_addons", query="kanji", updated_after="2026-09-21")
    assert [item["id"] for item in recent["items"]] == [NEW_ADDON]
    starred = await call(client, "search_addons", query="kanji", min_stars=10, anki_version_at_least="2.1.50")
    assert [item["id"] for item in starred["items"]] == [KANJI]


async def test_filter(client: Client) -> None:
    page = await call(client, "filter_addons", has_tests=True, sort_by="stars", limit=5)
    assert [item["id"] for item in page["items"]] == [OCCLUSION, KANJI]
    assert page["total"] == 2


async def test_cards_show_ai_development_only_with_evidence(client: Client) -> None:
    page = await call(client, "filter_addons", limit=100)
    by_id = {item["id"]: item for item in page["items"]}
    assert by_id[VIBE]["ai_development"] == {"tooling": ["claude-code", "agents-md"],
                                             "declaration": ["claude", "vibe-coded"]}
    assert [i for i, item in by_id.items() if "ai_development" in item] == [VIBE]
    tool = next(t for t in (await client.list_tools()).tools if t.name == "filter_addons")
    card_schema = tool.output_schema["$defs"]["AddonCard"]
    assert "ai_development" in card_schema["properties"]
    assert "ai_development" not in card_schema.get("required", [])


async def test_ai_development_omits_the_signal_not_found() -> None:
    assert AiDevelopment.of([], []) is None
    found = AiDevelopment.of([], ["vibe-coded"])
    assert found is not None
    assert found.model_dump(mode="json") == {"declaration": ["vibe-coded"]}


async def test_filter_by_several_languages(client: Client) -> None:
    both = await call(client, "filter_addons", language=["python", "JavaScript"])
    assert [item["id"] for item in both["items"]] == [OCCLUSION]
    one = await call(client, "filter_addons", language="handlebars")
    assert [item["id"] for item in one["items"]] == [KANJI]
    searched = await call(client, "search_addons", query="kanji", language=["Python", "Handlebars"])
    assert [item["id"] for item in searched["items"]] == [KANJI]
    none = await call(client, "filter_addons", language=["JavaScript", "Handlebars"])
    assert none["total"] == 0


async def test_language_parameter_accepts_a_name_or_a_list(client: Client) -> None:
    for tool in (await client.list_tools()).tools:
        if tool.name in {"search_addons", "filter_addons"}:
            types = {option.get("type") for option in tool.input_schema["properties"]["language"]["anyOf"]}
            assert {"string", "array"} <= types, tool.name


async def test_statistics_by_contained_language(client: Client) -> None:
    stats = await call(client, "get_statistics", group_by=["language"])
    group = stats["groups"][0]
    assert group["field"] == "language"
    assert group["counts"] == {"Python": 7, "Handlebars": 1, "JSON": 1, "JavaScript": 1, "(none)": 1}
    assert group["distinct_values"] == 5


async def test_filter_by_primary_language(client: Client) -> None:
    anywhere = await call(client, "filter_addons", language="JavaScript")
    assert [item["id"] for item in anywhere["items"]] == [OCCLUSION]
    assert anywhere["items"][0]["primary_language"] == "Python"
    mainly = await call(client, "search_addons", query="occlusion", primary_language="JavaScript")
    assert mainly["total"] == 0


async def test_filter_by_date(client: Client) -> None:
    page = await call(client, "filter_addons", updated_after="2026-09-21", limit=5)
    assert page["total"] == 2


async def test_tags(client: Client) -> None:
    tags = await call(client, "list_tags")
    assert tags["result"][0] == {"name": "dictionary", "group": "function",
                                 "description": "Lookup, definitions, translation", "addon_count": 2}
    page = await call(client, "filter_addons", tags=["dictionary"], exclude_tags=["mobile-compatible"])
    assert [item["id"] for item in page["items"]] == [NEW_ADDON]
    assert page["items"][0]["ai_tags"] == ["quiz", "dictionary"]
    found = await call(client, "search_addons", query="kanji", tags=["quiz"])
    assert [item["id"] for item in found["items"]] == [NEW_ADDON]
    top = await call(client, "top_addons", tag="dictionary", limit=1)
    assert top["items"][0]["id"] == KANJI
    stats = await call(client, "get_statistics", group_by=["ai_tag"])
    assert stats["groups"][0]["counts"]["dictionary"] == 2
    unknown = await client.call_tool("filter_addons", {"tags": ["stats"]})
    assert unknown.is_error
    assert "list_tags" in unknown.content[0].text



async def test_anki_versions(client: Client) -> None:
    latest = await call(client, "list_anki_versions")
    assert latest["result"][:2] == [{"version": "26.09.3", "point_version": 260903, "release_date": "2026-09-23"},
                                    {"version": "26.09", "point_version": 260900, "release_date": "2026-09-01"}]
    assert latest["result"][-1] == {"version": "2.1.0", "point_version": 0, "release_date": None}
    assert (await call(client, "list_anki_versions", snapshot=OLD.isoformat()))["result"] == []
    unknown = await client.call_tool("list_anki_versions", {"snapshot": "2000-01-01"})
    assert unknown.is_error
    resource = await client.read_resource("anki-addons://anki-versions")
    assert json.loads(resource.contents[0].text) == latest["result"]


async def test_reviews(client: Client) -> None:
    disliked = await call(client, "get_addon_reviews", addon_id=KANJI, vote="dislike", limit=1)
    assert (disliked["total"], disliked["likes"], disliked["dislikes"]) == (2, 3, 2)
    assert disliked["items"] == [{"date": "2026-09-25", "vote": "dislike", "text": "Crashes on Anki 25.09 when reviewing.",
                                  "author_reply": "Fixed in the next VERSION."}]
    old = await call(client, "get_addon_reviews", addon_id=KANJI, contains="slow", snapshot=OLD.isoformat())
    assert old["total"] == 1
    unknown = await client.call_tool("get_addon_reviews", {"addon_id": 424242})
    assert unknown.is_error
    resource = json.loads((await client.read_resource(f"anki-addons://addons/{KANJI}/reviews")).contents[0].text)  # type: ignore[union-attr]
    assert (resource["total"], resource["limit"], len(resource["items"])) == (5, 50, 5)


async def test_packages(client: Client) -> None:
    plain = (await call(client, "get_addon_packages", addon_id=KANJI))["result"]
    assert [p["min_point_version"] for p in plain] == [0, 250200]
    assert plain[1]["python_lines"] == 450
    assert (plain[1]["manifest_json"], plain[1]["config_json"], plain[1]["files"]) == (None, None, [])
    full = (await call(client, "get_addon_packages", addon_id=KANJI, include=["manifest", "config", "files"],
                       max_files=2))["result"]
    assert full[1]["manifest_json"] == '{"name": "Kanji Helper"}'
    assert full[1]["config_json"] == '{"font": "sans"}'
    assert (full[1]["files"], full[1]["file_count"]) == (["__init__.py", "manifest.json"], 3)
    assert (await call(client, "get_addon_packages", addon_id=KANJI, snapshot=OLD.isoformat()))["result"] == []
    assert (await client.call_tool("get_addon_packages", {"addon_id": 424242})).is_error
    resource = json.loads((await client.read_resource(f"anki-addons://addons/{KANJI}/packages")).contents[0].text)  # type: ignore[union-attr]
    assert resource == plain


async def test_get_addon_omits_releases_unless_included(client: Client) -> None:
    plain = await call(client, "get_addon", addon_id=KANJI)
    assert plain["github"]["releases"] is None
    assert plain["github"]["release_count"] == 2
    assert plain["github"]["commits_last_year"] == 3
    full = await call(client, "get_addon", addon_id=KANJI, include=["releases"])
    assert [r["tag_name"] for r in full["github"]["releases"]] == ["v3.0b1", "v2.0"]
    resource = json.loads((await client.read_resource(f"anki-addons://addons/{KANJI}")).contents[0].text)  # type: ignore[union-attr]
    assert resource["github"]["releases"] is None


async def test_get_addon_include(client: Client) -> None:
    plain = await call(client, "get_addon", addon_id=KANJI)
    assert plain["description"] is None
    assert plain["anki_web"]["links"] == []
    full = await call(client, "get_addon", addon_id=KANJI, include=["readme", "links"])
    assert full["readme"].startswith("# Kanji Helper")
    assert full["anki_web"]["links"]
    assert full["ai"]["provenance"]


async def test_get_addon_unknown_is_tool_error(client: Client) -> None:
    result = await client.call_tool("get_addon", {"addon_id": 424242})
    assert result.is_error
    assert "424242" in result.content[0].text


async def test_invalid_snapshot_is_tool_error(client: Client) -> None:
    result = await client.call_tool("search_addons", {"query": "kanji", "snapshot": "yesterday"})
    assert result.is_error
    assert "YYYY-MM-DD" in result.content[0].text


async def test_texts(client: Client) -> None:
    readme = await call(client, "get_addon_readme", addon_id=KANJI, max_chars=100)
    assert readme["kind"] == "readme"
    assert not readme["truncated"]
    description = await call(client, "get_addon_description", addon_id=KANJI)
    assert "kanji" in description["text"]


async def test_compatibility_and_maintenance(client: Client) -> None:
    verdicts = await call(client, "check_compatibility", addon_ids=[KANJI, OCCLUSION], anki_version="25.10")
    assert [v["verdict"] for v in verdicts["result"]] == ["supported", "likely"]
    assert verdicts["result"][1]["matching_branch"]["max_version_kind"] == "tested"
    page = await call(client, "filter_addons", anki_version_kind="hard")
    assert [c["id"] for c in page["items"]] == [HEATMAP]
    assert page["items"][0]["anki_point_version"] == 54
    newest = await call(client, "filter_addons", sort_by="anki_version", limit=1)
    assert newest["items"][0]["anki_version"] == "25.09~"
    bad = await client.call_tool("filter_addons", {"compatible_with_anki": "latest"})
    assert bad.is_error
    report = await call(client, "assess_maintenance", addon_id=KANJI)
    assert report["label"] == "active"


async def test_history_diff_and_snapshots(client: Client) -> None:
    snapshots = await call(client, "list_snapshots")
    assert [s["date"] for s in snapshots["result"]] == [OLD.isoformat(), "2026-10-01"]
    history = await call(client, "get_addon_history", addon_id=KANJI)
    assert [p["rating"] for p in history["points"]] == [100, 130]
    diff = await call(client, "diff_snapshots")
    assert diff["added_count"] == 1
    assert diff["removed_count"] == 1


async def test_statistics_top_similar_author(client: Client) -> None:
    stats = await call(client, "get_statistics", group_by=["license"])
    assert stats["aggregation"]["addon_number"] == 8
    top = await call(client, "top_addons", metric="stars", limit=1)
    assert top["items"][0]["id"] == OCCLUSION
    similar = await call(client, "find_similar_addons", addon_id=KANJI, limit=3)
    assert similar["result"][0]["card"]["id"] == NO_GITHUB
    author = await call(client, "list_addons_by_author", github_user="alice")
    assert author["total"] == 2


async def test_top_authors(client: Client) -> None:
    authors = (await call(client, "top_authors", limit=2))["result"]
    assert [a["id"] for a in authors] == [KANJI, OCCLUSION]
    assert authors[0]["addon_ids"] == [KANJI, NO_GITHUB, SAME_AUTHOR]
    assert authors[0]["approval"] == 0.9318
    assert authors[0]["last_update"] == "2026-09-20"
    by_recency = (await call(client, "top_authors", metric="recently_updated", limit=1))["result"]
    assert by_recency[0]["id"] == VIBE
    assert (await call(client, "top_authors", snapshot=OLD.isoformat()))["result"] == []
    stats = await call(client, "get_statistics", group_by=["license_source"])
    assert stats["groups"][0]["counts"]["ankiweb_terms"] == 1


async def test_list_addons_by_ankiweb_author(client: Client) -> None:
    author = await call(client, "list_addons_by_author", addon_id=KANJI)
    assert author["total"] == 3
    assert author["author"] == {"id": KANJI, "name": "Alice", "github_account": "Alice",
                                "github_users": ["Alice"], "forum_users": ["alice"],
                                "addon_count": 3,
                                "likes": 181, "last_update": "2026-09-20"}
    assert author["items"][0]["author_name"] == "Alice"


async def test_list_addons_by_author_name(client: Client) -> None:
    author = await call(client, "list_addons_by_author", author_name="alice")
    assert author["total"] == 3
    assert author["author"]["id"] == KANJI
    assert [a["id"] for a in author["authors"]] == [KANJI]


async def test_author_names_point_to_author_name(client: Client) -> None:
    # Names seen on cards and in author summaries must lead the AI to author_name, not to github_user or search.
    assert "list_addons_by_author(author_name=" in INSTRUCTIONS
    tools = {t.name: t for t in (await client.list_tools()).tools}
    assert "use author_name" in (tools["list_addons_by_author"].description or "")
    forum_users = json.dumps(tools["get_addon"].output_schema)
    assert "pass it as author_name to list_addons_by_author" in forum_users


async def test_group_addons(client: Client) -> None:
    result = await call(client, "group_addons", by="author", limit=1)
    alice = result["groups"][0]
    assert (alice["key"], alice["label"], alice["addon_count"], alice["approval"]) == ("1001", "Alice", 3, 0.9318)
    assert [e["title"] for e in alice["examples"]] == ["Kanji Helper", "Alice Utilities", "Simple Timer"]
    assert result["total_groups"] == 6
    assert result["note"].startswith("Showing groups 1-1 of 6")
    licenses = await call(client, "group_addons", by="license", updated_after="2026-01-01", has_github=True)
    assert [(g["key"], g["addon_count"]) for g in licenses["groups"]] == [("MIT", 4), ("GPL-3.0", 1)]
    bad = await client.call_tool("group_addons", {"by": "license", "tags": ["no-such-tag"]})
    assert bad.is_error


async def test_single_addon_tools_point_to_group_addons(client: Client) -> None:
    tools = {t.name: t.description or "" for t in (await client.list_tools()).tools}
    for name in ("get_addon", "list_addons_by_author", "assess_maintenance", "compare_forks", "top_addons"):
        assert "group_addons" in tools[name], name


async def test_list_addons_by_author_needs_a_key(client: Client) -> None:
    result = await client.call_tool("list_addons_by_author", {})
    assert result.is_error


async def test_filter_by_author_id(client: Client) -> None:
    page = await call(client, "filter_addons", author_id=KANJI, has_github=False)
    assert [item["id"] for item in page["items"]] == [NO_GITHUB]


async def test_fork_filters_and_details(client: Client) -> None:
    page = await call(client, "filter_addons", fork_of=KANJI)
    assert {item["id"] for item in page["items"]} == {NEW_ADDON, NO_GITHUB}
    assert {item["forked_from"] for item in page["items"]} == {KANJI}
    details = await call(client, "get_addon", addon_id=NEW_ADDON)
    assert details["forked_from"] == {"id": KANJI, "evidence": "github_fork"}
    assert details["github"]["fork_source"] == "alice/kanji-helper"
    forks = await call(client, "search_addons", query="kanji", has_forks=True)
    assert {item["id"] for item in forks["items"]} == {KANJI, NEW_ADDON}


async def test_duplicate_filters_and_details(client: Client) -> None:
    copies = await call(client, "filter_addons", duplicate_of=KANJI)
    assert [(item["id"], item["duplicate_of"]) for item in copies["items"]] == [(NO_GITHUB, KANJI)]
    originals = await call(client, "search_addons", query="timer", is_duplicate=False)
    assert originals["total"] == 0
    details = await call(client, "get_addon", addon_id=KANJI)
    assert (details["duplicate_of"], details["duplicates"]) == (None, [NO_GITHUB])
    assert (details["github"]["shared_with"], details["github"]["repo_sharing"]) == ([SAME_AUTHOR], "same_author")
    assert details["github"]["manifest_path"] == "manifest.json"



async def test_compare_forks(client: Client) -> None:
    family = await call(client, "compare_forks", addon_id=SAME_AUTHOR, anki_version="25.02")
    assert family["original_id"] == KANJI
    assert [(m["id"], m["role"], m["depth"]) for m in family["members"]] == [
        (KANJI, "original", 0), (NO_GITHUB, "fork", 1), (NEW_ADDON, "fork", 1), (SAME_AUTHOR, "fork", 2)]
    assert [m["compatibility"] for m in family["members"]] == ["supported"] * 4
    assert family["members"][2]["evidence"] == "github_fork"
    assert family["members"][0]["approval"] > 0
    assert "incomplete" in family["caveat"]
    single = await call(client, "compare_forks", addon_id=OCCLUSION)
    assert [m["id"] for m in single["members"]] == [OCCLUSION]
    assert (await client.call_tool("compare_forks", {"addon_id": 999})).is_error

async def test_description_as_html(client: Client) -> None:
    text = await call(client, "get_addon_description", addon_id=KANJI, format="html")
    assert text["text"].startswith("<p>Look up kanji")


async def test_description_html_resource(client: Client) -> None:
    html = (await client.read_resource(f"anki-addons://addons/{KANJI}/description.html")).contents[0].text  # type: ignore[union-attr]
    assert html.startswith("<p>")


async def test_query_sql_when_available(client: Client, repository: AddonRepository) -> None:
    if not type(repository).__name__.startswith("DuckDb"):
        pytest.skip("adapter has no SQL capability")
    result = await call(client, "query_sql", sql_query="SELECT count(*) AS n FROM addons WHERE has_github")
    assert result["rows"] == [[7]]
    rejected = await client.call_tool("query_sql", {"sql_query": "SELECT * FROM read_csv('/etc/passwd')"})
    assert rejected.is_error
    tools = {t.name: t.description or "" for t in (await client.list_tools()).tools}
    assert len(tools["query_sql"]) < 3000
    assert "get_sql_schema" in tools["query_sql"]
    schema = await client.call_tool("get_sql_schema", {"tables": ["authors"]})
    assert not schema.is_error
    assert "shared_item_count" in schema.content[0].text
    assert "github_stars" not in schema.content[0].text


async def test_resources(client: Client) -> None:
    record = json.loads((await client.read_resource(f"anki-addons://addons/{KANJI}")).contents[0].text)
    assert record["id"] == KANJI
    readme = (await client.read_resource(f"anki-addons://addons/{KANJI}/readme")).contents[0].text
    assert readme.startswith("# Kanji Helper")
    history = json.loads((await client.read_resource(f"anki-addons://addons/{KANJI}/history")).contents[0].text)
    assert len(history["points"]) == 2
    aggregation = json.loads((await client.read_resource("anki-addons://snapshots/latest/aggregation")).contents[0].text)
    assert aggregation["addon_number"] == 8
    metadata = json.loads((await client.read_resource(f"anki-addons://snapshots/{OLD}/metadata")).contents[0].text)
    assert metadata["date"] == OLD.isoformat()
    schema = json.loads((await client.read_resource("anki-addons://dataset/schema")).contents[0].text)
    assert "anki_web" in schema["properties"]
    card = (await client.read_resource("anki-addons://dataset/readme")).contents[0].text
    assert "Test dataset card" in card
    author = json.loads((await client.read_resource("anki-addons://authors/alice")).contents[0].text)
    assert author["total"] == 2
    tags = json.loads((await client.read_resource("anki-addons://tags")).contents[0].text)
    assert len(tags) == 14
    tagged = json.loads((await client.read_resource("anki-addons://tags/dictionary")).contents[0].text)
    assert [item["id"] for item in tagged["items"]] == [KANJI, NEW_ADDON]


async def test_missing_resource_is_error(client: Client) -> None:
    with pytest.raises(Exception, match="424242"):
        await client.read_resource("anki-addons://addons/424242")


async def test_prompt(client: Client) -> None:
    prompt = await client.get_prompt("upgrade_readiness", {"addon_ids": "1,2", "target_anki_version": "25.02"})
    text = prompt.messages[0].content.text  # type: ignore[union-attr]
    assert "check_compatibility" in text
    assert "25.02" in text
    readiness = await client.get_prompt("anki_release_readiness", {"anki_version": "26.05"})
    text = readiness.messages[0].content.text  # type: ignore[union-attr]
    assert "compatible_with_anki=26.05" in text
    assert "anki_version_kind" in text
    guide = (await client.read_resource("anki-addons://dataset/anki-versions")).contents[0].text  # type: ignore[union-attr]
    assert "231000" in guide
    assert "hard" in guide


@pytest.mark.parametrize("commit, expected", [
    (None, {"status": "ok", "version": __version__}),
    ("0123abc", {"status": "ok", "version": __version__, "commit": "0123abc"}),
])
def test_healthz_reports_version_and_commit(repository: AddonRepository, commit: str | None,
                                            expected: dict[str, str]) -> None:
    app = build_server(build_services(repository), commit=commit).streamable_http_app()
    with TestClient(app) as http:
        response = http.get("/healthz")
    assert response.status_code == 200
    assert response.json() == expected

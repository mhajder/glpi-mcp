import asyncio
import base64
import json

import httpx2
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from glpi_mcp.tools.common import html_to_text
from glpi_mcp.tools.itil import STATS_CONCURRENCY
from tests.conftest import API_VERSIONS_12
from tests.conftest import FakeGlpi
from tests.conftest import build_server

READ_TOOLS = {
    "glpi_server_info",
    "glpi_whoami",
    "glpi_get_entity_tree",
    "glpi_list_endpoints",
    "glpi_describe_schema",
    "glpi_list_items",
    "glpi_get_item",
    "glpi_graphql_query",
    "glpi_search_itil",
    "glpi_itil_stats",
    "glpi_get_itil",
    "glpi_get_itil_timeline",
    "glpi_list_itil_team",
    "glpi_search_projects",
    "glpi_get_project",
    "glpi_list_project_team",
    "glpi_search_project_tasks",
    "glpi_get_project_task",
    "glpi_list_project_task_team",
    "glpi_list_asset_types",
    "glpi_search_assets",
    "glpi_get_asset",
    "glpi_search_users",
    "glpi_get_user",
    "glpi_search_groups",
    "glpi_get_group",
    "glpi_search_entities",
    "glpi_get_entity",
    "glpi_list_profiles",
    "glpi_search_kb_articles",
    "glpi_get_kb_article",
    "glpi_list_kb_categories",
    "glpi_search_documents",
    "glpi_get_document",
    "glpi_download_document",
}
WRITE_TOOLS = {
    "glpi_create_item",
    "glpi_update_item",
    "glpi_delete_item",
    "glpi_create_itil",
    "glpi_update_itil",
    "glpi_delete_itil",
    "glpi_bulk_update_itil",
    "glpi_bulk_add_itil_followup",
    "glpi_bulk_delete_itil",
    "glpi_add_itil_followup",
    "glpi_add_itil_task",
    "glpi_add_itil_solution",
    "glpi_request_itil_validation",
    "glpi_add_itil_team_member",
    "glpi_remove_itil_team_member",
    "glpi_create_project",
    "glpi_update_project",
    "glpi_delete_project",
    "glpi_add_project_team_member",
    "glpi_remove_project_team_member",
    "glpi_create_project_task",
    "glpi_update_project_task",
    "glpi_delete_project_task",
    "glpi_add_project_task_team_member",
    "glpi_remove_project_task_team_member",
    "glpi_create_asset",
    "glpi_update_asset",
    "glpi_delete_asset",
    "glpi_create_kb_article",
    "glpi_update_kb_article",
    "glpi_delete_kb_article",
}

OPENAPI = {
    "paths": {
        "/Assets/Computer": {"get": {"description": "List computers"}, "post": {}},
        "/Assets/Computer/{id}": {"get": {}, "patch": {}, "delete": {}},
        "/Assets/Monitor": {"get": {}},
        "/Assets/Global": {"get": {}},
        "/Assets/Custom": {"get": {}},
        "/Assets/Custom/Badge": {"get": {}},
        "/Assistance/Ticket": {"get": {"summary": "List tickets"}},
    },
    "components": {
        "schemas": {
            "Ticket": {
                "type": "object",
                "x-itemtype": "Ticket",
                "properties": {
                    "id": {"type": "integer", "readOnly": True},
                    "status": {
                        "type": "object",
                        "properties": {"id": {"type": "integer", "enum": [1, 2]}},
                    },
                },
            },
            "Computer": {"type": "object", "properties": {}},
        }
    },
}


async def test_all_tools_listed(config, client_for):
    async with client_for(config) as client:
        names = {tool.name for tool in await client.list_tools()}
    assert names == READ_TOOLS | WRITE_TOOLS


async def test_read_only_hides_write_tools(config, client_for):
    async with client_for(config, read_only=True) as client:
        names = {tool.name for tool in await client.list_tools()}
    assert names == READ_TOOLS


async def test_read_tools_are_annotated_read_only(config, client_for):
    async with client_for(config) as client:
        tools = await client.list_tools()
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint == (tool.name in READ_TOOLS), tool.name


async def test_server_info(config):
    glpi = FakeGlpi(API_VERSIONS_12, version="3.0")
    async with Client(build_server(config, glpi.transport)) as client:
        result = await client.call_tool("glpi_server_info", {})
    assert result.data["api_version"] == "3.0"
    assert [v["version"] for v in result.data["api_versions"]] == [
        "1.0.0",
        "2.3.0",
        "3.0.0",
    ]
    assert result.data["auth_mode"].startswith("password-grant")


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        (
            "<p>Run:</p><pre>def f():\n    return 1\n\n\n\tdone</pre><p>End</p>",
            "Run:\n\ndef f():\n    return 1\n\n\n\tdone\n\nEnd",
        ),
        ("<pre><code>  key:\n    value</code></pre>", "  key:\n    value"),
        ("<p>  outside   </p><pre>  inside</pre>", "outside\n\n  inside"),
    ],
)
def test_html_to_text_keeps_pre_formatting(html, expected):
    assert html_to_text(html) == expected


async def test_whoami_drops_the_rights_table(config, client_for, glpi):
    glpi.get(
        "session",
        payload={
            "user_id": 2,
            "active_profile": {"id": 4, "name": "Super-Admin", "rights": {"x": 1}},
        },
    )
    glpi.get("Administration/User/Me", payload={"id": 2})
    async with client_for(config) as client:
        result = await client.call_tool("glpi_whoami", {})
    assert result.data["session"]["active_profile"] == {"id": 4, "name": "Super-Admin"}


async def test_get_asset_without_infocom(config, client_for, glpi):
    glpi.get("Assets/Computer/3", payload={"id": 3})
    glpi.get(
        "Assets/Computer/3/Infocom",
        status=404,
        payload={"status": "ERROR_ITEM_NOT_FOUND"},
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_get_asset",
            {"asset_type": "Computer", "asset_id": 3, "include_infocom": True},
        )
    assert result.data == {"id": 3, "infocom": None}


async def test_whoami_without_user_scope(config, client_for, glpi):
    glpi.get("session", payload={"user_id": 2, "name": "glpi"})
    glpi.get("Administration/User/Me", status=403, payload={"status": "ERROR"})
    async with client_for(config) as client:
        result = await client.call_tool("glpi_whoami", {})
    assert result.data == {"session": {"user_id": 2, "name": "glpi"}, "user": None}


async def test_search_itil_builds_the_filter(config, client_for, glpi):
    glpi.get(
        "Assistance/Ticket",
        payload=[{"id": 1, "name": "Printer", "content": "<p>long</p>", "status": {}}],
        headers={"Content-Range": "0-0/1"},
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_search_itil",
            {
                "text": "printer jam",
                "exclude_status": [5, 6],
                "ticket_type": 1,
                "entity_id": 0,
                "filters": {"team.id": 5},
            },
        )
    [request] = glpi.sent("GET", "Assistance/Ticket")
    assert request.param("filter") == (
        "status.id=out=(5,6);type==1;entity.id==0;"
        '(name=ilike="*printer jam*",content=ilike="*printer jam*");team.id==5'
    )
    assert request.param("sort") == "date_mod:desc"
    # The summary leaves the HTML description out.
    assert result.data["results"] == [{"id": 1, "name": "Printer", "status": {}}]
    assert result.data["total"] == 1
    assert result.data["has_more"] is False


async def test_search_itil_ticket_type_only_for_tickets(config, client_for, glpi):
    async with client_for(config) as client:
        with pytest.raises(ToolError, match="tickets only"):
            await client.call_tool(
                "glpi_search_itil", {"itil_type": "Change", "ticket_type": 1}
            )
    assert glpi.api_requests() == []


async def test_itil_stats_counts_each_status(config, client_for, glpi):
    # One request per ticket status, answered in order (1 to 6).
    for total in (12, 34, 0, 5, 7, 20):
        glpi.get(
            "Assistance/Ticket",
            payload=[{"id": 1}] if total else [],
            headers={"Content-Range": f"0-0/{total}"},
        )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_itil_stats", {"group_by": "status", "opened_after": "2026-01-01"}
        )
    assert result.data == {
        "itil_type": "Ticket",
        "group_by": "status",
        "counts": [
            {"value": 1, "label": "New", "count": 12},
            {"value": 2, "label": "Processing (assigned)", "count": 34},
            {"value": 3, "label": "Processing (planned)", "count": 0},
            {"value": 4, "label": "Pending", "count": 5},
            {"value": 5, "label": "Solved", "count": 7},
            {"value": 6, "label": "Closed", "count": 20},
        ],
        "total": 78,
    }
    requests = glpi.sent("GET", "Assistance/Ticket")
    assert [r.param("filter") for r in requests] == [
        f"date=ge=2026-01-01;status.id=={n}" for n in range(1, 7)
    ]
    assert {r.param("limit") for r in requests} == {"1"}


async def test_itil_stats_counts_the_given_categories(config, client_for, glpi):
    glpi.get("Assistance/Ticket", payload=[], headers={"Content-Range": "0-0/3"})
    glpi.get("Assistance/Ticket", payload=[], headers={"Content-Range": "0-0/9"})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_itil_stats",
            {"group_by": "category", "group_by_ids": [4, 7], "exclude_status": [6]},
        )
    assert result.data["counts"] == [
        {"value": 4, "label": 4, "count": 3},
        {"value": 7, "label": 7, "count": 9},
    ]
    assert result.data["total"] == 12
    requests = glpi.sent("GET", "Assistance/Ticket")
    assert [r.param("filter") for r in requests] == [
        "status.id=out=(6);category.id==4",
        "status.id=out=(6);category.id==7",
    ]


async def test_itil_stats_reports_a_missing_total_as_null(config, client_for, glpi):
    glpi.get("Assistance/Ticket", payload=[], headers={"Content-Range": "0-0/3"})
    glpi.get("Assistance/Ticket", payload=[{"id": 1}])  # no Content-Range
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_itil_stats", {"group_by": "category", "group_by_ids": [4, 7]}
        )
    assert result.data["counts"] == [
        {"value": 4, "label": 4, "count": 3},
        {"value": 7, "label": 7, "count": None},
    ]
    assert result.data["total"] == 3


async def test_itil_stats_group_by_ids_only_for_category_and_entity(
    config, client_for, glpi
):
    async with client_for(config) as client:
        with pytest.raises(ToolError, match="group_by_ids only applies"):
            await client.call_tool(
                "glpi_itil_stats", {"group_by": "status", "group_by_ids": [1]}
            )
    assert glpi.api_requests() == []


async def test_itil_stats_accepts_the_root_entity(config, client_for, glpi):
    glpi.get("Assistance/Ticket", payload=[], headers={"Content-Range": "0-0/4"})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_itil_stats", {"group_by": "entity", "group_by_ids": [0]}
        )
    assert result.data["counts"] == [{"value": 0, "label": 0, "count": 4}]
    [request] = glpi.sent("GET", "Assistance/Ticket")
    assert request.param("filter") == "entity.id==0"


async def test_itil_stats_uses_the_status_values_of_the_itil_type(
    config, client_for, glpi
):
    glpi.get("Assistance/Change", payload=[], headers={"Content-Range": "0-0/1"})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_itil_stats", {"group_by": "status", "itil_type": "Change"}
        )
    assert len(result.data["counts"]) == 12
    assert result.data["counts"][-1] == {"value": 14, "label": "Refused", "count": 1}
    assert result.data["total"] == 12


class _SlowBuckets(httpx2.AsyncBaseTransport):
    """Answer Assistance/Ticket after a pause, counting requests in flight.

    Each bucket's total is ten times its category ID, so a wrong order in the
    tool's output shows. Other requests (version list, token) go to ``glpi``.
    """

    def __init__(self, glpi: FakeGlpi) -> None:
        self.glpi = glpi
        self.in_flight = 0
        self.peak = 0

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if not request.url.path.endswith("/Assistance/Ticket"):
            return await self.glpi.transport.handle_async_request(request)
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            # Later buckets answer first, to prove output order is not
            # completion order.
            category = int(request.url.params["filter"].rsplit("==", 1)[1])
            await asyncio.sleep(0.01 * (10 - category))
        finally:
            self.in_flight -= 1
        return httpx2.Response(
            200, json=[], headers={"Content-Range": f"0-0/{category * 10}"}
        )


async def test_itil_stats_counts_buckets_concurrently_in_order(config):
    glpi = FakeGlpi()
    transport = _SlowBuckets(glpi)
    ids = [1, 2, 3, 4, 5, 6, 7, 8]
    async with Client(build_server(config, transport)) as client:
        result = await client.call_tool(
            "glpi_itil_stats", {"group_by": "category", "group_by_ids": ids}
        )
    assert result.data["counts"] == [
        {"value": i, "label": i, "count": i * 10} for i in ids
    ]
    assert result.data["total"] == sum(i * 10 for i in ids)
    # Requests overlapped, but never more than the cap at once.
    assert 1 < transport.peak == STATS_CONCURRENCY


async def test_itil_stats_bucket_error_cancels_the_others(config):
    class FailFirst(_SlowBuckets):
        def __init__(self, glpi: FakeGlpi) -> None:
            super().__init__(glpi)
            self.answered = 0

        async def handle_async_request(self, request):
            if request.url.params.get("filter") == "category.id==1":
                return httpx2.Response(400, json={"detail": "bad filter"})
            response = await super().handle_async_request(request)
            if request.url.path.endswith("/Assistance/Ticket"):
                self.answered += 1
            return response

    transport = FailFirst(FakeGlpi())
    async with Client(build_server(config, transport)) as client:
        with pytest.raises(ToolError, match="Error computing ticket stats"):
            await client.call_tool(
                "glpi_itil_stats", {"group_by": "category", "group_by_ids": [1, 2, 3]}
            )
    # The slower buckets were cancelled, not left running after the error.
    assert transport.in_flight == 0
    assert transport.answered == 0


async def test_itil_stats_skips_statuses_ruled_out_by_scope(config, client_for, glpi):
    # Only statuses 2 and 4 survive status=[1, 2, 4] minus exclude_status=[1].
    glpi.get("Assistance/Ticket", payload=[], headers={"Content-Range": "0-0/8"})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_itil_stats",
            {"group_by": "status", "status": [1, 2, 4], "exclude_status": [1]},
        )
    assert [(c["value"], c["count"]) for c in result.data["counts"]] == [
        (1, 0),
        (2, 8),
        (3, 0),
        (4, 8),
        (5, 0),
        (6, 0),
    ]
    assert result.data["total"] == 16
    requests = glpi.sent("GET", "Assistance/Ticket")
    assert sorted((r.param("filter") or "").rsplit("==", 1)[1] for r in requests) == [
        "2",
        "4",
    ]


async def test_itil_stats_queries_every_bucket_outside_status(config, client_for, glpi):
    # Skipping only applies to group_by='status'; other dimensions still
    # query every bucket.
    glpi.get("Assistance/Ticket", payload=[], headers={"Content-Range": "0-0/1"})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_itil_stats", {"group_by": "urgency", "exclude_status": [5, 6]}
        )
    assert [c["count"] for c in result.data["counts"]] == [1, 1, 1, 1, 1]
    assert len(glpi.sent("GET", "Assistance/Ticket")) == 5


async def test_itil_stats_needs_ids_for_category_and_entity(config, client_for, glpi):
    async with client_for(config) as client:
        for group_by in ("category", "entity"):
            with pytest.raises(ToolError, match="group_by_ids is required"):
                await client.call_tool("glpi_itil_stats", {"group_by": group_by})
    assert glpi.api_requests() == []


async def test_itil_stats_ticket_type_only_for_tickets(config, client_for, glpi):
    async with client_for(config) as client:
        with pytest.raises(ToolError, match="tickets only"):
            await client.call_tool(
                "glpi_itil_stats", {"group_by": "ticket_type", "itil_type": "Change"}
            )
    assert glpi.api_requests() == []


async def test_get_itil_converts_html(config, client_for, glpi):
    glpi.get(
        "Assistance/Problem/3",
        payload={"id": 3, "content": "<p>Line one</p><ul><li>a</li></ul>"},
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_get_itil", {"itil_type": "Problem", "item_id": 3}
        )
    assert result.data["content"] == "Line one\n\n- a"


async def test_timeline_filters_types(config, client_for, glpi):
    glpi.get(
        "Assistance/Ticket/1/Timeline",
        payload=[
            {"type": "Followup", "item": {"content": "<b>hi</b>"}},
            {"type": "Task", "item": {"content": "work"}},
        ],
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_get_itil_timeline", {"item_id": 1, "types": ["Followup"]}
        )
    assert result.data == {
        "count": 1,
        "timeline": [{"type": "Followup", "item": {"content": "hi"}}],
    }


async def test_create_ticket(config, client_for, glpi):
    glpi.post(
        "Assistance/Ticket",
        status=201,
        payload={"id": 42, "href": "/Assistance/Ticket/42"},
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_create_itil",
            {
                "name": "Printer jam",
                "content": "Paper stuck",
                "ticket_type": 1,
                "urgency": 4,
                "category_id": 7,
                "extra": {"request_type": 1},
            },
        )
    assert result.data["id"] == 42
    assert result.data["created"] is True
    [request] = glpi.sent("POST", "Assistance/Ticket")
    assert request.body == {
        "request_type": 1,
        "name": "Printer jam",
        "content": "Paper stuck",
        "type": 1,
        "urgency": 4,
        "category": 7,
    }


async def test_add_followup_and_task(config, client_for, glpi):
    glpi.post("Assistance/Ticket/1/Timeline/Followup", status=201, payload={"id": 9})
    glpi.post("Assistance/Ticket/1/Timeline/Task", status=201, payload={"id": 10})
    async with client_for(config) as client:
        await client.call_tool(
            "glpi_add_itil_followup",
            {"item_id": 1, "content": "Looking", "is_private": True},
        )
        await client.call_tool(
            "glpi_add_itil_task",
            {"item_id": 1, "content": "Replaced", "state": 2, "duration": 900},
        )
    assert glpi.sent("POST", "Assistance/Ticket/1/Timeline/Followup")[0].body == {
        "content": "Looking",
        "is_private": True,
    }
    assert glpi.sent("POST", "Assistance/Ticket/1/Timeline/Task")[0].body == {
        "content": "Replaced",
        "is_private": False,
        "state": 2,
        "duration": 900,
    }


async def test_team_member_add_and_remove(config, client_for, glpi):
    glpi.post("Assistance/Change/2/TeamMember", status=201)
    glpi.delete("Assistance/Change/2/TeamMember", status=200)
    args = {
        "itil_type": "Change",
        "item_id": 2,
        "member_type": "Group",
        "member_id": 4,
        "role": "assigned",
    }
    async with client_for(config) as client:
        await client.call_tool("glpi_add_itil_team_member", args)
        result = await client.call_tool("glpi_remove_itil_team_member", args)
    expected = {"type": "Group", "id": 4, "role": "assigned"}
    assert glpi.sent("POST", "Assistance/Change/2/TeamMember")[0].body == expected
    assert glpi.sent("DELETE", "Assistance/Change/2/TeamMember")[0].body == expected
    assert result.data["removed"] is True


async def test_delete_itil_force_purges(config, client_for, glpi):
    glpi.delete("Assistance/Ticket/5", status=200)
    async with client_for(config) as client:
        await client.call_tool("glpi_delete_itil", {"item_id": 5, "force": True})
    assert glpi.sent("DELETE", "Assistance/Ticket/5")[0].param("force") == "true"


async def test_bulk_update_itil_partial_failure(config, client_for, glpi):
    glpi.patch("Assistance/Ticket/1", payload={"id": 1, "name": "big item"})
    glpi.patch(
        "Assistance/Ticket/2",
        status=404,
        payload={"status": "ERROR_ITEM_NOT_FOUND", "title": "Not found"},
    )
    glpi.patch("Assistance/Ticket/3", payload={"id": 3})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_bulk_update_itil", {"item_ids": [1, 2, 3], "changes": {"status": 6}}
        )
    data = result.data
    assert data["action"] == "bulk_update_ticket"
    assert data["summary"] == {
        "requested": 3,
        "succeeded": 2,
        "failed": 1,
        "unknown": 0,
        "skipped": 0,
    }
    assert "aborted" not in data
    assert [(r["item_id"], r["status"]) for r in data["results"]] == [
        (1, "ok"),
        (2, "error"),
        (3, "ok"),
    ]
    assert "HTTP 404" in data["results"][1]["error"]
    # One session for the whole batch, and the failed item did not stop item 3.
    assert len(glpi.sent("POST", "/api.php/token")) == 1
    assert [r.path for r in glpi.sent("PATCH")] == [
        f"/api.php/v2.3/Assistance/Ticket/{i}" for i in (1, 2, 3)
    ]
    assert all(r.body == {"status": 6} for r in glpi.sent("PATCH"))


async def test_bulk_update_itil_needs_a_change(config, client_for, glpi):
    async with client_for(config) as client:
        with pytest.raises(
            ToolError, match=r"^Error bulk-updating tickets: .*at least one property"
        ):
            await client.call_tool(
                "glpi_bulk_update_itil", {"item_ids": [1], "changes": {}}
            )
    assert glpi.api_requests() == []


@pytest.mark.parametrize("tool", ["glpi_bulk_update_itil", "glpi_bulk_delete_itil"])
@pytest.mark.parametrize("item_ids", [[], list(range(1, 52)), [0], [1, -3]])
async def test_bulk_rejects_bad_item_ids_before_any_request(
    config, client_for, glpi, tool, item_ids
):
    args = {"item_ids": item_ids}
    if tool == "glpi_bulk_update_itil":
        args["changes"] = {"status": 2}
    async with client_for(config) as client:
        with pytest.raises(ToolError):
            await client.call_tool(tool, args)
    assert glpi.requests == []


async def test_bulk_accepts_the_maximum_number_of_items(config, client_for, glpi):
    ids = list(range(1, 51))
    for i in ids:
        glpi.delete(f"Assistance/Ticket/{i}")
    async with client_for(config) as client:
        result = await client.call_tool("glpi_bulk_delete_itil", {"item_ids": ids})
    assert result.data["summary"] == {
        "requested": 50,
        "succeeded": 50,
        "failed": 0,
        "unknown": 0,
        "skipped": 0,
    }


async def test_bulk_followup_posts_to_each_item(config, client_for, glpi):
    glpi.post("Assistance/Change/4/Timeline/Followup", payload={"id": 10})
    glpi.post("Assistance/Change/5/Timeline/Followup", payload={"id": 11})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_bulk_add_itil_followup",
            {
                "item_ids": [4, 5],
                "content": "Duplicate of #1",
                "itil_type": "Change",
                "is_private": True,
            },
        )
    data = result.data
    assert data["action"] == "bulk_add_followup_change"
    assert data["summary"] == {
        "requested": 2,
        "succeeded": 2,
        "failed": 0,
        "unknown": 0,
        "skipped": 0,
    }
    assert [r["id"] for r in data["results"]] == [10, 11]
    expected = {"content": "Duplicate of #1", "is_private": True}
    assert [r.body for r in glpi.sent("POST") if "Followup" in r.path] == [
        expected,
        expected,
    ]


async def test_bulk_delete_itil_force_purges_each_item(config, client_for, glpi):
    glpi.delete("Assistance/Ticket/5")
    glpi.delete("Assistance/Ticket/6")
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_bulk_delete_itil", {"item_ids": [5, 6], "force": True}
        )
    assert [r["purged"] for r in result.data["results"]] == [True, True]
    assert [r.param("force") for r in glpi.sent("DELETE")] == ["true", "true"]


async def test_bulk_delete_itil_without_force_trashes(config, client_for, glpi):
    glpi.delete("Assistance/Ticket/5")
    async with client_for(config) as client:
        result = await client.call_tool("glpi_bulk_delete_itil", {"item_ids": [5]})
    assert result.data["results"][0] == {
        "item_id": 5,
        "status": "ok",
        "deleted": True,
        "purged": False,
    }
    assert glpi.sent("DELETE")[0].param("force") is None


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("glpi_bulk_update_itil", {"changes": {"status": 2}}),
        ("glpi_bulk_add_itil_followup", {"content": "c"}),
        ("glpi_bulk_delete_itil", {}),
    ],
)
async def test_bulk_errors_are_reported_per_item(config, client_for, tool, args):
    # Every request is answered with HTTP 418: each item fails, the call does not.
    async with client_for(config) as client:
        result = await client.call_tool(tool, {"item_ids": [3, 4], **args})
    data = result.data
    assert data["summary"] == {
        "requested": 2,
        "succeeded": 0,
        "failed": 2,
        "unknown": 0,
        "skipped": 0,
    }
    assert "aborted" not in data
    assert [r["item_id"] for r in data["results"]] == [3, 4]
    assert all(r["status"] == "error" for r in data["results"])
    assert all("HTTP 418 from GLPI" in r["error"] for r in data["results"])


@pytest.mark.parametrize("status", [503, 429])
async def test_bulk_stops_and_skips_the_rest_on_a_glpi_wide_error(
    config, client_for, glpi, status
):
    glpi.patch("Assistance/Ticket/1", payload={"id": 1})
    glpi.patch("Assistance/Ticket/2", status=status, payload={"status": "ERROR"})
    glpi.patch("Assistance/Ticket/3", payload={"id": 3})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_bulk_update_itil", {"item_ids": [1, 2, 3], "changes": {"status": 6}}
        )
    data = result.data
    assert [(r["item_id"], r["status"]) for r in data["results"]] == [
        (1, "ok"),
        (2, "error"),
        (3, "skipped"),
    ]
    assert f"HTTP {status}" in data["results"][1]["error"]
    assert data["summary"] == {
        "requested": 3,
        "succeeded": 1,
        "failed": 1,
        "unknown": 0,
        "skipped": 1,
    }
    assert data["aborted"] is True
    assert "skipped" in data["message"]
    assert not any(r.path.endswith("/Ticket/3") for r in glpi.requests)


async def test_bulk_ambiguous_write_is_unknown_and_stops_the_batch(
    config, client_for, glpi
):
    glpi.post("Assistance/Ticket/1/Timeline/Followup", payload={"id": 10})
    glpi.post("Assistance/Ticket/3/Timeline/Followup", payload={"id": 12})

    def handler(request: httpx2.Request):
        if request.url.path.endswith("/Ticket/2/Timeline/Followup"):
            glpi.handle(request)  # recorded: the request did leave
            raise httpx2.ReadTimeout("timed out", request=request)
        return glpi.handle(request)

    glpi.transport = httpx2.MockTransport(handler)
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_bulk_add_itil_followup", {"item_ids": [1, 2, 3], "content": "c"}
        )
    data = result.data
    assert [(r["item_id"], r["status"]) for r in data["results"]] == [
        (1, "ok"),
        (2, "unknown"),
        (3, "skipped"),
    ]
    assert "MAY have been applied" in data["results"][1]["error"]
    assert data["summary"] == {
        "requested": 3,
        "succeeded": 1,
        "failed": 0,
        "unknown": 1,
        "skipped": 1,
    }
    assert data["aborted"] is True
    assert "'unknown'" in data["message"]
    assert "check them in GLPI before retrying" in data["message"]
    assert not any("/Ticket/3/" in r.path for r in glpi.requests)


async def test_bulk_deduplicates_item_ids(config, client_for, glpi):
    glpi.post("Assistance/Ticket/5/Timeline/Followup", payload={"id": 10})
    glpi.post("Assistance/Ticket/6/Timeline/Followup", payload={"id": 11})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_bulk_add_itil_followup", {"item_ids": [5, 5, 6], "content": "c"}
        )
    data = result.data
    assert len(glpi.sent("POST", "Assistance/Ticket/5/Timeline/Followup")) == 1
    assert [(r["item_id"], r["status"]) for r in data["results"]] == [
        (5, "ok"),
        (6, "ok"),
    ]
    assert data["summary"] == {
        "requested": 2,
        "succeeded": 2,
        "failed": 0,
        "unknown": 0,
        "skipped": 0,
        "duplicates_removed": 1,
    }


async def test_bulk_aborts_on_a_configuration_error(config, client_for, glpi):
    # No usable API version: every item would fail the same way.
    glpi.routes[("GET", "/api.php/")] = [(404, None, {})]
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_bulk_delete_itil", {"item_ids": [1, 2, 3]}
        )
    data = result.data
    assert [(r["item_id"], r["status"]) for r in data["results"]] == [
        (1, "error"),
        (2, "skipped"),
        (3, "skipped"),
    ]
    assert "GlpiVersionError" in data["results"][0]["error"]
    assert data["summary"] == {
        "requested": 3,
        "succeeded": 0,
        "failed": 1,
        "unknown": 0,
        "skipped": 2,
    }
    assert data["aborted"] is True
    assert glpi.sent("DELETE") == []


async def test_bulk_response_cannot_overwrite_item_id_or_status(
    config, client_for, glpi
):
    glpi.post(
        "Assistance/Ticket/5/Timeline/Followup",
        payload={"id": 10, "status": "weird", "item_id": 999},
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_bulk_add_itil_followup", {"item_ids": [5], "content": "c"}
        )
    entry = result.data["results"][0]
    assert entry["item_id"] == 5
    assert entry["status"] == "ok"
    assert entry["id"] == 10
    assert list(entry)[:2] == ["item_id", "status"]
    assert result.data["summary"]["succeeded"] == 1


async def test_bulk_followup_passes_request_type_id(config, client_for, glpi):
    glpi.post("Assistance/Ticket/5/Timeline/Followup", payload={"id": 10})
    async with client_for(config) as client:
        await client.call_tool(
            "glpi_bulk_add_itil_followup",
            {"item_ids": [5], "content": "c", "request_type_id": 3},
        )
    assert glpi.sent("POST", "Assistance/Ticket/5/Timeline/Followup")[0].body == {
        "content": "c",
        "is_private": False,
        "request_type": 3,
    }


async def test_api_error_is_a_tool_error_with_hint(config, client_for, glpi):
    glpi.get(
        "Assistance/Ticket/99",
        status=404,
        payload={"status": "ERROR_ITEM_NOT_FOUND", "title": "Not found"},
    )
    async with client_for(config) as client:
        with pytest.raises(ToolError, match=r"HTTP 404.*ERROR_ITEM_NOT_FOUND.*exist"):
            await client.call_tool("glpi_get_itil", {"item_id": 99})


async def test_bad_password_grant_explains_the_settings(config, client_for, glpi):
    glpi.routes[("POST", "/api.php/token")] = [(401, {"error": "invalid_client"}, {})]
    async with client_for(config) as client:
        with pytest.raises(ToolError, match="GLPI_CLIENT_ID"):
            await client.call_tool("glpi_whoami", {})


async def test_list_endpoints_and_describe_schema(config, client_for, glpi):
    glpi.get("doc.json", payload=OPENAPI)
    async with client_for(config) as client:
        endpoints = await client.call_tool("glpi_list_endpoints", {"prefix": "assets"})
        names = await client.call_tool("glpi_describe_schema", {})
        ticket = await client.call_tool("glpi_describe_schema", {"name": "ticket"})
        with pytest.raises(ToolError, match="No schema named 'Tick'"):
            await client.call_tool("glpi_describe_schema", {"name": "Tick"})
    paths = [e["path"] for e in endpoints.data["endpoints"]]
    assert "Assets/Computer" in paths
    assert "Assistance/Ticket" not in paths
    assert endpoints.data["endpoints"][paths.index("Assets/Computer")] == {
        "path": "Assets/Computer",
        "methods": ["GET", "POST"],
        "summary": "List computers",
    }
    assert names.data["schemas"] == ["Computer", "Ticket"]
    assert ticket.data["name"] == "Ticket"
    # Internal x-* keys are dropped.
    assert "x-itemtype" not in ticket.data["schema"]
    assert ticket.data["schema"]["properties"]["status"]["properties"]["id"] == {
        "type": "integer",
        "enum": [1, 2],
    }


async def test_list_asset_types(config, client_for, glpi):
    glpi.get("doc.json", payload=OPENAPI)
    async with client_for(config) as client:
        result = await client.call_tool("glpi_list_asset_types", {})
    assert result.data["asset_types"] == ["Computer", "Custom/Badge", "Monitor"]


async def test_search_assets_defaults_to_global(config, client_for, glpi):
    glpi.get("Assets/Global", payload=[{"id": 1, "_itemtype": "Computer"}])
    async with client_for(config) as client:
        await client.call_tool("glpi_search_assets", {"serial": "ABC 1"})
    assert glpi.sent("GET", "Assets/Global")[0].param("filter") == 'serial=="ABC 1"'


async def test_get_asset_with_infocom(config, client_for, glpi):
    glpi.get("Assets/Computer/3", payload={"id": 3, "name": "pc"})
    glpi.get("Assets/Computer/3/Infocom", payload={"warranty_duration": 36})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_get_asset",
            {"asset_type": "Computer", "asset_id": 3, "include_infocom": True},
        )
    assert result.data == {
        "id": 3,
        "name": "pc",
        "infocom": {"warranty_duration": 36},
    }


@pytest.mark.parametrize(
    "path", ["../token", "token", "Assets/Computer?x=1", "Assets/../../etc", ""]
)
async def test_generic_tools_reject_unsafe_paths(config, client_for, glpi, path):
    async with client_for(config) as client:
        with pytest.raises(ToolError, match=r"path|endpoint"):
            await client.call_tool("glpi_list_items", {"path": path})
    assert glpi.api_requests() == []


async def test_list_items_projects_fields(config, client_for, glpi):
    glpi.get(
        "Management/Contract",
        payload=[{"id": 1, "name": "c", "comment": "x"}, {"id": 2, "name": "d"}],
        headers={"Content-Range": "0-1/5"},
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_list_items",
            {"path": "Management/Contract", "fields": ["id"], "limit": 2},
        )
    assert result.data["results"] == [{"id": 1}, {"id": 2}]
    assert result.data["next_start"] == 2


async def test_get_user_by_login_with_a_dot(config, client_for, glpi):
    glpi.get("Administration/User", payload=[{"id": 8, "username": "j.doe"}])
    async with client_for(config) as client:
        result = await client.call_tool("glpi_get_user", {"username": "j.doe"})
    assert result.data["id"] == 8
    assert glpi.sent("GET", "Administration/User")[0].param("filter") == (
        "username==j.doe"
    )


async def test_get_user_refuses_an_ambiguous_login(config, client_for, glpi):
    glpi.get(
        "Administration/User",
        payload=[{"id": 8, "username": "j.doe"}, {"id": 9, "username": "j.doe"}],
    )
    async with client_for(config) as client:
        with pytest.raises(ToolError, match=r"IDs \[8, 9\]"):
            await client.call_tool("glpi_get_user", {"username": "j.doe"})


async def test_get_user_by_plain_login_uses_the_route(config, client_for, glpi):
    glpi.get("Administration/User/username/jdoe", payload={"id": 8})
    async with client_for(config) as client:
        result = await client.call_tool("glpi_get_user", {"username": "jdoe"})
    assert result.data == {"id": 8}


async def test_kb_create_files_under_categories_on_2_3(config, client_for, glpi):
    glpi.post("Knowledgebase/Article", status=201, payload={"id": 4})
    async with client_for(config) as client:
        await client.call_tool(
            "glpi_create_kb_article",
            {"name": "VPN", "content": "Steps", "filed_under": [2]},
        )
    assert glpi.sent("POST", "Knowledgebase/Article")[0].body["categories"] == [
        {"id": 2}
    ]


async def test_kb_create_files_under_parents_on_3_0(config):
    glpi = FakeGlpi(API_VERSIONS_12, version="3.0")
    glpi.post("Knowledgebase/Article", status=201, payload={"id": 4})
    glpi.get("Knowledgebase/Article", payload=[{"id": 1, "name": "Root"}])
    async with Client(build_server(config, glpi.transport)) as client:
        await client.call_tool(
            "glpi_create_kb_article",
            {"name": "VPN", "content": "Steps", "filed_under": [2]},
        )
        categories = await client.call_tool("glpi_list_kb_categories", {})
    assert glpi.sent("POST", "Knowledgebase/Article")[0].body["parents"] == [{"id": 2}]
    assert "note" in categories.data
    assert glpi.sent("GET", "Knowledgebase/Article")[0].param("filter") == (
        "parents=empty="
    )


async def test_delete_kb_article_always_purges(config, client_for, glpi):
    # GLPI has no trash for KB articles, so deletion is always a purge.
    glpi.delete("Knowledgebase/Article/4", status=200)
    async with client_for(config) as client:
        result = await client.call_tool("glpi_delete_kb_article", {"article_id": 4})
    assert glpi.sent("DELETE", "Knowledgebase/Article/4")[0].param("force") == "true"
    assert result.data == {
        "deleted": True,
        "purged": True,
        "endpoint": "Knowledgebase/Article/4",
    }


async def test_download_text_and_binary(config, client_for, glpi):
    glpi.get(
        "Management/Document/1/Download",
        content=b"log line",
        headers={"Content-Type": "text/plain; charset=utf-8"},
    )
    glpi.get(
        "Management/Document/2/Download",
        content=b"\x89PNG",
        headers={"Content-Type": "image/png"},
    )
    async with client_for(config) as client:
        text = await client.call_tool("glpi_download_document", {"document_id": 1})
        binary = await client.call_tool("glpi_download_document", {"document_id": 2})
        with pytest.raises(ToolError, match="more than max_bytes"):
            await client.call_tool(
                "glpi_download_document", {"document_id": 1, "max_bytes": 2}
            )
    assert text.data["text"] == "log line"
    assert base64.b64decode(binary.data["base64"]) == b"\x89PNG"


async def test_graphql_query(config, client_for, glpi):
    glpi.post("GraphQL", payload={"data": {"Ticket": []}})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_graphql_query", {"query": "{ Ticket { id } }"}
        )
    assert result.data == {"data": {"Ticket": []}}
    assert glpi.sent("POST", "GraphQL")[0].body == {"query": "{ Ticket { id } }"}


@pytest.mark.parametrize(
    "query",
    [
        'mutation { addTicket(name: "x") { id } }',
        'mutation AddTicket { addTicket(name: "x") { id } }',
        "subscription { ticketChanged { id } }",
        "{ Ticket { id } },mutation { addTicket { id } }",
        "query A { Ticket { id } } mutation B { addTicket { id } }",
        "# comment\nmutation { addTicket { id } }",
        '"""doc"""mutation { addTicket { id } }',
    ],
)
async def test_graphql_refuses_write_operations(config, client_for, glpi, query):
    async with client_for(config) as client:
        with pytest.raises(ToolError, match="Only GraphQL queries are allowed"):
            await client.call_tool("glpi_graphql_query", {"query": query})
    assert glpi.sent("POST", "GraphQL") == []


@pytest.mark.parametrize(
    "query",
    [
        '{ Ticket(filter: "name==mutation") { id } }',
        "{ Ticket { id } } # not a mutation",
        '{ Ticket(filter: """subscription""") { id } }',
        "{ Ticket { mutations_count } }",
    ],
)
def test_graphql_write_check_ignores_strings_comments_and_longer_names(query):
    from glpi_mcp.tools.generic import graphql_write_operation

    assert graphql_write_operation(query) is None


def test_plain_text_fields_keep_angle_brackets():
    from glpi_mcp.tools.common import html_to_text

    assert html_to_text("Owner: John <john@example.com>") == (
        "Owner: John <john@example.com>"
    )
    assert html_to_text("R&amp;D") == "R&D"
    assert html_to_text("<table><tr><td>Name</td><td>John</td></tr></table>") == (
        "Name\tJohn"
    )


def test_html_to_text_drops_style_and_script_and_keeps_br_single():
    from glpi_mcp.tools.common import html_to_text

    mail = (
        "<html><head><style>p { color: red; }</style></head>"
        "<body><p>Hello</p><script>alert(1)</script></body></html>"
    )
    assert html_to_text(mail) == "Hello"
    assert html_to_text("<p>a<br>b<br/>c</p>") == "a\nb\nc"


# ------------------------------------------------------------ GLPI errors

# (tool, arguments, request GLPI refuses, message prefix). FakeGlpi answers
# every unmocked request with HTTP 418, so each call fails on that request.
ERROR_CALLS = [
    ("glpi_whoami", {}, "GET session", "Error reading the GLPI session"),
    (
        "glpi_get_entity_tree",
        {},
        "GET Session/EntityTree",
        "Error reading the entity tree",
    ),
    ("glpi_list_endpoints", {}, "GET doc.json", "Error listing endpoints"),
    ("glpi_describe_schema", {}, "GET doc.json", "Error describing schema"),
    (
        "glpi_list_items",
        {"path": "Management/Contract"},
        "GET Management/Contract",
        "Error listing items",
    ),
    (
        "glpi_get_item",
        {"path": "Management/Contract", "item_id": 2},
        "GET Management/Contract/2",
        "Error getting item",
    ),
    (
        "glpi_create_item",
        {"path": "Management/Contract", "payload": {"name": "c"}},
        "POST Management/Contract",
        "Error creating item",
    ),
    (
        "glpi_update_item",
        {"path": "Management/Contract", "item_id": 2, "payload": {"name": "c"}},
        "PATCH Management/Contract/2",
        "Error updating item",
    ),
    (
        "glpi_delete_item",
        {"path": "Management/Contract", "item_id": 2},
        "DELETE Management/Contract/2",
        "Error deleting item",
    ),
    (
        "glpi_graphql_query",
        {"query": "{ Ticket { id } }"},
        "POST GraphQL",
        "Error running GraphQL query",
    ),
    (
        "glpi_search_itil",
        {"itil_type": "Problem"},
        "GET Assistance/Problem",
        "Error searching problems",
    ),
    (
        "glpi_itil_stats",
        {"group_by": "status"},
        "GET Assistance/Ticket",
        "Error computing ticket stats",
    ),
    (
        "glpi_get_itil",
        {"item_id": 3, "itil_type": "Change"},
        "GET Assistance/Change/3",
        "Error getting change 3",
    ),
    (
        "glpi_get_itil_timeline",
        {"item_id": 3},
        "GET Assistance/Ticket/3/Timeline",
        "Error getting the timeline of Ticket 3",
    ),
    (
        "glpi_create_itil",
        {"name": "t", "content": "c", "itil_type": "Problem"},
        "POST Assistance/Problem",
        "Error creating problem",
    ),
    (
        "glpi_update_itil",
        {"item_id": 3, "changes": {"status": 2}},
        "PATCH Assistance/Ticket/3",
        "Error updating ticket 3",
    ),
    (
        "glpi_delete_itil",
        {"item_id": 3},
        "DELETE Assistance/Ticket/3",
        "Error deleting ticket 3",
    ),
    (
        "glpi_add_itil_followup",
        {"item_id": 3, "content": "c"},
        "POST Assistance/Ticket/3/Timeline/Followup",
        "Error adding a followup to Ticket 3",
    ),
    (
        "glpi_add_itil_task",
        {"item_id": 3, "content": "c"},
        "POST Assistance/Ticket/3/Timeline/Task",
        "Error adding a task to Ticket 3",
    ),
    (
        "glpi_add_itil_solution",
        {"item_id": 3, "content": "c"},
        "POST Assistance/Ticket/3/Timeline/Solution",
        "Error adding a solution to Ticket 3",
    ),
    (
        "glpi_request_itil_validation",
        {"item_id": 3, "approver_id": 2},
        "POST Assistance/Ticket/3/Timeline/Validation",
        "Error requesting approval of Ticket 3",
    ),
    (
        "glpi_list_itil_team",
        {"item_id": 3},
        "GET Assistance/Ticket/3/TeamMember",
        "Error listing the team of Ticket 3",
    ),
    (
        "glpi_add_itil_team_member",
        {"item_id": 3, "member_type": "User", "member_id": 2, "role": "observer"},
        "POST Assistance/Ticket/3/TeamMember",
        "Error adding a team member to Ticket 3",
    ),
    (
        "glpi_remove_itil_team_member",
        {"item_id": 3, "member_type": "User", "member_id": 2, "role": "observer"},
        "DELETE Assistance/Ticket/3/TeamMember",
        "Error removing a team member from Ticket 3",
    ),
    (
        "glpi_search_projects",
        {},
        "GET Project",
        "Error searching projects",
    ),
    (
        "glpi_get_project",
        {"project_id": 3},
        "GET Project/3",
        "Error getting project 3",
    ),
    (
        "glpi_create_project",
        {"name": "p"},
        "POST Project",
        "Error creating project",
    ),
    (
        "glpi_update_project",
        {"project_id": 3, "changes": {"name": "p"}},
        "PATCH Project/3",
        "Error updating project 3",
    ),
    (
        "glpi_delete_project",
        {"project_id": 3},
        "DELETE Project/3",
        "Error deleting project 3",
    ),
    (
        "glpi_list_project_team",
        {"project_id": 3},
        "GET Project/3/TeamMember",
        "Error listing the team of project 3",
    ),
    (
        "glpi_add_project_team_member",
        {"project_id": 3, "member_type": "User", "member_id": 2},
        "POST Project/3/TeamMember",
        "Error adding a team member to project 3",
    ),
    (
        "glpi_remove_project_team_member",
        {"project_id": 3, "member_type": "User", "member_id": 2},
        "GET Project/3/TeamMember",
        "Error removing a team member from project 3",
    ),
    (
        "glpi_search_project_tasks",
        {},
        "GET Project/Task",
        "Error searching project tasks",
    ),
    (
        "glpi_get_project_task",
        {"project_task_id": 4},
        "GET Project/Task/4",
        "Error getting project task 4",
    ),
    (
        "glpi_create_project_task",
        {"project_id": 3, "name": "t"},
        "POST Project/Task",
        "Error creating project task",
    ),
    (
        "glpi_update_project_task",
        {"project_task_id": 4, "changes": {"name": "t"}},
        "PATCH Project/Task/4",
        "Error updating project task 4",
    ),
    (
        "glpi_delete_project_task",
        {"project_task_id": 4},
        "DELETE Project/Task/4",
        "Error deleting project task 4",
    ),
    (
        "glpi_list_project_task_team",
        {"project_task_id": 4},
        "GET Project/Task/4/TeamMember",
        "Error listing the team of project task 4",
    ),
    (
        "glpi_add_project_task_team_member",
        {"project_task_id": 4, "member_type": "User", "member_id": 2},
        "POST Project/Task/4/TeamMember",
        "Error adding a team member to project task 4",
    ),
    (
        "glpi_remove_project_task_team_member",
        {"project_task_id": 4, "member_type": "User", "member_id": 2},
        "GET Project/Task/4/TeamMember",
        "Error removing a team member from project task 4",
    ),
    ("glpi_list_asset_types", {}, "GET doc.json", "Error listing asset types"),
    ("glpi_search_assets", {}, "GET Assets/Global", "Error searching assets"),
    (
        "glpi_get_asset",
        {"asset_type": "Printer", "asset_id": 4},
        "GET Assets/Printer/4",
        "Error getting Printer 4",
    ),
    (
        "glpi_create_asset",
        {"asset_type": "Printer", "payload": {"name": "p"}},
        "POST Assets/Printer",
        "Error creating Printer",
    ),
    (
        "glpi_update_asset",
        {"asset_type": "Printer", "asset_id": 4, "changes": {"name": "p"}},
        "PATCH Assets/Printer/4",
        "Error updating Printer 4",
    ),
    (
        "glpi_delete_asset",
        {"asset_type": "Printer", "asset_id": 4},
        "DELETE Assets/Printer/4",
        "Error deleting Printer 4",
    ),
    (
        "glpi_search_users",
        {},
        "GET Administration/User",
        "Error searching users",
    ),
    (
        "glpi_get_user",
        {"user_id": 8},
        "GET Administration/User/8",
        "Error getting user",
    ),
    (
        "glpi_search_groups",
        {},
        "GET Administration/Group",
        "Error searching groups",
    ),
    (
        "glpi_get_group",
        {"group_id": 5},
        "GET Administration/Group/5",
        "Error getting group 5",
    ),
    (
        "glpi_search_entities",
        {},
        "GET Administration/Entity",
        "Error searching entities",
    ),
    (
        "glpi_get_entity",
        {"entity_id": 0},
        "GET Administration/Entity/0",
        "Error getting entity 0",
    ),
    (
        "glpi_list_profiles",
        {},
        "GET Administration/Profile",
        "Error listing profiles",
    ),
    (
        "glpi_search_kb_articles",
        {},
        "GET Knowledgebase/Article",
        "Error searching the knowledge base",
    ),
    (
        "glpi_get_kb_article",
        {"article_id": 6},
        "GET Knowledgebase/Article/6",
        "Error getting KB article 6",
    ),
    (
        "glpi_create_kb_article",
        {"name": "n", "content": "c"},
        "POST Knowledgebase/Article",
        "Error creating KB article",
    ),
    (
        "glpi_update_kb_article",
        {"article_id": 6, "changes": {"name": "n"}},
        "PATCH Knowledgebase/Article/6",
        "Error updating KB article 6",
    ),
    (
        "glpi_delete_kb_article",
        {"article_id": 6},
        "DELETE Knowledgebase/Article/6",
        "Error deleting KB article 6",
    ),
    (
        "glpi_list_kb_categories",
        {},
        "GET Knowledgebase/Category",
        "Error listing KB categories",
    ),
    (
        "glpi_search_documents",
        {},
        "GET Management/Document",
        "Error searching documents",
    ),
    (
        "glpi_get_document",
        {"document_id": 7},
        "GET Management/Document/7",
        "Error getting document 7",
    ),
    (
        "glpi_download_document",
        {"document_id": 7},
        "GET Management/Document/7/Download",
        "Error downloading document 7",
    ),
]


@pytest.mark.parametrize(
    ("tool", "args", "request_line", "prefix"),
    ERROR_CALLS,
    ids=[c[0] for c in ERROR_CALLS],
)
async def test_glpi_error_becomes_a_tool_error(
    config, client_for, tool, args, request_line, prefix
):
    async with client_for(config) as client:
        with pytest.raises(ToolError) as info:
            await client.call_tool(tool, args)
    assert str(info.value) == (
        f'{prefix}: HTTP 418 from GLPI ({request_line}): {{"detail": "not mocked"}}'
    )


# Bulk tools fail per item instead of raising, so ERROR_CALLS' "the call raises"
# shape does not fit; the bulk tests below cover their error paths.
BULK_TOOLS = {
    "glpi_bulk_update_itil",
    "glpi_bulk_add_itil_followup",
    "glpi_bulk_delete_itil",
}


def test_every_tool_has_an_error_case():
    # glpi_server_info only reads the version list; see the next test.
    assert {c[0] for c in ERROR_CALLS} | {"glpi_server_info"} | BULK_TOOLS == (
        READ_TOOLS | WRITE_TOOLS
    )


async def test_server_info_reports_a_glpi_without_the_api(config, client_for, glpi):
    glpi.routes[("GET", "/api.php/")] = [(404, None, {})]
    async with client_for(config) as client:
        with pytest.raises(
            ToolError, match=r"^Error reading GLPI server info: .*11\.0\.6"
        ):
            await client.call_tool("glpi_server_info", {})


# ------------------------------------------------------------ session


def test_auth_mode_names_each_mode(config):
    from glpi_mcp.tools.session import auth_mode

    assert auth_mode(config) == "password-grant (as glpi)"
    assert auth_mode(config.model_copy(update={"token_passthrough": True})) == (
        "token-passthrough (each caller's own GLPI token)"
    )
    assert auth_mode(config.model_copy(update={"oauth_login": True})) == (
        "glpi-login (each user's own GLPI account)"
    )


async def test_whoami_passes_an_unexpected_session_through(config, client_for, glpi):
    glpi.get("session", payload=["not", "an", "object"])
    glpi.get("Administration/User/Me", payload={"id": 2})
    async with client_for(config) as client:
        result = await client.call_tool("glpi_whoami", {})
    assert result.data == {"session": ["not", "an", "object"], "user": {"id": 2}}


async def test_whoami_reports_other_user_errors(config, client_for, glpi):
    glpi.get("session", payload={"user_id": 2})
    glpi.get("Administration/User/Me", status=404, payload={"status": "ERROR"})
    async with client_for(config) as client:
        with pytest.raises(ToolError, match=r"HTTP 404 .*GET Administration/User/Me"):
            await client.call_tool("glpi_whoami", {})


async def test_get_entity_tree(config, client_for, glpi):
    tree = {"id": 0, "name": "Root", "children": [{"id": 1, "name": "Paris"}]}
    glpi.get("Session/EntityTree", payload=tree)
    async with client_for(config) as client:
        result = await client.call_tool("glpi_get_entity_tree", {})
    assert result.data == {"entity_tree": tree}


# ------------------------------------------------------------ administration


async def test_search_users_matches_names_of_active_users(config, client_for, glpi):
    glpi.get(
        "Administration/User",
        payload=[{"id": 8, "username": "jdoe", "password_last_update": "x"}],
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_search_users", {"text": "do*e", "filters": {"entity.id": 1}}
        )
        await client.call_tool("glpi_search_users", {"active_only": False})
    first, second = glpi.sent("GET", "Administration/User")
    assert first.param("filter") == (
        "(username=ilike=*doe*,firstname=ilike=*doe*,realname=ilike=*doe*);"
        "is_active==1;entity.id==1"
    )
    # Only the summary properties are returned.
    assert result.data["results"] == [{"id": 8, "username": "jdoe"}]
    assert second.param("filter") is None


async def test_get_user_by_id(config, client_for, glpi):
    glpi.get("Administration/User/8", payload={"id": 8, "comment": "<p>VIP</p>"})
    async with client_for(config) as client:
        result = await client.call_tool("glpi_get_user", {"user_id": 8})
    assert result.data == {"id": 8, "comment": "VIP"}


@pytest.mark.parametrize("args", [{}, {"user_id": 8, "username": "jdoe"}])
async def test_get_user_needs_exactly_one_key(config, client_for, glpi, args):
    async with client_for(config) as client:
        with pytest.raises(ToolError, match="exactly one of 'user_id' and 'username'"):
            await client.call_tool("glpi_get_user", args)
    assert glpi.api_requests() == []


async def test_get_user_reports_an_unknown_login(config, client_for, glpi):
    glpi.get("Administration/User", payload=[])
    async with client_for(config) as client:
        with pytest.raises(ToolError, match=r"No user with login 'j\.doe'"):
            await client.call_tool("glpi_get_user", {"username": "j.doe"})


async def test_search_groups_and_entities_match_the_name(config, client_for, glpi):
    glpi.get("Administration/Group", payload=[{"id": 5, "name": "Helpdesk"}])
    glpi.get("Administration/Entity", payload=[{"id": 1, "name": "Paris"}])
    async with client_for(config) as client:
        groups = await client.call_tool(
            "glpi_search_groups", {"text": "help", "sort": "name:asc"}
        )
        entities = await client.call_tool(
            "glpi_search_entities", {"text": "par", "start": 10}
        )
    [group_request] = glpi.sent("GET", "Administration/Group")
    assert group_request.param("filter") == (
        "name=ilike=*help*,completename=ilike=*help*"
    )
    assert group_request.param("sort") == "name:asc"
    assert groups.data["results"] == [{"id": 5, "name": "Helpdesk"}]
    [entity_request] = glpi.sent("GET", "Administration/Entity")
    assert entity_request.param("filter") == (
        "name=ilike=*par*,completename=ilike=*par*"
    )
    assert entity_request.param("start") == "10"
    assert entity_request.param("limit") == "50"
    assert entities.data["start"] == 10


async def test_get_group_entity_and_list_profiles(config, client_for, glpi):
    glpi.get("Administration/Group/5", payload={"id": 5, "comment": "<b>L1</b>"})
    glpi.get("Administration/Entity/0", payload={"id": 0, "name": "Root"})
    glpi.get("Administration/Profile", payload=[{"id": 4, "name": "Super-Admin"}])
    async with client_for(config) as client:
        group = await client.call_tool("glpi_get_group", {"group_id": 5})
        entity = await client.call_tool("glpi_get_entity", {"entity_id": 0})
        profiles = await client.call_tool("glpi_list_profiles", {"limit": 5})
    assert group.data == {"id": 5, "comment": "L1"}
    assert entity.data == {"id": 0, "name": "Root"}
    assert profiles.data["results"] == [{"id": 4, "name": "Super-Admin"}]
    [request] = glpi.sent("GET", "Administration/Profile")
    assert request.param("filter") is None
    assert request.param("limit") == "5"


# ------------------------------------------------------------ assets


async def test_search_assets_of_one_type(config, client_for, glpi):
    glpi.get("Assets/Printer", payload=[{"id": 1, "name": "hp"}])
    async with client_for(config) as client:
        await client.call_tool(
            "glpi_search_assets",
            {
                "asset_type": "Printer",
                "name": "h*p",
                "otherserial": "INV-1",
                "entity_id": 0,
                "filter": "states.id==2",
            },
        )
    [request] = glpi.sent("GET", "Assets/Printer")
    assert request.param("filter") == (
        "name=ilike=*hp*;otherserial==INV-1;entity.id==0;states.id==2"
    )


async def test_get_asset_reports_infocom_errors_other_than_404(
    config, client_for, glpi
):
    glpi.get("Assets/Computer/3", payload={"id": 3})
    glpi.get("Assets/Computer/3/Infocom", status=403, payload={"status": "ERROR"})
    async with client_for(config) as client:
        with pytest.raises(
            ToolError, match=r"^Error getting Computer 3: HTTP 403 .*Infocom"
        ):
            await client.call_tool(
                "glpi_get_asset",
                {"asset_type": "Computer", "asset_id": 3, "include_infocom": True},
            )


async def test_asset_writes(config, client_for, glpi):
    glpi.post("Assets/Monitor", status=201, payload={"id": 9})
    glpi.patch("Assets/Monitor/9", payload={"id": 9})
    glpi.delete("Assets/Monitor/9", status=204)
    async with client_for(config) as client:
        created = await client.call_tool(
            "glpi_create_asset", {"asset_type": "Monitor", "payload": {"name": "m"}}
        )
        await client.call_tool(
            "glpi_update_asset",
            {"asset_type": "Monitor", "asset_id": 9, "changes": {"location": 4}},
        )
        deleted = await client.call_tool(
            "glpi_delete_asset", {"asset_type": "Monitor", "asset_id": 9}
        )
    assert created.data == {"created": True, "endpoint": "Assets/Monitor", "id": 9}
    assert glpi.sent("POST", "Assets/Monitor")[0].body == {"name": "m"}
    assert glpi.sent("PATCH", "Assets/Monitor/9")[0].body == {"location": 4}
    assert glpi.sent("DELETE", "Assets/Monitor/9")[0].param("force") is None
    assert deleted.data == {
        "deleted": True,
        "purged": False,
        "endpoint": "Assets/Monitor/9",
    }


# ------------------------------------------------------------ documents


async def test_search_and_get_documents(config, client_for, glpi):
    glpi.get("Management/Document", payload=[{"id": 7, "name": "invoice"}])
    glpi.get(
        "Management/Document/7", payload={"id": 7, "comment": "&lt;p&gt;Q1&lt;/p&gt;"}
    )
    async with client_for(config) as client:
        found = await client.call_tool(
            "glpi_search_documents", {"text": "inv", "filters": {"is_deleted": False}}
        )
        document = await client.call_tool("glpi_get_document", {"document_id": 7})
    [request] = glpi.sent("GET", "Management/Document")
    assert request.param("filter") == (
        "(name=ilike=*inv*,filename=ilike=*inv*);is_deleted==0"
    )
    assert found.data["results"] == [{"id": 7, "name": "invoice"}]
    # Entity-encoded HTML, as older GLPI versions stored it, is decoded too.
    assert document.data == {"id": 7, "comment": "Q1"}


async def test_download_text_that_is_not_utf8_is_base64(config, client_for, glpi):
    glpi.get(
        "Management/Document/1/Download",
        content=b"na\xefve",
        headers={"Content-Type": "text/plain"},
    )
    async with client_for(config) as client:
        result = await client.call_tool("glpi_download_document", {"document_id": 1})
    assert "text" not in result.data
    assert base64.b64decode(result.data["base64"]) == b"na\xefve"
    assert result.data["size"] == 5


# ------------------------------------------------------------ generic


async def test_describe_schema_summarizes_nested_properties(config, client_for, glpi):
    doc = {
        "components": {
            "schemas": {
                "Computer": {
                    "type": "object",
                    "description": "  A computer.  ",
                    "x-table": "glpi_computers",
                    "properties": {
                        "user": {"$ref": "#/components/schemas/User"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "odd": True,
                        "location": {
                            "type": "object",
                            "properties": {
                                "address": {
                                    "type": "object",
                                    "properties": {"street": {}, "city": {}},
                                }
                            },
                        },
                    },
                }
            }
        }
    }
    glpi.get("doc.json", payload=doc)
    async with client_for(config) as client:
        result = await client.call_tool("glpi_describe_schema", {"name": "computer"})
        with pytest.raises(
            ToolError, match=r"No schema named 'puter'\. Similar: Computer"
        ):
            await client.call_tool("glpi_describe_schema", {"name": "puter"})
    assert result.data == {
        "name": "Computer",
        "schema": {
            "type": "object",
            "description": "A computer.",
            "properties": {
                "user": {"$ref": "User"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "odd": True,
                "location": {
                    "type": "object",
                    # Deeper levels only list property names.
                    "properties": {
                        "address": {"type": "object", "properties": ["city", "street"]}
                    },
                },
            },
        },
    }


async def test_list_endpoints_skips_paths_without_operations(config, client_for, glpi):
    doc = {
        "paths": {
            "/Assets/Computer": {"parameters": [], "get": {"summary": " " + "x" * 200}},
            "/Assets/Monitor": {"parameters": []},
            "/Assets/Broken": "not an object",
        }
    }
    glpi.get("doc.json", payload=doc)
    async with client_for(config) as client:
        result = await client.call_tool("glpi_list_endpoints", {})
    assert result.data == {
        "count": 1,
        "endpoints": [
            {"path": "Assets/Computer", "methods": ["GET"], "summary": "x" * 160}
        ],
    }


async def test_get_item_by_path_and_id(config, client_for, glpi):
    glpi.get("Management/Contract/2", payload={"id": 2, "comment": "<p>Renew</p>"})
    glpi.get("Assistance/Ticket/5/TeamMember", payload=[{"id": 2, "type": "User"}])
    async with client_for(config) as client:
        text = await client.call_tool(
            "glpi_get_item", {"path": "Management/Contract", "item_id": 2}
        )
        raw = await client.call_tool(
            "glpi_get_item",
            {"path": "Management/Contract", "item_id": 2, "raw_html": True},
        )
        team = await client.call_tool(
            "glpi_get_item", {"path": "Assistance/Ticket/5/TeamMember"}
        )
    assert text.data == {"id": 2, "comment": "Renew"}
    assert raw.data == {"id": 2, "comment": "<p>Renew</p>"}
    # A list answer has no structured output; it arrives as JSON text.
    assert json.loads(team.content[0].text) == [{"id": 2, "type": "User"}]


async def test_list_items_passes_non_object_rows_through(config, client_for, glpi):
    glpi.get("Dropdowns/Location", payload=[3, {"id": 4, "name": "HQ"}])
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_list_items", {"path": "Dropdowns/Location", "fields": ["id"]}
        )
    assert result.data["results"] == [3, {"id": 4}]


# ------------------------------------------------------------ ITIL


async def test_search_itil_filters_by_status_priority_category_and_dates(
    config, client_for, glpi
):
    glpi.get("Assistance/Change", payload=[])
    async with client_for(config) as client:
        await client.call_tool(
            "glpi_search_itil",
            {
                "itil_type": "Change",
                "status": [1, 9],
                "priority": [5, 6],
                "category_id": 3,
                "opened_after": "2026-01-01",
                "opened_before": "2026-02-01",
            },
        )
    [request] = glpi.sent("GET", "Assistance/Change")
    assert request.param("filter") == (
        "status.id=in=(1,9);priority=in=(5,6);category.id==3;"
        "date=ge=2026-01-01;date=le=2026-02-01"
    )


async def test_create_itil_ticket_type_only_for_tickets(config, client_for, glpi):
    async with client_for(config) as client:
        with pytest.raises(ToolError, match=r"^Error creating change: .*tickets only"):
            await client.call_tool(
                "glpi_create_itil",
                {"name": "t", "content": "c", "itil_type": "Change", "ticket_type": 1},
            )
    assert glpi.api_requests() == []


async def test_update_itil_needs_a_change(config, client_for, glpi):
    async with client_for(config) as client:
        with pytest.raises(ToolError, match="at least one property"):
            await client.call_tool("glpi_update_itil", {"item_id": 1, "changes": {}})
    assert glpi.api_requests() == []


@pytest.mark.parametrize(
    ("role", "path"),
    [
        (None, "Assistance/Problem/4/TeamMember"),
        ("assigned", "Assistance/Problem/4/TeamMember/assigned"),
    ],
)
async def test_list_itil_team(config, client_for, glpi, role, path):
    members = [{"type": "User", "id": 2, "role": "assigned"}]
    glpi.get(path, payload=members)
    args = {"item_id": 4, "itil_type": "Problem"}
    if role:
        args["role"] = role
    async with client_for(config) as client:
        result = await client.call_tool("glpi_list_itil_team", args)
    assert result.data == {"team": members}
    assert len(glpi.sent("GET", path)) == 1


# ------------------------------------------------------------ projects


async def test_search_projects_builds_the_filter(config, client_for, glpi):
    glpi.get(
        "Project",
        payload=[{"id": 1, "name": "Rollout", "content": "<p>long</p>", "code": "R"}],
        headers={"Content-Range": "0-0/1"},
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_search_projects",
            {
                "text": "rollout",
                "status_id": 2,
                "type_id": 3,
                "manager_id": 7,
                "parent_project_id": 9,
                "entity_id": 0,
                "filters": {"priority": 4},
            },
        )
    [request] = glpi.sent("GET", "Project")
    assert request.param("filter") == (
        "status.id==2;type.id==3;user.id==7;parent.id==9;entity.id==0;"
        "(name=ilike=*rollout*,content=ilike=*rollout*);priority==4"
    )
    assert request.param("sort") == "date_mod:desc"
    # The summary leaves the HTML description out.
    assert result.data["results"] == [{"id": 1, "name": "Rollout", "code": "R"}]
    assert result.data["total"] == 1


async def test_get_project_converts_html(config, client_for, glpi):
    glpi.get("Project/3", payload={"id": 3, "content": "<p>Plan <b>it</b></p>"})
    async with client_for(config) as client:
        text = await client.call_tool("glpi_get_project", {"project_id": 3})
        raw = await client.call_tool(
            "glpi_get_project", {"project_id": 3, "raw_html": True}
        )
    assert text.data["content"] == "Plan it"
    assert raw.data["content"] == "<p>Plan <b>it</b></p>"


async def test_create_project(config, client_for, glpi):
    glpi.post("Project", status=201, payload={"id": 5, "href": "/Project/5"})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_create_project",
            {
                "name": "Rollout",
                "code": "R-1",
                "status_id": 2,
                "type_id": 3,
                "priority": 4,
                "percent_done": 10,
                "manager_id": 7,
                "manager_group_id": 8,
                "parent_project_id": 1,
                "entity_id": 0,
                "plan_start_date": "2026-01-01T00:00:00Z",
                "plan_end_date": "2026-02-01T00:00:00Z",
                "content": "Go",
                "extra": {"show_on_global_gantt": True},
            },
        )
    assert result.data["id"] == 5
    assert result.data["created"] is True
    [request] = glpi.sent("POST", "Project")
    assert request.body == {
        "show_on_global_gantt": True,
        "name": "Rollout",
        "code": "R-1",
        "status": 2,
        "type": 3,
        "priority": 4,
        "percent_done": 10,
        "user": 7,
        "group": 8,
        "parent": 1,
        "entity": 0,
        "plan_start_date": "2026-01-01T00:00:00Z",
        "plan_end_date": "2026-02-01T00:00:00Z",
        "content": "Go",
    }


async def test_update_and_delete_project(config, client_for, glpi):
    glpi.patch("Project/5", payload={"id": 5, "percent_done": 50})
    glpi.delete("Project/5", status=204)
    async with client_for(config) as client:
        updated = await client.call_tool(
            "glpi_update_project", {"project_id": 5, "changes": {"percent_done": 50}}
        )
        deleted = await client.call_tool(
            "glpi_delete_project", {"project_id": 5, "force": True}
        )
        with pytest.raises(ToolError, match="at least one property"):
            await client.call_tool(
                "glpi_update_project", {"project_id": 5, "changes": {}}
            )
    assert updated.data["percent_done"] == 50
    assert glpi.sent("PATCH", "Project/5")[0].body == {"percent_done": 50}
    assert glpi.sent("DELETE", "Project/5")[0].param("force") == "true"
    assert deleted.data["purged"] is True


async def test_search_project_tasks_builds_the_filter(config, client_for, glpi):
    glpi.get(
        "Project/Task",
        payload=[{"id": 2, "name": "Build", "content": "x", "is_milestone": True}],
        headers={"Content-Range": "0-0/1"},
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_search_project_tasks",
            {
                "project_id": 5,
                "parent_task_id": 1,
                "status_id": 2,
                "type_id": 3,
                "is_milestone": True,
                "text": "build",
            },
        )
    [request] = glpi.sent("GET", "Project/Task")
    assert request.param("filter") == (
        "project.id==5;parent_task.id==1;status.id==2;type.id==3;is_milestone==1;"
        "(name=ilike=*build*,content=ilike=*build*)"
    )
    assert result.data["results"] == [{"id": 2, "name": "Build", "is_milestone": True}]


async def test_get_project_task(config, client_for, glpi):
    glpi.get("Project/Task/2", payload={"id": 2, "content": "<p>Do it</p>"})
    async with client_for(config) as client:
        result = await client.call_tool("glpi_get_project_task", {"project_task_id": 2})
    assert result.data["content"] == "Do it"


async def test_create_project_task(config, client_for, glpi):
    glpi.post("Project/Task", status=201, payload={"id": 6, "href": "/Project/Task/6"})
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_create_project_task",
            {
                "project_id": 5,
                "name": "Build",
                "parent_task_id": 2,
                "status_id": 2,
                "type_id": 3,
                "percent_done": 20,
                "auto_percent_done": False,
                "auto_status": True,
                "is_milestone": True,
                "plan_start_date": "2026-01-05T00:00:00Z",
                "plan_end_date": "2026-01-09T00:00:00Z",
                "content": "Do it",
                "extra": {"is_recursive": True},
            },
        )
    assert result.data["id"] == 6
    [request] = glpi.sent("POST", "Project/Task")
    assert request.body == {
        "is_recursive": True,
        "name": "Build",
        "project": 5,
        "parent_task": 2,
        "status": 2,
        "type": 3,
        "percent_done": 20,
        "auto_percent_done": False,
        "auto_status": True,
        "is_milestone": True,
        "plan_start_date": "2026-01-05T00:00:00Z",
        "plan_end_date": "2026-01-09T00:00:00Z",
        "content": "Do it",
    }


async def test_update_and_delete_project_task(config, client_for, glpi):
    glpi.patch("Project/Task/6", payload={"id": 6, "is_milestone": True})
    glpi.delete("Project/Task/6", status=204)
    async with client_for(config) as client:
        await client.call_tool(
            "glpi_update_project_task",
            {"project_task_id": 6, "changes": {"is_milestone": True}},
        )
        deleted = await client.call_tool(
            "glpi_delete_project_task", {"project_task_id": 6}
        )
        with pytest.raises(ToolError, match="at least one property"):
            await client.call_tool(
                "glpi_update_project_task", {"project_task_id": 6, "changes": {}}
            )
    assert glpi.sent("PATCH", "Project/Task/6")[0].body == {"is_milestone": True}
    assert glpi.sent("DELETE", "Project/Task/6")[0].param("force") is None
    assert deleted.data["purged"] is False


@pytest.mark.parametrize(
    ("kind", "key", "base"),
    [
        ("project", "project_id", "Project/3/TeamMember"),
        ("project_task", "project_task_id", "Project/Task/4/TeamMember"),
    ],
)
async def test_project_team_member_list_add_and_remove(
    config, client_for, glpi, kind, key, base
):
    team = [
        {"id": 11, "itemtype": "User", "items_id": 2},
        {"id": 12, "itemtype": "Group", "items_id": 2},
    ]
    glpi.get(base, payload=team)
    glpi.post(base, status=201, payload={"id": 13, "href": "/"})
    glpi.delete(f"{base}/12", status=204)
    args = {key: 3 if kind == "project" else 4}
    member = {"member_type": "Group", "member_id": 2}
    async with client_for(config) as client:
        listed = await client.call_tool(f"glpi_list_{kind}_team", args)
        added = await client.call_tool(f"glpi_add_{kind}_team_member", args | member)
        removed = await client.call_tool(
            f"glpi_remove_{kind}_team_member", args | member
        )
        with pytest.raises(ToolError, match="Contact 2 is not in this team"):
            await client.call_tool(
                f"glpi_remove_{kind}_team_member",
                args | {"member_type": "Contact", "member_id": 2},
            )
    assert listed.data == {"team": team}
    assert added.data["id"] == 13
    assert glpi.sent("POST", base)[0].body == {"itemtype": "Group", "items_id": 2}
    # GLPI deletes the team row by its own ID, found by listing the team.
    assert len(glpi.sent("DELETE", f"{base}/12")) == 1
    assert removed.data == {
        "removed": True,
        "member_type": "Group",
        "member_id": 2,
        "team_member_id": 12,
    }


# ------------------------------------------------------------ knowledge base


async def test_search_kb_articles(config, client_for, glpi):
    glpi.get(
        "Knowledgebase/Article",
        payload=[{"id": 1, "name": "VPN", "answer": "<p>long</p>", "is_faq": True}],
    )
    async with client_for(config) as client:
        result = await client.call_tool(
            "glpi_search_kb_articles",
            {"text": "vpn", "faq_only": True, "filter": "date_mod=ge=2026-01-01"},
        )
    [request] = glpi.sent("GET", "Knowledgebase/Article")
    assert request.param("filter") == (
        "(name=ilike=*vpn*,content=ilike=*vpn*);is_faq==1;date_mod=ge=2026-01-01"
    )
    assert result.data["results"] == [{"id": 1, "name": "VPN", "is_faq": True}]


async def test_get_kb_article_as_text_or_html(config, client_for, glpi):
    glpi.get("Knowledgebase/Article/6", payload={"id": 6, "answer": "<p>Steps</p>"})
    async with client_for(config) as client:
        text = await client.call_tool("glpi_get_kb_article", {"article_id": 6})
        raw = await client.call_tool(
            "glpi_get_kb_article", {"article_id": 6, "raw_html": True}
        )
    assert text.data == {"id": 6, "answer": "Steps"}
    assert raw.data == {"id": 6, "answer": "<p>Steps</p>"}


async def test_kb_create_in_an_entity(config, client_for, glpi):
    glpi.post("Knowledgebase/Article", status=201, payload={"id": 4})
    async with client_for(config) as client:
        await client.call_tool(
            "glpi_create_kb_article",
            {"name": "VPN", "content": "Steps", "is_faq": True, "entity_id": 0},
        )
    assert glpi.sent("POST", "Knowledgebase/Article")[0].body == {
        "name": "VPN",
        "content": "Steps",
        "is_faq": True,
        "entity": 0,
    }


async def test_list_kb_categories_on_2_3(config, client_for, glpi):
    glpi.get(
        "Knowledgebase/Category",
        payload=[{"id": 2, "name": "Network", "comment": "<p>LAN</p>"}],
    )
    async with client_for(config) as client:
        result = await client.call_tool("glpi_list_kb_categories", {"limit": 10})
    [request] = glpi.sent("GET", "Knowledgebase/Category")
    assert request.param("limit") == "10"
    assert result.data["endpoint"] == "Knowledgebase/Category"
    assert result.data["results"] == [{"id": 2, "name": "Network", "comment": "LAN"}]
    assert "note" not in result.data


@pytest.mark.parametrize("value", [None, 5, "Plain text, no markup", ""])
def test_html_to_text_passes_values_without_markup_through(value):
    assert html_to_text(value) == value

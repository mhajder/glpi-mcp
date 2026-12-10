"""DRY_RUN_MODE: write tools describe the request and never send it."""

import pytest

WRITE_CALLS = [
    (
        "glpi_create_item",
        {"path": "Management/Contract", "payload": {"name": "c"}},
        "POST",
        "Management/Contract",
    ),
    (
        "glpi_update_item",
        {"path": "Assets/Computer", "item_id": 3, "payload": {"name": "pc"}},
        "PATCH",
        "Assets/Computer/3",
    ),
    (
        "glpi_delete_item",
        {"path": "Assets/Computer", "item_id": 3, "force": True},
        "DELETE",
        "Assets/Computer/3",
    ),
    (
        "glpi_create_itil",
        {"name": "t", "content": "c"},
        "POST",
        "Assistance/Ticket",
    ),
    (
        "glpi_update_itil",
        {"item_id": 1, "changes": {"status": 2}},
        "PATCH",
        "Assistance/Ticket/1",
    ),
    ("glpi_delete_itil", {"item_id": 1}, "DELETE", "Assistance/Ticket/1"),
    (
        "glpi_add_itil_followup",
        {"item_id": 1, "content": "c"},
        "POST",
        "Assistance/Ticket/1/Timeline/Followup",
    ),
    (
        "glpi_add_itil_task",
        {"item_id": 1, "content": "c"},
        "POST",
        "Assistance/Ticket/1/Timeline/Task",
    ),
    (
        "glpi_add_itil_solution",
        {"item_id": 1, "content": "c"},
        "POST",
        "Assistance/Ticket/1/Timeline/Solution",
    ),
    (
        "glpi_request_itil_validation",
        {"item_id": 1, "approver_id": 2},
        "POST",
        "Assistance/Ticket/1/Timeline/Validation",
    ),
    (
        "glpi_add_itil_team_member",
        {"item_id": 1, "member_type": "User", "member_id": 2, "role": "assigned"},
        "POST",
        "Assistance/Ticket/1/TeamMember",
    ),
    (
        "glpi_remove_itil_team_member",
        {"item_id": 1, "member_type": "User", "member_id": 2, "role": "assigned"},
        "DELETE",
        "Assistance/Ticket/1/TeamMember",
    ),
    (
        "glpi_create_project",
        {"name": "p", "manager_id": 2},
        "POST",
        "Project",
    ),
    (
        "glpi_update_project",
        {"project_id": 1, "changes": {"percent_done": 5}},
        "PATCH",
        "Project/1",
    ),
    ("glpi_delete_project", {"project_id": 1}, "DELETE", "Project/1"),
    (
        "glpi_add_project_team_member",
        {"project_id": 1, "member_type": "Contact", "member_id": 2},
        "POST",
        "Project/1/TeamMember",
    ),
    (
        "glpi_remove_project_team_member",
        {"project_id": 1, "member_type": "Contact", "member_id": 2},
        "DELETE",
        "Project/1/TeamMember/{team_member_id}",
    ),
    (
        "glpi_create_project_task",
        {"project_id": 1, "name": "t"},
        "POST",
        "Project/Task",
    ),
    (
        "glpi_update_project_task",
        {"project_task_id": 2, "changes": {"is_milestone": True}},
        "PATCH",
        "Project/Task/2",
    ),
    ("glpi_delete_project_task", {"project_task_id": 2}, "DELETE", "Project/Task/2"),
    (
        "glpi_add_project_task_team_member",
        {"project_task_id": 2, "member_type": "Group", "member_id": 2},
        "POST",
        "Project/Task/2/TeamMember",
    ),
    (
        "glpi_remove_project_task_team_member",
        {"project_task_id": 2, "member_type": "Group", "member_id": 2},
        "DELETE",
        "Project/Task/2/TeamMember/{team_member_id}",
    ),
    (
        "glpi_create_asset",
        {"asset_type": "Monitor", "payload": {"name": "m"}},
        "POST",
        "Assets/Monitor",
    ),
    (
        "glpi_update_asset",
        {"asset_type": "Monitor", "asset_id": 4, "changes": {"name": "m"}},
        "PATCH",
        "Assets/Monitor/4",
    ),
    (
        "glpi_delete_asset",
        {"asset_type": "Monitor", "asset_id": 4},
        "DELETE",
        "Assets/Monitor/4",
    ),
    (
        "glpi_create_kb_article",
        {"name": "n", "content": "c"},
        "POST",
        "Knowledgebase/Article",
    ),
    (
        "glpi_update_kb_article",
        {"article_id": 5, "changes": {"name": "n"}},
        "PATCH",
        "Knowledgebase/Article/5",
    ),
    (
        "glpi_delete_kb_article",
        {"article_id": 5},
        "DELETE",
        "Knowledgebase/Article/5",
    ),
]


@pytest.mark.parametrize(
    ("tool", "args", "method", "endpoint"),
    WRITE_CALLS,
    ids=[c[0] for c in WRITE_CALLS],
)
async def test_dry_run_sends_nothing(
    config, client_for, glpi, tool, args, method, endpoint
):
    dry = config.model_copy(update={"dry_run_mode": True})
    async with client_for(dry) as client:
        result = await client.call_tool(tool, args)
    assert result.data["dry_run"] is True
    assert result.data["method"] == method
    assert result.data["endpoint"] == endpoint
    assert all(r.method == "GET" for r in glpi.requests)


# Bulk tools answer with one preview per item instead of a single request.
BULK_WRITE_CALLS = [
    (
        "glpi_bulk_update_itil",
        {"item_ids": [1, 2], "changes": {"status": 6}},
        "bulk_update_ticket",
        [
            {
                "item_id": i,
                "method": "PATCH",
                "endpoint": f"Assistance/Ticket/{i}",
                "payload": {"status": 6},
            }
            for i in (1, 2)
        ],
    ),
    (
        "glpi_bulk_add_itil_followup",
        {"item_ids": [1, 2], "content": "c", "itil_type": "Problem"},
        "bulk_add_followup_problem",
        [
            {
                "item_id": i,
                "method": "POST",
                "endpoint": f"Assistance/Problem/{i}/Timeline/Followup",
                "payload": {"content": "c", "is_private": False},
            }
            for i in (1, 2)
        ],
    ),
    (
        "glpi_bulk_delete_itil",
        {"item_ids": [1, 2], "force": True},
        "bulk_delete_ticket",
        [
            {
                "item_id": i,
                "method": "DELETE",
                "endpoint": f"Assistance/Ticket/{i}",
                "params": {"force": "true"},
            }
            for i in (1, 2)
        ],
    ),
]


@pytest.mark.parametrize(
    ("tool", "args", "action", "results"),
    BULK_WRITE_CALLS,
    ids=[c[0] for c in BULK_WRITE_CALLS],
)
async def test_bulk_dry_run_previews_every_item_and_sends_nothing(
    config, client_for, glpi, tool, args, action, results
):
    dry = config.model_copy(update={"dry_run_mode": True})
    async with client_for(dry) as client:
        result = await client.call_tool(tool, args)
    assert result.data["dry_run"] is True
    assert result.data["action"] == action
    assert result.data["results"] == results
    assert result.data["summary"] == {"requested": 2}
    # No connection at all, not even the token grant.
    assert glpi.requests == []


async def test_bulk_dry_run_deduplicates_item_ids(config, client_for, glpi):
    dry = config.model_copy(update={"dry_run_mode": True})
    async with client_for(dry) as client:
        result = await client.call_tool(
            "glpi_bulk_add_itil_followup",
            {"item_ids": [5, 5, 6], "content": "c", "request_type_id": 3},
        )
    data = result.data
    assert [r["item_id"] for r in data["results"]] == [5, 6]
    assert all(r["payload"]["request_type"] == 3 for r in data["results"])
    assert data["summary"] == {"requested": 2, "duplicates_removed": 1}
    assert glpi.requests == []


def test_every_write_tool_is_covered():
    from tests.test_tools import WRITE_TOOLS

    assert {c[0] for c in WRITE_CALLS} | {c[0] for c in BULK_WRITE_CALLS} == WRITE_TOOLS

"""
Projects: search, read and write projects and project tasks, and their teams.

Confirmed against GLPI 11.0.8 (API 2.3) and GLPI 12.0.3 (API 2.3 and 3.0):

* Paths are flat collections, like the rest of the High-Level API: ``Project``
  and ``Project/Task``, each with ``/{id}``. A task's project is the property
  ``project``; ``Project/{id}/Task`` also lists or creates a project's tasks.
* Teams are sub-resources: ``Project/{id}/TeamMember`` and
  ``Project/Task/{id}/TeamMember``. A member is ``{"itemtype": ..., "items_id":
  ...}`` with itemtype User, Group, Supplier or Contact and no role. DELETE
  takes the ID of the team *row* (the ``id`` that GET lists), not the member's
  own ID, so removing a member looks that row up first.
* GLPI's property names differ from the legacy API's: a project's ``status`` is
  its ProjectState (not ``state``), ``user`` is its manager and ``group`` its
  manager group, ``parent`` is the parent project; a task has ``project``,
  ``parent_task``, ``status``, ``type``, ``is_milestone`` and ``auto_status``.
  Dates are ``plan_start_date``, ``plan_end_date``, ``real_start_date`` and
  ``real_end_date``. Status/type objects read back as ``{"id", "name"}``.
* ``priority`` is documented as 1-6 but GLPI does not enforce it. With
  ``auto_percent_done`` GLPI computes ``percent_done`` itself and ignores a
  value that is written.
* ProjectState has no dropdown endpoint, so states are plain IDs (GLPI ships
  1 New, 2 Processing, 3 Closed). ProjectType and ProjectTaskType are under
  ``Dropdowns/``.
* Deleting moves an item to the trash, where searches still list it with
  ``is_deleted`` true.
* 2.3 and 3.0 differ only in nested user objects, which carry ``name`` in 2.3
  and ``username`` in 3.0 (the manager in ``user``).
"""

from typing import Annotated
from typing import Any
from typing import Literal

import httpx2
from fastmcp import Context
from pydantic import Field

from glpi_mcp.glpi_client import GlpiClient
from glpi_mcp.models import GlpiConfig
from glpi_mcp.rsql import combine
from glpi_mcp.tools import common
from glpi_mcp.tools.common import CREATE_ANNOTATIONS
from glpi_mcp.tools.common import DELETE_ANNOTATIONS
from glpi_mcp.tools.common import READ_ANNOTATIONS
from glpi_mcp.tools.common import READ_ONLY_TAG
from glpi_mcp.tools.common import UPDATE_ANNOTATIONS
from glpi_mcp.tools.common import FieldsArg
from glpi_mcp.tools.common import FilterArg
from glpi_mcp.tools.common import FiltersArg
from glpi_mcp.tools.common import ForceArg
from glpi_mcp.tools.common import LimitArg
from glpi_mcp.tools.common import SortArg
from glpi_mcp.tools.common import StartArg
from glpi_mcp.tools.common import any_of
from glpi_mcp.tools.common import delete
from glpi_mcp.tools.common import dry_run_result
from glpi_mcp.tools.common import plain_text
from glpi_mcp.tools.common import query_filter
from glpi_mcp.tools.common import search
from glpi_mcp.tools.errors import fail

PROJECTS = "Project"
TASKS = "Project/Task"

# Properties returned by the search tools unless the caller asks for others;
# full items carry the HTML description and cost many more tokens.
PROJECT_SUMMARY_FIELDS = [
    "id",
    "name",
    "code",
    "status",
    "type",
    "priority",
    "percent_done",
    "user",
    "parent",
    "entity",
    "plan_start_date",
    "plan_end_date",
    "is_deleted",
]
TASK_SUMMARY_FIELDS = [
    "id",
    "name",
    "project",
    "parent_task",
    "status",
    "type",
    "percent_done",
    "is_milestone",
    "plan_start_date",
    "plan_end_date",
    "is_deleted",
]

ProjectIdArg = Annotated[int, Field(description="Project ID.", ge=1)]
TaskIdArg = Annotated[int, Field(description="Project task ID.", ge=1)]
OptionalIdArg = Annotated[int | None, Field(default=None, ge=0)]
RawHtmlArg = Annotated[
    bool,
    Field(
        default=False,
        description="Keep descriptions as HTML instead of converting them to plain "
        "text.",
    ),
]
TextArg = Annotated[
    str | None,
    Field(
        default=None,
        description="Words to find in the name or description (case-insensitive).",
    ),
]
StatusIdArg = Annotated[
    int | None,
    Field(
        default=None,
        ge=0,
        description="Project state ID; GLPI ships 1 New, 2 Processing, 3 Closed.",
    ),
]
PercentArg = Annotated[
    int | None,
    Field(
        default=None,
        ge=0,
        le=100,
        description="Percent done, 0-100. GLPI ignores it while auto_percent_done "
        "is on and computes it from the sub-items instead.",
    ),
]
AutoPercentArg = Annotated[
    bool | None,
    Field(
        default=None,
        description="Let GLPI compute percent_done from the sub-projects or sub-tasks.",
    ),
]
DateArg = Annotated[
    str | None,
    Field(default=None, description="Date/time, e.g. '2026-02-01T09:00:00Z'."),
]
ContentArg = Annotated[
    str | None, Field(default=None, description="Description; plain text or HTML.")
]
MemberTypeArg = Annotated[
    Literal["User", "Group", "Supplier", "Contact"],
    Field(description="Kind of team member."),
]
MemberIdArg = Annotated[
    int, Field(ge=1, description="User, group, supplier or contact ID.")
]


ProjectExtraArg = Annotated[
    dict[str, Any] | None,
    Field(
        default=None,
        description="More properties as named in the schema (glpi_describe_schema "
        "'Project'), merged into the request.",
    ),
]
TaskExtraArg = Annotated[
    dict[str, Any] | None,
    Field(
        default=None,
        description="More properties as named in the schema (glpi_describe_schema "
        "'ProjectTask'), merged into the request.",
    ),
]


def _set(payload: dict[str, Any], key: str, value: Any) -> None:
    """Add ``key`` to a request body unless no value was given."""
    if value is not None:
        payload[key] = value


def register_project_tools(
    mcp, config: GlpiConfig, transport: httpx2.AsyncBaseTransport | None = None
):
    """Register project, project task and team tools with the MCP server"""

    def project_path(project_id: int | None = None, *rest: str) -> str:
        return "/".join([PROJECTS, *([str(project_id)] if project_id else []), *rest])

    def task_path(task_id: int | None = None, *rest: str) -> str:
        return "/".join([TASKS, *([str(task_id)] if task_id else []), *rest])

    async def write(
        method: str, endpoint: str, payload: Any, action: str, **extra: Any
    ) -> Any:
        return await common.write(
            config, transport, method, endpoint, payload, action, **extra
        )

    async def remove_member(
        team: str, member_type: str, member_id: int
    ) -> dict[str, Any]:
        """Remove a member from the team at ``team`` (…/TeamMember).

        GLPI deletes a team row by its own ID, so the row is looked up first.
        """
        payload = {"itemtype": member_type, "items_id": member_id}
        if config.dry_run_mode:
            return dry_run_result(
                "remove team member",
                "DELETE",
                f"{team}/{{team_member_id}}",
                payload,
                note="The team row ID is looked up when the request is sent.",
            )
        async with GlpiClient(config, transport=transport) as glpi:
            rows = await glpi.get(team)
            row = next(
                (
                    row
                    for row in (rows if isinstance(rows, list) else [])
                    if isinstance(row, dict)
                    and row.get("itemtype") == member_type
                    and row.get("items_id") == member_id
                ),
                None,
            )
            if row is None:
                raise ValueError(f"{member_type} {member_id} is not in this team.")
            await glpi.delete(f"{team}/{row['id']}")
        return {
            "removed": True,
            "member_type": member_type,
            "member_id": member_id,
            "team_member_id": row["id"],
        }

    # ------------------------------------------------------------- projects

    @mcp.tool(
        tags={"glpi", "projects", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_search_projects(
        ctx: Context,
        text: TextArg = None,
        status_id: StatusIdArg = None,
        type_id: OptionalIdArg = None,
        manager_id: Annotated[
            int | None,
            Field(default=None, ge=1, description="User ID of the project manager."),
        ] = None,
        parent_project_id: Annotated[
            int | None,
            Field(
                default=None,
                ge=1,
                description="Only the sub-projects of this project.",
            ),
        ] = None,
        entity_id: OptionalIdArg = None,
        filters: FiltersArg = None,
        filter: FilterArg = None,
        sort: SortArg = "date_mod:desc",
        fields: FieldsArg = None,
        start: StartArg = 0,
        limit: LimitArg = 20,
    ) -> dict:
        """Search projects.

        Returns a compact summary of each project (ID, name, code, status,
        type, priority, progress, manager, dates) unless 'fields' asks for
        other properties; use glpi_get_project for the description and team.
        Projects in the trash are listed too, with is_deleted true.
        """
        try:
            clauses: dict[str, Any] = {}
            if status_id is not None:
                clauses["status.id"] = status_id
            if type_id is not None:
                clauses["type.id"] = type_id
            if manager_id is not None:
                clauses["user.id"] = manager_id
            if parent_project_id is not None:
                clauses["parent.id"] = parent_project_id
            if entity_id is not None:
                clauses["entity.id"] = entity_id
            rsql = combine(
                [
                    query_filter(clauses, None),
                    any_of(("name", "content"), text),
                    query_filter(filters, filter),
                ]
            )
            return await search(
                config,
                transport,
                PROJECTS,
                rsql,
                sort=sort,
                start=start,
                limit=limit,
                fields=fields or PROJECT_SUMMARY_FIELDS,
            )
        except Exception as e:
            await fail(ctx, "Error searching projects", e)

    @mcp.tool(
        tags={"glpi", "projects", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_get_project(
        ctx: Context,
        project_id: ProjectIdArg,
        raw_html: RawHtmlArg = False,
    ) -> Any:
        """Get a project with its description, tasks and team."""
        try:
            async with GlpiClient(config, transport=transport) as glpi:
                item = await glpi.get(project_path(project_id))
            return item if raw_html else plain_text(item)
        except Exception as e:
            await fail(ctx, f"Error getting project {project_id}", e)

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_create_project(
        ctx: Context,
        name: Annotated[str, Field(description="Project name.", min_length=1)],
        code: Annotated[
            str | None, Field(default=None, description="Project code.")
        ] = None,
        status_id: StatusIdArg = None,
        type_id: OptionalIdArg = None,
        priority: Annotated[
            int | None,
            Field(default=None, ge=1, le=6, description="1 (very low) to 6 (major)."),
        ] = None,
        percent_done: PercentArg = None,
        auto_percent_done: AutoPercentArg = None,
        manager_id: Annotated[
            int | None,
            Field(default=None, ge=1, description="User ID of the project manager."),
        ] = None,
        manager_group_id: Annotated[
            int | None,
            Field(default=None, ge=1, description="Group ID of the manager group."),
        ] = None,
        parent_project_id: Annotated[
            int | None,
            Field(
                default=None, ge=1, description="Make this a sub-project of a project."
            ),
        ] = None,
        entity_id: OptionalIdArg = None,
        plan_start_date: DateArg = None,
        plan_end_date: DateArg = None,
        content: ContentArg = None,
        extra: ProjectExtraArg = None,
    ) -> Any:
        """Create a project.

        The new project is created in the current entity unless 'entity_id' is
        given. Add team members afterwards with glpi_add_project_team_member
        and tasks with glpi_create_project_task.
        """
        try:
            payload: dict[str, Any] = {**(extra or {}), "name": name}
            _set(payload, "code", code)
            _set(payload, "status", status_id)
            _set(payload, "type", type_id)
            _set(payload, "priority", priority)
            _set(payload, "percent_done", percent_done)
            _set(payload, "auto_percent_done", auto_percent_done)
            _set(payload, "user", manager_id)
            _set(payload, "group", manager_group_id)
            _set(payload, "parent", parent_project_id)
            _set(payload, "entity", entity_id)
            _set(payload, "plan_start_date", plan_start_date)
            _set(payload, "plan_end_date", plan_end_date)
            _set(payload, "content", content)
            return await write("POST", project_path(), payload, "create")
        except Exception as e:
            await fail(ctx, "Error creating project", e)

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=UPDATE_ANNOTATIONS,
    )
    async def glpi_update_project(
        ctx: Context,
        project_id: ProjectIdArg,
        changes: Annotated[
            dict[str, Any],
            Field(
                description="Properties to change, e.g. {'status': 2, 'priority': "
                "4, 'percent_done': 50, 'user': 7, 'plan_end_date': "
                "'2026-06-30T00:00:00Z'}. See glpi_describe_schema 'Project'.",
            ),
        ],
    ) -> Any:
        """Update a project; only the given properties change.

        percent_done is computed by GLPI, and ignored here, while the project
        has auto_percent_done on.
        """
        try:
            if not changes:
                raise ValueError("Give at least one property to change.")
            return await write("PATCH", project_path(project_id), changes, "update")
        except Exception as e:
            await fail(ctx, f"Error updating project {project_id}", e)

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=DELETE_ANNOTATIONS,
    )
    async def glpi_delete_project(
        ctx: Context,
        project_id: ProjectIdArg,
        force: ForceArg = False,
    ) -> Any:
        """Delete a project: to the trash, or purged with force."""
        try:
            return await delete(config, transport, project_path(project_id), force)
        except Exception as e:
            await fail(ctx, f"Error deleting project {project_id}", e)

    # -------------------------------------------------------- project tasks

    @mcp.tool(
        tags={"glpi", "projects", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_search_project_tasks(
        ctx: Context,
        text: TextArg = None,
        project_id: Annotated[
            int | None,
            Field(default=None, ge=1, description="Only the tasks of this project."),
        ] = None,
        parent_task_id: Annotated[
            int | None,
            Field(default=None, ge=1, description="Only the sub-tasks of this task."),
        ] = None,
        status_id: StatusIdArg = None,
        type_id: OptionalIdArg = None,
        is_milestone: Annotated[
            bool | None,
            Field(default=None, description="Only milestones, or only other tasks."),
        ] = None,
        entity_id: OptionalIdArg = None,
        filters: FiltersArg = None,
        filter: FilterArg = None,
        sort: SortArg = "date_mod:desc",
        fields: FieldsArg = None,
        start: StartArg = 0,
        limit: LimitArg = 20,
    ) -> dict:
        """Search project tasks.

        Returns a compact summary of each task (ID, name, project, parent
        task, status, type, progress, dates) unless 'fields' asks for other
        properties; use glpi_get_project_task for the description and team.
        Tasks in the trash are listed too, with is_deleted true.
        """
        try:
            clauses: dict[str, Any] = {}
            if project_id is not None:
                clauses["project.id"] = project_id
            if parent_task_id is not None:
                clauses["parent_task.id"] = parent_task_id
            if status_id is not None:
                clauses["status.id"] = status_id
            if type_id is not None:
                clauses["type.id"] = type_id
            if is_milestone is not None:
                clauses["is_milestone"] = is_milestone
            if entity_id is not None:
                clauses["entity.id"] = entity_id
            rsql = combine(
                [
                    query_filter(clauses, None),
                    any_of(("name", "content"), text),
                    query_filter(filters, filter),
                ]
            )
            return await search(
                config,
                transport,
                TASKS,
                rsql,
                sort=sort,
                start=start,
                limit=limit,
                fields=fields or TASK_SUMMARY_FIELDS,
            )
        except Exception as e:
            await fail(ctx, "Error searching project tasks", e)

    @mcp.tool(
        tags={"glpi", "projects", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_get_project_task(
        ctx: Context,
        project_task_id: TaskIdArg,
        raw_html: RawHtmlArg = False,
    ) -> Any:
        """Get a project task with its description and team."""
        try:
            async with GlpiClient(config, transport=transport) as glpi:
                item = await glpi.get(task_path(project_task_id))
            return item if raw_html else plain_text(item)
        except Exception as e:
            await fail(ctx, f"Error getting project task {project_task_id}", e)

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_create_project_task(
        ctx: Context,
        project_id: ProjectIdArg,
        name: Annotated[str, Field(description="Task name.", min_length=1)],
        parent_task_id: Annotated[
            int | None,
            Field(default=None, ge=1, description="Make this a sub-task of a task."),
        ] = None,
        status_id: StatusIdArg = None,
        type_id: OptionalIdArg = None,
        percent_done: PercentArg = None,
        auto_percent_done: AutoPercentArg = None,
        auto_status: Annotated[
            bool | None,
            Field(
                default=None,
                description="Let GLPI derive the task's state from its progress.",
            ),
        ] = None,
        is_milestone: Annotated[
            bool | None,
            Field(default=None, description="Mark the task as a milestone."),
        ] = None,
        plan_start_date: DateArg = None,
        plan_end_date: DateArg = None,
        content: ContentArg = None,
        extra: TaskExtraArg = None,
    ) -> Any:
        """Create a task in a project.

        The task takes the project's entity. Add team members afterwards with
        glpi_add_project_task_team_member.
        """
        try:
            payload: dict[str, Any] = {
                **(extra or {}),
                "name": name,
                "project": project_id,
            }
            _set(payload, "parent_task", parent_task_id)
            _set(payload, "status", status_id)
            _set(payload, "type", type_id)
            _set(payload, "percent_done", percent_done)
            _set(payload, "auto_percent_done", auto_percent_done)
            _set(payload, "auto_status", auto_status)
            _set(payload, "is_milestone", is_milestone)
            _set(payload, "plan_start_date", plan_start_date)
            _set(payload, "plan_end_date", plan_end_date)
            _set(payload, "content", content)
            return await write("POST", task_path(), payload, "create")
        except Exception as e:
            await fail(ctx, "Error creating project task", e)

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=UPDATE_ANNOTATIONS,
    )
    async def glpi_update_project_task(
        ctx: Context,
        project_task_id: TaskIdArg,
        changes: Annotated[
            dict[str, Any],
            Field(
                description="Properties to change, e.g. {'status': 2, "
                "'percent_done': 50, 'is_milestone': true, 'name': 'New name'}. "
                "See glpi_describe_schema 'ProjectTask'.",
            ),
        ],
    ) -> Any:
        """Update a project task; only the given properties change.

        percent_done is computed by GLPI, and ignored here, while the task has
        auto_percent_done on.
        """
        try:
            if not changes:
                raise ValueError("Give at least one property to change.")
            return await write("PATCH", task_path(project_task_id), changes, "update")
        except Exception as e:
            await fail(ctx, f"Error updating project task {project_task_id}", e)

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=DELETE_ANNOTATIONS,
    )
    async def glpi_delete_project_task(
        ctx: Context,
        project_task_id: TaskIdArg,
        force: ForceArg = False,
    ) -> Any:
        """Delete a project task: to the trash, or purged with force."""
        try:
            return await delete(config, transport, task_path(project_task_id), force)
        except Exception as e:
            await fail(ctx, f"Error deleting project task {project_task_id}", e)

    # ----------------------------------------------------------------- teams

    @mcp.tool(
        tags={"glpi", "projects", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_list_project_team(ctx: Context, project_id: ProjectIdArg) -> Any:
        """List the members (users, groups, suppliers, contacts) of a project."""
        try:
            async with GlpiClient(config, transport=transport) as glpi:
                return {"team": await glpi.get(project_path(project_id, "TeamMember"))}
        except Exception as e:
            await fail(ctx, f"Error listing the team of project {project_id}", e)

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_add_project_team_member(
        ctx: Context,
        project_id: ProjectIdArg,
        member_type: MemberTypeArg,
        member_id: MemberIdArg,
    ) -> Any:
        """Add a user, group, supplier or contact to a project's team.

        Project teams have no roles; adding the same member twice is an error.
        """
        try:
            payload = {"itemtype": member_type, "items_id": member_id}
            endpoint = project_path(project_id, "TeamMember")
            return await write("POST", endpoint, payload, "add team member")
        except Exception as e:
            await fail(ctx, f"Error adding a team member to project {project_id}", e)

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=DELETE_ANNOTATIONS,
    )
    async def glpi_remove_project_team_member(
        ctx: Context,
        project_id: ProjectIdArg,
        member_type: MemberTypeArg,
        member_id: MemberIdArg,
    ) -> Any:
        """Remove a user, group, supplier or contact from a project's team."""
        try:
            return await remove_member(
                project_path(project_id, "TeamMember"), member_type, member_id
            )
        except Exception as e:
            await fail(
                ctx, f"Error removing a team member from project {project_id}", e
            )

    @mcp.tool(
        tags={"glpi", "projects", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_list_project_task_team(
        ctx: Context, project_task_id: TaskIdArg
    ) -> Any:
        """List the members (users, groups, suppliers, contacts) of a project task."""
        try:
            async with GlpiClient(config, transport=transport) as glpi:
                team = await glpi.get(task_path(project_task_id, "TeamMember"))
            return {"team": team}
        except Exception as e:
            await fail(
                ctx, f"Error listing the team of project task {project_task_id}", e
            )

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_add_project_task_team_member(
        ctx: Context,
        project_task_id: TaskIdArg,
        member_type: MemberTypeArg,
        member_id: MemberIdArg,
    ) -> Any:
        """Add a user, group, supplier or contact to a project task's team.

        This is the task's own team, separate from its project's team.
        """
        try:
            payload = {"itemtype": member_type, "items_id": member_id}
            endpoint = task_path(project_task_id, "TeamMember")
            return await write("POST", endpoint, payload, "add team member")
        except Exception as e:
            await fail(
                ctx,
                f"Error adding a team member to project task {project_task_id}",
                e,
            )

    @mcp.tool(
        tags={"glpi", "projects", "write"},
        annotations=DELETE_ANNOTATIONS,
    )
    async def glpi_remove_project_task_team_member(
        ctx: Context,
        project_task_id: TaskIdArg,
        member_type: MemberTypeArg,
        member_id: MemberIdArg,
    ) -> Any:
        """Remove a user, group, supplier or contact from a project task's team."""
        try:
            return await remove_member(
                task_path(project_task_id, "TeamMember"), member_type, member_id
            )
        except Exception as e:
            await fail(
                ctx,
                f"Error removing a team member from project task {project_task_id}",
                e,
            )

"""
Tickets, changes and problems: search, read, write, timeline and team tools.
"""

import asyncio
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
from glpi_mcp.tools.common import plain_text
from glpi_mcp.tools.common import query_filter
from glpi_mcp.tools.common import search
from glpi_mcp.tools.errors import fail

# Hard cap on items per bulk call: each one is a separate GLPI request.
MAX_BULK_ITEMS = 50

# Properties returned by glpi_search_itil unless the caller asks for others;
# full items carry the HTML description and cost many more tokens.
SUMMARY_FIELDS = [
    "id",
    "name",
    "type",
    "status",
    "priority",
    "urgency",
    "impact",
    "category",
    "entity",
    "date",
    "date_mod",
    "resolution_date",
]

ItilTypeArg = Annotated[
    Literal["Ticket", "Change", "Problem"],
    Field(default="Ticket", description="ITIL object type."),
]
ItilIdArg = Annotated[int, Field(description="Ticket, change or problem ID.", ge=1)]
ContentArg = Annotated[
    str, Field(description="Text of the entry; plain text or HTML.", min_length=1)
]
IsPrivateArg = Annotated[
    bool,
    Field(default=False, description="Visible to technicians only, not requesters."),
]
ItemIdsArg = Annotated[
    list[Annotated[int, Field(ge=1)]],
    Field(
        min_length=1,
        max_length=MAX_BULK_ITEMS,
        description=f"Ticket, change or problem IDs (1-{MAX_BULK_ITEMS}), e.g. "
        "gathered with glpi_search_itil. All must be of the same 'itil_type'. "
        "Duplicate IDs are processed once. Each ID is processed independently - "
        "one failure does not stop the rest.",
    ),
]
BulkPayloadArg = Annotated[
    dict[str, Any],
    Field(
        description="Properties to change on every item, e.g. {'status': 6, "
        "'priority': 2}. See glpi_describe_schema.",
    ),
]
OptionalIdArg = Annotated[int | None, Field(default=None, ge=0)]
RawHtmlArg = Annotated[
    bool,
    Field(
        default=False,
        description="Keep descriptions and timeline content as HTML instead of "
        "converting them to plain text.",
    ),
]
LevelArg = Annotated[
    int | None,
    Field(default=None, ge=1, le=5, description="1 (very low) to 5 (very high)."),
]
ExtraArg = Annotated[
    dict[str, Any] | None,
    Field(
        default=None,
        description="More properties as named in the schema (glpi_describe_schema "
        "'Ticket'), merged into the request, e.g. {'request_type': 1}.",
    ),
]
MemberTypeArg = Annotated[
    Literal["User", "Group", "Supplier"], Field(description="Kind of team member.")
]
RoleArg = Annotated[
    Literal["requester", "assigned", "observer"],
    Field(description="Role of the team member."),
]

STATUS_HELP = (
    "Status IDs. Ticket: 1 New, 2 Processing (assigned), 3 Processing (planned), "
    "4 Pending, 5 Solved, 6 Closed. Problem: 1 New, 7 Accepted, 2 Processing "
    "(assigned), 3 Processing (planned), 4 Pending, 5 Solved, 8 Observed, 6 "
    "Closed. Change: 1 New, 9 Evaluation, 10 Approval, 7 Accepted, 4 Pending, 11 "
    "Testing, 12 Qualification, 5 Applied, 8 Review, 6 Closed, 13 Cancelled, 14 "
    "Refused. glpi_describe_schema lists them for this GLPI."
)


# Structured counterpart of STATUS_HELP, used to label glpi_itil_stats buckets.
STATUS_LABELS: dict[str, dict[int, str]] = {
    "Ticket": {
        1: "New",
        2: "Processing (assigned)",
        3: "Processing (planned)",
        4: "Pending",
        5: "Solved",
        6: "Closed",
    },
    "Problem": {
        1: "New",
        7: "Accepted",
        2: "Processing (assigned)",
        3: "Processing (planned)",
        4: "Pending",
        5: "Solved",
        8: "Observed",
        6: "Closed",
    },
    "Change": {
        1: "New",
        9: "Evaluation",
        10: "Approval",
        7: "Accepted",
        4: "Pending",
        11: "Testing",
        12: "Qualification",
        5: "Applied",
        8: "Review",
        6: "Closed",
        13: "Cancelled",
        14: "Refused",
    },
}
PRIORITY_LABELS = {
    1: "Very low",
    2: "Low",
    3: "Medium",
    4: "High",
    5: "Very high",
    6: "Major",
}
LEVEL_LABELS = {1: "Very low", 2: "Low", 3: "Medium", 4: "High", 5: "Very high"}
TICKET_TYPE_LABELS = {1: "Incident", 2: "Request"}

# glpi_itil_stats dimensions with a small, fixed set of values: counted
# without extra input. 'status' is handled separately, its labels depend on
# the ITIL type.
FIXED_GROUP_BY: dict[str, tuple[str, dict[int, str]]] = {
    "priority": ("priority", PRIORITY_LABELS),
    "urgency": ("urgency", LEVEL_LABELS),
    "impact": ("impact", LEVEL_LABELS),
    "ticket_type": ("type", TICKET_TYPE_LABELS),
}
# Dimensions needing a caller-supplied ID list: there is no fixed value set.
ID_LIST_GROUP_BY = {"category": "category.id", "entity": "entity.id"}
MAX_STATS_IDS = 20
# glpi_itil_stats bucket requests in flight at once: faster than one by one
# on a slow GLPI, without flooding it with up to MAX_STATS_IDS requests.
STATS_CONCURRENCY = 5


def _set(payload: dict[str, Any], key: str, value: Any) -> None:
    """Add ``key`` to a request body unless no value was given."""
    if value is not None:
        payload[key] = value


def _scope_filter(
    itil_type: str,
    *,
    text: str | None,
    status: list[int] | None,
    exclude_status: list[int] | None,
    ticket_type: int | None,
    priority: list[int] | None,
    category_id: int | None,
    entity_id: int | None,
    opened_after: str | None,
    opened_before: str | None,
    filters: dict[str, Any] | None,
    filter: str | None,
) -> str | None:
    """Build the RSQL filter glpi_search_itil and glpi_itil_stats share."""
    clauses: dict[str, Any] = {}
    if status:
        clauses["status.id__in"] = status
    if exclude_status:
        clauses["status.id__out"] = exclude_status
    if ticket_type is not None:
        if itil_type != "Ticket":
            raise ValueError("'ticket_type' applies to tickets only.")
        clauses["type"] = ticket_type
    if priority:
        clauses["priority__in"] = priority
    if category_id is not None:
        clauses["category.id"] = category_id
    if entity_id is not None:
        clauses["entity.id"] = entity_id
    if opened_after:
        clauses["date__ge"] = opened_after
    if opened_before:
        clauses["date__le"] = opened_before
    return combine(
        [
            query_filter(clauses, None),
            any_of(("name", "content"), text),
            query_filter(filters, filter),
        ]
    )


def register_itil_tools(
    mcp, config: GlpiConfig, transport: httpx2.AsyncBaseTransport | None = None
):
    """Register ticket, change and problem tools with the MCP server"""

    def base(itil_type: str, item_id: int | None = None, *rest: str) -> str:
        parts = ["Assistance", itil_type]
        if item_id is not None:
            parts.append(str(item_id))
        return "/".join([*parts, *rest])

    async def write(
        method: str, endpoint: str, payload: Any, action: str, **extra: Any
    ) -> Any:
        return await common.write(
            config, transport, method, endpoint, payload, action, **extra
        )

    @mcp.tool(
        tags={"glpi", "itil", "tickets", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_search_itil(
        ctx: Context,
        itil_type: ItilTypeArg = "Ticket",
        text: Annotated[
            str | None,
            Field(
                default=None,
                description="Words to find in the title or description "
                "(case-insensitive).",
            ),
        ] = None,
        status: Annotated[
            list[int] | None, Field(default=None, description=STATUS_HELP)
        ] = None,
        exclude_status: Annotated[
            list[int] | None,
            Field(
                default=None,
                description="Status IDs to leave out, e.g. [5, 6] for tickets "
                "that are neither solved nor closed.",
            ),
        ] = None,
        ticket_type: Annotated[
            Literal[1, 2] | None,
            Field(default=None, description="Tickets only: 1 Incident, 2 Request."),
        ] = None,
        priority: Annotated[
            list[int] | None,
            Field(default=None, description="Priorities 1 (very low) to 6 (major)."),
        ] = None,
        category_id: OptionalIdArg = None,
        entity_id: OptionalIdArg = None,
        opened_after: Annotated[
            str | None,
            Field(
                default=None,
                description="Opened on or after this date/time, "
                "e.g. '2026-01-31' or '2026-01-31 08:00:00'.",
            ),
        ] = None,
        opened_before: Annotated[
            str | None,
            Field(default=None, description="Opened on or before this date/time."),
        ] = None,
        filters: FiltersArg = None,
        filter: FilterArg = None,
        sort: SortArg = "date_mod:desc",
        fields: FieldsArg = None,
        start: StartArg = 0,
        limit: LimitArg = 20,
    ) -> dict:
        """Search tickets, changes or problems.

        Returns a compact summary of each item (ID, title, status, priority,
        category, entity, dates) unless 'fields' asks for other properties;
        use glpi_get_itil for the description and glpi_get_itil_timeline for
        the conversation. The team (requesters, assignees) cannot be filtered
        on - GLPI computes it per item; read it with glpi_list_itil_team.
        """
        try:
            rsql = _scope_filter(
                itil_type,
                text=text,
                status=status,
                exclude_status=exclude_status,
                ticket_type=ticket_type,
                priority=priority,
                category_id=category_id,
                entity_id=entity_id,
                opened_after=opened_after,
                opened_before=opened_before,
                filters=filters,
                filter=filter,
            )
            return await search(
                config,
                transport,
                base(itil_type),
                rsql,
                sort=sort,
                start=start,
                limit=limit,
                fields=fields or SUMMARY_FIELDS,
            )
        except Exception as e:
            await fail(ctx, f"Error searching {itil_type.lower()}s", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_itil_stats(
        ctx: Context,
        group_by: Annotated[
            Literal[
                "status",
                "priority",
                "urgency",
                "impact",
                "ticket_type",
                "category",
                "entity",
            ],
            Field(description="Dimension to count by."),
        ],
        group_by_ids: Annotated[
            list[Annotated[int, Field(ge=0)]] | None,
            Field(
                default=None,
                max_length=MAX_STATS_IDS,
                description="Required when group_by is 'category' or 'entity': "
                "the IDs to break the count down by (0 is the root entity; "
                "entities count their own items only, not child entities; "
                "e.g. gathered with glpi_search_entities). Not allowed "
                "otherwise.",
            ),
        ] = None,
        itil_type: ItilTypeArg = "Ticket",
        text: Annotated[
            str | None,
            Field(
                default=None,
                description="Words to find in the title or description "
                "(case-insensitive).",
            ),
        ] = None,
        status: Annotated[
            list[int] | None, Field(default=None, description=STATUS_HELP)
        ] = None,
        exclude_status: Annotated[
            list[int] | None,
            Field(
                default=None,
                description="Status IDs to leave out, e.g. [5, 6] for tickets "
                "that are neither solved nor closed.",
            ),
        ] = None,
        ticket_type: Annotated[
            Literal[1, 2] | None,
            Field(default=None, description="Tickets only: 1 Incident, 2 Request."),
        ] = None,
        priority: Annotated[
            list[int] | None,
            Field(default=None, description="Priorities 1 (very low) to 6 (major)."),
        ] = None,
        category_id: OptionalIdArg = None,
        entity_id: OptionalIdArg = None,
        opened_after: Annotated[
            str | None,
            Field(
                default=None,
                description="Opened on or after this date/time, "
                "e.g. '2026-01-31' or '2026-01-31 08:00:00'.",
            ),
        ] = None,
        opened_before: Annotated[
            str | None,
            Field(default=None, description="Opened on or before this date/time."),
        ] = None,
        filters: FiltersArg = None,
        filter: FilterArg = None,
    ) -> dict:
        """Count tickets, changes or problems grouped by one dimension.

        group_by='status'/'priority'/'urgency'/'impact'/'ticket_type' needs no
        extra argument (every possible value is counted). group_by='category'
        or 'entity' needs group_by_ids: the specific IDs to break the count
        down by, as there is no fixed set of categories or entities to
        enumerate. 'entity' counts items directly in each given entity only,
        not in its child entities. 'total' is the sum of the counts shown, so
        for 'category' and 'entity' it only covers the given IDs: items without
        a category, or in another one, are not in it. A 'count' is null when
        GLPI sent no Content-Range for that bucket; such buckets are left out
        of 'total', which is then a lower bound. With group_by='status',
        statuses that status/exclude_status already rule out are reported
        with count 0 without querying GLPI. Grouping by assigned
        technician is not supported: GLPI cannot filter on the computed 'team'
        property.

        The other arguments scope the population first, exactly like
        glpi_search_itil (e.g. only tickets opened this month, excluding
        closed ones), before counting per bucket.
        """
        try:
            base_filter = _scope_filter(
                itil_type,
                text=text,
                status=status,
                exclude_status=exclude_status,
                ticket_type=ticket_type,
                priority=priority,
                category_id=category_id,
                entity_id=entity_id,
                opened_after=opened_after,
                opened_before=opened_before,
                filters=filters,
                filter=filter,
            )

            if group_by_ids and group_by not in ID_LIST_GROUP_BY:
                raise ValueError(
                    "group_by_ids only applies to group_by='category' or 'entity'."
                )

            labels: dict[int, Any]
            if group_by == "status":
                field = "status.id"
                labels = STATUS_LABELS[itil_type]
            elif group_by in FIXED_GROUP_BY:
                if group_by == "ticket_type" and itil_type != "Ticket":
                    raise ValueError("group_by='ticket_type' applies to tickets only.")
                field, labels = FIXED_GROUP_BY[group_by]
            else:
                if not group_by_ids:
                    raise ValueError(
                        f"group_by_ids is required when group_by={group_by!r}."
                    )
                field = ID_LIST_GROUP_BY[group_by]
                # GLPI gives no friendly name here, so the ID is its own label.
                labels = {i: i for i in group_by_ids}

            def scoped_out(value: int) -> bool:
                """True for a status bucket the scope filters already empty."""
                if group_by != "status":
                    return False
                return bool(
                    (status and value not in status)
                    or (exclude_status and value in exclude_status)
                )

            async with GlpiClient(config, transport=transport) as glpi:
                slots = asyncio.Semaphore(STATS_CONCURRENCY)

                async def count(value: int) -> int | None:
                    if scoped_out(value):
                        return 0
                    rsql = combine([base_filter, query_filter({field: value}, None)])
                    async with slots:
                        # One row is enough: only the Content-Range total is used.
                        page = await glpi.collection(
                            base(itil_type), filter=rsql, sort=None, start=0, limit=1
                        )
                    # None, not 0, when GLPI sent no Content-Range: "unknown"
                    # must not read as "no items".
                    return page.total

                # A TaskGroup cancels the other buckets on the first error, so
                # none outlives the client closing below.
                try:
                    async with asyncio.TaskGroup() as group:
                        tasks = [group.create_task(count(v)) for v in labels]
                except ExceptionGroup as errors:
                    # Report one bucket's error, as the sequential loop did.
                    raise errors.exceptions[0] from None
                totals = [task.result() for task in tasks]

            counts: list[dict[str, Any]] = [
                {"value": value, "label": label, "count": total}
                for (value, label), total in zip(labels.items(), totals, strict=True)
            ]

            return {
                "itil_type": itil_type,
                "group_by": group_by,
                "counts": counts,
                "total": sum(t for t in totals if t is not None),
            }
        except Exception as e:
            await fail(ctx, f"Error computing {itil_type.lower()} stats", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_get_itil(
        ctx: Context,
        item_id: ItilIdArg,
        itil_type: ItilTypeArg = "Ticket",
        raw_html: RawHtmlArg = False,
    ) -> Any:
        """Get a ticket, change or problem with its description and team."""
        try:
            async with GlpiClient(config, transport=transport) as glpi:
                item = await glpi.get(base(itil_type, item_id))
            return item if raw_html else plain_text(item)
        except Exception as e:
            await fail(ctx, f"Error getting {itil_type.lower()} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_get_itil_timeline(
        ctx: Context,
        item_id: ItilIdArg,
        itil_type: ItilTypeArg = "Ticket",
        types: Annotated[
            list[Literal["Followup", "Task", "Solution", "Validation", "Document"]]
            | None,
            Field(default=None, description="Only these kinds of entries."),
        ] = None,
        raw_html: RawHtmlArg = False,
    ) -> dict:
        """Get the timeline of a ticket, change or problem.

        Followups, tasks, solutions, approvals and documents in one list, each
        entry as {'type': ..., 'item': {...}}.
        """
        try:
            async with GlpiClient(config, transport=transport) as glpi:
                timeline = await glpi.get(base(itil_type, item_id, "Timeline"))
            entries = timeline if isinstance(timeline, list) else []
            if types:
                wanted = {t.lower() for t in types}
                entries = [
                    entry
                    for entry in entries
                    if isinstance(entry, dict)
                    and str(entry.get("type", "")).lower() in wanted
                ]
            if not raw_html:
                entries = plain_text(entries)
            return {"count": len(entries), "timeline": entries}
        except Exception as e:
            await fail(ctx, f"Error getting the timeline of {itil_type} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_create_itil(
        ctx: Context,
        name: Annotated[str, Field(description="Title.", min_length=1)],
        content: ContentArg,
        itil_type: ItilTypeArg = "Ticket",
        ticket_type: Annotated[
            Literal[1, 2] | None,
            Field(default=None, description="Tickets only: 1 Incident, 2 Request."),
        ] = None,
        urgency: LevelArg = None,
        impact: LevelArg = None,
        priority: Annotated[
            int | None,
            Field(
                default=None,
                ge=1,
                le=6,
                description="1 (very low) to 6 (major); computed from urgency "
                "and impact when omitted.",
            ),
        ] = None,
        category_id: OptionalIdArg = None,
        entity_id: OptionalIdArg = None,
        location_id: OptionalIdArg = None,
        extra: ExtraArg = None,
    ) -> Any:
        """Create a ticket, change or problem.

        The new item is created in the current entity unless 'entity_id' is
        given. Add requesters and technicians afterwards with
        glpi_add_itil_team_member.
        """
        try:
            payload: dict[str, Any] = {**(extra or {}), "name": name}
            payload["content"] = content
            if ticket_type is not None:
                if itil_type != "Ticket":
                    raise ValueError("'ticket_type' applies to tickets only.")
                payload["type"] = ticket_type
            _set(payload, "urgency", urgency)
            _set(payload, "impact", impact)
            _set(payload, "priority", priority)
            _set(payload, "category", category_id)
            _set(payload, "entity", entity_id)
            _set(payload, "location", location_id)
            return await write("POST", base(itil_type), payload, "create")
        except Exception as e:
            await fail(ctx, f"Error creating {itil_type.lower()}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=UPDATE_ANNOTATIONS,
    )
    async def glpi_update_itil(
        ctx: Context,
        item_id: ItilIdArg,
        changes: Annotated[
            dict[str, Any],
            Field(
                description="Properties to change, e.g. {'status': 2, 'priority': "
                "4, 'category': 7, 'name': 'New title'}. See glpi_describe_schema.",
            ),
        ],
        itil_type: ItilTypeArg = "Ticket",
    ) -> Any:
        """Update a ticket, change or problem; only the given properties change.

        To solve an item use glpi_add_itil_solution, which records the
        solution text; setting the status alone does not.
        """
        try:
            if not changes:
                raise ValueError("Give at least one property to change.")
            return await write("PATCH", base(itil_type, item_id), changes, "update")
        except Exception as e:
            await fail(ctx, f"Error updating {itil_type.lower()} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=DELETE_ANNOTATIONS,
    )
    async def glpi_delete_itil(
        ctx: Context,
        item_id: ItilIdArg,
        itil_type: ItilTypeArg = "Ticket",
        force: ForceArg = False,
    ) -> Any:
        """Delete a ticket, change or problem: to the trash, or purged with force."""
        try:
            return await delete(config, transport, base(itil_type, item_id), force)
        except Exception as e:
            await fail(ctx, f"Error deleting {itil_type.lower()} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_add_itil_followup(
        ctx: Context,
        item_id: ItilIdArg,
        content: ContentArg,
        itil_type: ItilTypeArg = "Ticket",
        is_private: IsPrivateArg = False,
        request_type_id: OptionalIdArg = None,
    ) -> Any:
        """Add a followup (a comment in the conversation) to a ticket, change or problem."""
        try:
            payload: dict[str, Any] = {"content": content, "is_private": is_private}
            _set(payload, "request_type", request_type_id)
            endpoint = base(itil_type, item_id, "Timeline", "Followup")
            return await write("POST", endpoint, payload, "add followup")
        except Exception as e:
            await fail(ctx, f"Error adding a followup to {itil_type} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=UPDATE_ANNOTATIONS,
    )
    async def glpi_bulk_update_itil(
        ctx: Context,
        item_ids: ItemIdsArg,
        changes: BulkPayloadArg,
        itil_type: ItilTypeArg = "Ticket",
    ) -> dict:
        """Update the same properties on several tickets, changes or problems.

        Applies 'changes' (as glpi_update_itil) to every ID in 'item_ids' (up to
        50, all of one 'itil_type'), one after the other and independently: an
        item failing does not stop the rest. Check the 'summary' and the
        per-item 'status' in the result. Duplicate IDs are processed once. A
        GLPI-wide error (timeout, rate limit, server error, rejected token, bad
        configuration) stops the batch: the remaining items are marked
        'skipped' and were not attempted. An item marked 'unknown' was sent but
        its outcome is not known (e.g. a timeout): it MAY have been applied, so
        check it in GLPI before retrying.
        """
        try:
            if not changes:
                raise ValueError("Give at least one property to change.")

            async def call(glpi: GlpiClient, item_id: int) -> Any:
                await glpi.patch(base(itil_type, item_id), json=changes)

            def preview(item_id: int) -> dict[str, Any]:
                return {
                    "method": "PATCH",
                    "endpoint": base(itil_type, item_id),
                    "payload": changes,
                }

            return await common.bulk(
                config,
                transport,
                item_ids,
                f"bulk_update_{itil_type.lower()}",
                call,
                preview,
            )
        except Exception as e:
            await fail(ctx, f"Error bulk-updating {itil_type.lower()}s", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_bulk_add_itil_followup(
        ctx: Context,
        item_ids: ItemIdsArg,
        content: ContentArg,
        itil_type: ItilTypeArg = "Ticket",
        is_private: IsPrivateArg = False,
        request_type_id: OptionalIdArg = None,
    ) -> dict:
        """Post the same followup to several tickets, changes or problems.

        Useful to close out duplicates with a pointer to the master item, or to
        broadcast one update to every affected item. Up to 50 IDs, all of one
        'itil_type'; duplicates are posted to once and each ID is processed
        independently - check the 'summary' and the per-item 'status'. A
        GLPI-wide error (timeout, rate limit, server error, rejected token, bad
        configuration) stops the batch: the remaining items are marked
        'skipped' and were not attempted. An item marked 'unknown' was sent
        but its outcome is not known (e.g. a timeout): the followup MAY have
        been posted, so check the item in GLPI before retrying to avoid a
        duplicate.
        """
        try:
            payload: dict[str, Any] = {"content": content, "is_private": is_private}
            _set(payload, "request_type", request_type_id)

            async def call(glpi: GlpiClient, item_id: int) -> Any:
                endpoint = base(itil_type, item_id, "Timeline", "Followup")
                return await glpi.post(endpoint, json=payload)

            def preview(item_id: int) -> dict[str, Any]:
                return {
                    "method": "POST",
                    "endpoint": base(itil_type, item_id, "Timeline", "Followup"),
                    "payload": payload,
                }

            return await common.bulk(
                config,
                transport,
                item_ids,
                f"bulk_add_followup_{itil_type.lower()}",
                call,
                preview,
            )
        except Exception as e:
            await fail(ctx, f"Error adding a bulk followup to {itil_type.lower()}s", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=DELETE_ANNOTATIONS,
    )
    async def glpi_bulk_delete_itil(
        ctx: Context,
        item_ids: ItemIdsArg,
        itil_type: ItilTypeArg = "Ticket",
        force: ForceArg = False,
    ) -> dict:
        """Delete several tickets, changes or problems: to the trash, or purged.

        Each of up to 50 IDs (all of one 'itil_type') is deleted as by
        glpi_delete_itil (force=true purges instead of trashing), independently
        (duplicate IDs are processed once); check the 'summary' and the
        per-item 'status'. A GLPI-wide error (timeout, rate limit, server
        error, rejected token, bad configuration) stops the batch: the
        remaining items are marked 'skipped' and were not attempted. An item
        marked 'unknown' was sent but its outcome is not known (e.g. a
        timeout): it MAY have been deleted, so check it in GLPI before
        retrying.
        """
        try:
            params = {"force": "true"} if force else None

            async def call(glpi: GlpiClient, item_id: int) -> Any:
                await glpi.delete(base(itil_type, item_id), params=params)
                return {"deleted": True, "purged": force}

            def preview(item_id: int) -> dict[str, Any]:
                return {
                    "method": "DELETE",
                    "endpoint": base(itil_type, item_id),
                    "params": params,
                }

            return await common.bulk(
                config,
                transport,
                item_ids,
                f"bulk_delete_{itil_type.lower()}",
                call,
                preview,
            )
        except Exception as e:
            await fail(ctx, f"Error bulk-deleting {itil_type.lower()}s", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_add_itil_task(
        ctx: Context,
        item_id: ItilIdArg,
        content: ContentArg,
        itil_type: ItilTypeArg = "Ticket",
        is_private: IsPrivateArg = False,
        state: Annotated[
            Literal[0, 1, 2] | None,
            Field(default=None, description="0 Information, 1 To do, 2 Done."),
        ] = None,
        duration: Annotated[
            int | None,
            Field(default=None, ge=0, description="Time spent, in seconds."),
        ] = None,
        category_id: OptionalIdArg = None,
        user_tech_id: Annotated[
            int | None,
            Field(default=None, ge=1, description="Technician user in charge."),
        ] = None,
        group_tech_id: Annotated[
            int | None,
            Field(default=None, ge=1, description="Technician group in charge."),
        ] = None,
        planned_begin: Annotated[
            str | None,
            Field(
                default=None, description="Planned start, e.g. '2026-02-01T09:00:00Z'."
            ),
        ] = None,
        planned_end: Annotated[
            str | None, Field(default=None, description="Planned end.")
        ] = None,
    ) -> Any:
        """Add a task (work to do or done, with time spent) to a ticket, change or problem."""
        try:
            payload: dict[str, Any] = {"content": content, "is_private": is_private}
            _set(payload, "state", state)
            _set(payload, "duration", duration)
            _set(payload, "category", category_id)
            _set(payload, "user_tech", user_tech_id)
            _set(payload, "group_tech", group_tech_id)
            _set(payload, "planned_begin", planned_begin)
            _set(payload, "planned_end", planned_end)
            endpoint = base(itil_type, item_id, "Timeline", "Task")
            return await write("POST", endpoint, payload, "add task")
        except Exception as e:
            await fail(ctx, f"Error adding a task to {itil_type} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_add_itil_solution(
        ctx: Context,
        item_id: ItilIdArg,
        content: ContentArg,
        itil_type: ItilTypeArg = "Ticket",
        solution_type_id: OptionalIdArg = None,
    ) -> Any:
        """Add a solution to a ticket, change or problem, which marks it solved.

        Depending on GLPI's settings the requester may still have to approve it.
        """
        try:
            payload: dict[str, Any] = {"content": content}
            _set(payload, "type", solution_type_id)
            endpoint = base(itil_type, item_id, "Timeline", "Solution")
            return await write("POST", endpoint, payload, "add solution")
        except Exception as e:
            await fail(ctx, f"Error adding a solution to {itil_type} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_request_itil_validation(
        ctx: Context,
        item_id: ItilIdArg,
        approver_id: Annotated[int, Field(ge=1, description="Approver's ID.")],
        itil_type: Annotated[
            Literal["Ticket", "Change"],
            Field(
                default="Ticket", description="Only tickets and changes have approvals."
            ),
        ] = "Ticket",
        approver_type: Annotated[
            Literal["User", "Group"],
            Field(
                default="User", description="Whether approver_id is a user or a group."
            ),
        ] = "User",
        comment: Annotated[
            str | None, Field(default=None, description="Message to the approver.")
        ] = None,
    ) -> Any:
        """Ask a user or group to approve a ticket or change."""
        try:
            payload: dict[str, Any] = {
                "requested_approver_type": approver_type,
                "requested_approver_id": approver_id,
            }
            _set(payload, "submission_comment", comment)
            endpoint = base(itil_type, item_id, "Timeline", "Validation")
            return await write("POST", endpoint, payload, "request validation")
        except Exception as e:
            await fail(ctx, f"Error requesting approval of {itil_type} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", READ_ONLY_TAG},
        annotations=READ_ANNOTATIONS,
    )
    async def glpi_list_itil_team(
        ctx: Context,
        item_id: ItilIdArg,
        itil_type: ItilTypeArg = "Ticket",
        role: Annotated[
            Literal["requester", "assigned", "observer"] | None,
            Field(default=None, description="Only members with this role."),
        ] = None,
    ) -> Any:
        """List the requesters, assigned technicians/groups and observers of an item."""
        try:
            rest = ["TeamMember", *([role] if role else [])]
            async with GlpiClient(config, transport=transport) as glpi:
                return {"team": await glpi.get(base(itil_type, item_id, *rest))}
        except Exception as e:
            await fail(ctx, f"Error listing the team of {itil_type} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=CREATE_ANNOTATIONS,
    )
    async def glpi_add_itil_team_member(
        ctx: Context,
        item_id: ItilIdArg,
        member_type: MemberTypeArg,
        member_id: Annotated[
            int, Field(ge=1, description="User, group or supplier ID.")
        ],
        role: RoleArg,
        itil_type: ItilTypeArg = "Ticket",
    ) -> Any:
        """Add a requester, assignee or observer (user, group or supplier) to an item.

        Assigning a technician: member_type='User', role='assigned'.
        """
        try:
            payload = {"type": member_type, "id": member_id, "role": role}
            endpoint = base(itil_type, item_id, "TeamMember")
            return await write("POST", endpoint, payload, "add team member")
        except Exception as e:
            await fail(ctx, f"Error adding a team member to {itil_type} {item_id}", e)

    @mcp.tool(
        tags={"glpi", "itil", "tickets", "write"},
        annotations=DELETE_ANNOTATIONS,
    )
    async def glpi_remove_itil_team_member(
        ctx: Context,
        item_id: ItilIdArg,
        member_type: MemberTypeArg,
        member_id: Annotated[
            int, Field(ge=1, description="User, group or supplier ID.")
        ],
        role: RoleArg,
        itil_type: ItilTypeArg = "Ticket",
    ) -> Any:
        """Remove a requester, assignee or observer from a ticket, change or problem."""
        try:
            payload = {"type": member_type, "id": member_id, "role": role}
            endpoint = base(itil_type, item_id, "TeamMember")
            result = await write("DELETE", endpoint, payload, "remove team member")
            return result if config.dry_run_mode else {"removed": True, **payload}
        except Exception as e:
            await fail(
                ctx, f"Error removing a team member from {itil_type} {item_id}", e
            )

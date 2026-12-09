"""Todo platform for Jira Board - one column (Jira status) per todo.* entity.

Design note on move vs. delete semantics: a Kanban-style drag in a frontend
like Hakanban is implemented as "remove item from source list, add it to
target list" - i.e. a delete call on one entity followed by a create call on
another, with no reliable signal tying the two together or fixing their
order. Rather than guess, `async_create_todo_item` is treated as the sole
authoritative "this issue is now in this column" signal (it transitions the
Jira issue, or creates a new one if the key is unseen), and
`async_delete_todo_items` is intentionally a no-op against Jira. Making
delete destructive (e.g. auto-transitioning to Done) risks silently closing
an issue that was merely being repositioned. The coordinator's next refresh
is always the final source of truth, so a delete with no matching create
elsewhere just has the card reappear rather than something being lost.

Design note on identifying moves: HA's standard `todo` create path
(`todo.add_item`, and every frontend built on it, confirmed against
Hakanban's own list/card model) does not let the caller choose `uid` - the
entity always assigns it. So a drag-move can't be recognized by uid staying
stable across the delete+create pair; it never does. Every card's summary
is written out as "KEY  text" (see `todo_items` below) specifically so the
Jira key can instead be recovered from the *summary text*, which - being
the visible card content - is what actually survives a drag unchanged.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from homeassistant.components.todo import TodoItem, TodoListEntity
from homeassistant.components.todo.const import TodoItemStatus, TodoListEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import COLUMN_SLUGS, COLUMNS, DOMAIN
from .coordinator import JiraBoardConfigEntry, JiraBoardCoordinator
from .helpers import async_call_jira

_LOGGER = logging.getLogger(__name__)

# Writes go to Jira one at a time.
PARALLEL_UPDATES = 1

# Matches the "KEY  " prefix this integration writes at the start of every
# card summary, e.g. "HA-38  Replace the filter" -> key="HA-38".
_KEY_PREFIX_RE = re.compile(r"^([A-Z][A-Z0-9]*-\d+)\s+")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: JiraBoardConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(JiraBoardColumn(coordinator, entry, column) for column in COLUMNS)


class JiraBoardColumn(CoordinatorEntity[JiraBoardCoordinator], TodoListEntity):
    """One Kanban column (= one Jira status) as a todo list."""

    _attr_has_entity_name = True
    # Big (priority icons as data: URIs) and only needed by the card, not in
    # the history.
    _unrecorded_attributes = frozenset({"all_epics", "all_priorities"})
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        # Lets a *new-card* create call pass a target project override in
        # `description` (see async_create_todo_item) - unrelated to how
        # `todo_items` below uses `description` for epic/project metadata
        # on reads, that's a separate direction and never collides since a
        # brand new card has no prior description of its own yet.
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(
        self,
        coordinator: JiraBoardCoordinator,
        entry: JiraBoardConfigEntry,
        column: str,
    ) -> None:
        super().__init__(coordinator)
        self._column = column
        self._attr_unique_id = f"{entry.entry_id}_{COLUMN_SLUGS[column]}"
        self._attr_translation_key = COLUMN_SLUGS[column]
        # One service device per entry (Jira site and account).
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Atlassian",
            model="Jira Cloud",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=coordinator.client.base_url,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # Rides along on every column entity (cheap, small list) so the
        # card can read it off whichever configured column it likes - see
        # jira-board-card.js's "Group by Epic" lanes for why this exists:
        # an Epic with zero cards currently on the board would otherwise
        # never get a lane, since todo_items only carries epic info for
        # issues that actually have a parent Epic.
        return {
            "all_epics": self.coordinator.all_epics,
            # Same reasoning as all_epics above - rides along so the
            # details popup's edit-mode priority dropdown (jira-board-
            # card.js) has real, site-configured options instead of
            # guessing at the standard Highest/High/Medium/Low/Lowest set,
            # which custom Jira workflows aren't guaranteed to use.
            "all_priorities": self.coordinator.all_priorities,
        }

    @property
    def todo_items(self) -> list[TodoItem]:
        issues = self.coordinator.data.get(self._column, [])
        done = self._column == "Done"
        return [
            TodoItem(
                uid=i["key"],
                summary=f"{i['key']}  {i['summary']}",
                status=TodoItemStatus.COMPLETED if done else TodoItemStatus.NEEDS_ACTION,
                # TodoItem has no dedicated field for this, so the frontend
                # card's extra metadata (project, epic, priority, due date)
                # rides along as a small JSON blob rather than a plain
                # string - see jira-board-card.js's "Group by Epic" lanes.
                description=json.dumps(
                    {
                        "project": i["project"],
                        "epic_key": i.get("epic_key"),
                        "epic_name": i.get("epic_name"),
                        "priority": i.get("priority"),
                        "priority_icon": i.get("priority_icon"),
                        "due_date": i.get("due_date"),
                        "assignee_name": i.get("assignee_name"),
                        "assignee_avatar": i.get("assignee_avatar"),
                        "labels": i.get("labels") or [],
                    }
                ),
            )
            for i in issues
        ]

    def _known_columns_for(self, key: str) -> list[str]:
        """Which column(s) the coordinator currently thinks this key is in."""
        return [
            col
            for col, issues in self.coordinator.data.items()
            if any(i["key"] == key for i in issues)
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        client = self.coordinator.client
        summary = item.summary or "New task"
        match = _KEY_PREFIX_RE.match(summary)
        key = match.group(1) if match else None
        existing_columns = self._known_columns_for(key) if key else []

        if key and existing_columns and self._column not in existing_columns:
            # Known issue reappearing (by its "KEY  text" prefix) in a
            # different column -> this is a drag-move. Transition the real
            # Jira issue to match.
            await self._async_move(key, self._column)
            return

        if key and self._column in existing_columns:
            # Recreated in the *same* column it's already in (e.g. a
            # refresh artifact) - nothing to do.
            return

        # No recognizable "KEY  " prefix -> a genuinely new card was typed
        # directly on the board, create a real Jira issue for it.
        # `description` (only meaningful here, on creation - see the
        # supported_features comment above) carries the project filter
        # and, if the card was typed inside a specific Epic's lane, that
        # Epic too, so the new issue is linked from the start instead of
        # landing in "Kein Epic". Two shapes for backward compatibility:
        # a bare project-key string (older card versions / anything else
        # driving todo.add_item directly), or a JSON blob
        # `{"project": ..., "epic": ...}` (current card.js).
        target_project = self.coordinator.default_project
        epic_key: str | None = None
        if item.description:
            try:
                payload = json.loads(item.description)
                if not isinstance(payload, dict):
                    raise ValueError
            except ValueError:  # json.JSONDecodeError is a ValueError
                payload = {"project": item.description}
            if payload.get("project") in self.coordinator.projects:
                target_project = payload["project"]
            epic = payload.get("epic")
            epic_key = epic if isinstance(epic, str) and epic else None
            if epic_key:
                # An Epic only ever exists in one project (its key's own
                # prefix, e.g. "HA-2" -> "HA") - Jira flatly rejects
                # creating an issue whose project doesn't match its
                # parent Epic's project ("must be created in the same
                # project as the parent"). Typing a card inside a
                # specific Epic's lane always means "this Epic's
                # project", regardless of what the board's project
                # filter happens to be set to - trust the Epic over
                # `payload["project"]`/default_project whenever they
                # disagree, rather than let the whole create fail
                # (found 2026-09-15: with the project filter/default on
                # a different project, every card typed into an Epic's
                # lane silently failed).
                epic_project = epic_key.split("-")[0]
                if epic_project in self.coordinator.projects:
                    target_project = epic_project
        new_key = await async_call_jira(
            client.create_issue(target_project, summary, epic_key=epic_key),
            "create_failed",
            summary=summary,
            project=target_project,
        )
        if self._column == COLUMNS[0]:
            self.coordinator.note_local_move(new_key, self._column)
            await self.coordinator.async_request_refresh()
            return
        # The issue exists now; if the transition fails it stays in the
        # first column, which the error says.
        await self._async_move(new_key, self._column)

    async def async_update_todo_item(self, item: TodoItem) -> None:
        # Only an explicit checkbox-complete is unambiguous enough to act
        # on; summary/description edits aren't synced back in this version.
        if item.uid and item.status == TodoItemStatus.COMPLETED:
            await self._async_move(item.uid, "Done")

    async def _async_move(self, key: str, column: str) -> None:
        """Transition the issue to the column's status, then refresh the board.

        Raises when Jira fails or its workflow refuses the move; the refresh
        puts the card back where Jira has it.
        """
        try:
            moved = await async_call_jira(
                self.coordinator.client.transition_to_status(key, column),
                "move_failed",
                issue_key=key,
                column=column,
            )
        except HomeAssistantError:
            await self.coordinator.async_request_refresh()
            raise
        if moved:
            self.coordinator.note_local_move(key, column)
        await self.coordinator.async_request_refresh()
        if not moved:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="move_rejected",
                translation_placeholders={"issue_key": key, "column": column},
            )

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        # Intentional no-op against Jira - see module docstring. Just
        # refresh so any card that's genuinely gone (deleted upstream)
        # drops out on its own.
        _LOGGER.debug(
            "Delete on column '%s' for %s - not transitioning Jira, see module docstring",
            self._column,
            uids,
        )
        await self.coordinator.async_request_refresh()

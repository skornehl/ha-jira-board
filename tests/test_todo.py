"""The todo columns: items, moves, new cards and errors."""
from __future__ import annotations

import json
from typing import Any

from aiohttp import ClientError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.jira_board.todo import JiraBoardColumn
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .conftest import DONE, IN_PROGRESS, IN_REVIEW, TO_DO, FakeJira


async def _items(hass: HomeAssistant, entity_id: str) -> list[dict[str, Any]]:
    response = await hass.services.async_call(
        "todo", "get_items", target={"entity_id": entity_id}, blocking=True, return_response=True
    )
    items: list[dict[str, Any]] = response[entity_id]["items"]
    return items


async def _add(hass: HomeAssistant, entity_id: str, item: str, description: str | None = None) -> None:
    data: dict[str, Any] = {"item": item}
    if description is not None:
        data["description"] = description
    await hass.services.async_call(
        "todo", "add_item", data, target={"entity_id": entity_id}, blocking=True
    )


async def test_columns(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    state = hass.states.get(TO_DO)
    assert state.attributes["friendly_name"] == "Jira Board To Do"
    assert [epic["key"] for epic in state.attributes["all_epics"]] == ["HA-10", "HA-11"]
    priorities = {p["name"]: p for p in state.attributes["all_priorities"]}
    assert priorities["High"]["icon_data"].startswith("data:image/svg+xml;base64,")
    assert "icon_data" not in priorities["Low"]
    assert {"all_epics", "all_priorities"} <= JiraBoardColumn._unrecorded_attributes

    to_do = {item["uid"]: item for item in await _items(hass, TO_DO)}
    # HA-5 has a status outside the columns.
    assert sorted(to_do) == ["HA-1", "HA-3", "HA-5"]
    assert to_do["HA-1"]["summary"] == "HA-1  Fix the thing"
    assert to_do["HA-1"]["status"] == "needs_action"
    meta = json.loads(to_do["HA-1"]["description"])
    assert meta["project"] == "HA"
    assert (meta["epic_key"], meta["epic_name"]) == ("HA-10", "Epic One")
    assert meta["priority"] == "High"
    assert meta["priority_icon"].startswith("data:")
    assert meta["due_date"] == "2027-01-31"
    assert meta["assignee_name"] == "Alex Example"
    assert meta["assignee_avatar"].startswith("data:")
    assert meta["labels"] == ["home"]

    # The subtask's Epic comes from its parent story.
    (subtask,) = await _items(hass, IN_REVIEW)
    assert json.loads(subtask["description"])["epic_key"] == "HA-10"

    (done,) = await _items(hass, DONE)
    assert done["status"] == "completed"
    assert json.loads(done["description"])["priority_icon"] is None
    assert await _items(hass, IN_PROGRESS) == []


async def test_drag_moves_issue(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    await _add(hass, IN_PROGRESS, "HA-1  Fix the thing")
    assert jira.issues["HA-1"]["fields"]["status"]["name"] == "In Progress"
    assert [item["uid"] for item in await _items(hass, IN_PROGRESS)] == ["HA-1"]
    assert "HA-1" not in {item["uid"] for item in await _items(hass, TO_DO)}


async def test_drag_same_column_does_nothing(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    await _add(hass, TO_DO, "HA-1  Fix the thing")
    assert jira.issues["HA-1"]["fields"]["status"]["name"] == "To Do"
    assert not jira.created


async def test_drag_rejected_by_workflow(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.blocked.add(("HA-1", "Done"))
    with pytest.raises(HomeAssistantError) as err:
        await _add(hass, DONE, "HA-1  Fix the thing")
    assert err.value.translation_key == "move_rejected"
    assert err.value.translation_placeholders == {"issue_key": "HA-1", "column": "Done"}
    assert jira.issues["HA-1"]["fields"]["status"]["name"] == "To Do"


@pytest.mark.parametrize(
    ("failure", "key"), [(500, "move_failed"), (ClientError("down"), "cannot_connect")]
)
async def test_drag_fails(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry, failure: Any, key: str
) -> None:
    jira.fail["/transitions"] = failure
    with pytest.raises(HomeAssistantError) as err:
        await _add(hass, DONE, "HA-1  Fix the thing")
    assert err.value.translation_key == key


@pytest.mark.parametrize(
    ("description", "project", "parent"),
    [
        (None, "HA", None),
        ("OPS", "OPS", None),
        (json.dumps({"project": "OPS"}), "OPS", None),
        # An Epic's lane wins over the project filter.
        (json.dumps({"project": "OPS", "epic": "HA-10"}), "HA", {"key": "HA-10"}),
        # Untracked projects and odd payloads fall back to the default project.
        (json.dumps({"project": "XYZ"}), "HA", None),
        (json.dumps([1, 2]), "HA", None),
        (json.dumps({"epic": 7}), "HA", None),
        (json.dumps({"epic": "XYZ-1"}), "HA", {"key": "XYZ-1"}),
    ],
)
async def test_new_card(
    hass: HomeAssistant,
    jira: FakeJira,
    loaded_entry: MockConfigEntry,
    description: str | None,
    project: str,
    parent: dict[str, str] | None,
) -> None:
    await _add(hass, TO_DO, "Buy milk", description)
    (fields,) = jira.created
    assert fields["project"] == {"key": project}
    assert fields["summary"] == "Buy milk"
    assert fields["issuetype"] == {"name": "Task"}
    assert fields.get("parent") == parent
    assert f"{project}-101" in {item["uid"] for item in await _items(hass, TO_DO)}


async def test_new_card_in_later_column(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    await _add(hass, IN_PROGRESS, "Buy milk")
    assert jira.issues["HA-101"]["fields"]["status"]["name"] == "In Progress"


async def test_new_card_move_rejected(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.blocked.add(("HA-101", "Done"))
    with pytest.raises(HomeAssistantError) as err:
        await _add(hass, DONE, "Buy milk")
    assert err.value.translation_key == "move_rejected"
    # Created anyway; it stays in the first column.
    assert jira.issues["HA-101"]["fields"]["status"]["name"] == "To Do"


async def test_new_card_move_fails(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.fail["/transitions"] = 500
    with pytest.raises(HomeAssistantError) as err:
        await _add(hass, DONE, "Buy milk")
    assert err.value.translation_key == "move_failed"
    assert "HA-101" in jira.issues


async def test_new_card_create_fails(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.fail["^/rest/api/3/issue$"] = 400
    with pytest.raises(HomeAssistantError) as err:
        await _add(hass, TO_DO, "Buy milk")
    assert err.value.translation_key == "create_failed"
    assert err.value.translation_placeholders["project"] == "HA"
    assert "400" in str(err.value.translation_placeholders["error"])


async def test_complete_moves_to_done(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    await hass.services.async_call(
        "todo",
        "update_item",
        {"item": "HA-1", "status": "completed"},
        target={"entity_id": TO_DO},
        blocking=True,
    )
    assert jira.issues["HA-1"]["fields"]["status"]["name"] == "Done"


async def test_complete_rejected(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.blocked.add(("HA-1", "Done"))
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "todo",
            "update_item",
            {"item": "HA-1", "status": "completed"},
            target={"entity_id": TO_DO},
            blocking=True,
        )
    assert err.value.translation_key == "move_rejected"


async def test_rename_is_not_synced(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    await hass.services.async_call(
        "todo",
        "update_item",
        {"item": "HA-1", "rename": "Something else"},
        target={"entity_id": TO_DO},
        blocking=True,
    )
    assert jira.issues["HA-1"]["fields"]["summary"] == "Fix the thing"
    assert jira.issues["HA-1"]["fields"]["status"]["name"] == "To Do"


async def test_delete_does_not_touch_jira(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    await hass.services.async_call(
        "todo", "remove_item", {"item": ["HA-1"]}, target={"entity_id": TO_DO}, blocking=True
    )
    assert "HA-1" in jira.issues
    assert "HA-1" in {item["uid"] for item in await _items(hass, TO_DO)}

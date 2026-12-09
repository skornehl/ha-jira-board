"""Polling: partial failures, the local-move memory and availability."""
from __future__ import annotations

import json

from aiohttp import ClientError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.jira_board.const import DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant

from .conftest import ASSETS, TO_DO, FakeJira


async def _refresh(entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()


async def test_partial_failures_keep_previous_data(
    hass: HomeAssistant,
    jira: FakeJira,
    loaded_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    coordinator = loaded_entry.runtime_data
    epics, priorities = coordinator.all_epics, coordinator.all_priorities
    jira.fail_jql["issuetype = Epic"] = 500
    jira.fail["/priority"] = ClientError("down")
    jira.fail_jql["key in"] = TimeoutError()
    await _refresh(loaded_entry)

    assert coordinator.last_update_success
    assert coordinator.all_epics == epics
    assert coordinator.all_priorities == priorities
    assert "Fetching Epics failed" in caplog.text
    assert "Fetching priorities failed" in caplog.text
    assert "Could not resolve Subtasks' Epics" in caplog.text
    # Without the parent lookup the subtask has no Epic this poll.
    (subtask,) = coordinator.data["In Review"]
    assert subtask["epic_key"] is None


async def test_parent_without_epic(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.parents["HA-3"] = None
    await _refresh(loaded_entry)
    (subtask,) = loaded_entry.runtime_data.data["In Review"]
    assert subtask["epic_key"] is None


async def test_no_subtasks_no_parent_lookup(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    del jira.issues["HA-4"]
    jira.fail_jql["key in"] = 500
    await _refresh(loaded_entry)
    assert loaded_entry.runtime_data.last_update_success
    assert loaded_entry.runtime_data.data["In Review"] == []


async def test_asset_falls_back_to_url(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry
) -> None:
    jira.fail["/alex.png"] = 404
    jira.fail["/high.svg"] = ClientError("blocked")
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    (issue, *_) = config_entry.runtime_data.data["To Do"]
    assert issue["assignee_avatar"] == f"{ASSETS}/alex.png"
    assert issue["priority_icon"] == f"{ASSETS}/high.svg"


async def test_local_move_survives_a_lagging_search(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    coordinator = loaded_entry.runtime_data
    coordinator.note_local_move("HA-1", "In Progress")
    coordinator.note_local_move("HA-999", "Done")
    await _refresh(loaded_entry)
    # Jira still says To Do: the board shows the move; the vanished issue is forgotten.
    assert [i["key"] for i in coordinator.data["In Progress"]] == ["HA-1"]
    assert coordinator.just_moved == {"HA-1": "In Progress"}

    jira.issues["HA-1"]["fields"]["status"] = {"name": "In Progress"}
    await _refresh(loaded_entry)
    assert coordinator.just_moved == {}


async def test_unavailable_and_back(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.fail_jql["ORDER BY updated"] = ClientError("down")
    await _refresh(loaded_entry)
    await hass.async_block_till_done()
    assert hass.states.get(TO_DO).state == STATE_UNAVAILABLE

    jira.fail_jql.clear()
    await _refresh(loaded_entry)
    await hass.async_block_till_done()
    assert hass.states.get(TO_DO).state == "3"


async def test_auth_failure_after_setup_starts_reauth(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.fail["/search/jql"] = 401
    await _refresh(loaded_entry)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_jql(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    coordinator = loaded_entry.runtime_data
    assert coordinator._jql().startswith("project in (HA, OPS) AND issuetype != Epic")
    assert "resolutiondate >= -14d" in coordinator._epic_jql()
    assert json.dumps(coordinator.projects) == '["HA", "OPS"]'

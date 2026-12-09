"""The actions behind the card's detail popup."""
from __future__ import annotations

from typing import Any

from aiohttp import ClientError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.jira_board.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import SITE, TO_DO, FakeJira


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> Any:
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=service == "get_issue"
    )


async def test_get_issue(hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry) -> None:
    result = await _call(hass, "get_issue", {"issue_key": " ha-1 ", "board_entity_id": TO_DO})
    assert result["key"] == "HA-1"
    assert result["url"] == f"{SITE}/browse/HA-1"
    assert result["summary"] == "Fix the thing"
    assert result["status"] == "To Do"
    assert result["issue_type"] == "Task"
    assert result["project"] == "HA"
    assert result["priority"] == "High"
    # Icons and avatars are embedded, not hotlinked.
    assert result["priority_icon"].startswith("data:image/svg+xml;base64,")
    assert result["assignee"]["name"] == "Alex Example"
    assert result["assignee"]["avatar"].startswith("data:")
    assert result["reporter"]["account_id"] == "account-1"
    assert result["labels"] == ["home"]
    assert result["due_date"] == "2027-01-31"
    assert result["description_html"] == "<p>Details</p>"
    assert result["comments"] == [
        {"author": "Alex Example", "created": "x", "body_html": "<p>Looks good</p>"}
    ]
    assert result["assignable_users"] == [
        {"account_id": "account-1", "name": "Alex Example", "avatar": result["assignee"]["avatar"]}
    ]


async def test_get_issue_without_priority_or_people(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    result = await _call(hass, "get_issue", {"issue_key": "HA-5"})
    assert result["priority"] is None
    assert result["priority_icon"] is None
    assert result["assignee"] is None


async def test_get_issue_user_without_avatar(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.assignable = [{"accountId": "account-2", "displayName": "Sam Example"}]
    result = await _call(hass, "get_issue", {"issue_key": "HA-1"})
    assert result["assignable_users"] == [
        {"account_id": "account-2", "name": "Sam Example", "avatar": None}
    ]


async def test_get_issue_assignable_users_fail(
    hass: HomeAssistant,
    jira: FakeJira,
    loaded_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    jira.fail["/user/assignable"] = 500
    result = await _call(hass, "get_issue", {"issue_key": "HA-1"})
    assert result["assignable_users"] == []
    assert "Could not fetch assignable users for HA" in caplog.text


@pytest.mark.parametrize(
    ("failure", "key"),
    [(404, "get_issue_failed"), (ClientError("down"), "cannot_connect"), (TimeoutError(), "cannot_connect")],
)
async def test_get_issue_fails(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry, failure: Any, key: str
) -> None:
    jira.fail["^/rest/api/3/issue/HA-1$"] = failure
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "get_issue", {"issue_key": "HA-1"})
    assert err.value.translation_key == key


@pytest.mark.parametrize("issue_key", ["HA-1/../../myself", "HA", "1-HA", "HA-1?x=1", ""])
async def test_invalid_issue_key(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry, issue_key: str
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "add_comment", {"issue_key": issue_key, "comment": "hi"})
    assert err.value.translation_key == "invalid_issue_key"
    assert not jira.comments


async def test_update_issue(hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry) -> None:
    await _call(
        hass,
        "update_issue",
        {
            "issue_key": "HA-1",
            "summary": "Fix the other thing",
            "description": "line 1\n\nline 3",
            "priority": "Low",
            "due_date": "",
            "assignee_account_id": "",
            "labels": ["a", "b"],
        },
    )
    fields = jira.updated["HA-1"]["fields"]
    assert fields["summary"] == "Fix the other thing"
    assert fields["description"]["content"] == [
        {"type": "paragraph", "content": [{"type": "text", "text": "line 1"}]},
        {"type": "paragraph"},
        {"type": "paragraph", "content": [{"type": "text", "text": "line 3"}]},
    ]
    assert fields["priority"] == {"name": "Low"}
    assert fields["duedate"] is None
    assert fields["assignee"] == {"accountId": None}
    assert fields["labels"] == ["a", "b"]


async def test_update_issue_summary_only(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    await _call(hass, "update_issue", {"issue_key": "HA-1", "summary": "New", "description": ""})
    assert jira.updated["HA-1"]["fields"] == {"summary": "New", "description": None}


async def test_update_issue_fails(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "update_issue", {"issue_key": "HA-999", "summary": "New"})
    assert err.value.translation_key == "update_issue_failed"
    assert err.value.translation_placeholders["issue_key"] == "HA-999"


async def test_add_comment(hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry) -> None:
    await _call(hass, "add_comment", {"issue_key": "HA-1", "comment": "Done?"})
    (comment,) = jira.comments["HA-1"]
    assert comment["body"]["content"] == [
        {"type": "paragraph", "content": [{"type": "text", "text": "Done?"}]}
    ]


async def test_add_comment_fails(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    jira.fail["/comment"] = 403
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "add_comment", {"issue_key": "HA-1", "comment": "Done?"})
    assert err.value.translation_key == "add_comment_failed"


async def test_board_entity_of_other_integration(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    er.async_get(hass).async_get_or_create("todo", "other", "list-1", suggested_object_id="shopping")
    for entity_id in ("todo.shopping", "todo.unknown"):
        with pytest.raises(ServiceValidationError) as err:
            await _call(hass, "add_comment", {"issue_key": "HA-1", "comment": "x", "board_entity_id": entity_id})
        assert err.value.translation_key == "invalid_board_entity"


async def test_board_not_loaded(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    for data in ({}, {"board_entity_id": TO_DO}):
        with pytest.raises(ServiceValidationError) as err:
            await _call(hass, "add_comment", {"issue_key": "HA-1", "comment": "x", **data})
        assert err.value.translation_key == "not_loaded"


async def test_no_board_configured(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "get_issue", {"issue_key": "HA-1"})
    assert err.value.translation_key == "not_loaded"

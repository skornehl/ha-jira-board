"""The bundled REST client, against the fake site."""
from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.jira_board.api import JiraApiError, JiraClient, format_issue_for_card
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .conftest import ASSETS, EMAIL, SITE, TOKEN, FakeJira


@pytest.fixture
def client(hass: HomeAssistant, jira: FakeJira) -> JiraClient:
    return JiraClient(async_get_clientsession(hass), f"{SITE}/", EMAIL, TOKEN)


async def test_basic_auth_header(
    client: JiraClient, aioclient_mock: AiohttpClientMocker
) -> None:
    await client.test_auth()
    (_, url, _, headers) = aioclient_mock.mock_calls[-1]
    assert str(url) == f"{SITE}/rest/api/3/myself"
    # base64 of "user@example.com:test-token"
    assert headers["Authorization"] == "Basic dXNlckBleGFtcGxlLmNvbTp0ZXN0LXRva2Vu"
    assert client.base_url == SITE


async def test_error_status(client: JiraClient, jira: FakeJira) -> None:
    jira.fail["/myself"] = 401
    with pytest.raises(JiraApiError) as err:
        await client.test_auth()
    assert err.value.status == 401
    assert err.value.auth_failed
    assert str(err.value) == "Jira API error 401: boom"

    jira.fail["/myself"] = 403
    with pytest.raises(JiraApiError) as err:
        await client.test_auth()
    assert not err.value.auth_failed


async def test_projects_truncated(
    client: JiraClient, jira: FakeJira, caplog: pytest.LogCaptureFixture
) -> None:
    jira.projects_last = False
    assert [p["key"] for p in await client.list_projects()] == ["HA", "OPS"]
    assert "More than 2 projects visible" in caplog.text


async def test_transition_to_unknown_status(
    client: JiraClient, jira: FakeJira, caplog: pytest.LogCaptureFixture
) -> None:
    assert not await client.transition_to_status("HA-1", "Blocked")
    assert "No transition to status 'Blocked' available for HA-1" in caplog.text


async def test_create_issue_without_epic(client: JiraClient, jira: FakeJira) -> None:
    assert await client.create_issue("OPS", "Something", issue_type="Bug") == "OPS-101"
    assert jira.created == [
        {"project": {"key": "OPS"}, "summary": "Something", "issuetype": {"name": "Bug"}}
    ]


async def test_update_issue_leaves_other_fields(client: JiraClient, jira: FakeJira) -> None:
    await client.update_issue("HA-1", "Only the summary")
    assert jira.updated["HA-1"] == {"fields": {"summary": "Only the summary"}}


async def test_asset(
    hass: HomeAssistant, client: JiraClient, jira: FakeJira, aioclient_mock: AiohttpClientMocker
) -> None:
    assert await client.fetch_asset_data_uri(f"{ASSETS}/x.svg") == (
        "data:image/svg+xml;base64,PHN2Zy8+"
    )
    # Without a content type: SVG, the usual type of Jira's icons.
    aioclient_mock.clear_requests()
    aioclient_mock.get("https://cdn.example.com/plain", content=b"abc")
    assert await client.fetch_asset_data_uri("https://cdn.example.com/plain") == (
        "data:image/svg+xml;base64,YWJj"
    )
    aioclient_mock.get("https://cdn.example.com/missing", status=404, text="gone")
    with pytest.raises(JiraApiError):
        await client.fetch_asset_data_uri("https://cdn.example.com/missing")


def test_format_minimal_issue() -> None:
    assert format_issue_for_card({"key": "HA-1"}, SITE) == {
        "key": "HA-1",
        "url": f"{SITE}/browse/HA-1",
        "summary": None,
        "status": None,
        "issue_type": None,
        "project": None,
        "assignee": None,
        "reporter": None,
        "priority": None,
        "priority_icon": None,
        "labels": [],
        "due_date": None,
        "created": None,
        "updated": None,
        "description_html": "",
        "comments": [],
    }

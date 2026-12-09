"""Fixtures: a fake Jira Cloud site behind aiohttp's test mocker.

Everything runs through the real JiraClient, so the tests cover the REST
calls too. All data is made up (example.atlassian.net, user@example.com).
"""
from __future__ import annotations

from collections.abc import Generator
import copy
import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.jira_board.const import (
    CONF_API_TOKEN,
    CONF_BASE_URL,
    CONF_DEFAULT_PROJECT,
    CONF_EMAIL,
    CONF_PROJECTS,
    DOMAIN,
)
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.core import HomeAssistant

SITE = "https://example.atlassian.net"
EMAIL = "user@example.com"
TOKEN = "test-token"
ASSETS = "https://assets.example.com"
UNIQUE_ID = f"{SITE}::{EMAIL}"
ENTRY_DATA = {CONF_BASE_URL: SITE, CONF_EMAIL: EMAIL, CONF_API_TOKEN: TOKEN}
ENTRY_OPTIONS = {CONF_PROJECTS: ["HA", "OPS"], CONF_DEFAULT_PROJECT: "HA"}

# Entity IDs of a new entry: device name "Jira Board" + column name.
TO_DO = "todo.jira_board_to_do"
IN_PROGRESS = "todo.jira_board_in_progress"
IN_REVIEW = "todo.jira_board_in_review"
DONE = "todo.jira_board_done"

EPIC = {"key": "HA-10", "fields": {"summary": "Epic One", "issuetype": {"name": "Epic"}}}
STORY = {"key": "HA-3", "fields": {"summary": "A story", "issuetype": {"name": "Story"}}}
PERSON = {
    "accountId": "account-1",
    "displayName": "Alex Example",
    "avatarUrls": {"48x48": f"{ASSETS}/alex.png"},
}


def _issue(
    key: str,
    summary: str,
    status: str,
    *,
    parent: dict[str, Any] | None = None,
    issue_type: str = "Task",
    **fields: Any,
) -> dict[str, Any]:
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "status": {"name": status},
            "project": {"key": key.split("-")[0]},
            "issuetype": {"name": issue_type},
            "parent": parent,
            "priority": None,
            "duedate": None,
            "assignee": None,
            "labels": [],
            **fields,
        },
    }


def default_issues() -> dict[str, dict[str, Any]]:
    """The board: one issue per case the coordinator handles."""
    issues = [
        _issue(
            "HA-1",
            "Fix the thing",
            "To Do",
            parent=EPIC,
            priority={"name": "High"},
            duedate="2027-01-31",
            assignee=PERSON,
            labels=["home"],
        ),
        _issue("HA-3", "A story", "To Do", parent=EPIC, issue_type="Story"),
        # A subtask: its Epic is the parent of its parent story.
        _issue("HA-4", "A subtask", "In Review", parent=STORY, issue_type="Subtask"),
        # A status outside the columns lands in the first column.
        _issue("HA-5", "Waiting", "Backlog"),
        _issue("OPS-1", "Shipped", "Done", priority={"name": "Low"}),
    ]
    return {issue["key"]: issue for issue in issues}


class FakeJira:
    """Answers the REST calls of JiraClient from in-memory data."""

    def __init__(self) -> None:
        self.issues = default_issues()
        self.epics = [
            {"key": "HA-10", "fields": {"summary": "Epic One"}},
            {"key": "HA-11", "fields": {"summary": "Empty Epic"}},
        ]
        # Story HA-3 has the Epic as its parent (for the subtask lookup).
        self.parents = {"HA-3": EPIC}
        self.projects = [
            {"key": "HA", "name": "Home"},
            {"key": "OPS", "name": "Operations"},
        ]
        self.projects_last = True
        self.priorities = [
            {"name": "High", "iconUrl": f"{ASSETS}/high.svg"},
            {"name": "Low", "iconUrl": None},
        ]
        self.assignable = [PERSON]
        # (issue key, status) pairs the workflow does not allow.
        self.blocked: set[tuple[str, str]] = set()
        # Path regex -> HTTP status or exception for every matching call.
        self.fail: dict[str, int | Exception] = {}
        # The same for searches whose JQL contains the key.
        self.fail_jql: dict[str, int | Exception] = {}
        self.created: list[dict[str, Any]] = []
        self.updated: dict[str, dict[str, Any]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self._next = 100

    def respond(
        self, method: str, url: URL, status: int = 200, json: Any = None, **kwargs: Any
    ) -> AiohttpClientMockResponse:
        return AiohttpClientMockResponse(method, url, status=status, json=json, **kwargs)

    async def handle(self, method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        path = url.path
        for pattern, failure in self.fail.items():
            if re.search(pattern, path):
                if isinstance(failure, Exception):
                    raise failure
                return self.respond(method, url, failure, text="boom")
        if url.host == URL(ASSETS).host:
            return self.respond(
                method,
                url,
                text="<svg/>",
                headers={"Content-Type": "image/svg+xml; charset=utf-8"},
            )
        route = f"{method.upper()} {path}"
        if route == "GET /rest/api/3/myself":
            return self.respond(method, url, json={"accountId": "account-1", "emailAddress": EMAIL})
        if route == "GET /rest/api/3/project/search":
            return self.respond(
                method, url, json={"values": self.projects, "isLast": self.projects_last}
            )
        if route == "POST /rest/api/3/search/jql":
            for part, failure in self.fail_jql.items():
                if part in data["jql"]:
                    if isinstance(failure, Exception):
                        raise failure
                    return self.respond(method, url, failure, text="boom")
            return self.respond(method, url, json={"issues": self._search(data["jql"])})
        if route == "GET /rest/api/3/priority":
            return self.respond(method, url, json=self.priorities)
        if route == "GET /rest/api/3/user/assignable/search":
            return self.respond(method, url, json=self.assignable)
        if route == "POST /rest/api/3/issue":
            return self._create(method, url, data)
        if match := re.fullmatch(r"/rest/api/3/issue/([^/]+)/transitions", path):
            return self._transitions(method, url, match.group(1), data)
        if match := re.fullmatch(r"/rest/api/3/issue/([^/]+)/comment", path):
            self.comments.setdefault(match.group(1), []).append(data)
            return self.respond(method, url, 201, json={"id": "1"})
        if match := re.fullmatch(r"/rest/api/3/issue/([^/]+)", path):
            key = match.group(1)
            if key not in self.issues:
                return self.respond(method, url, 404, text="Issue does not exist")
            if method.upper() == "PUT":
                self.updated[key] = data
                return self.respond(method, url, 204, text="")
            return self.respond(method, url, json=self._details(key))
        raise AssertionError(f"Unexpected request {route}")

    def _search(self, jql: str) -> list[dict[str, Any]]:
        if "issuetype = Epic" in jql:
            return self.epics
        if match := re.match(r"key in \((.*)\)", jql):
            keys = match.group(1).split(", ")
            return [
                {"key": key, "fields": {"parent": self.parents.get(key)}}
                for key in keys
            ]
        return list(copy.deepcopy(self.issues).values())

    def _create(self, method: str, url: URL, data: dict[str, Any]) -> AiohttpClientMockResponse:
        fields = data["fields"]
        self._next += 1
        key = f"{fields['project']['key']}-{self._next}"
        self.created.append(fields)
        self.issues[key] = _issue(key, fields["summary"], "To Do")
        return self.respond(method, url, 201, json={"key": key})

    def _transitions(
        self, method: str, url: URL, key: str, data: Any
    ) -> AiohttpClientMockResponse:
        columns = ["To Do", "In Progress", "In Review", "Done"]
        if method.upper() == "GET":
            transitions = [
                {"id": str(index), "to": {"name": column}}
                for index, column in enumerate(columns)
                if (key, column) not in self.blocked
            ]
            return self.respond(method, url, json={"transitions": transitions})
        status = columns[int(data["transition"]["id"])]
        self.issues[key]["fields"]["status"] = {"name": status}
        return self.respond(method, url, 204, text="")

    def _details(self, key: str) -> dict[str, Any]:
        issue = copy.deepcopy(self.issues[key])
        fields = issue["fields"]
        fields.update(
            description={"type": "doc"},
            reporter=PERSON,
            created="2026-12-01T10:00:00.000+0000",
            updated="2026-12-02T10:00:00.000+0000",
            comment={
                "comments": [
                    {"id": "7", "author": {"displayName": "Alex Example"}, "created": "x"}
                ]
            },
        )
        if fields["priority"]:
            fields["priority"]["iconUrl"] = f"{ASSETS}/high.svg"
        issue["renderedFields"] = {
            "description": "<p>Details</p>",
            "comment": {"comments": [{"id": "7", "body": "<p>Looks good</p>"}]},
        }
        return issue


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from custom_components."""


@pytest.fixture(autouse=True)
def mock_frontend(hass: HomeAssistant) -> Generator[MagicMock]:
    """Stand in for frontend, http and lovelace (no frontend build in tests).

    The integration only registers the card's static path and module URL.
    """
    hass.config.components.update({"frontend", "http", "lovelace"})
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    hass.data[DATA_EXTRA_MODULE_URL] = MagicMock()
    yield hass.http


@pytest.fixture
def jira(aioclient_mock: AiohttpClientMocker) -> FakeJira:
    """The fake Jira site, answering every request to it and to its assets."""
    fake = FakeJira()
    for host in (SITE, ASSETS):
        pattern = re.compile("^" + re.escape(host) + "/")
        for method in ("get", "post", "put"):
            aioclient_mock.request(method, pattern, side_effect=fake.handle)
    return fake


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Jira Board",
        version=2,
        minor_version=1,
        unique_id=UNIQUE_ID,
        data=dict(ENTRY_DATA),
        options=copy.deepcopy(ENTRY_OPTIONS),
    )


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry
) -> MockConfigEntry:
    """The entry, set up against the fake site."""
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


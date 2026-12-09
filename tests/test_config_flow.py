"""Config flow: user steps, reauth, reconfigure and the options flow."""
from __future__ import annotations

from typing import Any

from aiohttp import ClientError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.jira_board.const import (
    CONF_API_TOKEN,
    CONF_BASE_URL,
    CONF_DEFAULT_PROJECT,
    CONF_EMAIL,
    CONF_PROJECTS,
    DOMAIN,
)
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import ENTRY_DATA, ENTRY_OPTIONS, SITE, TOKEN, UNIQUE_ID, FakeJira

USER_INPUT = {
    CONF_BASE_URL: " https://Example.atlassian.net/ ",
    CONF_EMAIL: "User@Example.com ",
    CONF_API_TOKEN: TOKEN,
}
ERRORS = pytest.mark.parametrize(
    ("failure", "error"),
    [
        (401, "invalid_auth"),
        (403, "invalid_auth"),
        (500, "cannot_connect"),
        (ClientError("down"), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
        (RuntimeError("bug"), "unknown"),
    ],
)


async def _start_user_flow(hass: HomeAssistant) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


# User steps


async def test_user_flow(hass: HomeAssistant, jira: FakeJira) -> None:
    result = await _start_user_flow(hass)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "projects"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PROJECTS: ["HA", "OPS"]}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "default_project"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEFAULT_PROJECT: "OPS"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Jira Board"
    # Site and email normalised; credentials in data, projects in options.
    assert result["data"] == ENTRY_DATA
    assert result["options"] == {CONF_PROJECTS: ["HA", "OPS"], CONF_DEFAULT_PROJECT: "OPS"}
    assert result["result"].unique_id == UNIQUE_ID
    assert result["result"].version == 2
    await hass.async_block_till_done()
    assert result["result"].state is ConfigEntryState.LOADED


async def test_user_flow_adds_scheme(hass: HomeAssistant, jira: FakeJira) -> None:
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_BASE_URL: "example.atlassian.net"}
    )
    assert result["step_id"] == "projects"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PROJECTS: ["HA"]})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEFAULT_PROJECT: "HA"}
    )
    assert result["data"][CONF_BASE_URL] == SITE


@ERRORS
async def test_user_errors_recover(
    hass: HomeAssistant, jira: FakeJira, failure: Any, error: str
) -> None:
    result = await _start_user_flow(hass)
    jira.fail["/myself"] = failure
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    jira.fail.clear()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["step_id"] == "projects"


async def test_user_no_projects(hass: HomeAssistant, jira: FakeJira) -> None:
    result = await _start_user_flow(hass)
    jira.projects = []
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["errors"] == {"base": "no_projects_found"}


async def test_user_no_projects_selected(hass: HomeAssistant, jira: FakeJira) -> None:
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PROJECTS: []})
    assert result["step_id"] == "projects"
    assert result["errors"] == {"base": "no_projects_selected"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PROJECTS: ["HA"]})
    assert result["step_id"] == "default_project"


async def test_user_already_configured(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await _start_user_flow(hass)
    # Differently spelled, the same account.
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# Reauth


async def test_reauth(hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    placeholders = result["description_placeholders"]
    assert (placeholders["base_url"], placeholders["email"]) == (SITE, ENTRY_DATA[CONF_EMAIL])

    jira.fail["/myself"] = 401
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "still-wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    jira.fail.clear()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "new-token"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_API_TOKEN] == "new-token"
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED


# Reconfigure


async def test_reconfigure(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_API_TOKEN: "new-token"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data == {**ENTRY_DATA, CONF_API_TOKEN: "new-token"}
    assert config_entry.options == ENTRY_OPTIONS
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED


@ERRORS
async def test_reconfigure_errors_recover(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry, failure: Any, error: str
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    jira.fail["/project/search"] = failure
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    jira.fail.clear()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["reason"] == "reconfigure_successful"


async def test_reconfigure_other_account(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_EMAIL: "other@example.com"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert config_entry.data == ENTRY_DATA


# Options


async def test_options_flow(
    hass: HomeAssistant, jira: FakeJira, loaded_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PROJECTS: ["HA"], CONF_DEFAULT_PROJECT: "OPS"}
    )
    assert result["errors"] == {"base": "default_not_in_projects"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PROJECTS: [], CONF_DEFAULT_PROJECT: "HA"}
    )
    assert result["errors"] == {"base": "no_projects_selected"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PROJECTS: ["OPS"], CONF_DEFAULT_PROJECT: "OPS"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert loaded_entry.options == {CONF_PROJECTS: ["OPS"], CONF_DEFAULT_PROJECT: "OPS"}
    # Reloaded with the new projects; credentials untouched.
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert loaded_entry.runtime_data.projects == ["OPS"]
    assert loaded_entry.data == ENTRY_DATA


@pytest.mark.parametrize(
    ("failure", "reason"),
    [(401, "invalid_auth"), (ClientError("down"), "cannot_connect"), (RuntimeError(), "unknown")],
)
async def test_options_flow_aborts(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry, failure: Any, reason: str
) -> None:
    config_entry.add_to_hass(hass)
    jira.fail["/myself"] = failure
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


async def test_options_flow_no_projects(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    jira.projects = []
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_projects_found"

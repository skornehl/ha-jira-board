"""Setup, unload, migration and the card registration."""
from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from aiohttp import ClientError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.jira_board import CARD_URL_PATH, CARD_VERSION, async_migrate_entry
from custom_components.jira_board.const import (
    CONF_API_TOKEN,
    CONF_BASE_URL,
    CONF_DEFAULT_PROJECT,
    CONF_EMAIL,
    CONF_PROJECTS,
    DOMAIN,
)
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import ENTRY_DATA, ENTRY_OPTIONS, SITE, TO_DO, TOKEN, UNIQUE_ID, FakeJira


async def test_setup_and_unload(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, mock_frontend: MagicMock
) -> None:
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(TO_DO) is not None
    # The card is served and loaded with the current version.
    mock_frontend.async_register_static_paths.assert_awaited_once()
    (config,) = mock_frontend.async_register_static_paths.await_args.args[0]
    assert config.url_path == CARD_URL_PATH
    assert config.path.endswith("www/jira-board-card.js")

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED
    # The actions stay registered (async_setup) and say the board isn't loaded.
    assert hass.services.has_service(DOMAIN, "get_issue")


async def test_device(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), loaded_entry.entry_id)
    assert device.identifiers == {(DOMAIN, loaded_entry.entry_id)}
    assert device.name == "Jira Board"
    assert device.manufacturer == "Atlassian"
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    assert device.configuration_url == SITE
    entities = er.async_entries_for_device(er.async_get(hass), device.id)
    assert sorted(entity.unique_id for entity in entities) == sorted(
        f"{loaded_entry.entry_id}_{slug}" for slug in ("to_do", "in_progress", "in_review", "done")
    )


async def test_auth_failure_starts_reauth(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry
) -> None:
    jira.fail["/search/jql"] = 401
    config_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


@pytest.mark.parametrize("failure", [500, ClientError("down"), TimeoutError()])
async def test_not_ready(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry, failure: Any
) -> None:
    jira.fail["/search/jql"] = failure
    config_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


# Migration from version 1


def _v1_entry(data: dict[str, Any], options: dict[str, Any], unique_id: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, title="Jira Board", version=1, unique_id=unique_id, data=data, options=options
    )


V1_DATA = {
    CONF_BASE_URL: "https://Example.atlassian.net/",
    CONF_EMAIL: "User@Example.com",
    CONF_API_TOKEN: "old-token",
    CONF_PROJECTS: ["HA"],
    CONF_DEFAULT_PROJECT: "HA",
    "scan_interval": 120,
}


async def test_migrate_v1_data_only(hass: HomeAssistant, jira: FakeJira) -> None:
    entry = _v1_entry(dict(V1_DATA), {}, "https://Example.atlassian.net/::User@Example.com")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 1)
    assert entry.data == {CONF_BASE_URL: SITE, CONF_EMAIL: "user@example.com", CONF_API_TOKEN: "old-token"}
    assert entry.options == {CONF_PROJECTS: ["HA"], CONF_DEFAULT_PROJECT: "HA"}
    assert entry.unique_id == UNIQUE_ID


async def test_migrate_v1_options_win(hass: HomeAssistant, jira: FakeJira) -> None:
    """The options flow of version 1 saved everything to options, which overrode data."""
    entry = _v1_entry(dict(V1_DATA), {**ENTRY_DATA, **ENTRY_OPTIONS}, "old-id")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.data == ENTRY_DATA
    assert entry.options == ENTRY_OPTIONS
    assert entry.unique_id == UNIQUE_ID


async def test_migrate_keeps_entity_ids(hass: HomeAssistant, jira: FakeJira) -> None:
    """Entities of an existing entry keep their entity IDs (no device before)."""
    entry = _v1_entry(dict(V1_DATA), {}, "old-id")
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for slug in ("to_do", "in_progress", "in_review", "done"):
        registry.async_get_or_create(
            "todo", DOMAIN, f"{entry.entry_id}_{slug}", config_entry=entry, suggested_object_id=slug
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("todo.to_do") is not None
    assert hass.states.get("todo.done") is not None
    assert hass.states.get(TO_DO) is None
    assert registry.async_get("todo.to_do").device_id is not None


async def test_migrate_duplicate_keeps_unique_id(
    hass: HomeAssistant, jira: FakeJira, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    entry = _v1_entry(dict(V1_DATA), {}, "old-id")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 2
    assert entry.unique_id == "old-id"


async def test_migrate_from_newer_version_fails(hass: HomeAssistant, jira: FakeJira) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=3, data=dict(ENTRY_DATA), options=ENTRY_OPTIONS)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    # Newer Home Assistant refuses before it asks the integration.
    assert not await async_migrate_entry(hass, entry)


async def test_no_yaml_config(hass: HomeAssistant) -> None:
    """Configuration in YAML is not supported, setup still registers the actions."""
    assert await async_setup_component(hass, DOMAIN, {})
    assert hass.services.has_service(DOMAIN, "add_comment")


# Dashboard resource of the card


async def _setup_with_resources(
    hass: HomeAssistant, hass_storage: dict[str, Any], items: list[dict[str, Any]]
) -> ResourceStorageCollection:
    hass_storage["lovelace_resources"] = {
        "version": 1,
        "minor_version": 1,
        "key": "lovelace_resources",
        "data": {"items": items},
    }
    resources = ResourceStorageCollection(hass, MagicMock())
    hass.data[LOVELACE_DATA] = MagicMock(resources=resources)
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    return resources


async def test_card_resource_moves_to_current_version(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    resources = await _setup_with_resources(
        hass,
        hass_storage,
        [
            {"id": "a", "url": f"{CARD_URL_PATH}?v=24", "type": "module"},
            {"id": "b", "url": CARD_URL_PATH, "type": "module"},
            {"id": "c", "url": f"{CARD_URL_PATH}?v={CARD_VERSION}", "type": "module"},
            {"id": "d", "url": "/local/other-card.js", "type": "module"},
        ],
    )
    urls = {item["id"]: item["url"] for item in resources.async_items()}
    assert urls == {
        "a": f"{CARD_URL_PATH}?v={CARD_VERSION}",
        "b": f"{CARD_URL_PATH}?v={CARD_VERSION}",
        "c": f"{CARD_URL_PATH}?v={CARD_VERSION}",
        "d": "/local/other-card.js",
    }


async def test_card_resource_update_error_is_logged(
    hass: HomeAssistant, hass_storage: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    with patch.object(
        ResourceStorageCollection,
        "async_update_item",
        side_effect=HomeAssistantError("read only"),
    ):
        await _setup_with_resources(
            hass, hass_storage, [{"id": "a", "url": f"{CARD_URL_PATH}?v=1", "type": "module"}]
        )
    assert "Could not update the dashboard resource" in caplog.text


async def test_card_resource_yaml_mode_untouched(hass: HomeAssistant) -> None:
    hass.data[LOVELACE_DATA] = MagicMock(resources=MagicMock(spec=[]))
    assert await async_setup_component(hass, DOMAIN, {})


async def test_token_not_logged(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    assert TOKEN not in caplog.text

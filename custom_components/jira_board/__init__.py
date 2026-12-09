"""The Jira Board integration - a live, drag-and-drop Kanban view of Jira issues.

Each board column (To Do / In Progress / In Review / Done) is exposed as its
own `todo.*` entity. Moving a card between columns in a compatible frontend
(e.g. the Hakanban Lovelace card, HACS: neilellis/hakanban) transitions the
underlying Jira issue via the REST API - this is a genuine two-way sync, not
a one-off import.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import JiraClient
from .const import (
    CONF_API_TOKEN,
    CONF_BASE_URL,
    CONF_DEFAULT_PROJECT,
    CONF_EMAIL,
    CONF_PROJECTS,
    DOMAIN,
)
from .coordinator import JiraBoardConfigEntry, JiraBoardCoordinator
from .helpers import make_unique_id, normalize_base_url, normalize_email
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.TODO]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Bump on every change to www/jira-board-card.js. Appended as a query
# string on the registered URL purely for cache-busting - browsers treat a
# different URL as a different resource, so this is what actually
# guarantees a client picks up a new card version instead of possibly
# serving a stale cached copy despite cache_headers=False below (that flag
# only affects HA's own response headers, not whatever caching heuristics
# the browser decides to apply on its own).
# A dashboard resource for the card (see README, Companion App) is moved to
# the new version at setup as well.
CARD_VERSION = "26"
CARD_URL_PATH = f"/{DOMAIN}_static/jira-board-card.js"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions and the card, once per Home Assistant run."""
    async_setup_services(hass)
    await _async_register_frontend(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: JiraBoardConfigEntry) -> bool:
    """Set up one Jira site and account."""
    client = JiraClient(
        async_get_clientsession(hass),
        entry.data[CONF_BASE_URL],
        entry.data[CONF_EMAIL],
        entry.data[CONF_API_TOKEN],
    )
    coordinator = JiraBoardCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: JiraBoardConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, entry: JiraBoardConfigEntry) -> bool:
    """Migrate an entry to the current layout.

    Version 1 kept the projects in `data` and wrote everything the options
    flow showed (credentials included) to `options`, where it overrode
    `data`. Version 2 keeps the site and the credentials in `data` and the
    projects in `options`; the unique ID is the normalised site and email.
    """
    if entry.version > 2:
        # Set up by a newer version of the integration.
        return False

    if entry.version == 1:
        # The options flow of version 1 saved every key it showed, so a key
        # in options is the newer value.
        merged: dict[str, Any] = {**entry.data, **entry.options}
        base_url = normalize_base_url(merged[CONF_BASE_URL])
        email = normalize_email(merged[CONF_EMAIL])
        unique_id: str | None = make_unique_id(base_url, email)
        if any(
            other.unique_id == unique_id
            for other in hass.config_entries.async_entries(DOMAIN)
            if other.entry_id != entry.entry_id
        ):
            # Two entries for the same account: keep the unique ID as it was.
            unique_id = entry.unique_id
        hass.config_entries.async_update_entry(
            entry,
            data={
                CONF_BASE_URL: base_url,
                CONF_EMAIL: email,
                CONF_API_TOKEN: merged[CONF_API_TOKEN],
            },
            options={
                CONF_PROJECTS: list(merged[CONF_PROJECTS]),
                CONF_DEFAULT_PROJECT: merged[CONF_DEFAULT_PROJECT],
            },
            unique_id=unique_id,
            version=2,
            minor_version=1,
        )
        _LOGGER.debug("Migrated entry %s to version 2", entry.entry_id)

    return True


async def _async_register_frontend(hass: HomeAssistant) -> None:
    """Serve the bundled jira-board-card.js and auto-load it everywhere."""
    www_dir = Path(__file__).parent / "www"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL_PATH, str(www_dir / "jira-board-card.js"), cache_headers=False)]
    )
    add_extra_js_url(hass, f"{CARD_URL_PATH}?v={CARD_VERSION}")
    await _async_update_card_resource(hass)


async def _async_update_card_resource(hass: HomeAssistant) -> None:
    """Keep a dashboard resource for the card on the current CARD_VERSION.

    The Companion App doesn't load add_extra_js_url, so the README has users
    add the card as a dashboard resource. Unless that URL changes with the
    card too, the app keeps the old card from its cache. Only resources kept
    in storage are changed; YAML resources stay as written.
    """
    lovelace = hass.data.get(LOVELACE_DATA)
    if lovelace is None or not isinstance(lovelace.resources, ResourceStorageCollection):
        return
    resources = lovelace.resources
    # Loads the resources from storage if nothing has so far.
    await resources.async_get_info()
    for item in resources.async_items():
        parts = urlsplit(item.get("url", ""))
        if parts.path != CARD_URL_PATH:
            continue
        url = urlunsplit(parts._replace(query=f"v={CARD_VERSION}"))
        if url == item["url"]:
            continue
        try:
            await resources.async_update_item(item["id"], {"url": url})
        except HomeAssistantError as err:
            _LOGGER.warning("Could not update the dashboard resource %s: %s", item["url"], err)
            continue
        _LOGGER.info("Dashboard resource for the card now loads %s", url)

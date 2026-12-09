"""Actions behind the card's detail popup: fetch, edit and comment on an issue.

Registered once in async_setup (not per entry), so they exist even while no
board is loaded and say so instead of being missing.
"""
from __future__ import annotations

import logging
from typing import Any

from aiohttp import ClientError
import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er

from .api import JiraApiError, format_issue_for_card
from .const import DOMAIN, ISSUE_KEY_RE
from .coordinator import JiraBoardConfigEntry, JiraBoardCoordinator
from .helpers import async_call_jira

_LOGGER = logging.getLogger(__name__)

SERVICE_GET_ISSUE = "get_issue"
SERVICE_UPDATE_ISSUE = "update_issue"
SERVICE_ADD_COMMENT = "add_comment"
ATTR_ISSUE_KEY = "issue_key"
ATTR_BOARD_ENTITY_ID = "board_entity_id"
ATTR_SUMMARY = "summary"
ATTR_DESCRIPTION = "description"
ATTR_COMMENT = "comment"
ATTR_PRIORITY = "priority"
ATTR_DUE_DATE = "due_date"
ATTR_ASSIGNEE_ACCOUNT_ID = "assignee_account_id"
ATTR_LABELS = "labels"

GET_ISSUE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ISSUE_KEY): cv.string,
        vol.Optional(ATTR_BOARD_ENTITY_ID): cv.entity_id,
    }
)
UPDATE_ISSUE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ISSUE_KEY): cv.string,
        vol.Optional(ATTR_BOARD_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_SUMMARY): cv.string,
        # Optional and distinct from "" on purpose: omitted means "leave
        # the description untouched", "" means "clear it" - see
        # JiraClient.update_issue's docstring for why the card only ever
        # sends this when its textarea was actually edited.
        vol.Optional(ATTR_DESCRIPTION): cv.string,
        # Unlike description, always sent by the card (never lossy, so
        # there's no "only if changed" guard) - see JiraClient.
        # update_issue's docstring.
        vol.Optional(ATTR_PRIORITY): cv.string,
        vol.Optional(ATTR_DUE_DATE): cv.string,
        vol.Optional(ATTR_ASSIGNEE_ACCOUNT_ID): cv.string,
        vol.Optional(ATTR_LABELS): [cv.string],
    }
)
ADD_COMMENT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ISSUE_KEY): cv.string,
        vol.Optional(ATTR_BOARD_ENTITY_ID): cv.entity_id,
        vol.Required(ATTR_COMMENT): cv.string,
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_ISSUE,
        _async_get_issue,
        schema=GET_ISSUE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_UPDATE_ISSUE, _async_update_issue, schema=UPDATE_ISSUE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ADD_COMMENT, _async_add_comment, schema=ADD_COMMENT_SCHEMA
    )


def _get_coordinator(call: ServiceCall) -> JiraBoardCoordinator:
    """Pick which configured board should serve this call.

    The card always passes its own column entity's ID along, so a second
    board (second config entry, e.g. a different Jira site - see the
    "single site per entry" limitation in the README) routes correctly
    instead of silently hitting whichever entry happens to be first. Falls
    back to the first loaded board if no entity is given (covers the common
    single-board case, and any caller that omits it).
    """
    hass = call.hass
    if board_entity_id := call.data.get(ATTR_BOARD_ENTITY_ID):
        entity = er.async_get(hass).async_get(board_entity_id)
        if entity is None or entity.platform != DOMAIN or entity.config_entry_id is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_board_entity",
                translation_placeholders={"entity_id": board_entity_id},
            )
        entry: JiraBoardConfigEntry | None = hass.config_entries.async_get_entry(
            entity.config_entry_id
        )
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        return entry.runtime_data
    entries: list[JiraBoardConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return entries[0].runtime_data


def _get_issue_key(call: ServiceCall) -> str:
    """The issue key of the call, checked before it goes into a REST path."""
    issue_key = str(call.data[ATTR_ISSUE_KEY]).strip().upper()
    if not ISSUE_KEY_RE.match(issue_key):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="invalid_issue_key",
            translation_placeholders={"issue_key": str(call.data[ATTR_ISSUE_KEY])},
        )
    return issue_key


async def _async_get_issue(call: ServiceCall) -> ServiceResponse:
    coordinator = _get_coordinator(call)
    issue_key = _get_issue_key(call)
    issue = await async_call_jira(
        coordinator.client.get_issue(issue_key), "get_issue_failed", issue_key=issue_key
    )
    result: dict[str, Any] = format_issue_for_card(issue, coordinator.client.base_url)
    # Swap the hotlinked priority icon URL for the coordinator's
    # already-embedded data: URI when available - see coordinator.py's
    # async_embed_asset docstring for why the board's cards don't hotlink
    # it either.
    for p in coordinator.all_priorities:
        if p["name"] == result.get("priority") and p.get("icon_data"):
            result["priority_icon"] = p["icon_data"]
            break
    # Same embed-not-hotlink treatment for assignee/reporter avatars -
    # format_issue_for_card's _person() hands back the raw hotlinked
    # avatarUrls straight from Jira, since it has no access to the
    # coordinator's asset cache (pure data reshaping, no API calls of
    # its own) - swap them here instead, same as priority_icon above.
    for person_key in ("assignee", "reporter"):
        person = result.get(person_key)
        if person and person.get("avatar"):
            person["avatar"] = await coordinator.async_embed_asset(person["avatar"])
    # Fetched fresh per popup-open rather than cached on the
    # coordinator like all_epics/all_priorities: unlike those, "who
    # can be assigned" is per-project, not board-wide, and only ever
    # needed while the edit form's assignee dropdown is actually open
    # - not worth carrying on every poll for something used this
    # rarely.
    try:
        assignable = await coordinator.client.list_assignable_users(result["project"])
    except (JiraApiError, ClientError, TimeoutError) as err:
        _LOGGER.warning(
            "Could not fetch assignable users for %s: %s - edit popup's assignee "
            "dropdown will just show the issue's current assignee",
            result["project"],
            err,
        )
        result["assignable_users"] = []
    else:
        result["assignable_users"] = [
            {
                "account_id": u["account_id"],
                "name": u["name"],
                # Same embed-not-hotlink treatment as everything else
                # image-shaped (coordinator.py's async_embed_asset).
                "avatar": await coordinator.async_embed_asset(u["avatar_url"]),
            }
            for u in assignable
        ]
    return result


async def _async_update_issue(call: ServiceCall) -> None:
    coordinator = _get_coordinator(call)
    issue_key = _get_issue_key(call)
    await async_call_jira(
        coordinator.client.update_issue(
            issue_key,
            call.data[ATTR_SUMMARY],
            description=call.data.get(ATTR_DESCRIPTION),
            priority=call.data.get(ATTR_PRIORITY),
            due_date=call.data.get(ATTR_DUE_DATE),
            assignee_account_id=call.data.get(ATTR_ASSIGNEE_ACCOUNT_ID),
            labels=call.data.get(ATTR_LABELS),
        ),
        "update_issue_failed",
        issue_key=issue_key,
    )
    # The card shows "KEY  summary" straight from the coordinator's
    # cached data - without this, a renamed issue would only catch up
    # on the board itself after the next poll, even though the popup
    # that just saved it already shows the new text.
    await coordinator.async_request_refresh()


async def _async_add_comment(call: ServiceCall) -> None:
    coordinator = _get_coordinator(call)
    issue_key = _get_issue_key(call)
    await async_call_jira(
        coordinator.client.add_comment(issue_key, call.data[ATTR_COMMENT]),
        "add_comment_failed",
        issue_key=issue_key,
    )

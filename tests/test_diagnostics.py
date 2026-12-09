"""Diagnostics: settings and counts, nothing secret or personal."""
from __future__ import annotations

import json

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.jira_board.diagnostics import async_get_config_entry_diagnostics
from homeassistant.core import HomeAssistant

from .conftest import EMAIL, ENTRY_OPTIONS, SITE, TOKEN


async def test_diagnostics(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    result = await async_get_config_entry_diagnostics(hass, loaded_entry)
    assert result["entry"] == {
        "version": 2,
        "minor_version": 1,
        "data": {"base_url": "**REDACTED**", "email": "**REDACTED**", "api_token": "**REDACTED**"},
        "options": ENTRY_OPTIONS,
    }
    assert result["coordinator"] == {
        "last_update_success": True,
        "update_interval": "0:02:00",
        "projects": ["HA", "OPS"],
        "default_project": "HA",
        "issues_per_column": {"To Do": 3, "In Progress": 0, "In Review": 1, "Done": 1},
        "epics": 2,
        "priorities": ["High", "Low"],
        "pending_local_moves": 0,
    }
    dumped = json.dumps(result)
    for secret in (SITE, EMAIL, TOKEN, "Fix the thing", "Alex Example"):
        assert secret not in dumped

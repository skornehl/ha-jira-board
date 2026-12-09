"""Diagnostics: the entry's settings and what the last poll found, without issue content."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_API_TOKEN, CONF_BASE_URL, CONF_EMAIL
from .coordinator import JiraBoardConfigEntry

TO_REDACT = {CONF_API_TOKEN, CONF_BASE_URL, CONF_EMAIL}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: JiraBoardConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    data = coordinator.data or {}
    return {
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "update_interval": str(coordinator.update_interval),
            "projects": coordinator.projects,
            "default_project": coordinator.default_project,
            # Counts only: summaries, people and labels are the user's data.
            "issues_per_column": {column: len(issues) for column, issues in data.items()},
            "epics": len(coordinator.all_epics),
            "priorities": [p["name"] for p in coordinator.all_priorities],
            "pending_local_moves": len(coordinator.just_moved),
        },
    }

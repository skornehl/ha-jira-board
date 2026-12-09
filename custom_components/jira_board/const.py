"""Constants for the Jira Board integration."""

import re
from typing import Final

DOMAIN: Final = "jira_board"

CONF_BASE_URL: Final = "base_url"
CONF_EMAIL: Final = "email"
CONF_API_TOKEN: Final = "api_token"
CONF_PROJECTS: Final = "projects"
CONF_DEFAULT_PROJECT: Final = "default_project"

DEFAULT_SCAN_INTERVAL_SECONDS: Final = 120

# Board columns, in display order. Value = Jira status name (must match
# exactly, case-sensitive, as returned by the Jira REST API / used as
# `to.name` on issue transitions). This is the union of statuses seen across
# the projects this was built against; not every project's workflow
# necessarily offers every column as a valid transition target - a move that
# isn't a valid transition for a given issue is rejected with an error and
# reverted on the next coordinator refresh.
COLUMNS: Final[list[str]] = ["To Do", "In Progress", "In Review", "Done"]

# Slug of each column: the entity's unique ID suffix and translation key
# (the entity ID of a new entry is e.g. todo.jira_board_to_do).
COLUMN_SLUGS: Final[dict[str, str]] = {
    "To Do": "to_do",
    "In Progress": "in_progress",
    "In Review": "in_review",
    "Done": "done",
}

# A Jira issue key, e.g. "HA-42": project key (an uppercase letter, then
# uppercase letters, digits or underscores), a dash and the issue number.
# Checked before a key from an action goes into a REST path.
ISSUE_KEY_RE: Final = re.compile(r"^[A-Z][A-Z0-9_]*-\d+$")

# JQL fragment: only issues that are "live" on the board (not older resolved
# work) - Done issues resolved more than N days ago are excluded so the
# board doesn't accumulate ancient history forever.
DONE_RETENTION_DAYS: Final = 14

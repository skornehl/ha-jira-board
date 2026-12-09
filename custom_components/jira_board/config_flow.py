"""Config flow for the Jira Board integration.

Three steps: credentials -> pick which projects to track (multi-select,
populated live from the account's actual Jira projects, not free-typed
keys) -> pick which of those is the default for brand-new cards.

The site and the credentials go to the entry's `data` (changed by the
reauth and reconfigure flows), the projects to its `options` (changed by
the options flow).
"""
from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from aiohttp import ClientError
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import JiraApiError, JiraClient, Project
from .const import (
    CONF_API_TOKEN,
    CONF_BASE_URL,
    CONF_DEFAULT_PROJECT,
    CONF_EMAIL,
    CONF_PROJECTS,
    DOMAIN,
)
from .coordinator import JiraBoardConfigEntry
from .helpers import make_unique_id, normalize_base_url, normalize_email

_LOGGER = logging.getLogger(__name__)

URL_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.URL)
)
EMAIL_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL, autocomplete="username")
)
TOKEN_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(
        type=selector.TextSelectorType.PASSWORD, autocomplete="current-password"
    )
)


def _credentials_schema(base_url: str | None = None, email: str | None = None) -> vol.Schema:
    """Site, email and API token; the site and email pre-filled when known."""
    url_key = (
        vol.Required(CONF_BASE_URL)
        if base_url is None
        else vol.Required(CONF_BASE_URL, default=base_url)
    )
    email_key = (
        vol.Required(CONF_EMAIL) if email is None else vol.Required(CONF_EMAIL, default=email)
    )
    return vol.Schema(
        {
            url_key: URL_SELECTOR,
            email_key: EMAIL_SELECTOR,
            vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR,
        }
    )


def _project_options(projects: list[Project]) -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(value=p["key"], label=f"{p['key']} — {p['name']}")
        for p in projects
    ]


def _projects_schema(projects: list[Project]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_PROJECTS): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=_project_options(projects),
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            )
        }
    )


def _default_project_schema(chosen_keys: list[str]) -> vol.Schema:
    options = [selector.SelectOptionDict(value=k, label=k) for k in chosen_keys]
    return vol.Schema(
        {
            vol.Required(CONF_DEFAULT_PROJECT, default=chosen_keys[0]): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=options, mode=selector.SelectSelectorMode.DROPDOWN
                )
            )
        }
    )


def _options_schema(
    all_projects: list[Project], current_projects: list[str], current_default: str
) -> vol.Schema:
    project_options = _project_options(all_projects)
    # Default-project options intentionally stay the *full* project list
    # here, not just the currently-tracked ones: HA's selectors aren't
    # reactive to each other within one step, so there's no way to narrow
    # this dropdown live to whatever's mid-edit in the projects field above
    # it. Picking a default outside the submitted projects is instead
    # rejected server-side (see JiraBoardOptionsFlow.async_step_init).
    return vol.Schema(
        {
            vol.Required(CONF_PROJECTS, default=current_projects): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=project_options,
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
            vol.Required(
                CONF_DEFAULT_PROJECT, default=current_default
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=project_options, mode=selector.SelectSelectorMode.DROPDOWN
                )
            ),
        }
    )


async def _async_validate(
    hass: HomeAssistant, base_url: str, email: str, api_token: str
) -> tuple[str | None, list[Project]]:
    """Log in and list the visible projects.

    Returns the form error (None when the login worked) and the projects.
    """
    client = JiraClient(async_get_clientsession(hass), base_url, email, api_token)
    try:
        await client.test_auth()
        projects = await client.list_projects()
    except JiraApiError as err:
        # 403: Jira denies the basic login, e.g. until a CAPTCHA was solved
        # in the browser.
        if err.status in (401, 403):
            return "invalid_auth", []
        return "cannot_connect", []
    except (ClientError, TimeoutError):
        return "cannot_connect", []
    except Exception:
        _LOGGER.exception("Unexpected error validating Jira credentials")
        return "unknown", []
    return None, projects


class JiraBoardConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Jira Board."""

    VERSION = 2
    MINOR_VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._projects: list[str] = []
        self._available_projects: list[Project] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            base_url = normalize_base_url(user_input[CONF_BASE_URL])
            email = normalize_email(user_input[CONF_EMAIL])
            await self.async_set_unique_id(make_unique_id(base_url, email))
            self._abort_if_unique_id_configured()
            error, self._available_projects = await _async_validate(
                self.hass, base_url, email, user_input[CONF_API_TOKEN]
            )
            if error is None and not self._available_projects:
                error = "no_projects_found"
            if error is None:
                self._data = {
                    CONF_BASE_URL: base_url,
                    CONF_EMAIL: email,
                    CONF_API_TOKEN: user_input[CONF_API_TOKEN],
                }
                return await self.async_step_projects()
            errors["base"] = error

        # On an error the form keeps the site and email, not the token.
        suggested = {
            key: user_input[key] for key in (CONF_BASE_URL, CONF_EMAIL) if user_input
        }
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_credentials_schema(), suggested),
            errors=errors,
        )

    async def async_step_projects(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_PROJECTS):
                errors["base"] = "no_projects_selected"
            else:
                self._projects = list(user_input[CONF_PROJECTS])
                return await self.async_step_default_project()

        return self.async_show_form(
            step_id="projects",
            data_schema=_projects_schema(self._available_projects),
            errors=errors,
        )

    async def async_step_default_project(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title="Jira Board",
                data=self._data,
                options={
                    CONF_PROJECTS: self._projects,
                    CONF_DEFAULT_PROJECT: user_input[CONF_DEFAULT_PROJECT],
                },
            )

        return self.async_show_form(
            step_id="default_project",
            data_schema=_default_project_schema(self._projects),
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Jira rejected the API token: ask for a new one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            error, _ = await _async_validate(
                self.hass,
                entry.data[CONF_BASE_URL],
                entry.data[CONF_EMAIL],
                user_input[CONF_API_TOKEN],
            )
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_TOKEN: user_input[CONF_API_TOKEN]}
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR}),
            description_placeholders={
                "base_url": entry.data[CONF_BASE_URL],
                "email": entry.data[CONF_EMAIL],
            },
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter the site, email and API token of the entry again.

        The site and email identify the account (the unique ID), so they may
        only change in spelling; another account is a new entry.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            base_url = normalize_base_url(user_input[CONF_BASE_URL])
            email = normalize_email(user_input[CONF_EMAIL])
            await self.async_set_unique_id(make_unique_id(base_url, email))
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            error, _ = await _async_validate(
                self.hass, base_url, email, user_input[CONF_API_TOKEN]
            )
            if error is None:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_BASE_URL: base_url,
                        CONF_EMAIL: email,
                        CONF_API_TOKEN: user_input[CONF_API_TOKEN],
                    },
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_credentials_schema(entry.data[CONF_BASE_URL], entry.data[CONF_EMAIL]),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: JiraBoardConfigEntry) -> JiraBoardOptionsFlow:
        return JiraBoardOptionsFlow()


class JiraBoardOptionsFlow(OptionsFlowWithReload):
    """Change which projects are tracked and the default project later,
    without removing and re-adding the whole integration."""

    def __init__(self) -> None:
        self._available_projects: list[Project] = []

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self.config_entry
        current_projects: list[str] = list(entry.options[CONF_PROJECTS])
        current_default: str = entry.options[CONF_DEFAULT_PROJECT]

        if not self._available_projects:
            error, self._available_projects = await _async_validate(
                self.hass,
                entry.data[CONF_BASE_URL],
                entry.data[CONF_EMAIL],
                entry.data[CONF_API_TOKEN],
            )
            if error is not None:
                return self.async_abort(reason=error)
            if not self._available_projects:
                return self.async_abort(reason="no_projects_found")

        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_PROJECTS):
                errors["base"] = "no_projects_selected"
            elif user_input[CONF_DEFAULT_PROJECT] not in user_input[CONF_PROJECTS]:
                errors["base"] = "default_not_in_projects"
            else:
                return self.async_create_entry(
                    data={
                        CONF_PROJECTS: list(user_input[CONF_PROJECTS]),
                        CONF_DEFAULT_PROJECT: user_input[CONF_DEFAULT_PROJECT],
                    }
                )
            current_projects = list(user_input.get(CONF_PROJECTS) or [])
            current_default = user_input[CONF_DEFAULT_PROJECT]

        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(
                self._available_projects, current_projects, current_default
            ),
            errors=errors,
        )

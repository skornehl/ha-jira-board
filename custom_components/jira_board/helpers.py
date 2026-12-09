"""Helpers shared by the setup, the config flow, the actions and the todo platform."""
from __future__ import annotations

from collections.abc import Awaitable
from urllib.parse import urlsplit, urlunsplit

from aiohttp import ClientError

from homeassistant.exceptions import HomeAssistantError

from .api import JiraApiError
from .const import DOMAIN


def normalize_base_url(url: str) -> str:
    """The site URL with a scheme, without spaces, trailing slash or upper-case host."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", "")
    )


def normalize_email(email: str) -> str:
    """The email without spaces, in lower case."""
    return email.strip().lower()


def make_unique_id(base_url: str, email: str) -> str:
    """The unique ID of an entry: one per site and account."""
    return f"{base_url}::{email}"


async def async_call_jira[T](
    request: Awaitable[T], translation_key: str, **placeholders: str
) -> T:
    """Await a Jira request from an action; raise its errors as HomeAssistantError.

    An error answer from Jira uses translation_key with the placeholders and
    the error; a network error is "cannot_connect".
    """
    try:
        return await request
    except JiraApiError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=translation_key,
            translation_placeholders={**placeholders, "error": str(err)},
        ) from err
    except (ClientError, TimeoutError) as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"error": str(err) or type(err).__name__},
        ) from err

"""Config flow for the WebMenü4HA integration."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
import logging
import re
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .client import (
    WebMenueAuthError,
    WebMenueClient,
    WebMenueConnectionError,
    WebMenueError,
    WebMenueProtocolError,
    mask,
)
from .const import (
    CONF_EXCLUDED_DATES,
    CONF_EXCLUDED_WEEKDAYS,
    CONF_HIDE_ADDITIVES,
    CONF_MASK_TITLE,
    CONF_MEAL_DURATION,
    CONF_MEAL_TIME,
    CONF_SHORT_CALENDAR_TITLE,
    CONF_UPDATE_HOURS,
    CONF_URL,
    CONF_WEEKS_AHEAD,
    DEFAULT_MEAL_DURATION,
    DEFAULT_UPDATE_HOURS,
    DEFAULT_WEEKS_AHEAD,
    DOMAIN,
    UPDATE_HOURS_CHOICES,
)

_LOGGER = logging.getLogger(__name__)


# The settings form is used twice (setup step 2 and the options dialog), so the
# schema and the date check live here once instead of being copied.
def _options_schema(current: Mapping[str, Any]) -> vol.Schema:
    """Build the settings form, pre-filled from `current`."""
    return vol.Schema(
        {
            vol.Required(
                CONF_UPDATE_HOURS,
                default=str(current.get(CONF_UPDATE_HOURS, DEFAULT_UPDATE_HOURS)),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=UPDATE_HOURS_CHOICES,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                    translation_key="update_hours",
                )
            ),
            vol.Required(
                CONF_WEEKS_AHEAD,
                default=int(current.get(CONF_WEEKS_AHEAD, DEFAULT_WEEKS_AHEAD)),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=1, max=8, step=1, mode=selector.NumberSelectorMode.BOX
                )
            ),
            vol.Optional(
                CONF_EXCLUDED_WEEKDAYS,
                default=list(current.get(CONF_EXCLUDED_WEEKDAYS, [])),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=["0", "1", "2", "3", "4"],
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                    translation_key="weekday",
                )
            ),
            vol.Optional(
                CONF_EXCLUDED_DATES,
                default=str(current.get(CONF_EXCLUDED_DATES, "")),
            ): selector.TextSelector(),
            vol.Optional(
                CONF_HIDE_ADDITIVES,
                default=bool(current.get(CONF_HIDE_ADDITIVES, False)),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_SHORT_CALENDAR_TITLE,
                default=bool(current.get(CONF_SHORT_CALENDAR_TITLE, True)),
            ): selector.BooleanSelector(),
            # Text instead of a time picker: an empty field must be possible (= all-day event).
            vol.Optional(
                CONF_MEAL_TIME,
                description={"suggested_value": current.get(CONF_MEAL_TIME, "")},
            ): selector.TextSelector(),
            vol.Required(
                CONF_MEAL_DURATION,
                default=int(current.get(CONF_MEAL_DURATION, DEFAULT_MEAL_DURATION)),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=5,
                    max=180,
                    step=5,
                    mode=selector.NumberSelectorMode.BOX,
                    unit_of_measurement="min",
                )
            ),
            vol.Optional(
                CONF_MASK_TITLE,
                default=bool(current.get(CONF_MASK_TITLE, False)),
            ): selector.BooleanSelector(),
        }
    )


def _normalise_url(raw: str) -> str | None:
    """Reduce whatever was typed to https://host[:port]; None if it cannot be an address.

    Drops path (e.g. /webmenue/login.aspx), query, fragment and user info, lower-cases
    the host and always uses https (the login sends a password).
    """
    text = raw.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None
    if not host or "." not in host or any(c.isspace() for c in host):
        return None
    return f"https://{host}" + (f":{port}" if port and port != 443 else "")


def _option_errors(user_input: Mapping[str, Any]) -> dict[str, str]:
    """Validate the free-text fields: excluded dates (YYYY-MM-DD) and meal time (HH:MM)."""
    errors: dict[str, str] = {}
    for part in re.split(r"[;,]", str(user_input.get(CONF_EXCLUDED_DATES, ""))):
        part = part.strip()
        if not part:
            continue
        try:
            date.fromisoformat(part)
        except ValueError:
            errors[CONF_EXCLUDED_DATES] = "invalid_date"
            break
    meal_time = str(user_input.get(CONF_MEAL_TIME, "")).strip()
    if meal_time:
        try:
            datetime.strptime(meal_time, "%H:%M")
        except ValueError:
            errors[CONF_MEAL_TIME] = "invalid_time"
    return errors


def _clean_options(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Turn the submitted form into the stored options (numbers as int, time trimmed)."""
    return {
        **user_input,
        CONF_UPDATE_HOURS: int(user_input[CONF_UPDATE_HOURS]),
        CONF_WEEKS_AHEAD: int(user_input[CONF_WEEKS_AHEAD]),
        CONF_MEAL_DURATION: int(user_input[CONF_MEAL_DURATION]),
        CONF_MEAL_TIME: str(user_input.get(CONF_MEAL_TIME, "")).strip(),
    }


class WebMenueConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one child (= one portal login) per config entry."""

    VERSION = 1

    def __init__(self) -> None:
        """Remember the validated login between step 1 and step 2."""
        self._login: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> WebMenueOptionsFlow:
        """Return the options flow."""
        return WebMenueOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: URL and login of one child."""
        errors: dict[str, str] = {}
        if user_input is not None:
            # Clean up what was typed. The password is never touched.
            url = _normalise_url(user_input[CONF_URL])
            username = user_input[CONF_USERNAME].strip()
            password = user_input[CONF_PASSWORD]
            if url is None:
                errors[CONF_URL] = "invalid_url"
            elif not username or not password:
                # Do not waste a login attempt (the portal may lock accounts).
                errors["base"] = "invalid_auth"
        if user_input is not None and not errors:
            session = async_create_clientsession(self.hass, cookie_jar=aiohttp.CookieJar())
            client = WebMenueClient(session, url, username, password)
            try:
                # One week is enough to validate the login and learn the WebMenü ID.
                data = await client.async_fetch(1)
            except WebMenueAuthError:
                errors["base"] = "invalid_auth"
            except WebMenueConnectionError:
                errors["base"] = "cannot_connect"
            except WebMenueProtocolError:
                errors["base"] = "not_webmenue"
            except WebMenueError:
                _LOGGER.exception("Unexpected portal behaviour during setup")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(data.wmid or f"{url}|{username}")
                self._abort_if_unique_id_configured()
                self._login = {CONF_URL: url, CONF_USERNAME: username, CONF_PASSWORD: password}
                return await self.async_step_options()
            finally:
                await session.close()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_URL,
                        default=(user_input or {}).get(CONF_URL, "https://"),
                    ): str,
                    vol.Required(
                        CONF_USERNAME, default=(user_input or {}).get(CONF_USERNAME, "")
                    ): str,
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_options(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: settings (the same ones the options dialog offers later)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _option_errors(user_input)
            if not errors:
                options = _clean_options(user_input)
                name = self._login[CONF_USERNAME]
                return self.async_create_entry(
                    # HA writes entry titles into its own log lines: masked by default.
                    title=mask(name) if options.get(CONF_MASK_TITLE, False) else name,
                    data=self._login,
                    options=options,
                )

        return self.async_show_form(
            step_id="options",
            data_schema=_options_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication after the portal rejected the login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            session = async_create_clientsession(self.hass, cookie_jar=aiohttp.CookieJar())
            client = WebMenueClient(
                session,
                entry.data[CONF_URL],
                entry.data[CONF_USERNAME],
                user_input[CONF_PASSWORD],
            )
            try:
                await client.async_fetch(1)
            except WebMenueAuthError:
                errors["base"] = "invalid_auth"
            except WebMenueConnectionError:
                errors["base"] = "cannot_connect"
            except WebMenueProtocolError:
                errors["base"] = "not_webmenue"
            except WebMenueError:
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
            finally:
                await session.close()

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    )
                }
            ),
            description_placeholders={"username": mask(entry.data[CONF_USERNAME])},
            errors=errors,
        )


class WebMenueOptionsFlow(OptionsFlow):
    """Change the settings of one child later on."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        entry = self.config_entry

        if user_input is not None:
            errors = _option_errors(user_input)
            if not errors:
                options = _clean_options(user_input)
                name = entry.data[CONF_USERNAME]
                new_title = mask(name) if options.get(CONF_MASK_TITLE, False) else name
                if entry.title != new_title:
                    self.hass.config_entries.async_update_entry(entry, title=new_title)
                return self.async_create_entry(data=options)

        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(user_input or entry.options),
            errors=errors,
        )

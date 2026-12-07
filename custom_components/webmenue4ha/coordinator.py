"""Data update coordinator for the WebMenü integration (read-only)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client import (
    PortalData,
    WebMenueAuthError,
    WebMenueClient,
    WebMenueError,
    mask,
)
from .const import (
    CONF_EXCLUDED_DATES,
    CONF_EXCLUDED_WEEKDAYS,
    CONF_HIDE_ADDITIVES,
    CONF_UPDATE_HOURS,
    CONF_URL,
    CONF_WEEKS_AHEAD,
    DEFAULT_UPDATE_HOURS,
    DEFAULT_WEEKS_AHEAD,
    DOMAIN,
    PORTAL_TZ,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class MissingDay:
    """A day with offers that is still orderable but has no order."""

    day: date
    deadline: datetime | None  # timezone aware


@dataclass
class WebMenueData:
    """Result of one update."""

    portal: PortalData
    missing: list[MissingDay] = field(default_factory=list)


class WebMenueCoordinator(DataUpdateCoordinator[WebMenueData]):
    """Fetches the portal data for one child."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialise the coordinator with its own session (= own cookie jar)."""
        # Every child has its own login, so every coordinator needs its own cookies.
        session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
        self.client = WebMenueClient(
            session,
            entry.data[CONF_URL],
            entry.data[CONF_USERNAME],
            entry.data[CONF_PASSWORD],
        )
        super().__init__(
            hass,
            _LOGGER,
            # The name shows up in HA's own log lines, so it must not contain the real ID.
            name=f"{DOMAIN}_{mask(entry.unique_id)}",
            config_entry=entry,
            update_interval=timedelta(
                hours=int(entry.options.get(CONF_UPDATE_HOURS, DEFAULT_UPDATE_HOURS))
            ),
        )

    async def _async_update_data(self) -> WebMenueData:
        """Fetch data (read-only) and work out which days were forgotten."""
        options = self.config_entry.options
        _LOGGER.debug(
            "Update started: interval %s h, weeks ahead %s, excluded weekdays %s, "
            "excluded dates %r, hide additives %s",
            options.get(CONF_UPDATE_HOURS, DEFAULT_UPDATE_HOURS),
            options.get(CONF_WEEKS_AHEAD, DEFAULT_WEEKS_AHEAD),
            options.get(CONF_EXCLUDED_WEEKDAYS, []),
            options.get(CONF_EXCLUDED_DATES, ""),
            options.get(CONF_HIDE_ADDITIVES, False),
        )
        try:
            portal = await self.client.async_fetch(
                int(options.get(CONF_WEEKS_AHEAD, DEFAULT_WEEKS_AHEAD))
            )
        except WebMenueAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except WebMenueError as err:
            raise UpdateFailed(str(err)) from err

        # Optional: hide everything in round brackets (additives) from all texts.
        if options.get(CONF_HIDE_ADDITIVES, False):
            for offer in portal.offers:
                offer.text = offer.text_clean

        # Exceptions configured by the user: weekdays (0 = Monday) and single dates.
        excluded_weekdays = {int(w) for w in options.get(CONF_EXCLUDED_WEEKDAYS, [])}
        excluded_dates: set[date] = set()
        for part in str(options.get(CONF_EXCLUDED_DATES, "")).replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                excluded_dates.add(date.fromisoformat(part))
            except ValueError:
                _LOGGER.warning("Ignoring invalid excluded date: %r", part)

        today = dt_util.now().date()
        now = dt_util.utcnow()
        missing: list[MissingDay] = []
        _LOGGER.debug(
            "Account %s (WebMenue ID %s), balance %s EUR, %d offers read",
            mask(portal.username),
            mask(portal.wmid),
            portal.balance,
            len(portal.offers),
        )
        for day in sorted({o.date for o in portal.offers}):
            day_offers = [o for o in portal.offers if o.date == day]
            ordered_offers = [o for o in day_offers if o.ordered]
            day_deadline = day_offers[0].order_deadline
            if day < today:
                reason = "in the past"
            elif day.weekday() in excluded_weekdays:
                reason = "excluded weekday"
            elif day in excluded_dates:
                reason = "excluded date"
            else:
                reason = ""
            _LOGGER.debug(
                "%s %-10s offers=%d ordered=%d editable=%s deadline=%s%s",
                day,
                day_offers[0].weekday,
                len(day_offers),
                len(ordered_offers),
                any(o.editable for o in day_offers),
                f"{day_deadline:%d.%m. %H:%M}" if day_deadline else "-",
                f" [ignored: {reason}]" if reason else "",
            )
            for o in ordered_offers:
                _LOGGER.debug("    -> [%s] %s", o.group, o.text)
            if reason or ordered_offers:
                continue
            deadlines = [
                o.order_deadline.replace(tzinfo=PORTAL_TZ)
                for o in day_offers
                if o.order_deadline is not None
            ]
            deadline = min(deadlines) if deadlines else None
            # Orderable = the portal says the deadline is open and ours has not passed yet.
            if not any(o.editable for o in day_offers):
                _LOGGER.debug("    not ordered, deadline already expired (portal)")
                continue
            if deadline is not None and deadline <= now:
                _LOGGER.debug("    not ordered, deadline already expired (local check)")
                continue
            _LOGGER.debug("    NOT ORDERED and still orderable -> order missing")
            missing.append(MissingDay(day=day, deadline=deadline))

        _LOGGER.debug(
            "Update finished for %s: %d offers, %d day(s) without order",
            mask(portal.username),
            len(portal.offers),
            len(missing),
        )
        return WebMenueData(portal=portal, missing=missing)

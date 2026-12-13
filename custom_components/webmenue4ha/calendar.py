"""Calendar with the ordered meals."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.const import CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import WebMenueConfigEntry
from .client import Offer
from .const import (
    CONF_MEAL_DURATION,
    CONF_MEAL_TIME,
    CONF_SHORT_CALENDAR_TITLE,
    DEFAULT_MEAL_DURATION,
    DOMAIN,
)
from .coordinator import WebMenueCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WebMenueConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the calendar of one child."""
    async_add_entities([WebMenueCalendar(entry.runtime_data, entry)])


class WebMenueCalendar(CoordinatorEntity[WebMenueCoordinator], CalendarEntity):
    """All-day events for every ordered meal in the fetched weeks."""

    _attr_has_entity_name = True
    _attr_translation_key = "meals"

    def __init__(self, coordinator: WebMenueCoordinator, entry: WebMenueConfigEntry) -> None:
        """Initialise the calendar."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.unique_id}_meals"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name=entry.data[CONF_USERNAME],
            manufacturer="NTC WebMenü",
            entry_type=DeviceEntryType.SERVICE,
        )

    def _to_event(self, offer: Offer) -> CalendarEvent:
        """Short title as summary (if enabled); the full menu goes into the description."""
        options = self.coordinator.config_entry.options
        short = options.get(CONF_SHORT_CALENDAR_TITLE, True)
        details = [offer.group] if offer.group else []
        if offer.price is not None:
            details.append(f"{offer.price:.2f} EUR")

        # No meal time configured = all-day event; otherwise a timed event of the set length.
        start: date | datetime = offer.date
        end: date | datetime = offer.date + timedelta(days=1)
        meal_time = str(options.get(CONF_MEAL_TIME, "")).strip()
        if meal_time:
            try:
                parsed = datetime.strptime(meal_time, "%H:%M")
            except ValueError:
                parsed = None  # invalid value (should not happen, the form validates it)
            if parsed is not None:
                start = datetime.combine(
                    offer.date,
                    time(parsed.hour, parsed.minute),
                    tzinfo=dt_util.get_default_time_zone(),
                )
                end = start + timedelta(
                    minutes=int(options.get(CONF_MEAL_DURATION, DEFAULT_MEAL_DURATION))
                )
        return CalendarEvent(
            start=start,
            end=end,
            summary=offer.title if short and offer.title else offer.text,
            description="\n".join([" - ".join(details), offer.text]).strip(),
        )

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current or next ordered meal."""
        now = dt_util.now()
        for offer in self.coordinator.data.portal.offers:
            if not offer.ordered:
                continue
            event = self._to_event(offer)
            # A timed meal that is already over must not be shown as "current/next".
            end = (
                event.end
                if isinstance(event.end, datetime)
                else datetime.combine(event.end, time.min, tzinfo=now.tzinfo)
            )
            if end > now:
                return event
        return None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return ordered meals inside the requested range."""
        first: date = dt_util.as_local(start_date).date()
        last: date = dt_util.as_local(end_date).date()
        return [
            self._to_event(offer)
            for offer in self.coordinator.data.portal.offers
            if offer.ordered and first <= offer.date < last
        ]

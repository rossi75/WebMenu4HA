"""Calendar with the ordered meals."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.const import CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import WebMenueConfigEntry
from .client import Offer
from .const import CONF_SHORT_CALENDAR_TITLE, DOMAIN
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
        short = self.coordinator.config_entry.options.get(CONF_SHORT_CALENDAR_TITLE, True)
        details = [offer.group] if offer.group else []
        if offer.price is not None:
            details.append(f"{offer.price:.2f} EUR")
        return CalendarEvent(
            start=offer.date,
            end=offer.date + timedelta(days=1),
            summary=offer.title if short and offer.title else offer.text,
            description="\n".join([" - ".join(details), offer.text]).strip(),
        )

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current or next ordered meal."""
        today = dt_util.now().date()
        for offer in self.coordinator.data.portal.offers:
            if offer.ordered and offer.date >= today:
                return self._to_event(offer)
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

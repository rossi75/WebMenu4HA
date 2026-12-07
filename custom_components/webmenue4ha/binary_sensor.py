"""Binary sensor: an orderable day without an order."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import WebMenueConfigEntry
from .const import DOMAIN
from .coordinator import WebMenueCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WebMenueConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the binary sensor of one child."""
    async_add_entities([WebMenueOrderMissing(entry.runtime_data, entry)])


class WebMenueOrderMissing(CoordinatorEntity[WebMenueCoordinator], BinarySensorEntity):
    """On if at least one orderable day has no order (and is not an exception day)."""

    _attr_has_entity_name = True
    _attr_translation_key = "order_missing"

    def __init__(self, coordinator: WebMenueCoordinator, entry: WebMenueConfigEntry) -> None:
        """Initialise the binary sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.unique_id}_order_missing"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name=entry.data[CONF_USERNAME],
            manufacturer="NTC WebMenü",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def is_on(self) -> bool:
        """Return True if an order is missing."""
        return bool(self.coordinator.data.missing)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """List the affected days with their deadlines."""
        return {
            "missing_days": [
                {
                    "date": m.day.isoformat(),
                    "deadline": m.deadline.isoformat() if m.deadline else None,
                }
                for m in self.coordinator.data.missing
            ]
        }

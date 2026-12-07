"""Sensors for the WebMenü integration."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import WebMenueConfigEntry
from .const import DOMAIN
from .coordinator import WebMenueCoordinator, WebMenueData


def _meal_attrs(offer) -> dict[str, Any]:
    """Attributes describing one ordered offer."""
    return {
        "date": offer.date.isoformat(),
        "weekday": offer.weekday,
        "group": offer.group,
        "title": offer.title,
        "meal": offer.text,
        "price": offer.price,
    }


@dataclass(frozen=True, kw_only=True)
class WebMenueSensorDescription(SensorEntityDescription):
    """Sensor description with value and attribute callbacks."""

    value_fn: Callable[[WebMenueData], Any]
    attrs_fn: Callable[[WebMenueData], dict[str, Any]] | None = None


SENSORS: tuple[WebMenueSensorDescription, ...] = (
    WebMenueSensorDescription(
        key="balance",
        translation_key="balance",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        value_fn=lambda d: d.portal.balance,
    ),
    WebMenueSensorDescription(
        key="meal_today",
        translation_key="meal_today",
        # State is limited to 255 characters.
        value_fn=lambda d: next(
            (
                o.text[:255]
                for o in d.portal.offers
                if o.ordered and o.date == dt_util.now().date()
            ),
            None,
        ),
        attrs_fn=lambda d: next(
            (
                _meal_attrs(o)
                for o in d.portal.offers
                if o.ordered and o.date == dt_util.now().date()
            ),
            {},
        ),
    ),
    WebMenueSensorDescription(
        key="meal_next",
        translation_key="meal_next",
        value_fn=lambda d: next(
            (
                o.text[:255]
                for o in d.portal.offers
                if o.ordered and o.date > dt_util.now().date()
            ),
            None,
        ),
        attrs_fn=lambda d: next(
            (
                _meal_attrs(o)
                for o in d.portal.offers
                if o.ordered and o.date > dt_util.now().date()
            ),
            {},
        ),
    ),
    WebMenueSensorDescription(
        key="orders_this_week",
        translation_key="orders_this_week",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: sum(
            1
            for o in d.portal.offers
            if o.ordered and o.date.isocalendar()[:2] == dt_util.now().date().isocalendar()[:2]
        ),
        attrs_fn=lambda d: {
            "meals": [
                _meal_attrs(o)
                for o in d.portal.offers
                if o.ordered
                and o.date.isocalendar()[:2] == dt_util.now().date().isocalendar()[:2]
            ]
        },
    ),
    WebMenueSensorDescription(
        key="missing_deadline",
        translation_key="missing_deadline",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: min(
            (m.deadline for m in d.missing if m.deadline is not None), default=None
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WebMenueConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensors of one child."""
    coordinator = entry.runtime_data
    async_add_entities(WebMenueSensor(coordinator, entry, d) for d in SENSORS)


class WebMenueSensor(CoordinatorEntity[WebMenueCoordinator], SensorEntity):
    """A sensor of one child."""

    _attr_has_entity_name = True
    entity_description: WebMenueSensorDescription

    def __init__(
        self,
        coordinator: WebMenueCoordinator,
        entry: WebMenueConfigEntry,
        description: WebMenueSensorDescription,
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name=entry.data[CONF_USERNAME],
            manufacturer="NTC WebMenü",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional attributes."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)

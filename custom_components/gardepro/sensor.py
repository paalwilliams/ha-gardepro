"""Sensors for values the camera last reported."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import CameraState, GardeProConfigEntry, GardeProCoordinator
from .entity import GardeProEntity, add_for_each_camera


def _number(camera: CameraState, key: str) -> float | None:
    try:
        return float(camera.device[key])
    except (KeyError, TypeError, ValueError):
        return None


def _battery(camera: CameraState) -> float | None:
    value = _number(camera, "battery")
    return None if value is None else min(100, max(0, value))


def _sd_used(camera: CameraState) -> float | None:
    used, total = _number(camera, "sdUsed"), _number(camera, "sdTotal")
    return round(used / total * 100, 1) if used is not None and total else None


@dataclass(frozen=True, kw_only=True)
class GardeProSensorDescription(SensorEntityDescription):
    """Describes a GardePro sensor."""

    value_fn: Callable[[CameraState], float | datetime | None]


SENSORS = (
    GardeProSensorDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
        value_fn=_battery,
    ),
    GardeProSensorDescription(
        key="signal",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
        value_fn=lambda camera: _number(camera, "signals"),
    ),
    GardeProSensorDescription(
        key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda camera: _number(camera, "temperature"),
    ),
    GardeProSensorDescription(
        key="sd_used",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_sd_used,
    ),
    GardeProSensorDescription(
        key="last_photo",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda camera: camera.latest.uploaded if camera.latest else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GardeProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors."""
    add_for_each_camera(
        entry,
        async_add_entities,
        lambda sim_id: [GardeProSensor(entry.runtime_data, sim_id, d) for d in SENSORS],
    )


class GardeProSensor(GardeProEntity, SensorEntity):
    """A GardePro sensor."""

    entity_description: GardeProSensorDescription

    def __init__(
        self, coordinator: GardeProCoordinator, sim_id: str, description: GardeProSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, sim_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | datetime | None:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.camera) if self.camera else None

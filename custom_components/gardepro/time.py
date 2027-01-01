"""Time-of-day camera settings, in the camera's own time zone."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GardeProConfigEntry, GardeProCoordinator
from .entity import GardeProSettingEntity, add_for_each_camera

OPERATING = {"operationHoursStart": "onduty_time", "operationHoursEnd": "offduty_time"}
TIMES = {
    "transfer_start": ("cellularStartTime", "cellular_start_time"),
    # When start and end match, the camera works around the clock.
    "operating_start": ("operationHoursStart", "onduty_time"),
    "operating_end": ("operationHoursEnd", "offduty_time"),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GardeProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up times."""
    add_for_each_camera(
        entry,
        async_add_entities,
        lambda sim_id: [GardeProTime(entry.runtime_data, sim_id, key) for key in TIMES],
    )


class GardeProTime(GardeProSettingEntity, TimeEntity):
    """A camera setting."""

    def __init__(self, coordinator: GardeProCoordinator, sim_id: str, key: str) -> None:
        """Initialize the time."""
        super().__init__(coordinator, sim_id, key)
        self._write, self._read = TIMES[key]

    @property
    def available(self) -> bool:
        """Return whether the camera reports this setting."""
        return super().available and self.settings.get(self._read) is not None

    @property
    def native_value(self) -> time | None:
        """Return the time; the API counts minutes after midnight."""
        if (minutes := self.settings.get(self._read)) is None:
            return None
        return time(minutes // 60 % 24, minutes % 60)

    async def async_set_value(self, value: time) -> None:
        """Change the time."""
        changes = {self._write: value.hour * 60 + value.minute}
        if self._write in OPERATING:
            # The API expects start and end together.
            changes = {w: self.settings[r] for w, r in OPERATING.items()} | changes
        await self.coordinator.change_settings(self.sim_id, changes)

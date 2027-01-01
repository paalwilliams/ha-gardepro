"""Fires when a new capture arrives or gets a species."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import EVENT_IDENTIFIED, EVENT_NEW_PHOTO, EVENT_NEW_VIDEO
from .coordinator import Capture, GardeProConfigEntry, GardeProCoordinator
from .entity import GardeProEntity, add_for_each_camera


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GardeProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up event entities."""
    add_for_each_camera(
        entry, async_add_entities, lambda sim_id: [GardeProEvent(entry.runtime_data, sim_id)]
    )


class GardeProEvent(GardeProEntity, EventEntity):
    """New capture event."""

    _attr_event_types = [EVENT_NEW_PHOTO, EVENT_NEW_VIDEO, EVENT_IDENTIFIED]

    def __init__(self, coordinator: GardeProCoordinator, sim_id: str) -> None:
        """Initialize the event."""
        super().__init__(coordinator, sim_id, "capture")

    async def async_added_to_hass(self) -> None:
        """Listen for new media."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.capture_listener(self.sim_id, self._on_capture))

    @callback
    def _on_capture(self, event: str, capture: Capture) -> None:
        self._trigger_event(event, self.coordinator.describe(capture))
        self.async_write_ha_state()

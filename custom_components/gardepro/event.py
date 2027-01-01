"""Fires when a camera's new photo or video arrives."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Media
from .const import EVENT_NEW_PHOTO, EVENT_NEW_VIDEO
from .coordinator import GardeProConfigEntry, GardeProCoordinator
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

    _attr_event_types = [EVENT_NEW_PHOTO, EVENT_NEW_VIDEO]

    def __init__(self, coordinator: GardeProCoordinator, sim_id: str) -> None:
        """Initialize the event."""
        super().__init__(coordinator, sim_id, "capture")

    async def async_added_to_hass(self) -> None:
        """Listen for new media."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.add_media_listener(self.sim_id, self._new_media))

    @callback
    def _new_media(self, media: Media, path: Path) -> None:
        self._trigger_event(
            EVENT_NEW_VIDEO if media.is_video else EVENT_NEW_PHOTO,
            {
                "file": self.coordinator.media_path(path),
                "uploaded": media.uploaded.isoformat(),
            },
        )
        self.async_write_ha_state()

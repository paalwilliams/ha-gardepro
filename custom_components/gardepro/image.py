"""Latest photo from each camera."""

from __future__ import annotations

from datetime import datetime
import mimetypes

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GardeProConfigEntry, GardeProCoordinator
from .entity import GardeProEntity, add_for_each_camera


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GardeProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up image entities."""
    add_for_each_camera(
        entry, async_add_entities, lambda sim_id: [GardeProImage(hass, entry.runtime_data, sim_id)]
    )


class GardeProImage(GardeProEntity, ImageEntity):
    """The newest photo."""

    def __init__(self, hass: HomeAssistant, coordinator: GardeProCoordinator, sim_id: str) -> None:
        """Initialize the image."""
        GardeProEntity.__init__(self, coordinator, sim_id, "latest_photo")
        ImageEntity.__init__(self, hass)

    @property
    def image_last_updated(self) -> datetime | None:
        """Return when the photo reached the cloud."""
        return self.camera.latest.uploaded if self.camera and self.camera.latest else None

    @property
    def content_type(self) -> str:
        """Return the photo's content type."""
        path = self.camera.latest_path if self.camera else None
        return (mimetypes.guess_type(path.name)[0] if path else None) or "image/jpeg"

    async def async_image(self) -> bytes | None:
        """Return the saved photo."""
        if not self.camera or not (path := self.camera.latest_path):
            return None
        try:
            return await self.hass.async_add_executor_job(path.read_bytes)
        except OSError:
            return None

"""On/off camera settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GardeProConfigEntry, GardeProCoordinator
from .entity import GardeProSettingEntity, add_for_each_camera


@dataclass(frozen=True, kw_only=True)
class GardeProSwitchDescription(SwitchEntityDescription):
    """Describes a setting. Reads and writes use different names in the API."""

    read: str
    write: str


SWITCHES = (
    # These two raise SIM data and battery use, according to GardePro's portal.
    GardeProSwitchDescription(
        key="cellular_instant", read="cellular_instant", write="cellularInstant"
    ),
    GardeProSwitchDescription(
        key="transfer_each_capture", read="instant_upload", write="instantUpload"
    ),
    GardeProSwitchDescription(key="video_sound", read="video_sound", write="videoSound"),
    GardeProSwitchDescription(key="side_motion", read="auxiliary_pir", write="sideMotion"),
    GardeProSwitchDescription(key="loop_recording", read="sd_override", write="loopRecording"),
    GardeProSwitchDescription(key="info_strip", read="date_stamp", write="infoStrip"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GardeProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up switches."""
    add_for_each_camera(
        entry,
        async_add_entities,
        lambda sim_id: [GardeProSwitch(entry.runtime_data, sim_id, d) for d in SWITCHES],
    )


class GardeProSwitch(GardeProSettingEntity, SwitchEntity):
    """A camera setting."""

    entity_description: GardeProSwitchDescription

    def __init__(
        self, coordinator: GardeProCoordinator, sim_id: str, description: GardeProSwitchDescription
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, sim_id, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Return whether the camera reports this setting."""
        return super().available and self.settings.get(self.entity_description.read) is not None

    @property
    def is_on(self) -> bool:
        """Return the setting."""
        return self.settings.get(self.entity_description.read) == 1

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the setting on."""
        await self.coordinator.change_settings(self.sim_id, {self.entity_description.write: 1})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the setting off."""
        await self.coordinator.change_settings(self.sim_id, {self.entity_description.write: 0})

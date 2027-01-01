"""Shared entity code."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import CameraState, GardeProConfigEntry, GardeProCoordinator


class GardeProEntity(CoordinatorEntity[GardeProCoordinator]):
    """Base entity for a camera."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: GardeProCoordinator, sim_id: str, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.sim_id = sim_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{sim_id}_{key}"
        device = coordinator.data[sim_id].device
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sim_id)},
            manufacturer="GardePro",
            model=device.get("model"),
            name=device.get("name") or f"GardePro {sim_id}",
            sw_version=device.get("firmwareVersion"),
        )

    @property
    def camera(self) -> CameraState | None:
        """Return the camera's current state."""
        return self.coordinator.data.get(self.sim_id)

    @property
    def available(self) -> bool:
        """Return whether the camera is still on the account."""
        return super().available and self.camera is not None


@callback
def add_for_each_camera(
    entry: GardeProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[str], Iterable[Entity]],
) -> None:
    """Add entities for current cameras, and for ones added later."""
    known: set[str] = set()

    @callback
    def check() -> None:
        new = set(entry.runtime_data.data) - known
        known.update(new)
        if new:
            async_add_entities([e for sim_id in sorted(new) for e in factory(sim_id)])

    check()
    entry.async_on_unload(entry.runtime_data.async_add_listener(check))

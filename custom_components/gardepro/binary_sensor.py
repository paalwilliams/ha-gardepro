"""Warnings about the plan and unsent settings."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GardeProConfigEntry
from .entity import GardeProAccountEntity, GardeProEntity, add_for_each_camera

LOW_FRACTION = 0.1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GardeProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors."""
    async_add_entities([GardeProPlanLow(entry.runtime_data, "plan_low")])
    add_for_each_camera(
        entry,
        async_add_entities,
        lambda sim_id: [GardeProSettingsWaiting(entry.runtime_data, sim_id, "settings_waiting")],
    )


class GardeProPlanLow(GardeProAccountEntity, BinarySensorEntity):
    """On when under 10% of the plan's photos or video is left."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool | None:
        """Return whether the plan is running low."""
        shares = [
            plan[left] / plan[total]
            for plan in self.coordinator.account.plans
            for left, total in (
                ("photoNum", "photoNumTotal"),
                ("liteVideoNum", "liteVideoNumTotal"),
            )
            if isinstance(plan.get(left), int) and (plan.get(total) or 0) > 0
        ]
        return min(shares) < LOW_FRACTION if shares else None


class GardeProSettingsWaiting(GardeProEntity, BinarySensorEntity):
    """On while the camera hasn't picked up a changed setting."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        """Return whether changes are waiting."""
        if not self.camera or not self.camera.settings:
            return None
        return bool(self.camera.settings["waiting"])

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return which settings are waiting."""
        if not self.camera or not self.camera.settings:
            return None
        # Names only: values may include the camera password.
        return {"settings": self.camera.settings["waiting"]}

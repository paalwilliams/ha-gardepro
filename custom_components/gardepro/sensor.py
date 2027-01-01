"""Sensors for values the camera last reported."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import (
    UNLIMITED_LEVEL,
    Account,
    CameraState,
    GardeProConfigEntry,
    GardeProCoordinator,
    plan_balance,
)
from .entity import GardeProAccountEntity, GardeProEntity, add_for_each_camera

MESSAGE_UPLOAD = 2002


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


def _total(account: Account, key: str) -> int | None:
    values = [p[key] for p in account.plans if isinstance(p.get(key), int)]
    return sum(values) if values else None


def _unlimited(account: Account) -> bool:
    return any(p.get("pricingLevel") == UNLIMITED_LEVEL for p in account.plans)


def _left(account: Account, index: int) -> int | None:
    if _unlimited(account):
        return None
    balances = [b for p in account.plans if (b := plan_balance(p))]
    return sum(b[index] for b in balances) if balances else None


def _plan_attrs(account: Account, total: str) -> dict[str, Any]:
    return {
        "plan_total": _total(account, total),
        "unlimited": _unlimited(account),
        "note": "Photos and video share one balance: 1 photo = 10 seconds of video.",
    }


def _plan_end(account: Account) -> datetime | None:
    ends = [p["validityEnd"] for p in account.plans if p.get("validityEnd")]
    return dt_util.utc_from_timestamp(max(ends) / 1000) if ends else None


def _message_text(message: dict[str, Any]) -> str:
    content = str(message.get("content") or "")
    if message.get("type") == MESSAGE_UPLOAD or "/thumb" in content:
        return (
            "New video uploaded"
            if content.lower().endswith((".mp4", ".mov"))
            else ("New photo uploaded")
        )
    return (content or f"Message type {message.get('type')}")[:255]


@dataclass(frozen=True, kw_only=True)
class GardeProAccountDescription(SensorEntityDescription):
    """Describes an account sensor."""

    value_fn: Callable[[Account], int | str | datetime | None]
    attrs_fn: Callable[[Account], dict[str, Any]] | None = None


ACCOUNT_SENSORS = (
    GardeProAccountDescription(
        key="photos_left",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda a: _left(a, 0),
        attrs_fn=lambda a: _plan_attrs(a, "photoNumTotal"),
    ),
    GardeProAccountDescription(
        key="video_left",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda a: _left(a, 1),
        attrs_fn=lambda a: _plan_attrs(a, "liteVideoNumTotal"),
    ),
    GardeProAccountDescription(
        key="extra_photos_left",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda a: a.addons.get("thumbnail"),
    ),
    GardeProAccountDescription(
        key="hd_photos_left",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda a: a.addons.get("hdPhotoNum"),
    ),
    GardeProAccountDescription(
        key="hd_video_left",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda a: a.addons.get("hdVideoNum"),
    ),
    GardeProAccountDescription(
        key="live_left",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda a: a.addons.get("liveDuration"),
    ),
    GardeProAccountDescription(
        key="plan_ends",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_plan_end,
        attrs_fn=lambda a: {
            "plan": ", ".join(str(p.get("pricingTitle")) for p in a.plans),
            "trial": any(p.get("trialPeriod") for p in a.plans),
            "renews_automatically": any(
                (p.get("subscription") or {}).get("autoRenewal") for p in a.plans
            ),
        },
    ),
    GardeProAccountDescription(
        key="last_message",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda a: _message_text(a.messages[0]) if a.messages else None,
        attrs_fn=lambda a: {
            "recent": [
                {"time": f"{m.get('createTime')} UTC", "message": _message_text(m)}
                for m in a.messages[:10]
            ]
        },
    ),
    GardeProAccountDescription(
        key="favorites",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda a: a.favorites,
    ),
    GardeProAccountDescription(
        key="shared_with",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda a: a.shared_with,
    ),
)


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
        value_fn=lambda camera: camera.latest.uploaded_at if camera.latest else None,
    ),
    GardeProSensorDescription(
        key="captures",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda camera: len(camera.captures),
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
        lambda sim_id: [
            *(GardeProSensor(entry.runtime_data, sim_id, d) for d in SENSORS),
            GardeProSpeciesSensor(entry.runtime_data, sim_id, "last_species"),
        ],
    )
    async_add_entities(GardeProAccountSensor(entry.runtime_data, d) for d in ACCOUNT_SENSORS)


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


class GardeProSpeciesSensor(GardeProEntity, SensorEntity):
    """What was last identified in a capture."""

    @property
    def native_value(self) -> str | None:
        """Return the species names."""
        if not self.camera or not (capture := self.camera.latest_identified):
            return None
        return ", ".join(self.coordinator.species(capture))[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return details of that capture."""
        if not self.camera or not (capture := self.camera.latest_identified):
            return None
        return self.coordinator.describe(capture)


class GardeProAccountSensor(GardeProAccountEntity, SensorEntity):
    """An account sensor."""

    entity_description: GardeProAccountDescription

    def __init__(
        self, coordinator: GardeProCoordinator, description: GardeProAccountDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> int | str | datetime | None:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.coordinator.account)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra details."""
        fn = self.entity_description.attrs_fn
        return fn(self.coordinator.account) if fn else None

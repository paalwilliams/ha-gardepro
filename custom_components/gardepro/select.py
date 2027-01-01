"""Camera settings with a fixed list of choices, as offered by GardePro's portal."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GardeProConfigEntry, GardeProCoordinator
from .entity import GardeProSettingEntity, add_for_each_camera

PHOTO_MP = {
    0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 5, 7: 5, 8: 8, 9: 8, 10: 12, 11: 12,
    13: 16, 14: 18, 15: 20, 17: 24, 21: 32, 25: 48, 27: 64,
}  # fmt: skip
VIDEO_QUALITY = {1: "720p", 0: "1080p", 2: "1296p", 3: "1440p", 5: "2160p"}
PREVIEW_QUALITY = {
    0: "320x180", 1: "640x360", 2: "960x540", 3: "1280x720", 4: "1600x900", 5: "1920x1080",
}  # fmt: skip
DELAYS = [0, 5, 10, 15, 20, 30, 40, 50, 60, 120, 180, 240, 300, 600, 900, 1200, 1800, 2700, 3600]


def duration(seconds: int) -> str:
    """Return a duration like 10 s, 5 min or 1 h 30 min."""
    if seconds < 60:
        return f"{seconds} s"
    hours, minutes = divmod(seconds // 60, 60)
    return " ".join(
        p for p in (f"{hours} h" if hours else "", f"{minutes} min" if minutes else "") if p
    )


def _supported(
    labels: dict[int, str], mask_key: str, default: int
) -> Callable[..., dict[int, str]]:
    def options(settings: dict[str, Any]) -> dict[int, str]:
        mask = (settings.get("para") or {}).get(mask_key)
        mask = default if mask is None else mask
        return {value: label for value, label in labels.items() if mask >> value & 1}

    return options


def _photo_quality(settings: dict[str, Any]) -> dict[int, str]:
    found = _supported({k: f"{v} MP" for k, v in PHOTO_MP.items()}, "photo_quality", 41512)(
        settings
    )
    labels = list(found.values())
    return {k: f"{v} (mode {k})" if labels.count(v) > 1 else v for k, v in found.items()}


def _delays(settings: dict[str, Any]) -> dict[int, str]:
    values = (settings.get("para") or {}).get("pir_delay_list") or DELAYS
    return {v: duration(v) if v else "None" for v in values}


def _fixed(options: dict[int, str]) -> Callable[..., dict[int, str]]:
    return lambda settings: options


@dataclass(frozen=True, kw_only=True)
class GardeProSelectDescription(SelectEntityDescription):
    """Describes a setting. Reads and writes use different names in the API."""

    read: str
    write: str
    options_fn: Callable[[dict[str, Any]], dict[int, str]]


SELECTS = (
    GardeProSelectDescription(
        key="media_type",
        read="photo_or_video",
        write="mediaType",
        options_fn=_fixed({0: "Photo", 1: "Video", 2: "Photo and video"}),
    ),
    GardeProSelectDescription(
        key="photo_quality", read="photo_quality", write="photoQuality", options_fn=_photo_quality
    ),
    GardeProSelectDescription(
        key="photo_burst",
        read="multi_shot",
        write="photoBurst",
        options_fn=lambda s: {
            n: str(n + 1) for n in range((s.get("para") or {}).get("photo_burst") or 5)
        },
    ),
    GardeProSelectDescription(
        key="video_quality",
        read="video_quality",
        write="videoQuality",
        options_fn=_supported(VIDEO_QUALITY, "video_quality", 3),
    ),
    # The portal limits video to 10 s while cellular is on.
    GardeProSelectDescription(
        key="video_length",
        read="video_length",
        write="videoLength",
        options_fn=_fixed({n: duration(n) for n in (3, 5, 10)}),
    ),
    GardeProSelectDescription(
        key="video_length_night",
        read="video_length_night",
        write="videoLengthNight",
        options_fn=_fixed({n: duration(n) for n in (3, 5, 10)}),
    ),
    GardeProSelectDescription(
        key="detection_delay",
        read="triger_min_interval",
        write="detectionDelay",
        options_fn=_delays,
    ),
    GardeProSelectDescription(
        key="motion_sensitivity",
        read="pir",
        write="pirSensitivity",
        options_fn=_fixed({0: "High", 1: "Medium", 2: "Low"}),
    ),
    GardeProSelectDescription(
        key="transfer_interval",
        read="cellular_interval",
        write="cellularInterval",
        options_fn=_fixed({m: duration(m * 60) for m in range(30, 1441, 30)}),
    ),
    GardeProSelectDescription(
        key="max_transfer_time",
        read="max_upload_time",
        write="maxUploadTime",
        options_fn=_fixed({n: duration(n) for n in (300, 600, 900, 1200)}),
    ),
    GardeProSelectDescription(
        key="preview_quality",
        read="thumbnail_quality",
        write="thumbnailQuality",
        options_fn=_supported(PREVIEW_QUALITY, "thumbnail_quality", 15),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GardeProConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up selects."""
    add_for_each_camera(
        entry,
        async_add_entities,
        lambda sim_id: [GardeProSelect(entry.runtime_data, sim_id, d) for d in SELECTS],
    )


class GardeProSelect(GardeProSettingEntity, SelectEntity):
    """A camera setting."""

    entity_description: GardeProSelectDescription

    def __init__(
        self, coordinator: GardeProCoordinator, sim_id: str, description: GardeProSelectDescription
    ) -> None:
        """Initialize the select."""
        super().__init__(coordinator, sim_id, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Return whether the camera reports this setting."""
        return super().available and self.settings.get(self.entity_description.read) is not None

    @property
    def _choices(self) -> dict[int, str]:
        choices = dict(self.entity_description.options_fn(self.settings))
        current = self.settings.get(self.entity_description.read)
        if current is not None and current not in choices:
            choices[current] = f"Other ({current})"
        return choices

    @property
    def options(self) -> list[str]:
        """Return the choices."""
        return list(self._choices.values())

    @property
    def current_option(self) -> str | None:
        """Return the current choice."""
        return self._choices.get(self.settings.get(self.entity_description.read))

    async def async_select_option(self, option: str) -> None:
        """Change the setting."""
        value = next(v for v, label in self._choices.items() if label == option)
        await self.coordinator.change_settings(self.sim_id, {self.entity_description.write: value})

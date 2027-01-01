"""Polls GardePro's cloud, saves captures and keeps an index of them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
import json
import logging
import math
from pathlib import Path
import re
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, CONF_TOKEN
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .api import GardeProAuthError, GardeProClient, GardeProError, GardeProTokenExpired, Media
from .const import (
    ACCOUNT_INTERVAL,
    CONF_BASE_URL,
    CONF_COUNTRY,
    CONF_USER_ID,
    DOMAIN,
    EVENT_IDENTIFIED,
    EVENT_MAX_AGE,
    EVENT_NEW_PHOTO,
    EVENT_NEW_VIDEO,
    HISTORY,
    INITIAL_CAPTURES,
    RELOGIN_INTERVAL,
    SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)
SAVE_DELAY = 10
TRIGGERS = {"M": "motion", "T": "time lapse"}

type GardeProConfigEntry = ConfigEntry[GardeProCoordinator]
type EventListener = Callable[[str, Capture], None]


@dataclass
class Capture:
    """A photo or video saved in Home Assistant."""

    key: str
    path: str  # relative to the media directory
    uploaded: str
    taken: str
    video: bool
    hd: bool
    clock_ok: bool = True
    trigger: str | None = None
    resolution: str | None = None
    species: list[int] = field(default_factory=list)

    @property
    def uploaded_at(self) -> datetime:
        """Return when it reached the cloud."""
        return datetime.fromisoformat(self.uploaded)

    @property
    def taken_at(self) -> datetime:
        """Return when it was taken."""
        return datetime.fromisoformat(self.taken)

    @property
    def order(self) -> tuple[str, str, int]:
        """Sort by time taken, then by the camera's own numbering."""
        _, folder, name = self.key.split("/")
        return (self.taken, folder, int(re.search(r"\d+", name).group()))


@dataclass
class CameraState:
    """What we know about one camera."""

    device: dict[str, Any]
    settings: dict[str, Any] = field(default_factory=dict)
    captures: dict[str, Capture] = field(default_factory=dict)
    # Keys handled by version 0.1, which kept no details about them.
    legacy: set[str] = field(default_factory=set)
    initialized: bool = False
    scanned: bool = False

    def newest_first(self) -> list[Capture]:
        """Return captures, newest first."""
        return sorted(self.captures.values(), key=lambda c: c.order, reverse=True)

    @property
    def latest(self) -> Capture | None:
        """Return the newest preview photo."""
        photos = [c for c in self.captures.values() if not c.video and not c.hd]
        return max(photos, key=lambda c: c.order, default=None)

    @property
    def latest_identified(self) -> Capture | None:
        """Return the newest capture with a species."""
        found = [c for c in self.captures.values() if c.species]
        return max(found, key=lambda c: c.order, default=None)


UNLIMITED_LEVEL = 100
VIDEO_SECONDS_PER_PHOTO = 10


def plan_balance(plan: dict[str, Any]) -> tuple[int, int] | None:
    """Return photos or video seconds left, or None if unlimited or unknown.

    Both come out of one shared balance where a photo costs as much as 10 seconds
    of video, so each raw number has to be reduced by what the other one used.
    This matches what GardePro's app and portal show.
    """
    if plan.get("pricingLevel") == UNLIMITED_LEVEL:
        return None
    try:
        photos, photos_total = int(plan["photoNum"]), int(plan["photoNumTotal"])
        video, video_total = int(plan["liteVideoNum"]), int(plan["liteVideoNumTotal"])
    except (KeyError, TypeError, ValueError):
        return None
    photos_left = photos - math.ceil((video_total - video) / VIDEO_SECONDS_PER_PHOTO)
    video_left = video - VIDEO_SECONDS_PER_PHOTO * (photos_total - photos)
    return max(0, photos_left), max(0, video_left)


@dataclass
class Account:
    """Plan balances and other account details."""

    plans: list[dict[str, Any]] = field(default_factory=list)
    addons: dict[str, Any] = field(default_factory=dict)
    messages: list[dict[str, Any]] = field(default_factory=list)
    favorites: int | None = None
    shared_with: int | None = None


class GardeProCoordinator(DataUpdateCoordinator[dict[str, CameraState]]):
    """Coordinator for one GardePro account."""

    config_entry: GardeProConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: GardeProConfigEntry, client: GardeProClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL
        )
        self.client = client
        self.cameras: dict[str, CameraState] = {}
        self.account = Account()
        self.species_names: dict[int, str] = {}
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._stored: dict[str, Any] = {}
        self._species_since = 0
        self._account_read: datetime | None = None
        self._last_login: datetime | None = None
        self._listeners_by_camera: dict[str, list[EventListener]] = {}
        dirs = hass.config.media_dirs
        self._source = "local" if "local" in dirs else next(iter(dirs))
        self.root = Path(dirs[self._source])

    async def _async_setup(self) -> None:
        self._stored = await self._store.async_load() or {}
        self._species_since = self._stored.get("species_since", 0)

    # --- Lookups used by entities and the media browser

    def capture_listener(self, sim_id: str, listener: EventListener) -> Callable[[], None]:
        """Call listener for each event about a camera's captures."""
        listeners = self._listeners_by_camera.setdefault(sim_id, [])
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    def media_url(self, capture: Capture) -> str:
        """Return the /media URL path for a saved file."""
        return f"/media/{self._source}/{capture.path}"

    def species(self, capture: Capture) -> list[str]:
        """Return readable species names."""
        return [self.species_names.get(tag, f"Tag {tag}") for tag in capture.species]

    def describe(self, capture: Capture) -> dict[str, Any]:
        """Return capture details as entity attributes."""
        return {
            "file": self.media_url(capture),
            "species": self.species(capture),
            "taken": capture.taken,
            "uploaded": capture.uploaded,
            "trigger": capture.trigger,
            "resolution": capture.resolution,
            "camera_clock_ok": capture.clock_ok,
        }

    def camera_name(self, sim_id: str) -> str:
        """Return the name shown in Home Assistant."""
        device = dr.async_get(self.hass).async_get_device(identifiers={(DOMAIN, sim_id)})
        if device and (name := device.name_by_user or device.name):
            return name
        return f"GardePro {sim_id}"

    async def change_settings(self, sim_id: str, changes: dict[str, int]) -> None:
        """Change camera settings on a person's request."""
        camera = self.cameras[sim_id]
        try:
            await self.client.update_settings(camera.device["id"], changes)
        except GardeProTokenExpired as err:
            await self.async_request_refresh()
            raise HomeAssistantError("GardePro session ended. Try again in a minute.") from err
        except GardeProError as err:
            raise HomeAssistantError(f"GardePro didn't save the setting: {err}") from err
        camera.settings = await self.client.settings(camera.device["id"]) or camera.settings
        self.async_update_listeners()

    # --- Polling

    async def _async_update_data(self) -> dict[str, CameraState]:
        try:
            try:
                return await self._poll()
            except GardeProTokenExpired:
                await self._relogin()
                return await self._poll()
        except GardeProAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except GardeProError as err:
            raise UpdateFailed(str(err)) from err

    async def _relogin(self) -> None:
        now = dt_util.utcnow()
        if self._last_login and now - self._last_login < RELOGIN_INTERVAL:
            raise UpdateFailed("Session ended again within an hour; waiting before logging back in")
        data = self.config_entry.data
        country = (await self.client.countries()).get(data[CONF_COUNTRY])
        if country is None:
            raise GardeProError("Country no longer supported")
        self._last_login = now
        await self.client.login(data[CONF_EMAIL], data[CONF_PASSWORD], country)
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={
                **data,
                CONF_TOKEN: self.client.token,
                CONF_USER_ID: self.client.user_id,
                CONF_BASE_URL: self.client.base_url,
            },
        )

    async def _poll(self) -> dict[str, CameraState]:
        devices = await self.client.devices()
        for sim_id, device in devices.items():
            if sim_id not in self.cameras:
                self.cameras[sim_id] = self._restore(device, self._stored.get(sim_id))
            self.cameras[sim_id].device = device
        for sim_id in set(self.cameras) - set(devices):
            del self.cameras[sim_id]
        await self._read_account()
        for sim_id, camera in self.cameras.items():
            settings = await self.client.settings(camera.device["id"])
            camera.settings = settings or camera.settings
            try:
                await self._sync_captures(sim_id, camera)
            except GardeProTokenExpired:
                raise
            except (GardeProError, OSError) as err:
                # Keep the sensors alive; missed captures are retried next poll.
                _LOGGER.warning("Could not fetch captures for camera %s: %s", sim_id, err)
        await self._sync_species()
        return dict(self.cameras)

    async def _read_account(self) -> None:
        if not self.species_names:
            for tag in await self.client.optional("/species/tag/list") or []:
                self.species_names[int(tag["tagValue"])] = tag["tagLabel"]
        now = dt_util.utcnow()
        if self._account_read and now - self._account_read < ACCOUNT_INTERVAL:
            return
        self._account_read = now
        account, user = self.account, self.client.user_id
        if (plans := await self.client.optional("/plans/basic")) is not None:
            account.plans = plans
        if (addons := await self.client.optional("/plans/data-packages")) is not None:
            account.addons = addons
        if (messages := await self.client.optional(f"/user/messages/{user}/0/20")) is not None:
            account.messages = messages
        favorites = await self.client.optional(f"/gallery/favorite?userId={user}")
        account.favorites = len(favorites or [])
        account.shared_with = len(await self.client.optional("/device/share/visitor/list") or [])

    # --- Captures

    @staticmethod
    def _restore(device: dict[str, Any], saved: dict[str, Any] | None) -> CameraState:
        if saved is None:
            return CameraState(device)
        captures = {c["key"]: Capture(**c) for c in saved.get("captures", [])}
        return CameraState(
            device, captures=captures, legacy=set(saved.get("seen", [])), initialized=True
        )

    @callback
    def _save_index(self) -> None:
        def data() -> dict[str, Any]:
            for sim_id, camera in self.cameras.items():
                if camera.initialized:
                    self._stored[sim_id] = {
                        "captures": [asdict(c) for c in camera.captures.values()],
                        "seen": sorted(camera.legacy),
                    }
            self._stored["species_since"] = self._species_since
            return self._stored

        self._store.async_delay_save(data, SAVE_DELAY)

    async def _sync_captures(self, sim_id: str, camera: CameraState) -> None:
        if camera.scanned and camera.captures:
            newest = max(key.split("/")[1] for key in camera.captures)
            start = datetime.strptime(newest[:8], "%Y%m%d") - timedelta(days=1)
        else:
            start = dt_util.utcnow() - HISTORY
        media = await self.client.media_since(sim_id, start.strftime("%Y%m%d"))
        missing = [m for m in media if m.key not in camera.captures]
        recent = dt_util.utcnow() - EVENT_MAX_AGE
        backlog: list[Media] = []
        if not camera.initialized:
            announce: set[str] = set()
            backlog, missing = missing[:-INITIAL_CAPTURES], missing[-INITIAL_CAPTURES:]
        else:
            announce = {
                m.key
                for m in missing
                if m.uploaded > recent and not m.is_hd and m.key not in camera.legacy
            }
            if not camera.scanned:
                backlog = [m for m in missing if m.key not in announce][:-INITIAL_CAPTURES]
                skip = {m.key for m in backlog}
                missing = [m for m in missing if m.key not in skip]
        camera.initialized = camera.scanned = True
        for item in missing:
            if (capture := await self._try_save(sim_id, camera, item)) and item.key in announce:
                self._fire(sim_id, EVENT_NEW_VIDEO if capture.video else EVENT_NEW_PHOTO, capture)
        self._save_index()
        if backlog:
            self.config_entry.async_create_background_task(
                self.hass, self._save_backlog(sim_id, camera, backlog), f"{DOMAIN} backlog"
            )

    async def _save_backlog(self, sim_id: str, camera: CameraState, backlog: list[Media]) -> None:
        """Save older captures, newest first, without announcing them."""
        for item in reversed(backlog):
            if item.key not in camera.captures:
                await self._try_save(sim_id, camera, item)
        self._save_index()
        self.async_update_listeners()

    async def _try_save(self, sim_id: str, camera: CameraState, item: Media) -> Capture | None:
        try:
            capture = await self._save(camera, item)
        except GardeProTokenExpired:
            # The next poll logs in again; anything unsaved is picked up later.
            camera.scanned = False
            return None
        except (GardeProError, OSError) as err:
            _LOGGER.warning("Could not save a capture from camera %s: %s", sim_id, err)
            camera.scanned = False
            return None
        camera.captures[item.key] = capture
        camera.legacy.discard(item.key)
        self._save_index()
        return capture

    async def _save(self, camera: CameraState, item: Media) -> Capture:
        """Save a file under media/gardepro/<camera>/<day>/."""
        content, metadata = await self.client.download(item)
        taken, clock_ok = self._taken(item, metadata, camera.settings.get("time_zone"))
        name = slugify(camera.device.get("name") or "") or "camera"
        filename = f"{item.folder}_{item.media_id}{'_hd' if item.is_hd else ''}.{item.ext}"

        def write() -> str:
            base = self.root / DOMAIN
            # Keep using the same folder if the camera is renamed.
            existing = sorted(base.glob(f"*_{item.sim_id}"))
            folder = (existing[0] if existing else base / f"{name}_{item.sim_id}") / item.folder[:8]
            folder.mkdir(parents=True, exist_ok=True)
            temp = folder / f".{filename}.part"
            temp.write_bytes(content)
            temp.replace(folder / filename)
            return (folder / filename).relative_to(self.root).as_posix()

        path = await self.hass.async_add_executor_job(write)
        try:
            tags = [int(t) for t in json.loads(metadata["animal-class-tags"])["tags"]]
        except (KeyError, TypeError, ValueError):
            tags = []
        trigger = metadata.get("trigger-type")
        return Capture(
            key=item.key,
            path=path,
            uploaded=item.uploaded.isoformat(),
            taken=taken.isoformat(),
            clock_ok=clock_ok,
            video=item.is_video,
            hd=item.is_hd,
            trigger=TRIGGERS.get(trigger or "", trigger),
            resolution=metadata.get("resolution"),
            species=tags,
        )

    @staticmethod
    def _taken(item: Media, metadata: dict[str, str], zone: str | None) -> tuple[datetime, bool]:
        """Return when it was taken, and whether the camera's clock is believable.

        The camera stamps its local time but labels it UTC. If that lands after
        the upload, the clock is wrong and the upload time is the better answer.
        """
        try:
            stamp = datetime.strptime(metadata["media-date"], "%Y%m%dT%H%M%SZ")
            taken = stamp.replace(tzinfo=ZoneInfo(zone or "")).astimezone(dt_util.UTC)
        except (KeyError, ValueError, OSError):
            return item.uploaded, True
        if taken > item.uploaded + timedelta(minutes=5):
            return item.uploaded, False
        return taken, True

    async def _sync_species(self) -> None:
        """Apply species added or corrected after upload."""
        changed, self._species_since = await self.client.species_changes(self._species_since)
        recent = dt_util.utcnow() - EVENT_MAX_AGE
        for key, tags in changed.items():
            sim_id = key.split("/")[0]
            camera = self.cameras.get(sim_id)
            if not camera or not (capture := camera.captures.get(key)) or capture.species == tags:
                continue
            first = not capture.species
            capture.species = tags
            if first and tags and capture.uploaded_at > recent:
                self._fire(sim_id, EVENT_IDENTIFIED, capture)
        if changed:
            self._save_index()

    @callback
    def _fire(self, sim_id: str, event: str, capture: Capture) -> None:
        for listener in list(self._listeners_by_camera.get(sim_id, [])):
            listener(event, capture)

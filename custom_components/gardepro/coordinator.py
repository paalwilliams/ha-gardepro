"""Polls GardePro's cloud and saves new photos."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util, slugify

from .api import GardeProAuthError, GardeProClient, GardeProError, GardeProTokenExpired, Media
from .const import (
    CONF_BASE_URL,
    CONF_COUNTRY,
    CONF_USER_ID,
    DOMAIN,
    INITIAL_PHOTOS,
    RELOGIN_INTERVAL,
    SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

type GardeProConfigEntry = ConfigEntry[GardeProCoordinator]


@dataclass
class CameraState:
    """What we know about one camera."""

    device: dict[str, Any]
    latest: Media | None = None
    latest_path: Path | None = None
    seen: set[str] = field(default_factory=set)
    initialized: bool = False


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
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._stored: dict[str, Any] = {}
        self._last_login: datetime | None = None
        self._media_listeners: dict[str, list[Callable[[Media, Path], None]]] = {}
        root = hass.config.media_dirs.get("local") or next(iter(hass.config.media_dirs.values()))
        self._source = "local" if "local" in hass.config.media_dirs else next(
            iter(hass.config.media_dirs)
        )
        self._root = Path(root)

    async def _async_setup(self) -> None:
        self._stored = await self._store.async_load() or {}

    def add_media_listener(
        self, sim_id: str, listener: Callable[[Media, Path], None]
    ) -> Callable[[], None]:
        """Call listener for each new photo or video from a camera."""
        listeners = self._media_listeners.setdefault(sim_id, [])
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    def media_path(self, path: Path) -> str:
        """Return the /media URL path for a saved file."""
        return f"/media/{self._source}/{path.relative_to(self._root).as_posix()}"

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
        countries = await GardeProClient(
            self.client._session, data[CONF_BASE_URL]  # noqa: SLF001
        ).countries()
        if (country := countries.get(data[CONF_COUNTRY])) is None:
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
                saved = self._stored.get(sim_id, {})
                self.cameras[sim_id] = CameraState(
                    device, seen=set(saved.get("seen", [])), initialized=bool(saved)
                )
            self.cameras[sim_id].device = device
        for sim_id in set(self.cameras) - set(devices):
            del self.cameras[sim_id]
        for sim_id, camera in self.cameras.items():
            try:
                await self._sync_media(sim_id, camera)
            except GardeProTokenExpired:
                raise
            except (GardeProError, OSError) as err:
                # Keep status sensors alive; unseen photos are retried next poll.
                _LOGGER.warning("Could not fetch photos for camera %s: %s", sim_id, err)
        return dict(self.cameras)

    async def _sync_media(self, sim_id: str, camera: CameraState) -> None:
        if camera.initialized and camera.seen:
            newest = max(key.split("/")[1] for key in camera.seen)
            day = datetime.strptime(newest[:8], "%Y%m%d") - timedelta(days=1)
            media = await self.client.media_since(sim_id, day.strftime("%Y%m%d"))
        else:
            for days in (7, 60, 730):
                start = dt_util.utcnow() - timedelta(days=days)
                media = await self.client.media_since(sim_id, start.strftime("%Y%m%d"))
                if media:
                    break

        unseen = [m for m in media if m.key not in camera.seen]
        first_run = not camera.initialized
        if first_run:
            # Older items are marked as seen without being downloaded.
            camera.seen = {m.key for m in unseen[:-INITIAL_PHOTOS]}
            unseen = unseen[-INITIAL_PHOTOS:]
            camera.initialized = True

        try:
            for item in unseen:
                path = await self._save(camera, item)
                camera.seen.add(item.key)
                if not item.is_video and (
                    camera.latest is None or item.sort_key >= camera.latest.sort_key
                ):
                    camera.latest, camera.latest_path = item, path
                if not first_run and not item.is_hd:
                    for listener in list(self._media_listeners.get(sim_id, [])):
                        listener(item, path)
            if camera.latest is None:
                photos = [m for m in media if not m.is_video and m.key in camera.seen]
                if photos:
                    camera.latest_path = await self._save(camera, photos[-1])
                    camera.latest = photos[-1]
        finally:
            # Only keys the next listing can return need remembering.
            listed = {m.key for m in media}
            if listed:
                camera.seen &= listed
            self._stored[sim_id] = {"seen": sorted(camera.seen)}
            await self._store.async_save(self._stored)

    async def _save(self, camera: CameraState, item: Media) -> Path:
        """Save a file under media/gardepro/<camera>/<day>/ unless it's there already."""
        name = slugify(camera.device.get("name") or "") or "camera"
        folder = self._root / DOMAIN / f"{name}_{item.sim_id}" / item.folder[:8]
        suffix = "_hd" if item.is_hd else ""
        path = folder / f"{item.folder}_{item.media_id}{suffix}.{item.ext}"
        if await self.hass.async_add_executor_job(path.exists):
            return path
        content = await self.client.download(item)

        def write() -> None:
            folder.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(f".{path.name}.part")
            temp.write_bytes(content)
            temp.replace(path)

        await self.hass.async_add_executor_job(write)
        return path

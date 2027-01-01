"""Browse every saved capture, newest first."""

from __future__ import annotations

import mimetypes

from homeassistant.components.media_player import MediaClass, MediaType
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import CameraState, Capture, GardeProCoordinator

ALL, PHOTOS, VIDEOS = "all", "photos", "videos"
TITLES = {ALL: "All captures", PHOTOS: "Photos", VIDEOS: "Videos"}


async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    """Set up the GardePro media source."""
    return GardeProMediaSource(hass)


class GardeProMediaSource(MediaSource):
    """Captures by camera, type and species."""

    name = "GardePro"

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the source."""
        super().__init__(DOMAIN)
        self.hass = hass

    def _cameras(self) -> dict[str, tuple[GardeProCoordinator, CameraState]]:
        return {
            sim_id: (entry.runtime_data, camera)
            for entry in self.hass.config_entries.async_loaded_entries(DOMAIN)
            for sim_id, camera in entry.runtime_data.cameras.items()
        }

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        """Return the saved file for a capture."""
        sim_id, _, rest = item.identifier.partition("/")
        found = self._cameras().get(sim_id)
        capture = found[1].captures.get(rest.removeprefix("file/")) if found else None
        if not found or not capture:
            raise Unresolvable("Capture not found")
        mime = mimetypes.guess_type(capture.path)[0] or "application/octet-stream"
        return PlayMedia(found[0].media_url(capture), mime)

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        """Return a folder."""
        cameras = self._cameras()
        if not item.identifier:
            return self._folder(
                None,
                "GardePro",
                [self._folder(s, c.camera_name(s)) for s, (c, _) in sorted(cameras.items())],
            )
        sim_id, _, group = item.identifier.partition("/")
        if sim_id not in cameras:
            raise Unresolvable("Camera not found")
        coordinator, camera = cameras[sim_id]
        captures = camera.newest_first()
        if not group:
            species = sorted(
                {
                    (coordinator.species_names.get(t, f"Tag {t}"), t)
                    for c in captures
                    for t in c.species
                }
            )
            groups = [*TITLES.items(), *((f"species-{tag}", name) for name, tag in species)]
            return self._folder(
                sim_id,
                coordinator.camera_name(sim_id),
                [self._folder(f"{sim_id}/{key}", title) for key, title in groups],
            )
        if group in TITLES:
            title = TITLES[group]
            captures = [c for c in captures if group == ALL or c.video == (group == VIDEOS)]
        else:
            try:
                tag = int(group.removeprefix("species-"))
            except ValueError as err:
                raise Unresolvable("Folder not found") from err
            title = coordinator.species_names.get(tag, f"Tag {tag}")
            captures = [c for c in captures if tag in c.species]
        return self._folder(
            item.identifier, title, [self._file(coordinator, sim_id, c) for c in captures]
        )

    @staticmethod
    def _folder(
        identifier: str | None, title: str, children: list[BrowseMediaSource] | None = None
    ) -> BrowseMediaSource:
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=identifier,
            media_class=MediaClass.DIRECTORY,
            media_content_type="",
            title=title,
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=MediaClass.DIRECTORY,
        )

    @staticmethod
    def _file(coordinator: GardeProCoordinator, sim_id: str, capture: Capture) -> BrowseMediaSource:
        when = dt_util.as_local(capture.taken_at).strftime("%b %-d, %Y %-I:%M %p")
        labels = [when, *coordinator.species(capture), *(["HD"] if capture.hd else [])]
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=f"{sim_id}/file/{capture.key}",
            media_class=MediaClass.VIDEO if capture.video else MediaClass.IMAGE,
            media_content_type=MediaType.VIDEO if capture.video else MediaType.IMAGE,
            title=" · ".join(labels),
            can_play=True,
            can_expand=False,
            thumbnail=None if capture.video else coordinator.media_url(capture),
        )

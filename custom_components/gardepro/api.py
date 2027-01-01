"""Client for the cloud API behind the GardePro Mobile web portal.

DATA USAGE: reads here are answered by GardePro's servers or Amazon S3, so they
don't use the camera's SIM data. The one exception is update_settings, which
sends the camera a small message and must only run when a person asks for it.
Do not add HD original requests (/v2/device/gallery/original), live view
(/device/online/livestream) or /device/status, which may contact the camera.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json as jsonlib
import re
from typing import Any

import aiohttp
from yarl import URL

from .s3 import S3Credentials, S3Object, parse_listing, presign_get

TIMEOUT = aiohttp.ClientTimeout(total=60)
HEADERS = {
    "source": "Web",
    "appName": "GardePro Mobile",
    "appBrand": "GardePro WEB",
    "appVer": "1.0.0",
}
CODE_LOGIN_OK = 2200
CODES_BAD_LOGIN = {2203, 2243}
CODE_TOKEN_EXPIRED = 2205
CODE_NO_DEVICES = 23300
CODE_SETTINGS_SAVED = 7201
MAX_PAGES = 20

MEDIA_RE = re.compile(
    r"^(?P<sim>\d+)/(?P<folder>20\d{12})/(?P<kind>thumb|origin)(?P<id>\d+)[^/]*\.(?P<ext>[A-Za-z0-9]+)$"
)
VIDEO_EXTS = {"mp4", "mov"}
PHOTO_EXTS = {"jpg", "jpeg", "png", "webp"}


class GardeProError(Exception):
    """The service could not be reached or gave an unexpected answer."""


class GardeProAuthError(GardeProError):
    """Email or password rejected."""


class GardeProTokenExpired(GardeProError):
    """The session token is no longer valid."""


@dataclass(frozen=True)
class Media:
    """A photo or video the camera has already uploaded."""

    key: str
    sim_id: str
    folder: str
    media_id: int
    ext: str
    is_hd: bool
    uploaded: datetime

    @property
    def is_video(self) -> bool:
        """Return whether this is a video."""
        return self.ext in VIDEO_EXTS

    @property
    def sort_key(self) -> tuple[str, int]:
        """Order media the way the portal does."""
        return (self.folder, self.media_id)

    @classmethod
    def from_object(cls, obj: S3Object) -> Media | None:
        """Parse an S3 object, or return None if it isn't camera media."""
        if not (match := MEDIA_RE.match(obj.key)):
            return None
        ext = match["ext"].lower()
        if ext not in VIDEO_EXTS | PHOTO_EXTS:
            return None
        return cls(
            key=obj.key,
            sim_id=match["sim"],
            folder=match["folder"],
            media_id=int(match["id"]),
            ext=ext,
            is_hd=match["kind"] == "origin",
            uploaded=obj.last_modified,
        )


class GardeProClient:
    """Client for one GardePro account."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        token: str | None = None,
        user_id: str | None = None,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self.base_url = base_url
        self.token = token
        self.user_id = user_id
        self._creds: S3Credentials | None = None
        self._creds_expire = datetime.min.replace(tzinfo=UTC)

    async def _request(self, method: str, path: str, json: Any = None) -> dict[str, Any]:
        headers = dict(HEADERS)
        if self.token:
            headers["authorization"] = self.token
            headers["app_userid"] = str(self.user_id)
        try:
            async with self._session.request(
                method, f"{self.base_url}{path}", json=json, headers=headers, timeout=TIMEOUT
            ) as resp:
                resp.raise_for_status()
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise GardeProError(f"Request failed: {type(err).__name__}") from err
        if not isinstance(body, dict):
            raise GardeProError("Unexpected response format")
        # An unrecognised token is answered with a generic code 500.
        if self.token and body.get("code") in (CODE_TOKEN_EXPIRED, 500):
            raise GardeProTokenExpired(f"Session rejected (code {body.get('code')})")
        return body

    async def countries(self) -> dict[str, dict[str, Any]]:
        """Return supported countries by ISO code."""
        body = await self._request("POST", "/v2/user/countriesSupported", {})
        return {c["countryIso2"]: c for c in body.get("data") or []}

    async def login(self, email: str, password: str, country: dict[str, Any]) -> None:
        """Log in and keep the session token."""
        self.token = None
        self._creds = None
        self.base_url = country["baseUrl"]
        body = await self._request(
            "POST",
            "/user/login/email",
            {
                "email": email,
                "password": password,
                "currency": country["countryCurrency"],
                "serverZone": country["serverZone"],
                "country": country["countryIso2"],
            },
        )
        code = body.get("code")
        if code in CODES_BAD_LOGIN:
            raise GardeProAuthError("Email or password rejected")
        data = body.get("data") or {}
        if code != CODE_LOGIN_OK or not data.get("token"):
            raise GardeProError(f"Login failed (code {code})")
        self.token = data["token"]
        self.user_id = str(data["userId"])

    async def devices(self) -> dict[str, dict[str, Any]]:
        """Return cameras by SIM device id, with last-reported status."""
        body = await self._request(
            "GET", f"/v2/device/list/withstatus/{self.user_id}?withTags=1&withWFTC=1"
        )
        data = body.get("data")
        if data is None and body.get("code") != CODE_NO_DEVICES:
            raise GardeProError(f"Camera list failed (code {body.get('code')})")
        return {
            str(d["simDeviceId"]): d
            for d in data or []
            if d.get("simDeviceId") and d.get("model") != "Hub"
        }

    async def optional(self, path: str) -> Any:
        """Return data that is nice to have, or None if it can't be read."""
        try:
            return (await self._request("GET", path)).get("data")
        except GardeProError:
            # Includes code 500, which these endpoints also use for other failures.
            return None

    async def settings(self, device_id: int) -> dict[str, Any] | None:
        """Return settings, including changes the camera hasn't picked up yet."""
        data = await self.optional(f"/device/settings/{device_id}")
        if not isinstance(data, dict):
            return None
        try:
            waiting = jsonlib.loads(data.get("wait_to_sync") or "{}")
        except ValueError:
            waiting = {}
        return {**data, **waiting, "waiting": sorted(waiting)}

    async def update_settings(self, device_id: int, changes: dict[str, int]) -> None:
        """Change settings. This sends the camera a small message over its SIM."""
        body = await self._request("PUT", f"/device/settings/{device_id}", changes)
        if body.get("code") != CODE_SETTINGS_SAVED:
            raise GardeProError(f"Setting not accepted (code {body.get('code')})")

    async def species_changes(self, since: int) -> tuple[dict[str, list[int]], int]:
        """Return species tags changed since a timestamp, by object key."""
        changed: dict[str, list[int]] = {}
        for _ in range(MAX_PAGES):
            data = await self.optional(f"/species/gallery/tag/sync/{since}/50")
            if not isinstance(data, dict):
                break
            for row in data.get("syncData") or []:
                # Keys may start with the bucket name.
                parts = str(row.get("s3Fullkey", "")).split("/")[-3:]
                changed["/".join(parts)] = [
                    int(t["tagValue"]) for t in row.get("tagInfos") or [] if "tagValue" in t
                ]
            newest = int(data.get("syncTimestamp") or 0)
            if data.get("syncFinish", True) or newest <= since:
                return changed, max(since, newest)
            since = newest
        return changed, since

    async def _credentials(self) -> S3Credentials:
        if self._creds and datetime.now(UTC) < self._creds_expire:
            return self._creds
        body = await self._request(
            "GET", f"/device/s3/federationtoken/user/{self.user_id}?dynamic=1"
        )
        if not (data := body.get("data")):
            raise GardeProError(f"No photo storage access (code {body.get('code')})")
        try:
            self._creds = S3Credentials(
                region=data["regionId"],
                bucket=data["bucketName"],
                access_key=data["accessKeyId"],
                secret_key=data["secretAccessKey"],
                session_token=data["sessionToken"],
            )
            lifetime = int(data.get("durationSeconds") or 60)
        except (KeyError, ValueError) as err:
            raise GardeProError("Unexpected photo storage response") from err
        self._creds_expire = datetime.now(UTC) + timedelta(seconds=max(lifetime - 60, 10))
        return self._creds

    async def _s3_get(
        self, key: str = "", query: dict[str, str] | None = None
    ) -> tuple[bytes, dict[str, str]]:
        url = presign_get(await self._credentials(), key, query)
        try:
            async with self._session.get(URL(url, encoded=True), timeout=TIMEOUT) as resp:
                if resp.status == 403:
                    self._creds = None
                if resp.status >= 400:
                    raise GardeProError(f"Photo storage answered {resp.status}")
                prefix = "x-amz-meta-"
                metadata = {
                    k.lower().removeprefix(prefix): v
                    for k, v in resp.headers.items()
                    if k.lower().startswith(prefix)
                }
                return await resp.read(), metadata
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GardeProError(f"Photo storage failed: {type(err).__name__}") from err

    async def media_since(self, sim_id: str, folder: str) -> list[Media]:
        """List media in folders at or after the given YYYYMMDD[HHMMSS] prefix."""
        query = {
            "list-type": "2",
            "prefix": f"{sim_id}/",
            "start-after": f"{sim_id}/{folder}",
            "max-keys": "1000",
        }
        found: list[Media] = []
        for _ in range(MAX_PAGES):
            objects, token = parse_listing((await self._s3_get(query=query))[0].decode())
            found += [m for o in objects if (m := Media.from_object(o))]
            if not token:
                break
            query["continuation-token"] = token
        return sorted(found, key=lambda m: m.sort_key)

    async def download(self, media: Media) -> tuple[bytes, dict[str, str]]:
        """Download a file that is already in the cloud, with its metadata."""
        return await self._s3_get(media.key)

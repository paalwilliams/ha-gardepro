"""End-to-end tests against a simulated GardePro cloud."""

from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import botocore.auth
import botocore.awsrequest
import botocore.credentials
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.gardepro.s3 import S3Credentials, presign_get
from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util

LOGIN = {"email": "a@example.com", "password": "good", "country": "US"}


class Cloud:
    def __init__(self):
        self.files = {}
        self.token = None
        self.logins = 0
        self.requests = []
        self.broken_file = None
        self.status = {"battery": 130, "signals": 4, "temperature": -3, "sdUsed": 8, "sdTotal": 32}

    def add(self, key, when=None):
        self.files[key] = when or datetime.now(UTC).replace(microsecond=0)

    async def handle(self, method, url, data):
        self.requests.append((method, url.path))
        reply = lambda body=None, **kw: AiohttpClientMockResponse(method, url, json=body, **kw)
        if url.host.endswith("amazonaws.com"):
            key = unquote(url.path).removeprefix("/bucket").removeprefix("/")
            if key:
                if key == self.broken_file:
                    return reply(status=500)
                return AiohttpClientMockResponse(method, url, response=b"img:" + key.encode())
            start = url.query["start-after"]
            rows = "".join(
                f"<Contents><Key>{k}</Key><LastModified>{t:%Y-%m-%dT%H:%M:%S}.000Z</LastModified><Size>9</Size></Contents>"
                for k, t in sorted(self.files.items())
                if k.startswith(url.query["prefix"]) and k > start
            )
            xml = f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated>{rows}</ListBucketResult>'
            return AiohttpClientMockResponse(method, url, text=xml)
        if url.path.endswith("countriesSupported"):
            return reply({"code": 1000, "data": [{"countryIso2": "US", "countryCurrency": 0, "serverZone": "US", "baseUrl": "https://us.api.zopudt.com/api"}]})
        if url.path.endswith("/user/login/email"):
            if data["password"] != "good":
                return reply({"code": 2203, "success": False})
            self.logins += 1
            self.token = f"t{self.logins}"
            return reply({"code": 2200, "data": {"token": self.token, "userId": 7}})
        if self.token is None:
            return reply({"code": 2205})
        if "federationtoken" in url.path:
            return reply({"data": {"regionId": "us-east-2", "bucketName": "bucket", "accessKeyId": "AK", "secretAccessKey": "SK", "sessionToken": "ST+/=", "keyName": "11", "durationSeconds": 3600}})
        if "/v2/device/list/withstatus/7" in url.path:
            return reply({"code": 1, "data": [{"id": 1, "simDeviceId": 11, "name": "Back Gate", "model": "X66", **self.status}]})
        raise AssertionError(f"unexpected request {method} {url}")


@pytest.fixture
def cloud(aioclient_mock, hass, tmp_path, enable_custom_integrations):
    import re

    hass.config.media_dirs = {"local": str(tmp_path)}
    cloud = Cloud()
    for verb in (aioclient_mock.get, aioclient_mock.post):
        verb(re.compile(".*"), side_effect=cloud.handle)
    return cloud


def folder(ago=timedelta()):
    return (datetime.now(UTC) - ago).strftime("%Y%m%d%H%M%S")


async def setup(hass):
    flow = await hass.config_entries.flow.async_init("gardepro", context={"source": "user"})
    bad = await hass.config_entries.flow.async_configure(flow["flow_id"], {**LOGIN, "password": "x"})
    assert bad["errors"] == {"base": "invalid_auth"}
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], LOGIN)
    assert done["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert done["result"].state is ConfigEntryState.LOADED
    return done["result"]


async def poll(hass, entry):
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_full_cycle(hass, cloud, tmp_path):
    old = folder(timedelta(hours=3))
    for i in range(1, 31):
        cloud.add(f"11/{old}/thumb{i}.jpg")
    cloud.add(f"11/0000DEL/1/{old}/thumb5.jpg")
    entry = await setup(hass)

    assert hass.states.get("sensor.back_gate_battery").state == "100"
    assert hass.states.get("sensor.back_gate_signal_bars").state == "4.0"
    assert hass.states.get("sensor.back_gate_sd_card_used").state == "25.0"
    assert hass.states.get("event.back_gate_new_capture").state == "unknown"
    assert len([p for p in tmp_path.rglob("*") if p.is_file()]) == 20
    image = hass.data["image"].get_entity("image.back_gate_latest_photo")
    assert await image.async_image() == f"img:11/{old}/thumb30.jpg".encode()

    fired = []
    hass.bus.async_listen(
        "state_changed",
        lambda e: fired.append(e.data["new_state"]) if e.data["entity_id"].startswith("event.") else None,
    )
    new = folder()
    cloud.add(f"11/{new}/thumb9_a+b.jpg")
    cloud.add(f"11/{new}/thumb10.jpg")
    cloud.add(f"11/{new}/thumb11.mp4")
    cloud.add(f"11/{new}/origin10.jpg")
    await poll(hass, entry)
    assert [s.attributes["event_type"] for s in fired] == ["new_photo", "new_photo", "new_video"]
    path = fired[1].attributes["file"]
    assert path == f"/media/local/gardepro/back_gate_11/{new[:8]}/{new}_10.jpg"
    assert (tmp_path / path.removeprefix("/media/local/")).is_file()
    assert b"10.jpg" in await image.async_image()

    downloads = len(cloud.requests)
    await poll(hass, entry)
    assert len(fired) == 3
    assert len(cloud.requests) - downloads == 2  # camera list + photo list only

    # Restart: nothing is announced twice.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not [s for s in fired[3:] if s.state not in ("unavailable", fired[2].state)]
    image = hass.data["image"].get_entity("image.back_gate_latest_photo")
    assert b"10.jpg" in await image.async_image()

    # Only these cloud reads are allowed: nothing that could make the camera transmit.
    allowed = {
        ("POST", "/api/v2/user/countriesSupported"),
        ("POST", "/api/user/login/email"),
        ("GET", "/api/v2/device/list/withstatus/7"),
        ("GET", "/api/device/s3/federationtoken/user/7"),
    }
    assert {
        (m.upper(), p) for m, p in cloud.requests if not p.startswith("/bucket")
    } == allowed
    assert {m.upper() for m, p in cloud.requests if p.startswith("/bucket")} == {"GET"}


async def test_failed_download_is_retried(hass, cloud):
    cloud.add(f"11/{folder(timedelta(hours=1))}/thumb1.jpg")
    entry = await setup(hass)
    key = f"11/{folder()}/thumb2.jpg"
    cloud.add(key)
    cloud.broken_file = key
    await poll(hass, entry)
    assert hass.states.get("event.back_gate_new_capture").state == "unknown"
    assert hass.states.get("sensor.back_gate_battery").state == "100"
    cloud.broken_file = None
    await poll(hass, entry)
    assert hass.states.get("event.back_gate_new_capture").attributes["event_type"] == "new_photo"


async def test_empty_camera_first_photo_fires(hass, cloud):
    entry = await setup(hass)
    assert hass.states.get("sensor.back_gate_last_photo_received").state == "unknown"
    cloud.add(f"11/{folder()}/thumb1.jpg")
    await poll(hass, entry)
    assert hass.states.get("event.back_gate_new_capture").attributes["event_type"] == "new_photo"


async def test_token_expiry_relogin_is_limited(hass, cloud):
    entry = await setup(hass)
    cloud.token = None
    await poll(hass, entry)
    assert cloud.logins == 2 and entry.runtime_data.last_update_success
    assert entry.data["token"] == "t2"
    cloud.token = None
    await poll(hass, entry)
    await poll(hass, entry)
    assert cloud.logins == 2 and not entry.runtime_data.last_update_success


async def test_polls_on_schedule(hass, cloud):
    await setup(hass)
    before = len(cloud.requests)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5, seconds=5))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(cloud.requests) > before


@pytest.mark.parametrize(
    ("key", "query"),
    [("11/20270101000000/thumb1_a+b =é~.jpg", {}), ("", {"list-type": "2", "prefix": "11/", "start-after": "11/2027", "continuation-token": "a+/="})],
)
def test_signature_matches_botocore(key, query, monkeypatch):
    now = datetime(2027, 1, 1, 5, 0, tzinfo=UTC)
    ours = presign_get(S3Credentials("us-east-2", "bucket", "AK", "SK", "ST+/="), key, query, now=now)
    base = ours.split("&X-Amz-Signature")[0].split("?")[0]
    from urllib.parse import quote
    qs = "&".join(f"{k}={quote(v, safe='~')}" for k, v in query.items())
    req = botocore.awsrequest.AWSRequest("GET", base + (f"?{qs}" if qs else ""))
    monkeypatch.setattr(botocore.auth, "get_current_datetime", lambda *a, **k: now.replace(tzinfo=None), raising=False)
    signer = botocore.auth.S3SigV4QueryAuth(botocore.credentials.Credentials("AK", "SK", "ST+/="), "s3", "us-east-2", expires=300)
    signer.add_auth(req)
    assert ours.split("Signature=")[1] == req.url.split("Signature=")[1]

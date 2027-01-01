"""End-to-end tests against a simulated GardePro cloud."""

from datetime import UTC, datetime, timedelta
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import botocore.auth
import botocore.awsrequest
import botocore.credentials
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.gardepro.coordinator import plan_balance
from custom_components.gardepro.s3 import S3Credentials, presign_get
from homeassistant.components.media_source import async_browse_media, async_resolve_media
from homeassistant.config_entries import ConfigEntryState
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

LOGIN = {"email": "a@example.com", "password": "good", "country": "US"}


class Cloud:
    def __init__(self):
        self.files = {}
        self.token = None
        self.logins = 0
        self.requests = []
        self.broken_file = None
        self.meta = {}
        self.tag_sync = []
        self.settings = {"photo_or_video": 2, "pir": 1, "photo_quality": 13, "thumbnail_quality": 2, "cellular_interval": 480, "cellular_start_time": 1380, "onduty_time": 1020, "offduty_time": 1020, "cellular_instant": 1, "triger_min_interval": 60, "password": 1234, "time_zone": "US/Mountain", "para": {"photo_quality": 169878048, "thumbnail_quality": 7, "photo_burst": 3, "pir_delay_list": [0, 3, 60]}}
        self.puts = []
        self.photos_left = 500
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
                return AiohttpClientMockResponse(method, url, response=b"img:" + key.encode(), headers={f"x-amz-meta-{k}": v for k, v in self.meta.get(key, {}).items()})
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
        if url.path.endswith("/device/settings/1"):
            if method.upper() == "PUT":
                self.puts.append(data)
                self.settings["wait_to_sync"] = '{"pir": 2}'
                return reply({"code": 7201})
            return reply({"code": 7200, "data": self.settings})
        canned = {
            "/api/species/tag/list": [{"tagValue": 1, "tagLabel": "Buck"}, {"tagValue": 8, "tagLabel": "Human"}],
            "/api/plans/basic": [{"pricingTitle": "Basic", "photoNum": self.photos_left, "photoNumTotal": 500, "liteVideoNum": 4890, "liteVideoNumTotal": 5000, "validityEnd": 1801328842000, "trialPeriod": True}],
            "/api/plans/data-packages": {"liveDuration": 601, "hdPhotoNum": 0, "hdVideoNum": 0, "thumbnail": 0},
            "/api/user/messages/7/0/20": [{"type": 2002, "createTime": "2027-01-01 00:57:03", "content": "trailcamera-media/11/x/thumb1.JPG"}],
            "/api/gallery/favorite": [],
            "/api/device/share/visitor/list": None,
        }
        if url.path in canned:
            return reply({"code": 1000, "data": canned[url.path]})
        if "/species/gallery/tag/sync/" in url.path:
            return reply({"code": 1000, "data": {"syncFinish": True, "syncTimestamp": 5, "syncData": self.tag_sync}})
        raise AssertionError(f"unexpected request {method} {url}")


@pytest.fixture
def cloud(aioclient_mock, hass, tmp_path, enable_custom_integrations):
    import re

    hass.config.media_dirs = {"local": str(tmp_path)}
    cloud = Cloud()
    for verb in (aioclient_mock.get, aioclient_mock.post, aioclient_mock.put):
        verb(re.compile(".*"), side_effect=cloud.handle)
    return cloud


async def async_fire_store(hass):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await hass.async_block_till_done(wait_background_tasks=True)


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
    assert len([p for p in tmp_path.rglob("*") if p.is_file()]) == 30
    assert hass.states.get("sensor.back_gate_captures_saved").state == "30"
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
    assert len(cloud.requests) - downloads == 4  # cameras, settings, captures, species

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
        ("GET", "/api/device/settings/1"),
        ("GET", "/api/species/tag/list"),
        ("GET", "/api/plans/basic"),
        ("GET", "/api/plans/data-packages"),
        ("GET", "/api/user/messages/7/0/20"),
        ("GET", "/api/gallery/favorite"),
        ("GET", "/api/device/share/visitor/list"),
    }
    assert {
        (m.upper(), p)
        for m, p in cloud.requests
        if not p.startswith("/bucket") and "/species/gallery/tag/sync/" not in p
    } == allowed
    assert {m.upper() for m, p in cloud.requests if "/tag/sync/" in p} == {"GET"}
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


async def test_details_species_and_clock(hass, cloud):
    old, now = folder(timedelta(hours=1)), datetime.now(UTC).replace(microsecond=0)
    cloud.add(f"11/{old}/thumb1.jpg", now - timedelta(hours=1))
    entry = await setup(hass)
    mountain = ZoneInfo("US/Mountain")
    good = (now - timedelta(minutes=2)).astimezone(mountain).strftime("%Y%m%dT%H%M%SZ")
    fast = (now + timedelta(hours=2)).astimezone(mountain).strftime("%Y%m%dT%H%M%SZ")
    a, b = f"11/{folder()}/thumb2.jpg", f"11/{folder()}/thumb3_0_-1.MP4"
    cloud.meta[a] = {"media-date": good, "trigger-type": "M", "resolution": "960x540", "animal-class-tags": '{"tags":[1]}'}
    cloud.meta[b] = {"media-date": fast, "trigger-type": "T", "animal-class-tags": '{"tags":[]}'}
    cloud.add(a, now)
    cloud.add(b, now)
    await poll(hass, entry)
    photo = hass.states.get("image.back_gate_latest_photo").attributes
    assert photo["species"] == ["Buck"] and photo["trigger"] == "motion" and photo["camera_clock_ok"]
    assert datetime.fromisoformat(photo["taken"]) == now - timedelta(minutes=2)
    video = hass.states.get("event.back_gate_new_capture").attributes
    assert video["event_type"] == "new_video" and not video["camera_clock_ok"]
    assert datetime.fromisoformat(video["taken"]) == now
    assert hass.states.get("sensor.back_gate_last_identified").state == "Buck"

    cloud.tag_sync = [{"s3Fullkey": f"trailcamera-media/{b}", "tagInfos": [{"tagValue": 8}]}]
    await poll(hass, entry)
    event = hass.states.get("event.back_gate_new_capture").attributes
    assert event["event_type"] == "identified" and event["species"] == ["Human"]
    assert hass.states.get("sensor.back_gate_last_identified").state == "Human"


async def test_browse_all_captures(hass, cloud):
    assert await async_setup_component(hass, "media_source", {})
    f = folder(timedelta(hours=1))
    cloud.meta[f"11/{f}/thumb2.jpg"] = {"animal-class-tags": '{"tags":[8]}'}
    for name in ("thumb1.jpg", "thumb2.jpg", "thumb3.mp4"):
        cloud.add(f"11/{f}/{name}")
    await setup(hass)
    root = "media-source://gardepro"
    assert [c.title for c in (await async_browse_media(hass, root)).children] == ["Back Gate"]
    groups = (await async_browse_media(hass, f"{root}/11")).children
    assert [c.title for c in groups] == ["All captures", "Photos", "Videos", "Human"]
    sizes = [len((await async_browse_media(hass, g.media_content_id)).children) for g in groups]
    assert sizes == [3, 2, 1, 1]
    human = (await async_browse_media(hass, groups[3].media_content_id)).children[0]
    assert human.title.endswith("Human") and human.thumbnail.endswith("_2.jpg")
    played = await async_resolve_media(hass, human.media_content_id, None)
    assert played.url.endswith("_2.jpg") and played.mime_type == "image/jpeg"


async def test_plan(hass, cloud):
    entry = await setup(hass)
    assert hass.states.get("sensor.gardepro_account_plan_photos_left").state == "489"
    assert hass.states.get("sensor.gardepro_account_plan_video_left").state == "4890"
    assert hass.states.get("sensor.gardepro_account_live_view_left").state == "601"
    assert hass.states.get("sensor.gardepro_account_last_message").state == "New photo uploaded"
    assert hass.states.get("binary_sensor.gardepro_account_plan_running_low").state == "off"
    cloud.photos_left = 20
    entry.runtime_data._account_read = None
    await poll(hass, entry)
    assert hass.states.get("binary_sensor.gardepro_account_plan_running_low").state == "on"


async def test_settings(hass, cloud):
    await setup(hass)
    assert cloud.puts == []
    call = hass.services.async_call
    sensitivity = "select.back_gate_motion_sensitivity"
    assert hass.states.get(sensitivity).state == "Medium"
    assert hass.states.get("select.back_gate_photo_quality").state == "16 MP"
    assert hass.states.get("select.back_gate_transfer_interval").state == "8 h"
    assert hass.states.get("select.back_gate_delay_between_triggers").attributes["options"] == ["None", "3 s", "1 min"]
    assert hass.states.get("time.back_gate_transfer_start_time").state == "23:00:00"
    assert hass.states.get("switch.back_gate_loop_recording").state == "unavailable"
    await call("select", "select_option", {"entity_id": sensitivity, "option": "Low"}, blocking=True)
    assert hass.states.get(sensitivity).state == "Low"
    waiting = hass.states.get("binary_sensor.back_gate_settings_waiting_for_camera")
    assert waiting.state == "on" and waiting.attributes["settings"] == ["pir"]
    await call("switch", "turn_off", {"entity_id": "switch.back_gate_cellular_instant_uses_more_data"}, blocking=True)
    await call("time", "set_value", {"entity_id": "time.back_gate_operating_hours_start", "time": "06:30:00"}, blocking=True)
    assert cloud.puts == [
        {"pirSensitivity": 2},
        {"cellularInstant": 0},
        {"operationHoursStart": 390, "operationHoursEnd": 1020},
    ]
    assert "1234" not in str([s.as_dict() for s in hass.states.async_all()])


async def test_upgrade_from_first_version(hass, hass_storage, cloud):
    """Captures saved by 0.1 get details without being announced again."""
    key = f"11/{folder(timedelta(hours=1))}/thumb1.jpg"
    cloud.add(key)
    entry = await setup(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    name = f"gardepro.{entry.entry_id}"
    await async_fire_store(hass)
    hass_storage[name] = {"version": 1, "minor_version": 1, "key": name, "data": {"11": {"seen": [key]}}}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.back_gate_captures_saved").state == "1"
    assert hass.states.get("event.back_gate_new_capture").state == "unknown"


@pytest.mark.parametrize(
    ("photo", "video", "level", "expected"),
    [
        (500, 4890, 1, (489, 4890)),  # a real account: the app shows 489
        (494, 5000, 1, (494, 4940)),
        (500, 4999, 1, (499, 4999)),
        (10, 50, 1, (0, 0)),
        (500, 5000, 100, None),
    ],
)
def test_shared_plan_balance(photo, video, level, expected):
    plan = {"photoNum": photo, "photoNumTotal": 500, "liteVideoNum": video, "liteVideoNumTotal": 5000, "pricingLevel": level}
    assert plan_balance(plan) == expected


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

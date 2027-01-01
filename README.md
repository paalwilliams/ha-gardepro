# GardePro Mobile for Home Assistant

Unofficial integration for GardePro cellular trail cameras, built and used with an X66.
Not affiliated with GardePro; the name and logo belong to them.

## What you get

- **Every capture**: photos and videos in GardePro's cloud are saved to `media/gardepro/`.
  Browse them under Media > GardePro by type or species, newest first.
- **Events** for new photos, new videos and identified species, with the file path for notifications.
- **Sensors** for battery, signal, temperature, SD card, last capture and last identified species.
- **Plan balance**, including a warning when under 10% is left.
- **Camera settings** such as motion sensitivity, capture type and transfer interval.

## SIM data

Reading captures, status and plan details every 5 minutes only contacts GardePro's cloud, so it
doesn't use the camera's SIM data. **Changing a setting does**: it sends the camera a small message.
HD requests and live view are deliberately left out because they use much more.

## Install

### HACS (recommended)

Needs [HACS](https://hacs.xyz) and Home Assistant 2026.12 or newer.

[![Open this repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=paalwilliams&repository=ha-gardepro&category=integration)

1. Use the button above, or in HACS open the three-dot menu > **Custom repositories**, add
   `https://github.com/paalwilliams/ha-gardepro` and choose the type **Integration**.
2. Open **GardePro Mobile** in HACS and select **Download**.
3. Restart Home Assistant.
4. Go to Settings > Devices & services > **Add integration**, choose **GardePro Mobile** and sign in
   with your GardePro account.

HACS shows new versions as updates. Restart Home Assistant after each one.

### Manual

Copy `custom_components/gardepro` to `/config/custom_components/`, restart Home Assistant,
then add **GardePro Mobile** under Settings > Devices & services.

### Dashboard gallery (optional)

Copy `www/gardepro-captures-card.js` to `/config/www/`, add `/local/gardepro-captures-card.js`
as a JavaScript module under Settings > Dashboards > Resources, then add:

```yaml
type: custom:gardepro-captures-card
entity: sensor.YOUR_CAMERA_captures_saved
```

### Dashboard settings card (optional)

A tile that opens all the camera's settings in a dialog. Copy `www/trail-camera-settings-card.js`
to `/config/www/`, add `/local/trail-camera-settings-card.js` as a JavaScript module, then add:

```yaml
type: custom:trail-camera-settings-card
title: Camera settings
entities:
  - entity: select.YOUR_CAMERA_capture_type
    name: Capture type
    icon: mdi:camera
    group: Capture
  - entity: switch.YOUR_CAMERA_video_sound
    name: Video sound
    group: Recording
```

HACS installs only the integration, so copy the cards by hand.

## Notes

- The API is undocumented and may change without warning.
- If a photo's timestamp is later than its upload, the camera's clock is wrong. The upload time is
  used instead, and `camera_clock_ok` is false.

## Test

    uv run --no-project --python 3.14 --with pytest-homeassistant-custom-component --with botocore --with habluetooth==7.1.2 python -m pytest -q

## License

Copyright (C) 2026 paalwilliams

This program is free software, licensed under the
[GNU Affero General Public License v3.0 only](LICENSE) (`AGPL-3.0-only`).

The GardePro logo in `custom_components/gardepro/brand` is not covered by this license and belongs
to its owner.

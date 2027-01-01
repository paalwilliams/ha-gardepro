# GardePro Mobile for Home Assistant

Unofficial, read-only integration for GardePro cellular trail cameras, built for the X66.

- Every 5 minutes it checks GardePro's cloud and saves new photos and videos to `media/gardepro/`.
- Each camera gets a latest-photo image, a new-capture event, and battery, signal, temperature, SD and last-photo sensors.
- **It never uses the camera's SIM data.** It only reads what the camera has already uploaded. Never add HD requests, live view or settings changes: those make the camera transmit.

## Install

Copy `custom_components/gardepro` to `/config/custom_components/`, restart Home Assistant,
then add **GardePro Mobile** under Settings > Devices & services.

## Test

    uv run --no-project --python 3.14 --with pytest-homeassistant-custom-component --with botocore --with habluetooth==7.1.2 python -m pytest -q

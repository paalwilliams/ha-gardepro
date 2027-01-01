"""Constants for the GardePro integration."""

from datetime import timedelta

DOMAIN = "gardepro"
BOOTSTRAP_URL = "https://us.api.zopudt.com/api"
CONF_COUNTRY = "country"
CONF_BASE_URL = "base_url"
CONF_USER_ID = "user_id"

# Polling only reads GardePro's cloud; it never contacts the camera.
SCAN_INTERVAL = timedelta(minutes=5)
# If another login invalidates our token, don't fight the phone app over it.
RELOGIN_INTERVAL = timedelta(hours=1)
# Photos saved per camera on first setup (without firing events).
INITIAL_PHOTOS = 20
EVENT_NEW_PHOTO = "new_photo"
EVENT_NEW_VIDEO = "new_video"

"""GardePro cellular trail cameras."""

from __future__ import annotations

from homeassistant.const import CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .api import GardeProClient
from .const import CONF_BASE_URL, CONF_USER_ID, DOMAIN
from .coordinator import GardeProConfigEntry, GardeProCoordinator

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.EVENT,
    Platform.IMAGE,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]


async def async_setup_entry(hass: HomeAssistant, entry: GardeProConfigEntry) -> bool:
    """Set up GardePro from a config entry."""
    client = GardeProClient(
        async_get_clientsession(hass),
        entry.data[CONF_BASE_URL],
        entry.data[CONF_TOKEN],
        entry.data[CONF_USER_ID],
    )
    coordinator = GardeProCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GardeProConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: GardeProConfigEntry) -> None:
    """Forget sync state; saved photos are kept."""
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()

"""The MirAIe integration."""

from __future__ import annotations

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import DOMAIN
from .hub import ApplianceBroker, ApplianceHub

PLATFORMS = [
    Platform.CLIMATE,
    Platform.SWITCH,
    Platform.SENSOR,
    Platform.WATER_HEATER,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.TIME,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Keep the hub and its HTTP session alive until the entry is unloaded."""
    hubs = hass.data.setdefault(DOMAIN, {})
    hub = ApplianceHub()
    try:
        await hub.init(
            entry.data["username"], entry.data["password"], ApplianceBroker()
        )
        hubs[entry.entry_id] = hub
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException as err:
        hubs.pop(entry.entry_id, None)
        await hub.close()
        if isinstance(err, (ClientError, TimeoutError)):
            raise ConfigEntryNotReady("MirAIe cloud unavailable") from err
        raise
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the platforms and stop the shared MQTT listener."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    hub = hass.data[DOMAIN].pop(entry.entry_id)
    await hub.close()
    return True

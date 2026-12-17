"""The MirAIe integration."""

from __future__ import annotations

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.storage import Store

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
    Platform.SELECT,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Keep the hub and its HTTP session alive until the entry is unloaded."""
    hubs = hass.data.setdefault(DOMAIN, {})
    hub = ApplianceHub()
    try:
        await hub.init(
            entry.data["username"], entry.data["password"], ApplianceBroker()
        )
        if hub.heaters:
            store = Store(hass, 1, f"{DOMAIN}.timers.{entry.entry_id}")
            saved = await store.async_load() or {}

            def schedules():
                return {h.device.id: h.drafts.copy() for h in hub.heaters}

            def save():
                store.async_delay_save(schedules, 1)

            for heater in hub.heaters:
                heater.drafts = {**saved.get(heater.device.id, {}), **heater.drafts}
                heater.on_draft_change = save
            if schedules() != saved:
                save()
            hub.timer_store = store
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
    if store := getattr(hub, "timer_store", None):
        await store.async_save({h.device.id: h.drafts for h in hub.heaters})
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove locally staged timers when the account is removed."""
    await Store(hass, 1, f"{DOMAIN}.timers.{entry.entry_id}").async_remove()

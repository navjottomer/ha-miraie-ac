"""AM and PM water heater timers."""

from datetime import time

from homeassistant.components.time import TimeEntity

from .const import DOMAIN
from .timers import SLOTS, TimerEntity, set_timer


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        TimerTime(heater, slot, "time") for heater in hub.heaters for slot in SLOTS
    )


class TimerTime(TimerEntity, TimeEntity):
    @property
    def native_value(self):
        return (
            time.fromisoformat(self.timer["time"]) if self.timer.get("time") else None
        )

    async def async_set_value(self, value: time) -> None:
        await set_timer(self.heater, self.slot, at=value)

"""Individual water heater schedule targets."""

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import UnitOfTemperature

from .const import DOMAIN
from .timers import MAX_TEMP, MIN_TEMP, SLOTS, TimerEntity, set_timer


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        TimerTarget(heater, slot, "target") for heater in hub.heaters for slot in SLOTS
    )


class TimerTarget(TimerEntity, NumberEntity):
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = MIN_TEMP
    _attr_native_max_value = MAX_TEMP
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self):
        return self.timer.get("target_celsius")

    async def async_set_native_value(self, value: float) -> None:
        await set_timer(self.heater, self.slot, target=value)

"""WH-101 manual heating and schedule selectors."""

from typing import ClassVar

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .heater import HeaterEntity
from .timers import HEATING_MODES, enabled_slots, set_heating_mode, set_schedule

SCHEDULES = {
    "Manual": (),
    "Scheduled AM": (1,),
    "Scheduled PM": (2,),
    "Scheduled AM + PM": (1, 2),
}


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        entity
        for heater in hub.heaters
        for entity in (
            ControlMode(heater, "control_mode"),
            HeatingMode(heater, "heating_mode"),
        )
    )


class ControlMode(HeaterEntity, SelectEntity):
    """Reflect the actual enabled slots, including changes from the appliance."""

    _attr_name = "Control mode"
    _attr_icon = "mdi:calendar-clock"
    _attr_options: ClassVar[list[str]] = list(SCHEDULES)

    @property
    def current_option(self):
        enabled = enabled_slots(self.heater)
        return next(
            (name for name, slots in SCHEDULES.items() if enabled == slots), None
        )

    async def async_select_option(self, option):
        if option not in SCHEDULES:
            raise ServiceValidationError("Choose Manual or a listed schedule")
        await set_schedule(self.heater, SCHEDULES[option])


class HeatingMode(HeaterEntity, SelectEntity):
    """Set the current heating profile without editing a saved timer."""

    _attr_name = "Heating mode"
    _attr_icon = "mdi:water-boiler"
    _attr_options: ClassVar[list[str]] = list(HEATING_MODES)

    @property
    def current_option(self):
        return next(
            (name for name, code in HEATING_MODES.items() if self.heater.mode == code),
            None,
        )

    async def async_select_option(self, option):
        await set_heating_mode(self.heater, option)

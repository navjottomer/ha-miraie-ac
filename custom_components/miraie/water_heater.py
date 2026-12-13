"""Panasonic MirAIe water heater platform."""

from typing import Any

from homeassistant.components.water_heater import (
    STATE_ELECTRIC,
    WaterHeaterEntity,
    WaterHeaterEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .heater import HeaterEntity
from .hub import ApplianceHub
from .timers import MAX_TEMP, MIN_TEMP, selected_timer, set_timer


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Create one water heater per WH device."""
    hub: ApplianceHub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(MirAIeWaterHeater(heater) for heater in hub.heaters)


class MirAIeWaterHeater(HeaterEntity, WaterHeaterEntity):
    """Route target changes to an unambiguous active timer."""

    _attr_name = None
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = MIN_TEMP
    _attr_max_temp = MAX_TEMP
    _attr_target_temperature_step = 1
    _attr_supported_features = (
        WaterHeaterEntityFeature.ON_OFF | WaterHeaterEntityFeature.TARGET_TEMPERATURE
    )

    @property
    def current_operation(self) -> str | None:
        return {STATE_ON: STATE_ELECTRIC, STATE_OFF: STATE_OFF}.get(self.heater.power)

    @property
    def current_temperature(self) -> float | None:
        return self.heater.current

    @property
    def target_temperature(self) -> float | None:
        return self.heater.target

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "mode": self.heater.mode,
            "heating_state": self.heater.heating_state,
            "off_time_raw": self.heater.off_time,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.heater.device.turn_on()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.heater.device.turn_off()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        await set_timer(
            self.heater, selected_timer(self.heater), target=kwargs["temperature"]
        )

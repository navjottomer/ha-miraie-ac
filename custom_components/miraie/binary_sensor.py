"""Connectivity and fault indicators for MirAIe water heaters."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory

from .const import DOMAIN
from .heater import HeaterEntity


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        entity
        for heater in hub.heaters
        for entity in (
            Connectivity(heater, "online"),
            Fault(heater, "fault"),
            Heating(heater, "heating"),
        )
    )


class Connectivity(HeaterEntity, BinarySensorEntity):
    _attr_name = "Connectivity"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.heater.online


class Fault(HeaterEntity, BinarySensorEntity):
    _attr_name = "Fault"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self):
        faults = self.heater.faults
        return None if faults is None else bool(faults)

    @property
    def extra_state_attributes(self):
        return {"faults": self.heater.faults}


class Heating(HeaterEntity, BinarySensorEntity):
    _attr_name = "Heating"
    _attr_device_class = BinarySensorDeviceClass.HEAT

    @property
    def is_on(self):
        if self.heater.power == "off":
            return False
        if self.heater.heating_state is None:
            return None
        return self.heater.heating_state == "heating"

import logging

from homeassistant.config_entries import ConfigEntry

from custom_components.solis_modbus import ModbusController
from custom_components.solis_modbus.const import ENTITIES, POLL_PROFILE_CUSTOM
from custom_components.solis_modbus.helpers import (
    get_controller_from_entry,
    get_poll_profile,
    is_essential_only,
    writable_definition_is_polled,
)
from custom_components.solis_modbus.sensor_data.switch_sensors import get_switch_sensors
from custom_components.solis_modbus.sensors.solis_binary_sensor import SolisBinaryEntity

_LOGGER = logging.getLogger(__name__)

# Serialize control writes — a single Modbus link can't take concurrent writes.
PARALLEL_UPDATES = 1


async def async_setup_entry(hass, config_entry: ConfigEntry, async_add_devices):
    modbus_controller: ModbusController = get_controller_from_entry(hass, config_entry)

    switch_sensors = get_switch_sensors(modbus_controller.inverter_config)

    essential_only = is_essential_only(config_entry)
    if essential_only:
        # Read-only mode (#149): the 43xxx holding groups aren't polled, so control
        # switches would be dead weight. Keep only the virtual enable switch (90005).
        switch_sensors = [s for s in switch_sensors if s.get("register") == 90005]
        _LOGGER.info("Poll profile '%s': control switches suppressed (read-only)", get_poll_profile(config_entry))
    elif get_poll_profile(config_entry) == POLL_PROFILE_CUSTOM:
        # Switches read the cache the 43xxx blocks fill: keep those whose registers
        # the chosen sensor sets poll.
        switch_sensors = [s for s in switch_sensors if writable_definition_is_polled(s, modbus_controller)]

    switch_entities: list[SolisBinaryEntity] = []

    for main_entity in switch_sensors:
        for child_entity in main_entity[ENTITIES]:
            child_entity["register"] = main_entity.get("register", main_entity.get("read_register"))
            child_entity["write_register"] = main_entity.get("write_register", None)
            switch_entities.append(SolisBinaryEntity(hass, modbus_controller, child_entity))

    config_entry.runtime_data.entities["switch"] = switch_entities
    async_add_devices(switch_entities, True)

    return True

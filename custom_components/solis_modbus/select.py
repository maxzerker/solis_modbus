import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.solis_modbus import ModbusController
from custom_components.solis_modbus.const import POLL_PROFILE_CUSTOM
from custom_components.solis_modbus.helpers import (
    get_controller_from_entry,
    get_poll_profile,
    is_essential_only,
    writable_definition_is_polled,
)
from custom_components.solis_modbus.sensor_data.select_sensors import get_select_sensors
from custom_components.solis_modbus.sensors.solis_select_entity import SolisSelectEntity

_LOGGER = logging.getLogger(__name__)

# Serialize control writes — a single Modbus link can't take concurrent writes.
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_devices,
) -> None:
    controller: ModbusController = get_controller_from_entry(hass, config_entry)

    if is_essential_only(config_entry):
        # Read-only mode (#149): setting registers aren't polled — skip select entities.
        _LOGGER.info("Poll profile '%s': select entities suppressed (read-only)", get_poll_profile(config_entry))
        return

    sensor_groups = get_select_sensors(controller.inverter_config)
    if get_poll_profile(config_entry) == POLL_PROFILE_CUSTOM:
        # Selects read the cache the 43xxx blocks fill, and re-write their
        # companions from it: keep those whose registers the chosen sets poll.
        sensor_groups = [g for g in sensor_groups if writable_definition_is_polled(g, controller)]

    sensors: list[SolisSelectEntity] = []
    for sensor_group in sensor_groups:
        sensors.append(SolisSelectEntity(hass, controller, sensor_group))
    _LOGGER.info(f"Select entities = {len(sensors)}")
    config_entry.runtime_data.entities["select"] = sensors
    async_add_devices(sensors, True)

"""Sensor sets for the Custom poll profile: every entity has a deliberate home.

The tables in data/sensor_sets.py classify ~500 entities by set. These tests make
sure a new entity is never filed silently by the fallback, that every control is
reachable through a settings set, and that what the planner produces over the real
definitions builds and trims as intended.
"""

from unittest.mock import MagicMock

import pytest

from custom_components.solis_modbus.const import CONF_POLL_SENSOR_SETS, TOU_VERSION_REGISTER
from custom_components.solis_modbus.data.enums import Category, InverterType
from custom_components.solis_modbus.data.sensor_sets import (
    CATEGORY_TO_SET,
    DEFAULT_SENSOR_SETS,
    IDENTITY_SET,
    READING_SETS,
    SENSOR_SETS,
    SETTINGS_SETS,
    entity_set,
    resolve_entity_set,
    sensor_sets_from_config,
)
from custom_components.solis_modbus.data.solis_config import SOLIS_INVERTERS, InverterConfig, InverterOptions
from custom_components.solis_modbus.read_planner import (
    block_poll_speed,
    custom_fast_frames,
    custom_is_wanted,
    declared_registers,
    entity_registers,
    plan_read_groups,
)
from custom_components.solis_modbus.sensor_data.hybrid_sensors import hybrid_sensors, hybrid_sensors_derived
from custom_components.solis_modbus.sensor_data.select_sensors import get_select_sensors
from custom_components.solis_modbus.sensor_data.string_sensors import (
    multi_mppt_derived,
    multi_mppt_groups,
    string_sensors,
    string_sensors_derived,
)
from custom_components.solis_modbus.sensor_data.switch_sensors import get_switch_sensors
from custom_components.solis_modbus.sensor_data.time_sensors import get_time_sensors
from custom_components.solis_modbus.sensors.solis_base_sensor import SolisSensorGroup

MAPS = {"hybrid": (hybrid_sensors, hybrid_sensors_derived), "string": (string_sensors, string_sensors_derived)}


def _real(blocks):
    """(block, entity) for every entity that is not a reserve placeholder."""
    for block in blocks:
        for entity in block["entities"]:
            if entity.get("type") != "reserve":
                yield block, entity


def _template(model):
    return next(inv for inv in SOLIS_INVERTERS if inv.model == model)


def _plan(blocks, derived, selected):
    return plan_read_groups(blocks, custom_is_wanted(blocks, derived, selected, declared_registers(blocks)))


def _built_registers(group):
    return sorted(reg for sensor in group.sensors for reg in sensor.registrars)


def _controller():
    controller = MagicMock()
    controller.inverter_config = InverterConfig(model="S6-EH3P", wattage=[10000], phases=3, type=InverterType.HYBRID, options=InverterOptions())
    return controller


# --- the tables ------------------------------------------------------------------


def test_every_category_has_a_set():
    assert set(CATEGORY_TO_SET) == set(Category)


def test_sets_split_into_readings_and_settings():
    assert READING_SETS | SETTINGS_SETS == set(SENSOR_SETS)
    assert not READING_SETS & SETTINGS_SETS
    assert IDENTITY_SET not in SENSOR_SETS
    assert set(DEFAULT_SENSOR_SETS) == READING_SETS


@pytest.mark.parametrize("map_name", sorted(MAPS))
def test_every_entity_resolves_without_the_fallback(map_name):
    """A "fallback" hit means a new entity nobody classified; give it a deliberate home."""
    blocks, derived = MAPS[map_name]
    strays = [f"{block['register_start']}:{entity.get('name')}" for block, entity in _real(blocks) if resolve_entity_set(entity, block)[1] == "fallback"]
    strays += [f"derived:{entity.get('name')}" for entity in derived if resolve_entity_set(entity)[1] == "fallback"]
    assert not strays


@pytest.mark.parametrize("map_name", sorted(MAPS))
def test_editable_entities_live_in_a_settings_set(map_name):
    """A number must never appear from a readings set: selecting it would unlock controls."""
    blocks, _ = MAPS[map_name]
    strays = [entity.get("name") for _, entity in _real(blocks) if entity.get("editable") and entity_set(entity, _) not in SETTINGS_SETS]
    assert not strays


@pytest.mark.parametrize("start", [33000, 35000, 33022])
def test_hybrid_identity_blocks_resolve_to_identity(start):
    block = next(block for block in hybrid_sensors if block["register_start"] == start)
    assert {entity_set(entity, block) for _, entity in _real([block])} == {IDENTITY_SET}


def test_resolution_order_entity_override_then_block_then_category():
    block = {"register_start": 999, "set": "grid"}
    assert resolve_entity_set({"set": "pv", "category": Category.PV_INFORMATION}, block) == ("pv", "entity")
    assert resolve_entity_set({"unique": "solis_modbus_inverter_grid_power_net"}, block) == ("grid", "override")
    assert resolve_entity_set({"category": Category.PV_INFORMATION}, block) == ("grid", "block")
    assert resolve_entity_set({"category": Category.PV_INFORMATION}, {"register_start": 33049}) == ("pv", "category")
    assert resolve_entity_set({"mppt": 3}, None) == ("pv", "mppt")
    assert resolve_entity_set({"name": "unclassified"}, None)[1] == "fallback"


def test_generated_multi_mppt_groups_resolve_to_pv():
    for block in multi_mppt_groups():
        assert {entity_set(entity, block) for _, entity in _real([block])} == {"pv"}
    assert {entity_set(entity) for entity in multi_mppt_derived()} == {"pv"}


def test_sensor_sets_from_config_defaults_drops_unknown_and_honours_empty():
    assert sensor_sets_from_config({}) == READING_SETS
    assert sensor_sets_from_config({CONF_POLL_SENSOR_SETS: []}) == frozenset()
    assert sensor_sets_from_config({CONF_POLL_SENSOR_SETS: ["pv", "turbo"]}) == {"pv"}


# --- controls are reachable --------------------------------------------------------


@pytest.mark.parametrize(("model", "map_name"), [("S6-EH1P", "hybrid"), ("S5-GR3P", "string")])
def test_every_control_register_is_polled_by_a_settings_set(model, map_name):
    """Switches, selects and times read the cache the 43xxx blocks fill.

    Each register a control reads must belong to an entity in a settings set, so
    selecting that set polls it and the control appears — and only then.
    """
    config = _template(model).clone_with_options(InverterOptions(), "S2_WL_ST")
    blocks, _ = MAPS[map_name]
    covering: dict[int, set[str]] = {}
    for block, entity in _real(blocks):
        for reg in entity_registers(entity):
            covering.setdefault(reg, set()).add(entity_set(entity, block))

    controls = [({s.get("register", s.get("read_register")), *s.get("companion_writes", [])}) for s in get_switch_sensors(config)]
    controls += [({s["register"], *s.get("companion_writes", [])}) for s in get_select_sensors(config)]
    controls += [{t["register"], t["register"] + 1} for t in get_time_sensors(config)]
    checked = 0
    for registers in controls:
        registers = {reg for reg in registers if isinstance(reg, int) and reg < 90000}
        for reg in registers:
            assert reg in covering, f"register {reg} is polled by no block"
            assert covering[reg] & SETTINGS_SETS, f"register {reg} only in {covering[reg]}, no settings set polls it"
            checked += 1
    assert checked > 0


# --- what the planner produces over the real definitions --------------------------


@pytest.mark.parametrize("map_name", sorted(MAPS))
@pytest.mark.parametrize("selected", [DEFAULT_SENSOR_SETS, tuple(SENSOR_SETS), ("pv",), ("settings_tou",), ()], ids=lambda s: ",".join(s) or "none")
def test_every_planned_request_builds_into_a_contiguous_group(map_name, selected):
    blocks, derived = MAPS[map_name]
    planned = _plan(blocks, derived, selected)
    for group in planned:
        built = SolisSensorGroup(hass=MagicMock(), definition=group, controller=_controller())
        registers = _built_registers(built)
        assert registers == list(range(registers[0], registers[0] + len(registers)))
        assert built.start_register == group["register_start"]
        assert built.registrar_count == len(registers)
        assert built.poll_speed is block_poll_speed(group)


@pytest.mark.parametrize("map_name", sorted(MAPS))
def test_custom_with_every_set_reads_exactly_what_full_reads(map_name):
    blocks, derived = MAPS[map_name]
    assert declared_registers(_plan(blocks, derived, SENSOR_SETS)) == declared_registers(blocks)


@pytest.mark.parametrize("map_name", sorted(MAPS))
def test_default_sets_select_something(map_name):
    blocks, derived = MAPS[map_name]
    assert _plan(blocks, derived, DEFAULT_SENSOR_SETS)


def test_pv_and_grid_trims_the_battery_block_to_the_grid_port_pair():
    planned = {group["register_start"]: group for group in _plan(hybrid_sensors, hybrid_sensors_derived, ("pv", "grid"))}
    assert 33132 not in planned
    assert declared_registers([planned[33151]]) == {33151, 33152}


def test_battery_only_reads_a_single_register_from_block_33041():
    """Max Inverter Current (33041) is diagnostics; only the BMS temperature (33043) is battery."""
    (planned,) = [group for group in _plan(hybrid_sensors, hybrid_sensors_derived, ("battery",)) if 33043 in declared_registers([group])]
    assert (planned["register_start"], declared_registers([planned])) == (33043, {33043})


def test_grid_power_net_survives_a_grid_only_selection():
    planned = _plan(hybrid_sensors, hybrid_sensors_derived, ("grid",))
    assert {33263, 33264} <= declared_registers(planned)


def test_a_settings_set_polls_the_tou_version_register():
    assert TOU_VERSION_REGISTER in declared_registers(_plan(hybrid_sensors, hybrid_sensors_derived, ("settings_battery",)))
    assert TOU_VERSION_REGISTER not in declared_registers(_plan(hybrid_sensors, hybrid_sensors_derived, ("battery",)))


def test_battery_limits_and_storage_mode_are_separate_sets():
    """The SOC/current/voltage numbers and the storage-mode switches can be taken alone."""
    limits = declared_registers(_plan(hybrid_sensors, hybrid_sensors_derived, ("settings_battery",)))
    assert {43010, 43011, 43017, 43018, 43024, 43117, 43118, 43137, 43481} <= limits  # the limit numbers
    assert not limits & {43110, 43111}  # ...without the storage-mode word

    mode = declared_registers(_plan(hybrid_sensors, hybrid_sensors_derived, ("settings_storage_mode",)))
    assert mode >= {43110, 43111}
    assert not mode & {43010, 43011, 43017, 43018, 43117, 43118, 43481}

    block = next(b for b in hybrid_sensors if b["register_start"] == 43110)
    assert {entity_set(entity, block) for _, entity in _real([block])} == {"settings_storage_mode"}


def test_registers_inside_a_polled_range_that_nobody_picked_are_reserves():
    planned = _plan(hybrid_sensors, hybrid_sensors_derived, ("grid",))
    energy = next(group for group in planned if 33171 in declared_registers([group]))
    names = [entity.get("name") for entity in energy["entities"] if entity.get("type") != "reserve"]
    reserves = [entity for entity in energy["entities"] if entity.get("type") == "reserve"]
    assert "Total Energy Imported From Grid" in names
    assert "Total Energy Consumption" not in names  # load set: not selected
    assert any("33177" in entity["register"] for entity in reserves)


# --- the fast floor follows from the plan ------------------------------------------


def test_custom_fast_frames_counts_the_planned_fast_tier():
    """S6-EH1P, default toggles except generator and Smart Port, default reading sets.

    Eight fast blocks: 33041 (BMS temperature), 33049 (PV), 33070 (AC/status), 33116 (faults),
    33126 (meter), 33132 (battery/load), 33251 (meter), 33512 (grid-port phase power).
    """
    config = {"model": "S6-EH1P", "has_generator": False, "has_smart_port": False, CONF_POLL_SENSOR_SETS: list(DEFAULT_SENSOR_SETS)}
    assert custom_fast_frames(config) == 8
    assert custom_fast_frames({**config, CONF_POLL_SENSOR_SETS: ["pv", "grid"]}) == 4  # 33049, 33126, 33151, 33251


def test_custom_fast_frames_ignores_settings_sets_and_hardware_left_off():
    """Settings are read at the normal/slow tiers; a set whose hardware is off adds nothing."""
    config = {"model": "S6-EH1P", "has_generator": False, "has_smart_port": False, CONF_POLL_SENSOR_SETS: list(DEFAULT_SENSOR_SETS)}
    with_settings = custom_fast_frames({**config, CONF_POLL_SENSOR_SETS: list(SENSOR_SETS)})
    assert with_settings == custom_fast_frames(config)
    everything_on = custom_fast_frames({"model": "S6-EH1P", CONF_POLL_SENSOR_SETS: list(SENSOR_SETS)})
    assert everything_on == with_settings + 3  # generator 33530, Smart Port 34328 and 34391


def test_custom_fast_frames_is_zero_for_an_unknown_model():
    assert custom_fast_frames({"model": "not a model"}) == 0


def test_fewer_sets_never_need_more_fast_frames():
    everything = custom_fast_frames({"model": "S6-EH1P", CONF_POLL_SENSOR_SETS: list(SENSOR_SETS)})
    assert custom_fast_frames({"model": "S6-EH1P", CONF_POLL_SENSOR_SETS: ["pv"]}) <= everything

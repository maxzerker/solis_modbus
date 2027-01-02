"""Functional sensor sets for the Custom poll profile.

A set groups entities by what the user cares about (PV, grid, battery, ...),
not by where they sit in the register map. The read planner (read_planner.py)
turns "this set is selected" into read requests. Pure Python: no Home Assistant
imports, so the planner and its tests run anywhere.

Each entity resolves to exactly one set, first match wins:

1. an explicit ``"set"`` key on the entity definition,
2. ``ENTITY_SET_OVERRIDES``, keyed by the entity's ``unique`` — for the few
   entities whose Category is missing or misleading, and for derived sensors,
   which have no Category,
3. an explicit ``"set"`` key on the block (register-block definition),
4. ``BLOCK_SET_OVERRIDES``, keyed by the block's ``register_start``,
5. the ``"mppt"`` tag (per-MPPT entities, static and generated),
6. ``CATEGORY_TO_SET``, from the entity's Category,
7. a fallback that tests/test_sensor_sets.py flags, so a new entity is never
   filed silently.
"""

from __future__ import annotations

from custom_components.solis_modbus.const import CONF_POLL_SENSOR_SETS
from custom_components.solis_modbus.data.enums import Category

# Always polled under the Custom profile and not offered for selection: device
# and serial detection, and the clock the drift sensor reads.
IDENTITY_SET = "identity"

_READING_SETS = {
    "pv": "PV / DC",
    "grid": "Grid & meter",
    "ac": "Inverter AC output",
    "battery": "Battery & BMS",
    "load": "Load & energy totals",
    "status": "Status, faults & diagnostics",
    "smart_port": "Smart Port",
    "generator": "Generator",
}

# The 43xxx/44xxx blocks: writable entities, and the hidden registers that feed
# the switch/select/time controls. Each control appears when its set is selected.
_SETTINGS_SETS = {
    "settings_battery": "Settings: battery limits (SOC, current, voltage)",
    "settings_storage_mode": "Settings: storage mode switches",
    "settings_tou": "Settings: time-of-use & charge slots",
    "settings_grid": "Settings: grid, export limit & output power",
    "settings_control": "Settings: remote control, dispatch & functions",
    "settings_generator": "Settings: generator",
}

# Ordered: readings first, then settings. The order is the form's checkbox order.
SENSOR_SETS: dict[str, str] = {**_READING_SETS, **_SETTINGS_SETS}
READING_SETS = frozenset(_READING_SETS)
SETTINGS_SETS = frozenset(_SETTINGS_SETS)
DEFAULT_SENSOR_SETS = tuple(_READING_SETS)

# Hybrid protocol-document sections. Mixed blocks need no override: the planner
# works per entity, so a battery setting sitting in the remote-control block
# follows its own Category.
CATEGORY_TO_SET = {
    Category.PV_INFORMATION: "pv",
    Category.METER_INFORMATION: "grid",
    Category.ENERGY_DATA: "grid",
    Category.AC_INFORMATION: "ac",
    Category.BATTERY_INFORMATION: "battery",
    Category.LOAD_INFORMATION: "load",
    Category.HISTORICAL_DATA: "load",
    Category.STATUS_INFORMATION: "status",
    Category.DEVICE_INTERNAL_DATA: "status",
    # "Basic Information" outside the identity blocks is bus/mode/temperature
    # style data: diagnostics. The identity blocks are listed below.
    Category.BASIC_INFORMATION: "status",
    Category.GRID_CODE_INFORMATION: "status",
    Category.FUNCTIONAL_INFORMATION: "status",
    Category.OTHER_INFORMATION: "status",
    Category.SMART_PORT_INFORMATION: "smart_port",
    Category.GENERATOR_INFORMATION: "generator",
    Category.BATTERY_SETTING: "settings_battery",
    Category.BACKUP_PORT_SETTING: "settings_battery",
    Category.HYBRID_MODE_SETTING: "settings_tou",
    Category.POWER_CONTROL_SETTING: "settings_grid",
    Category.AC_PORT_SETTING: "settings_grid",
    Category.GRID_CODE_SETTING: "settings_grid",
    Category.REMOTE_CONTROL_SETTING: "settings_control",
    Category.REMOTE_DISPATCH_SETTING: "settings_control",
    Category.FUNCTIONAL_SETTING: "settings_control",
    Category.BASIC_SETTING: "settings_control",
    Category.SMART_PORT_SETTING: "settings_control",
    Category.HISTORY_DATA_QUERY_SETTING: "settings_control",
    Category.GENERATOR_SETTING: "settings_generator",
}

BLOCK_SET_OVERRIDES: dict[int, str] = {
    # Hybrid identity.
    33000: IDENTITY_SET,
    35000: IDENTITY_SET,
    33022: IDENTITY_SET,
    # Battery limits block (43007-43028): the SOC, current and voltage numbers,
    # plus its first entity "Power State" (43007, the inverter on/off switch),
    # which is filed under power control.
    43007: "settings_battery",
    # The storage-mode word (43110/43111): the bit switches and the Storage Mode
    # select live here, apart from the limits so either can be taken alone.
    43110: "settings_storage_mode",
    # Peak shaving is filed under hybrid mode but is a grid-power setting.
    43487: "settings_grid",
    # String inverters carry no Category at all: a default per block, refined
    # per entity in ENTITY_SET_OVERRIDES.
    2999: "pv",
    3033: "ac",
    3089: "settings_grid",
    3179: "settings_control",
    3250: "grid",
    3280: "grid",
    36013: "grid",
    36022: "status",
    36028: "load",
    36050: "load",
    3110: "settings_grid",
}

ENTITY_SET_OVERRIDES: dict[str, str] = {
    # Derived sensors (no Category).
    "solis_modbus_inverter_last_polled": IDENTITY_SET,
    "solis_modbus_inverter_clock_rectification": IDENTITY_SET,
    "solis_modbus_inverter_model_definition": IDENTITY_SET,
    "solis_modbus_inverter_current_status_string": "status",
    "solis_modbus_inverter_flexible_export_status": "settings_grid",
    "solis_modbus_inverter_power_factor": "ac",
    "solis_modbus_inverter_battery_charge_power": "battery",
    "solis_modbus_inverter_battery_discharge_power": "battery",
    "solis_modbus_inverter_battery_power_combined": "battery",
    "solis_modbus_inverter_battery_bms_state": "battery",
    "solis_modbus_inverter_battery2_bms_state": "battery",
    "solis_modbus_inverter_battery_combined_soc": "battery",
    "solis_modbus_inverter_battery_combined_power": "battery",
    "solis_modbus_inverter_grid_power_net": "grid",
    "solis_modbus_inverter_grid_export_power": "grid",
    "solis_modbus_inverter_grid_import_power": "grid",
    "solis_modbus_inverter_today_net_grid_energy": "grid",
    # Hybrid readings whose Category is misleading. (The same key serves the
    # string inverter's 3041 "Inverter Temperature".)
    "solis_modbus_inverter_ac_grid_port_power": "grid",
    "solis_modbus_inverter_temperature": "status",
    # Hybrid settings: one editable value in the generator block, and the
    # function switches filed under hybrid mode.
    "solis_modbus_inverter_mppt_scanning_interval": "settings_control",
    "solis_modbus_inverter_hybrid_function_control": "settings_control",
    # String inverters (block defaults above, refinements here).
    "solis_modbus_product_model": IDENTITY_SET,
    "solis_modbus_dsp_software_version": IDENTITY_SET,
    "solis_modbus_hmi_major_version": IDENTITY_SET,
    "solis_modbus_ac_output_type": IDENTITY_SET,
    "solis_modbus_dc_input_type": IDENTITY_SET,
    "solis_modbus_active_power": "ac",
    "solis_modbus_inverter_working_mode": "status",
    "solis_modbus_inverter_status": "status",
    "solis_modbus_inverter_limited_active_power_output_value": "settings_grid",
    "solis_modbus_inverter_reactive_power_regulation_rated_power_output_value": "settings_grid",
    "solis_modbus_inverter_actual_limited_active_power": "settings_grid",
    "solis_modbus_inverter_actual_adjusted_power_factor": "settings_grid",
    "solis_modbus_inverter_actual_power_factor_adjustment": "settings_grid",
}

# Registers at or above this are synthetic ids (90005 enable switch, 90006/90007
# derived sources) or literal arguments (0/1), never Modbus addresses.
VIRTUAL_REGISTER_BASE = 90000

_HOLDING_REGISTER_BASE = 40000


def _is_set(value) -> bool:
    return value == IDENTITY_SET or value in SENSOR_SETS


def _fallback_set(entity: dict) -> str:
    """Where an unclassified entity would land; a test makes sure nothing does."""
    if entity.get("editable"):
        return "settings_control"
    registers = [int(r) for r in entity.get("register", []) if str(r).isdigit()]
    if registers and min(registers) >= _HOLDING_REGISTER_BASE:
        return "settings_control"
    return "status"


def resolve_entity_set(entity: dict, block: dict | None = None) -> tuple[str, str]:
    """The entity's sensor set and where it came from.

    The source is one of "entity", "override", "block", "block_override", "mppt",
    "category" or "fallback". "fallback" means nothing above matched: the set is
    still a valid one, but the entity should get an explicit home.
    """
    if _is_set(entity.get("set")):
        return entity["set"], "entity"
    override = ENTITY_SET_OVERRIDES.get(entity.get("unique"))
    if override is not None:
        return override, "override"
    if block is not None:
        if _is_set(block.get("set")):
            return block["set"], "block"
        override = BLOCK_SET_OVERRIDES.get(block.get("register_start"))
        if override is not None:
            return override, "block_override"
    if entity.get("mppt"):
        return "pv", "mppt"
    from_category = CATEGORY_TO_SET.get(entity.get("category"))
    if from_category is not None:
        return from_category, "category"
    return _fallback_set(entity), "fallback"


def entity_set(entity: dict, block: dict | None = None) -> str:
    """The sensor set an entity definition belongs to."""
    return resolve_entity_set(entity, block)[0]


def sensor_sets_from_config(config: dict) -> frozenset[str]:
    """The sets selected for the Custom profile: defaults when none stored, unknown values dropped.

    An explicitly empty selection is honoured (identity only).
    """
    stored = config.get(CONF_POLL_SENSOR_SETS)
    if stored is None:
        return frozenset(DEFAULT_SENSOR_SETS)
    return frozenset(s for s in stored if s in SENSOR_SETS)

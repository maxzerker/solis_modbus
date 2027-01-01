"""Read planner for the Custom poll profile: wanted registers -> read requests.

Pure Python (no Home Assistant imports at module level): it works on the
register-block definition dicts of sensor_data/ and emits the same shape, so the
result feeds straight into SolisSensorGroup and the unchanged poll loop.

Rule: one request per block that holds at least one wanted register, covering
[min wanted, max wanted]. Registers inside that range which nobody asked for are
read anyway and become "reserve" entities (read, never created); entities outside
the range are dropped. A block contributing a single register yields a 1-register
request.

Why one request per block rather than one per contiguous run of wanted registers:
a frame costs at least MIN_INTER_FRAME_MS of spacing whatever its size, while an
extra register costs about 2 ms of line time at 9600 baud, so bridging a gap
inside a block is always cheaper than a second frame. Gaps *between* blocks are
not merged: nothing has verified that those registers answer, and one illegal
address fails the whole frame (the bisect recovery exists for that).
"""

from __future__ import annotations

import math
from collections.abc import Callable

from custom_components.solis_modbus.const import (
    FAST_FLOOR_SAFETY,
    POLL_INTERVAL_FAST_MIN_EXTREME,
    TOU_VERSION_REGISTER,
)
from custom_components.solis_modbus.data.enums import PollSpeed
from custom_components.solis_modbus.data.sensor_sets import IDENTITY_SET, SETTINGS_SETS, entity_set, sensor_sets_from_config
from custom_components.solis_modbus.data.solis_config import SOLIS_INVERTERS, InverterType, inverter_options_from_config

# data_retrieval decides input vs holding by the same threshold.
HOLDING_REGISTER_BASE = 40000


def entity_registers(entity: dict) -> list[int]:
    """The Modbus addresses an entity definition reads, as ints (definitions store strings)."""
    register = entity.get("register", [])
    if not isinstance(register, (list, tuple)):
        register = [register]
    return [int(r) for r in register]


def declared_registers(blocks: list[dict]) -> set[int]:
    """Every register the given blocks read."""
    return {reg for block in blocks for entity in block.get("entities", []) for reg in entity_registers(entity)}


def block_poll_speed(block: dict) -> PollSpeed:
    """The tier a block is read at; mirrors the default SolisSensorGroup applies."""
    return block.get("poll_speed", PollSpeed.NORMAL if block.get("register_start", 0) < HOLDING_REGISTER_BASE else PollSpeed.SLOW)


def plan_read_groups(blocks: list[dict], is_wanted: Callable[[dict, dict], bool]) -> list[dict]:
    """Trim every block that holds a wanted entity to the wanted range; drop the rest.

    ``is_wanted(entity, block)`` decides per entity definition. Reserve entries
    are never asked: they only keep a block contiguous.
    """
    planned: list[dict] = []
    for block in blocks:
        entities = block.get("entities", [])
        wanted: dict[int, bool] = {}
        hit_registers: set[int] = set()
        for entity in entities:
            if entity.get("type") == "reserve":
                continue
            wanted[id(entity)] = bool(is_wanted(entity, block))
            if wanted[id(entity)]:
                hit_registers.update(entity_registers(entity))
        if not hit_registers:
            continue

        low, high = min(hit_registers), max(hit_registers)
        kept: list[dict] = []
        for entity in entities:
            registers = entity_registers(entity)
            if not registers or registers[-1] < low or registers[0] > high:
                continue  # outside the wanted range: not read
            if entity.get("type") == "reserve" or wanted[id(entity)]:
                kept.append(entity)
            else:
                # Read with the frame anyway; never created (sensor.py skips "reserve").
                kept.append({"type": "reserve", "register": entity["register"]})
        planned.append({**block, "register_start": min(entity_registers(e)[0] for e in kept), "entities": kept})
    return planned


def custom_is_wanted(
    blocks: list[dict],
    derived: list[dict],
    selected_sets,
    known_registers: set[int] | None = None,
) -> Callable[[dict, dict], bool]:
    """The Custom profile's predicate: an entity is wanted when its set is selected.

    The identity set always is. So is any register a selected derived sensor
    reads, and, when a settings set is selected, the TOU version register (33289):
    tou_v2_active() reads it from the cache to hide the V1 controls on V2 firmware.
    """
    selected = frozenset(selected_sets)
    wanted_registers: set[int] = set()
    for entity in derived:
        if entity.get("type") != "reserve" and entity_set(entity) in selected:
            wanted_registers.update(entity_registers(entity))
    if known_registers is not None:
        # Drop synthetic ids (90006/90007) and literal arguments (0/1): no block declares them.
        wanted_registers &= set(known_registers)
    if selected & SETTINGS_SETS:
        wanted_registers.add(TOU_VERSION_REGISTER)

    def is_wanted(entity: dict, block: dict) -> bool:
        entity_s_set = entity_set(entity, block)
        if entity_s_set == IDENTITY_SET or entity_s_set in selected:
            return True
        return bool(wanted_registers.intersection(entity_registers(entity)))

    return is_wanted


def fast_interval_floor(fast_frames: int, frame_ms: int, safety: float = FAST_FLOOR_SAFETY) -> int:
    """Lowest fast-poll interval, in seconds, that fits this many fast frames in one cycle.

    Each frame needs its mandatory spacing whatever its size, and the transactions
    themselves need room between the gaps; ``safety`` scales the spacing to leave
    that room (1.5 puts extreme's 4 live frames at 2 s). Never below the extreme
    floor, so a minimal selection cannot go under 2 s either.
    """
    return max(POLL_INTERVAL_FAST_MIN_EXTREME, math.ceil(fast_frames * frame_ms / 1000 * safety))


def definitions_for_config(config: dict) -> tuple[list[dict], list[dict]]:
    """The register blocks and derived sensors this entry's model and hardware toggles allow.

    Mirrors async_setup_entry before any profile filter: model -> hybrid/string
    definitions, then the feature filter. MPPT-count trimming is skipped, which
    can only over-count frames (a safer floor). The definition modules import
    Home Assistant, so they are imported here rather than at module level.
    """
    template = next((inv for inv in SOLIS_INVERTERS if inv.model == config.get("model")), None)
    if template is None:
        return [], []
    inverter_config = template.clone_with_options(inverter_options_from_config(config, template), config.get("connection", "S2_WL_ST"))
    if inverter_config.type in (InverterType.STRING, InverterType.GRID):
        from custom_components.solis_modbus.sensor_data.string_sensors import string_sensors as blocks
        from custom_components.solis_modbus.sensor_data.string_sensors import string_sensors_derived as derived
    else:
        from custom_components.solis_modbus.sensor_data.hybrid_sensors import hybrid_sensors as blocks
        from custom_components.solis_modbus.sensor_data.hybrid_sensors import hybrid_sensors_derived as derived
    allowed = [
        block
        for block in blocks
        if not block.get("feature_requirement") or any(feature in inverter_config.features for feature in block["feature_requirement"])
    ]
    return allowed, derived


def custom_fast_frames(config: dict) -> int:
    """Fast-tier frames per cycle that the Custom profile's selected sets need (0 for an unknown model)."""
    blocks, derived = definitions_for_config(config)
    if not blocks:
        return 0
    is_wanted = custom_is_wanted(blocks, derived, sensor_sets_from_config(config), declared_registers(blocks))
    return sum(1 for block in plan_read_groups(blocks, is_wanted) if block_poll_speed(block) == PollSpeed.FAST)

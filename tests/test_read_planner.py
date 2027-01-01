"""Read planner for the Custom poll profile: wanted registers -> read requests.

The planner is pure Python over the register-block definition dicts, so these
tests use small synthetic blocks. tests/test_sensor_sets.py runs it over the real
definitions.
"""

import pytest

from custom_components.solis_modbus.const import POLL_INTERVAL_FAST_MIN_EXTREME
from custom_components.solis_modbus.data.enums import Category, PollSpeed
from custom_components.solis_modbus.read_planner import (
    block_poll_speed,
    custom_is_wanted,
    declared_registers,
    entity_registers,
    fast_interval_floor,
    plan_read_groups,
)


def _entity(name, *registers, **extra):
    return {"name": name, "unique": f"u_{name}", "register": [str(r) for r in registers], **extra}


def _reserve(*registers):
    return {"type": "reserve", "register": [str(r) for r in registers]}


def _block(start, entities, speed=PollSpeed.FAST, **extra):
    return {"register_start": start, "poll_speed": speed, "entities": entities, **extra}


def _registers(group):
    return [reg for entity in group["entities"] for reg in entity_registers(entity)]


def _names(group):
    return [entity["name"] for entity in group["entities"] if entity.get("type") != "reserve"]


def _by_names(*names):
    return lambda entity, block: entity.get("name") in names


# a: 100, b: 101-102, (gap filler 103), c: 104
BLOCK = _block(100, [_entity("a", 100), _entity("b", 101, 102), _reserve(103), _entity("c", 104)], scan_interval=60)


class TestPlanReadGroups:
    def test_a_fully_wanted_block_passes_through_unchanged(self):
        planned = plan_read_groups([BLOCK], lambda entity, block: True)
        assert planned == [BLOCK]
        assert planned[0]["entities"][0] is BLOCK["entities"][0]

    def test_trims_to_the_wanted_range(self):
        planned = plan_read_groups([BLOCK], _by_names("c"))
        assert planned[0]["register_start"] == 104
        assert _registers(planned[0]) == [104]

    def test_a_single_wanted_register_becomes_a_one_register_request(self):
        """The 1:1 case: nothing else in the block is wanted, so one frame reads one register."""
        planned = plan_read_groups([BLOCK], _by_names("a"))
        assert (planned[0]["register_start"], len(_registers(planned[0]))) == (100, 1)

    def test_registers_nobody_asked_for_inside_the_range_become_reserves(self):
        planned = plan_read_groups([BLOCK], _by_names("a", "c"))
        assert _registers(planned[0]) == [100, 101, 102, 103, 104]
        assert _names(planned[0]) == ["a", "c"]
        reserves = [entity for entity in planned[0]["entities"] if entity.get("type") == "reserve"]
        assert [entity_registers(entity) for entity in reserves] == [[101, 102], [103]]
        # The same shape apply_mppt_count emits: sensor.py never creates a "reserve".
        assert all(set(reserve) == {"type", "register"} for reserve in reserves)

    def test_blocks_with_nothing_wanted_are_dropped(self):
        assert plan_read_groups([BLOCK], _by_names("zzz")) == []

    def test_keeps_the_block_s_own_keys_and_poll_speed(self):
        planned = plan_read_groups([BLOCK], _by_names("c"))
        assert planned[0]["poll_speed"] is PollSpeed.FAST
        assert planned[0]["scan_interval"] == 60

    def test_multi_register_entities_are_read_whole(self):
        planned = plan_read_groups([BLOCK], _by_names("b"))
        assert _registers(planned[0]) == [101, 102]

    def test_never_merges_across_blocks(self):
        """Gaps between blocks are unverified, and one illegal address fails a whole frame."""
        other = _block(110, [_entity("d", 110)])
        planned = plan_read_groups([BLOCK, other], lambda entity, block: True)
        assert [group["register_start"] for group in planned] == [100, 110]

    def test_output_is_a_gap_free_run_from_its_start(self):
        """What SolisSensorGroup.validate_sequential_registrars demands of every group."""
        for wanted in (("a", "c"), ("a",), ("c",), ("b", "c")):
            planned = plan_read_groups([BLOCK], _by_names(*wanted))[0]
            registers = _registers(planned)
            assert registers == list(range(planned["register_start"], planned["register_start"] + len(registers)))

    def test_input_and_holding_blocks_stay_separate_requests(self):
        holding = _block(43000, [_entity("h", 43000)], speed=PollSpeed.SLOW)
        planned = plan_read_groups([BLOCK, holding], lambda entity, block: True)
        assert len(planned) == 2

    def test_declared_registers_walks_every_entity(self):
        assert declared_registers([BLOCK]) == {100, 101, 102, 103, 104}

    @pytest.mark.parametrize(
        ("block", "expected"),
        [
            ({"register_start": 33000}, PollSpeed.NORMAL),
            ({"register_start": 43000}, PollSpeed.SLOW),
            ({"register_start": 33000, "poll_speed": PollSpeed.ONCE}, PollSpeed.ONCE),
        ],
    )
    def test_block_poll_speed_defaults_like_the_group_class(self, block, expected):
        assert block_poll_speed(block) is expected


class TestCustomIsWanted:
    def test_identity_is_always_wanted(self):
        block = _block(33000, [_entity("model", 33000)], speed=PollSpeed.ONCE)
        block["set"] = "identity"
        assert plan_read_groups([block], custom_is_wanted([block], [], frozenset()))

    def test_a_selected_set_makes_its_entities_wanted(self):
        block = _block(33049, [_entity("pv", 33049, category=Category.PV_INFORMATION)])
        assert plan_read_groups([block], custom_is_wanted([block], [], {"pv"}))
        assert not plan_read_groups([block], custom_is_wanted([block], [], {"battery"}))

    def test_a_selected_derived_sensor_polls_its_sources_whatever_their_own_set(self):
        block = _block(200, [_entity("cell", 200, 201, category=Category.BATTERY_INFORMATION)])
        derived = [{"name": "pv thing", "set": "pv", "register": ["200", "201"]}]
        planned = plan_read_groups([block], custom_is_wanted([block], derived, {"pv"}, declared_registers([block])))
        assert _names(planned[0]) == ["cell"]

    def test_synthetic_and_literal_registers_are_not_hits(self):
        block = _block(100, [_entity("x", 100)])
        derived = [{"name": "last", "set": "pv", "register": ["90006", "0", "1"]}]
        assert plan_read_groups([block], custom_is_wanted([block], derived, {"pv"}, declared_registers([block]))) == []

    def test_a_settings_set_polls_the_tou_version_register(self):
        """tou_v2_active() reads 33289 from the cache to hide the V1 controls on V2 firmware."""
        block = _block(33289, [_entity("tou", 33289, category=Category.STATUS_INFORMATION)], speed=PollSpeed.SLOW)
        assert plan_read_groups([block], custom_is_wanted([block], [], {"settings_battery"}))
        assert not plan_read_groups([block], custom_is_wanted([block], [], {"battery"}))


@pytest.mark.parametrize(
    ("fast_frames", "expected"),
    [(0, 2), (1, 2), (2, 2), (3, 2), (4, 2), (5, 3), (6, 3), (8, 4), (11, 6)],
)
def test_fast_interval_floor(fast_frames, expected):
    """4 live frames -> 2s is extreme's budget and the calibration point."""
    assert fast_interval_floor(fast_frames, 310) == expected


def test_fast_interval_floor_never_drops_below_extreme():
    assert fast_interval_floor(0, 10) == POLL_INTERVAL_FAST_MIN_EXTREME

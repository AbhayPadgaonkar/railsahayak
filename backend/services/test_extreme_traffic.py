import json
from pathlib import Path

import pytest

from backend.config.timetables import gen_realtime
from backend.services import section_sim as sim_module
from backend.services.section_sim import (
    SectionSim,
    SimStop,
    SimTrain,
    _parse_time_seconds,
    _stops_from_entry,
)

TIMETABLE_PATH = (
    Path(__file__).resolve().parent.parent
    / "config"
    / "timetables"
    / "realtime_timetable.json"
)


def _empty_sim(monkeypatch) -> SectionSim:
    monkeypatch.setattr(sim_module, "active_decisions", list)
    sim = SectionSim()
    sim.trains.clear()
    sim.schedule = []
    return sim


def _accelerated_sim(entries: list[dict], monkeypatch) -> SectionSim:
    monkeypatch.setattr(sim_module, "active_decisions", list)
    sim = SectionSim()
    sim.schedule = sorted(
        [dict(e) for e in entries],
        key=lambda e: _parse_time_seconds(e["scheduled_time"]),
    )
    for entry in sim.schedule:
        entry["_spawned"] = False
        entry["_spawned_day"] = -1
    sim.trains.clear()
    sim._elapsed_min = 0.0
    sim._completed_trains = 0
    sim._spawn_due_accelerated()
    return sim


# ---------------------------------------------------------------------------
# 24-hour extreme-traffic timetable
# ---------------------------------------------------------------------------


def test_generated_timetable_is_extreme_24_hour_mix():
    data = json.loads(TIMETABLE_PATH.read_text(encoding="utf-8"))
    schedule = data["schedule"]

    assert data["mode"] == "accelerated"
    assert len(schedule) == len(gen_realtime.generate()["schedule"])
    assert len(schedule) >= 150
    assert len({e["train_id"] for e in schedule}) == len(schedule)

    # Every hour of the day and both main-line directions are populated.
    assert {int(e["scheduled_time"][:2]) for e in schedule} == set(range(24))
    by_hour_dir = {
        (int(e["scheduled_time"][:2]), e["line_id"]) for e in schedule
    }
    for hour in range(24):
        for line_id in ("UP_MAIN", "DN_MAIN"):
            assert (hour, line_id) in by_hour_dir

    # All service classes / priority bands from the generator are present.
    types = {e["train_type"] for e in schedule}
    assert types == {
        "VANDE_BHARAT",
        "RAJDHANI",
        "SHATABDI",
        "MAIL_EXPRESS",
        "PASSENGER",
        "MEMU",
        "GOODS",
    }

    # Some trains stop, some skip stations, and every halt is 30 seconds.
    with_stops = [e for e in schedule if e["stops"]]
    without_stops = [e for e in schedule if not e["stops"]]
    assert with_stops and without_stops
    assert any(0 < len(e["stops"]) < 6 for e in schedule)
    for entry in with_stops:
        for stop in entry["stops"]:
            assert stop["block_id"].endswith("_BC")
            assert stop["dwell_sec"] == 30
            assert "dwell_min" not in stop

    # Every station is served by stops across the day.
    stopped_blocks = {
        stop["block_id"] for entry in with_stops for stop in entry["stops"]
    }
    assert stopped_blocks == {
        f"{station}_BC".upper()
        for station in ("st_a1", "st_a2", "st_b1", "st_b2", "st_c1", "st_c2")
    }

    # Some trains are routed through station loops in both directions.
    sim = SectionSim()
    loop_entries = [e for e in schedule if e.get("loop_station")]
    assert loop_entries
    assert {e["line_id"] for e in loop_entries} == {"UP_MAIN", "DN_MAIN"}
    # Showcase entries deliberately route the goods train into ST_A1's
    # loop without on-demand gating; all other loop candidates are only
    # taken on demand when a higher-priority train catches up behind.
    showcase_loops = [
        e for e in loop_entries if e.get("loop_on_demand") is not True
    ]
    assert len(showcase_loops) == 24
    for entry in showcase_loops:
        assert entry["train_type"] == "GOODS"
        assert entry["loop_station"] == "st_a1"
        assert entry["line_id"] == "UP_MAIN"
        assert entry["scheduled_time"].endswith(":00:00")
    for entry in loop_entries:
        assert sim._loop_line_for(entry["line_id"], entry["loop_station"])
        assert entry["train_type"] in gen_realtime.LOOP_ELIGIBLE_TYPES
        assert any(
            stop["block_id"] == f"{entry['loop_station'].upper()}_BC"
            for stop in entry["stops"]
        )
    on_demand = [
        e for e in loop_entries if e.get("loop_on_demand") is True
    ]
    assert on_demand
    assert {e["line_id"] for e in on_demand} == {"UP_MAIN", "DN_MAIN"}


def test_timetable_stop_dwell_seconds_convert_to_sim_minutes():
    stops = _stops_from_entry(
        {"stops": [{"block_id": "ST_A1_BC", "dwell_sec": 30}]}
    )
    assert stops == [SimStop("ST_A1_BC", 0.5)]
    # Existing dwell_min entries remain supported.
    legacy = _stops_from_entry(
        {"stops": [{"block_id": "ST_A1_BC", "dwell_min": 2}]}
    )
    assert legacy == [SimStop("ST_A1_BC", 2.0)]


# ---------------------------------------------------------------------------
# Accelerated simulation
# ---------------------------------------------------------------------------


def test_accelerated_mode_spawns_due_trains_and_repeats_daily(monkeypatch):
    entry = {
        "train_id": "DAY-1",
        "train_type": "VANDE_BHARAT",
        "line_id": "UP_MAIN",
        "scheduled_time": "00:00:00",
        "speed_kmph": 130,
        "delay_min": 0,
        "stops": [],
    }
    sim = _accelerated_sim([entry], monkeypatch)
    assert [t.train_id for t in sim.trains] == ["DAY-1"]

    # 2 sim-minutes per tick clears one 4 km block at 130 km/h.
    for _ in range(25):
        sim._advance(2.0)
    assert sim._completed_trains == 1
    assert sim.trains == []
    assert sim.schedule[0]["_spawned"] is True

    # Reaching the next day reuses the 24-hour schedule without rewinding
    # the accumulated clock and without duplicating an active train.
    while sim._elapsed_min < 24 * 60:
        sim._advance(1.0)
    assert sim._elapsed_min >= 24 * 60
    assert [t.train_id for t in sim.trains] == ["DAY-1"]
    assert sim.schedule[0]["_spawned_day"] == 1


def test_station_stop_dwells_30_seconds_and_blocks_leave_immediately(
    monkeypatch,
):
    sim = _empty_sim(monkeypatch)
    stopper = SimTrain(
        "STOPPER",
        "ST_A1_BC",
        "UP_MAIN",
        0.99,
        90,
        stops=[SimStop("ST_A1_BC", 0.5)],
    )
    sim.trains.append(stopper)

    # Arriving at the end of the station block starts a 0.5 sim-min (30 s) halt.
    sim._advance(0.05)
    assert stopper.block_id == "ST_A1_BC"
    assert stopper.position == 1.0
    assert stopper._dwell_remaining == pytest.approx(0.5)
    assert stopper.dwelling is True
    assert stopper.dwell_remaining_sec == 30.0

    sim._advance(0.25)
    assert stopper._dwell_remaining == pytest.approx(0.25)
    assert stopper.dwell_remaining_sec == 15.0
    assert (stopper.block_id, stopper.position) == ("ST_A1_BC", 1.0)

    # The countdown can reach zero on a poll while the train is still halted
    # in the station block; it remains marked dwelling until it departs.
    sim._advance(0.25)
    assert stopper._dwell_remaining == pytest.approx(0.0)
    assert stopper.dwell_remaining_sec == 0.0
    assert stopper.dwelling is True
    assert (stopper.block_id, stopper.position) == ("ST_A1_BC", 1.0)

    # The next movement clears the station block into CD and ends the stop.
    sim._advance(0.1)
    assert (stopper.block_id, stopper.line_id, stopper.position) == (
        "ST_A1_CD",
        "UP_MAIN",
        0.0,
    )
    assert stopper.dwelling is False

    # A train skipping the station leaves the same block without dwelling.
    sim.trains.clear()
    express = SimTrain("EXPRESS", "ST_A1_BC", "UP_MAIN", 0.99, 90)
    sim.trains.append(express)
    sim._advance(0.05)
    assert express._dwell_remaining == 0.0
    assert (express.block_id, express.position) == ("ST_A1_CD", 0.0)


def test_sensors_expose_station_stop_state(monkeypatch):
    from backend.api import sensors_api
    from backend.services.section_sim import section_sim

    sim = _empty_sim(monkeypatch)
    stopper = SimTrain(
        "STOPPER-SENSOR",
        "ST_A1_BC",
        "UP_MAIN",
        0.99,
        90,
        stops=[SimStop("ST_A1_BC", 0.5)],
    )
    sim.trains.append(stopper)
    sim._advance(0.05)
    assert stopper.dwelling is True

    monkeypatch.setattr(section_sim, "trains", [stopper])
    monkeypatch.setattr(sensors_api, "active_decisions", list)
    row = next(
        t
        for t in sensors_api._live_trains_for_station("st_a1")
        if t["train_id"] == "STOPPER-SENSOR"
    )
    assert row["stopped"] is True
    assert row["speed_kmph"] == 0
    assert row["dwell_remaining_sec"] == 30.0

    # Once it departs the station block the marker is moving again.
    sim._advance(0.5)
    sim._advance(0.1)
    row = next(
        t
        for t in sensors_api._live_trains_for_station("st_a1")
        if t["train_id"] == "STOPPER-SENSOR"
    )
    assert row["stopped"] is False
    assert row["speed_kmph"] == 90
    assert row["dwell_remaining_sec"] == 0.0


def test_train_waits_at_outer_signal_when_station_block_occupied(
    monkeypatch,
):
    sim = _empty_sim(monkeypatch)
    follower = SimTrain("FOLLOWER", "ST_A1_AB", "UP_MAIN", 0.0, 60)
    occupier = SimTrain("OCCUPIER", "ST_A1_BC", "UP_MAIN", 0.5, 0)
    sim.trains.extend([follower, occupier])

    # Outer Warner (inside AB) is caution; the train creeps past it, then is
    # held by the red Home signal at the entrance to the occupied station block.
    assert sim.train_signal_status(follower) == ("single_yellow", False)
    for _ in range(12):
        sim._advance(0.25)

    assert follower.block_id == "ST_A1_AB"
    assert follower.position > 100 / 300  # past Outer_Warner_UP_ST_A1
    assert sim.train_signal_status(follower) == ("red", True)
    sim._advance(1.0)
    assert follower.block_id == "ST_A1_AB"
    assert follower.position == pytest.approx(0.34375)


def test_on_demand_loop_only_diverts_when_higher_priority_approaches(
    monkeypatch,
):
    sim = _empty_sim(monkeypatch)
    low = SimTrain(
        "LOW",
        "ST_A2_AB",
        "UP_MAIN",
        0.9,
        80,
        train_type="PASSENGER",
        loop_station="st_a2",
        loop_on_demand=True,
    )
    sim.trains.append(low)

    # No train behind: the loop stop is skipped and it stays on the main line.
    assert sim._next_route(low) == ("ST_A2_BC", "UP_MAIN")

    # A higher-priority train two blocks behind justifies the loop stop.
    high = SimTrain(
        "HIGH", "ST_A1_DE", "UP_MAIN", 0.5, 130, train_type="VANDE_BHARAT"
    )
    sim.trains.append(high)
    assert sim._next_route(low) == ("ST_A2_BC", "UP_LOOP")

    # A lower or equal priority follower behind does not trigger a loop.
    sim.trains.remove(high)
    peer = SimTrain(
        "PEER", "ST_A1_DE", "UP_MAIN", 0.5, 80, train_type="PASSENGER"
    )
    sim.trains.append(peer)
    assert sim._next_route(low) == ("ST_A2_BC", "UP_MAIN")


def test_loop_train_yields_to_approaching_higher_priority_train(
    monkeypatch,
):
    sim = _empty_sim(monkeypatch)
    low = SimTrain(
        "LOW", "ST_A1_BC", "UP_LOOP", 0.0, 60, train_type="GOODS"
    )
    high = SimTrain(
        "HIGH", "ST_A1_AB", "UP_MAIN", 0.5, 110, train_type="VANDE_BHARAT"
    )
    sim.trains.extend([low, high])

    sim._advance(0.5)
    assert (low.block_id, low.line_id, low.position) == (
        "ST_A1_BC",
        "UP_LOOP",
        0.0,
    )
    assert low._ai_yield_min > 0
    assert high.position > 0.5

    # Once the higher-priority train has cleared the station's merge block,
    # the loop train is released and rejoins the main line.
    high.block_id = "ST_A1_DE"
    high.position = 0.5
    sim._advance(0.5)
    assert low.position > 0.0
    assert low._ai_yield_min == 0.0


def test_loop_train_uses_its_own_station_signal(monkeypatch):
    sim = _empty_sim(monkeypatch)
    loop_train = SimTrain("LOOP-A2", "ST_A2_BC", "UP_LOOP", 0.0, 60)
    sig = sim._next_signal_ahead(loop_train)
    assert sig is not None
    assert sig["id"] == "Loop_Starter_UP_ST_A2"


def test_simulator_obeys_active_ai_decisions(monkeypatch):
    held_decision = {
        "train_id": "AI-HOLD",
        "block_id": "ST_A1_AB",
        "line_id": "UP_MAIN",
        "allow_movement": False,
        "max_speed": None,
        "signal_state": "RED",
        "updated_at": 9999999999.0,
    }
    monkeypatch.setattr(
        sim_module, "active_decisions", lambda: [held_decision]
    )
    sim = SectionSim()
    sim.trains.clear()
    for entry in sim.schedule:
        entry["_spawned"] = True
    sim._elapsed_min = 0.0
    held = SimTrain("AI-HOLD", "ST_A1_AB", "UP_MAIN", 0.2, 90)
    sim.trains.append(held)

    sim._advance(1.0)
    assert (held.block_id, held.position) == ("ST_A1_AB", 0.2)

    # A recommendation that allows movement with a max speed caps the sim.
    held_decision.update(
        {"allow_movement": True, "max_speed": 30, "signal_state": "GREEN"}
    )
    sim._advance(1.0)
    assert held.block_id == "ST_A1_AB"
    assert held.position == pytest.approx(0.2 + 30 / 60 / 4)


def test_showcase_cluster_halts_main_loop_and_outer_simultaneously(
    monkeypatch,
):
    showcase = gen_realtime._showcase_entries()[:3]
    assert [e["train_type"] for e in showcase] == [
        "GOODS",
        "MEMU",
        "VANDE_BHARAT",
    ]
    for index, entry in enumerate(showcase, start=1):
        entry["train_id"] = f"SHOW-{index}"
    sim = _accelerated_sim(showcase, monkeypatch)

    trio_seen = False
    for _ in range(60):
        sim._advance(0.5)
        by_id = {t.train_id: t for t in sim.trains}
        if len(by_id) != 3:
            continue
        goods, memu, vande = (
            by_id[sim.schedule[0]["train_id"]],
            by_id[sim.schedule[1]["train_id"]],
            by_id[sim.schedule[2]["train_id"]],
        )
        aspects = sim.signal_aspects()
        outer_aspect, _held = sim.train_signal_status(vande, aspects)
        if (
            memu.block_id == "ST_A1_BC"
            and memu.line_id == "UP_MAIN"
            and memu.dwelling
            and goods.block_id == "ST_A1_BC"
            and goods.line_id == "UP_LOOP"
            and vande.block_id == "ST_A1_AB"
            and vande.line_id == "UP_MAIN"
            and outer_aspect == "red"
        ):
            trio_seen = True
            assert 0.0 < memu.dwell_remaining_sec <= 30.0
            assert goods._ai_yield_min > 0
            break
    assert trio_seen

    # The sensor row exposes all three states for the live yard UI.
    from backend.api import sensors_api
    from backend.services.section_sim import section_sim

    monkeypatch.setattr(section_sim, "trains", list(sim.trains))
    monkeypatch.setattr(sensors_api, "active_decisions", list)
    rows = {
        t["train_id"]: t
        for t in sensors_api._live_trains_for_station("st_a1")
    }
    goods_row = rows[goods.train_id]
    memu_row = rows[memu.train_id]
    vande_row = rows[vande.train_id]
    assert goods_row["in_loop"] is True
    assert goods_row["loop_waiting"] is True
    assert memu_row["stopped"] is True
    assert memu_row["dwell_remaining_sec"] > 0
    assert vande_row["waiting_at_outer"] is True
    assert vande_row["allow_movement"] is False
    assert vande_row["speed_kmph"] == 0


def test_extreme_timetable_runs_end_to_end(monkeypatch):
    monkeypatch.setattr(sim_module, "active_decisions", list)
    sim = SectionSim()
    assert sim.mode == "accelerated"

    loop_train_ids: set[str] = set()
    saw_outer_wait = False
    saw_dwell = False
    for _ in range(2880):  # full 24 simulated hours in 0.5-min steps
        sim._advance(0.5)
        for train in sim.trains:
            if sim._is_loop_line(train.line_id):
                loop_train_ids.add(train.train_id)
            if train._dwell_remaining > 0:
                saw_dwell = True
        if not saw_outer_wait:
            aspects = sim.signal_aspects()
            for train in sim.trains:
                if train.block_id.endswith("_AB"):
                    aspect, _ = sim.train_signal_status(train, aspects)
                    if aspect == "red":
                        saw_outer_wait = True
                        break

    assert loop_train_ids
    assert saw_outer_wait
    assert saw_dwell
    assert sim._completed_trains >= 150
    # Block|line occupancy remains unique at all times.
    keys = [(t.block_id, t.line_id) for t in sim.trains]
    assert len(keys) == len(set(keys))
    # The timetable loops after 24 h without rewinding the elapsed clock.
    assert sim._elapsed_min >= 24 * 60

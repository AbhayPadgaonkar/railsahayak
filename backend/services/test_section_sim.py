from backend.services.section_sim import SectionSim, SimTrain


def _empty_sim() -> SectionSim:
    sim = SectionSim()
    sim.trains.clear()
    for entry in sim.schedule:
        entry["_spawned"] = True
    return sim


def test_seed_from_decisions_skips_occupied_block():
    sim = SectionSim()
    sim.trains.clear()
    for entry in sim.schedule:
        entry["_spawned"] = True
    sim.trains.append(SimTrain("OCC", "ST_A1_AB", "UP_MAIN", 0.5, 60))

    sim._seed_from_decisions(
        {
            "DUP": {
                "train_id": "DUP",
                "block_id": "ST_A1_AB",
                "line_id": "UP_MAIN",
                "max_speed": 90,
            },
            "FREE": {
                "train_id": "FREE",
                "block_id": "ST_A1_BC",
                "line_id": "UP_MAIN",
                "max_speed": 90,
            },
        }
    )

    assert [(t.train_id, t.block_id) for t in sim.trains] == [
        ("OCC", "ST_A1_AB"),
        ("FREE", "ST_A1_BC"),
    ]


def test_realtime_init_skips_second_train_in_same_block():
    sim = SectionSim()
    sim.trains.clear()
    now_min = sim._wall_minutes()
    hh, mm = divmod(now_min, 60)
    scheduled = f"{hh:02d}:{mm:02d}"
    base = {
        "train_type": "PASSENGER",
        "line_id": "UP_MAIN",
        "scheduled_time": scheduled,
        "speed_kmph": 60,
        "delay_min": 0,
        "stops": [],
        "_spawned": False,
    }
    first = {**base, "train_id": "INIT-A"}
    second = {**base, "train_id": "INIT-B"}
    sim.schedule = [first, second]

    sim._realtime_init()

    assert [t.train_id for t in sim.trains] == ["INIT-A"]
    assert first["_spawned"] is True
    assert second["_spawned"] is True


def test_realtime_init_has_unique_block_line_pairs():
    sim = SectionSim()
    keys = [(t.block_id, t.line_id) for t in sim.trains]
    assert len(keys) == len(set(keys))


def test_signal_aspects_progress_red_yellow_double_yellow_green():
    sim = _empty_sim()
    aspects = sim.signal_aspects()
    # Loop departure signals are held red when no train is in the loop;
    # all other signals clear green on an empty line.
    assert all(
        aspect == ("red" if "Loop" in sid else "green")
        for sid, aspect in aspects.items()
    )

    # Train in ST_A1_BC: Home (block boundary) is red; Outer Warner
    # (inside ST_A1_AB) looks one segment further ahead -> single yellow.
    sim.trains.append(SimTrain("T1", "ST_A1_BC", "UP_MAIN", 0.5, 60))
    aspects = sim.signal_aspects()
    assert aspects["Home_UP_ST_A1"] == "red"
    assert aspects["Outer_Warner_UP_ST_A1"] == "single_yellow"
    assert aspects["Starter_UP_ST_A1"] == "green"

    # Train in ST_A1_CD: Starter red, Home single yellow, Outer Warner
    # double yellow.
    sim.trains[0] = SimTrain("T1", "ST_A1_CD", "UP_MAIN", 0.5, 60)
    aspects = sim.signal_aspects()
    assert aspects["Starter_UP_ST_A1"] == "red"
    assert aspects["Home_UP_ST_A1"] == "single_yellow"
    assert aspects["Outer_Warner_UP_ST_A1"] == "double_yellow"


def test_train_held_by_red_signal_and_proceeds_when_clear():
    sim = _empty_sim()
    lead = SimTrain("LEAD", "ST_A1_BC", "UP_MAIN", 0.5, 60)
    follower = SimTrain("FOLLOW", "ST_A1_AB", "UP_MAIN", 0.9, 60)
    sim.trains.extend([follower, lead])

    # Home protects BC (occupied by lead): follower is held in place, not
    # creeping past or through the red signal.
    assert sim.train_signal_status(follower) == ("red", True)
    sim._advance(1.0)
    assert follower.block_id == "ST_A1_AB"
    assert follower.position == 0.9
    assert lead.block_id == "ST_A1_BC"
    assert abs(lead.position - 0.75) < 1e-6

    # Lead clears BC into CD; follower remains held for the rest of that tick.
    sim._advance(1.0)
    assert lead.block_id == "ST_A1_CD"
    assert follower.block_id == "ST_A1_AB"
    assert follower.position == 0.9

    # Now Home shows single yellow (CD occupied beyond clear BC), so the
    # follower can proceed at caution speed and enter BC.
    aspects = sim.signal_aspects()
    assert aspects["Home_UP_ST_A1"] == "single_yellow"
    assert aspects["Starter_UP_ST_A1"] == "red"
    assert sim.train_signal_status(follower) == ("single_yellow", False)
    sim._advance(1.0)
    assert follower.block_id == "ST_A1_BC"
    assert follower.position == 0.0


def test_single_yellow_and_double_yellow_restrict_speed():
    sim = _empty_sim()
    follower = SimTrain("FOLLOW", "ST_A1_AB", "UP_MAIN", 0.0, 60)
    ahead = SimTrain("AHEAD", "ST_A1_BC", "UP_MAIN", 0.5, 60)
    sim.trains.extend([follower, ahead])

    sim._advance(1.0)
    # single yellow caps at 30 km/h -> 0.5 km / 4 km = 0.125 block
    assert abs(follower.position - 0.125) < 1e-6

    sim.trains.clear()
    follower = SimTrain("FOLLOW", "ST_A1_AB", "UP_MAIN", 0.0, 60)
    ahead = SimTrain("AHEAD", "ST_A1_CD", "UP_MAIN", 0.5, 60)
    sim.trains.extend([follower, ahead])
    sim._advance(1.0)
    # double yellow caps at 50 km/h -> 50/60 km / 4 km = 0.2083 block
    assert abs(follower.position - (50 / 60 / 4)) < 1e-6


def test_three_occupied_blocks_hold_and_cap_trains():
    sim = _empty_sim()
    ab = SimTrain("AB", "ST_A1_AB", "UP_MAIN", 0.0, 110)
    bc = SimTrain("BC", "ST_A1_BC", "UP_MAIN", 0.0, 110)
    cd = SimTrain("CD", "ST_A1_CD", "UP_MAIN", 0.0, 90)
    sim.trains.extend([ab, bc, cd])

    aspects = sim.signal_aspects()
    assert aspects["Outer_Warner_UP_ST_A1"] == "single_yellow"
    assert aspects["Home_UP_ST_A1"] == "red"
    assert aspects["Starter_UP_ST_A1"] == "red"
    assert aspects["Adv_Starter_UP_ST_A1"] == "green"
    assert sim.train_signal_status(ab, aspects) == ("single_yellow", False)
    assert sim.train_signal_status(bc, aspects) == ("red", True)

    sim._advance(1.0)
    # BC is held by the red Starter; AB advances at the single-yellow
    # caution cap; CD proceeds toward the clear Advance Starter.
    assert (bc.block_id, bc.position) == ("ST_A1_BC", 0.0)
    assert abs(ab.position - 30 / 60 / 4) < 1e-6
    assert abs(cd.position - 90 / 60 / 4) < 1e-6


def test_advance_starter_protects_de_and_next_station_block():
    sim = _empty_sim()
    # Train in the station's DE block (900-1000): Adv Starter protects DE ->
    # red, Starter protects CD -> single yellow, Home -> double yellow.
    sim.trains.append(SimTrain("T", "ST_A1_DE", "UP_MAIN", 0.5, 60))
    aspects = sim.signal_aspects()
    assert aspects["Adv_Starter_UP_ST_A1"] == "red"
    assert aspects["Starter_UP_ST_A1"] == "single_yellow"
    assert aspects["Home_UP_ST_A1"] == "double_yellow"
    assert aspects["Outer_Warner_UP_ST_A1"] == "green"

    # Train in the next station's AB: DE is clear, so Adv Starter looks one
    # block further -> single yellow; cascade back through Starter (double
    # yellow), while Home only looks three blocks ahead -> green.
    sim.trains[0] = SimTrain("AHEAD", "ST_A2_AB", "UP_MAIN", 0.5, 60)
    aspects = sim.signal_aspects()
    assert aspects["Adv_Starter_UP_ST_A1"] == "single_yellow"
    assert aspects["Starter_UP_ST_A1"] == "double_yellow"
    assert aspects["Home_UP_ST_A1"] == "green"
    assert aspects["Outer_Warner_UP_ST_A1"] == "green"


def test_advance_starter_red_only_after_train_passes_signal():
    sim = _empty_sim()
    # A train still in CD (700-900) has not reached Adv Starter at x=900:
    # Starter is red for CD, but Adv Starter sees its own DE block clear.
    sim.trains.append(SimTrain("T", "ST_A1_CD", "UP_MAIN", 0.8, 60))
    aspects = sim.signal_aspects()
    assert aspects["Adv_Starter_UP_ST_A1"] == "green"
    assert aspects["Starter_UP_ST_A1"] == "red"
    assert aspects["Home_UP_ST_A1"] == "single_yellow"
    assert aspects["Outer_Warner_UP_ST_A1"] == "double_yellow"

    # Once the train crosses x=900 into DE, Starter clears to single yellow
    # and Adv Starter turns red for DE.
    sim.trains[0].block_id = "ST_A1_DE"
    aspects = sim.signal_aspects()
    assert aspects["Adv_Starter_UP_ST_A1"] == "red"
    assert aspects["Starter_UP_ST_A1"] == "single_yellow"
    assert aspects["Home_UP_ST_A1"] == "double_yellow"
    assert aspects["Outer_Warner_UP_ST_A1"] == "green"


def test_red_signal_holds_train_in_place():
    sim = _empty_sim()
    follower = SimTrain("FOLLOW", "ST_A1_BC", "UP_MAIN", 0.3, 60)
    ahead = SimTrain("AHEAD", "ST_A1_CD", "UP_MAIN", 0.5, 60)
    sim.trains.extend([follower, ahead])

    # Starter protects CD (occupied), so the follower is held at its current
    # position with no movement authority.
    assert sim.signal_aspects()["Starter_UP_ST_A1"] == "red"
    assert sim.train_signal_status(follower) == ("red", True)
    sim._advance(5.0)
    assert follower.block_id == "ST_A1_BC"
    assert follower.position == 0.3


def test_sensors_hide_phantom_decision_and_overlay_live_aspect(monkeypatch):
    from backend.api import sensors_api
    from backend.services.section_sim import section_sim

    follower = SimTrain("FOLLOW", "ST_A1_AB", "UP_MAIN", 0.9, 60)
    lead = SimTrain("LEAD", "ST_A1_BC", "UP_MAIN", 0.5, 60)
    monkeypatch.setattr(section_sim, "trains", [follower, lead])
    monkeypatch.setattr(
        sensors_api,
        "active_decisions",
        lambda: [
            {
                "train_id": "FOLLOW",
                "block_id": "ST_A1_AB",
                "line_id": "UP_MAIN",
                "allow_movement": True,
                "max_speed": 110,
                "signal_state": "GREEN",
            },
            {
                "train_id": "PHANTOM",
                "block_id": "ST_A1_BC",
                "line_id": "UP_MAIN",
                "allow_movement": True,
                "max_speed": 110,
                "signal_state": "GREEN",
            },
        ],
    )

    trains = list(sensors_api._live_trains_for_station("st_a1"))
    by_id = {t["train_id"]: t for t in trains}
    assert "PHANTOM" not in by_id
    assert set(by_id) == {"FOLLOW", "LEAD"}
    assert len({(t["block_id"], t["line_id"]) for t in trains}) == len(trains)
    # Stale GREEN/110 decision snapshot is replaced by the live red Home aspect.
    assert by_id["FOLLOW"]["signal_state"] == "RED"
    assert by_id["FOLLOW"]["allow_movement"] is False
    assert by_id["FOLLOW"]["max_speed"] == 0


def test_dn_signals_and_movement_follow_dn_direction():
    sim = _empty_sim()
    sim.trains.append(SimTrain("T", "ST_A1_BC", "DN_MAIN", 0.5, 60))
    aspects = sim.signal_aspects()
    # DN traversal on st_a1 is CD -> BC -> AB: Home (x=700) protects BC.
    assert aspects["Home_DN_ST_A1"] == "red"
    assert aspects["Outer_Warner_DN_ST_A1"] == "single_yellow"
    assert aspects["Starter_DN_ST_A1"] == "green"

    sim.trains.clear()
    lead = SimTrain("LEAD", "ST_A1_BC", "DN_MAIN", 0.5, 60)
    follower = SimTrain("FOLLOW", "ST_A1_CD", "DN_MAIN", 0.9, 60)
    sim.trains.extend([follower, lead])
    assert sim.train_signal_status(follower) == ("red", True)

    # Lead clears BC into AB; follower is held during this tick.
    sim._advance(2.0)
    assert lead.block_id == "ST_A1_AB"
    assert follower.block_id == "ST_A1_CD"
    assert follower.position == 0.9

    # Home_DN turns single yellow (BC clear, AB occupied by lead) and
    # Starter_DN turns red, so the follower may proceed at caution speed.
    aspects = sim.signal_aspects()
    assert aspects["Home_DN_ST_A1"] == "single_yellow"
    assert aspects["Starter_DN_ST_A1"] == "red"
    sim._advance(1.0)
    assert follower.block_id == "ST_A1_BC"
    assert follower.position == 0.0


# ---------------------------------------------------------------------------
# Loop routing and loop departure signals
# ---------------------------------------------------------------------------


def test_loop_starter_red_without_loop_train_and_mirrors_main_starter():
    sim = _empty_sim()
    aspects = sim.signal_aspects()
    assert aspects["Loop_Starter_UP_ST_A1"] == "red"
    assert aspects["Loop_Starter_DN_ST_A1"] == "red"

    # A train in ST_A1_BC on UP_LOOP: merge block CD is clear and the main
    # Starter is green, so the loop departure mirrors green.
    sim.trains.append(SimTrain("LOOP", "ST_A1_BC", "UP_LOOP", 0.0, 60))
    aspects = sim.signal_aspects()
    assert aspects["Starter_UP_ST_A1"] == "green"
    assert aspects["Loop_Starter_UP_ST_A1"] == "green"
    # The opposite-direction loop stays red.
    assert aspects["Loop_Starter_DN_ST_A1"] == "red"

    # A main-line train in ST_A1_CD turns Starter (and the loop departure)
    # red: the loop train must not exit onto an occupied merge block.
    sim.trains.append(SimTrain("MAIN", "ST_A1_CD", "UP_MAIN", 0.5, 60))
    aspects = sim.signal_aspects()
    assert aspects["Starter_UP_ST_A1"] == "red"
    assert aspects["Loop_Starter_UP_ST_A1"] == "red"


def test_loop_starter_mirrors_restrictive_main_starter():
    sim = _empty_sim()
    sim.trains.append(SimTrain("LOOP", "ST_A1_BC", "UP_LOOP", 0.0, 60))
    # DE occupied -> Starter single yellow; loop departure mirrors it.
    sim.trains.append(SimTrain("AHEAD", "ST_A1_DE", "UP_MAIN", 0.5, 60))
    aspects = sim.signal_aspects()
    assert aspects["Starter_UP_ST_A1"] == "single_yellow"
    assert aspects["Loop_Starter_UP_ST_A1"] == "single_yellow"

    # Two blocks ahead occupied -> Starter double yellow; mirrored.
    sim.trains[1] = SimTrain("AHEAD", "ST_A2_AB", "UP_MAIN", 0.5, 60)
    aspects = sim.signal_aspects()
    assert aspects["Starter_UP_ST_A1"] == "double_yellow"
    assert aspects["Loop_Starter_UP_ST_A1"] == "double_yellow"


def test_loop_signals_are_station_local():
    sim = _empty_sim()
    sim.trains.append(SimTrain("L2", "ST_A2_BC", "UP_LOOP", 0.5, 60))
    aspects = sim.signal_aspects()
    # A train in st_a2's loop must not clear or block st_a1's loop signals.
    assert aspects["Loop_Starter_UP_ST_A1"] == "red"
    assert aspects["Loop_Starter_UP_ST_A2"] == "green"


def test_up_loop_routed_train_enters_and_exits_loop():
    sim = _empty_sim()
    train = SimTrain(
        "LOOP-UP", "ST_A1_AB", "UP_MAIN", 0.9, 60, loop_station="st_a1"
    )
    sim.trains.append(train)

    # Reaching ST_A1_BC switches the train onto UP_LOOP.
    sim._advance(1.0)
    assert (train.block_id, train.line_id, train.position) == (
        "ST_A1_BC",
        "UP_LOOP",
        0.0,
    )
    assert train.loop_taken is True
    assert sim.signal_aspects()["Loop_Starter_UP_ST_A1"] == "green"

    # After clearing the loop block it rejoins UP_MAIN at ST_A1_CD.
    sim._advance(4.0)
    assert (train.block_id, train.line_id, train.position) == (
        "ST_A1_CD",
        "UP_MAIN",
        0.0,
    )


def test_dn_loop_routed_train_enters_and_exits_loop():
    sim = _empty_sim()
    train = SimTrain(
        "LOOP-DN", "ST_A1_CD", "DN_MAIN", 0.9, 60, loop_station="st_a1"
    )
    sim.trains.append(train)

    sim._advance(1.0)
    assert (train.block_id, train.line_id, train.position) == (
        "ST_A1_BC",
        "DN_LOOP",
        0.0,
    )
    assert sim.signal_aspects()["Loop_Starter_DN_ST_A1"] == "green"

    # DN loop exits into ST_A1_AB (the next DN_MAIN block toward x=0).
    sim._advance(4.0)
    assert (train.block_id, train.line_id, train.position) == (
        "ST_A1_AB",
        "DN_MAIN",
        0.0,
    )


def test_loop_train_held_when_merge_block_occupied():
    sim = _empty_sim()
    loop_train = SimTrain("LOOP", "ST_A1_BC", "UP_LOOP", 0.0, 60)
    main_train = SimTrain("MAIN", "ST_A1_CD", "UP_MAIN", 0.5, 60)
    sim.trains.extend([loop_train, main_train])

    assert sim.signal_aspects()["Loop_Starter_UP_ST_A1"] == "red"
    assert sim.train_signal_status(loop_train) == ("red", True)
    sim._advance(1.0)
    assert (loop_train.block_id, loop_train.line_id, loop_train.position) == (
        "ST_A1_BC",
        "UP_LOOP",
        0.0,
    )
    # The main-line train itself is not held up by the loop train.
    assert main_train.block_id == "ST_A1_CD"
    assert main_train.position > 0.5


def test_loop_entry_requires_main_station_block_clear():
    sim = _empty_sim()
    routed = SimTrain(
        "LOOP", "ST_A1_AB", "UP_MAIN", 0.9, 60, loop_station="st_a1"
    )
    occupier = SimTrain("MAIN", "ST_A1_BC", "UP_MAIN", 0.5, 60)
    sim.trains.extend([routed, occupier])

    # Target loop block is free, but the shared main station block is not:
    # the train must wait in AB and cannot enter the loop.
    sim._advance(1.0)
    assert (routed.block_id, routed.line_id) == ("ST_A1_AB", "UP_MAIN")
    assert routed.loop_taken is False


def test_loop_routed_train_held_when_target_loop_occupied():
    sim = _empty_sim()
    routed = SimTrain(
        "LOOP2", "ST_A1_AB", "UP_MAIN", 0.9, 60, loop_station="st_a1"
    )
    in_loop = SimTrain("LOOP1", "ST_A1_BC", "UP_LOOP", 0.4, 60)
    sim.trains.extend([routed, in_loop])

    # Main BC is clear so the global Home aspect is green, but the loop
    # route target is occupied: the approaching loop-routed train is held.
    aspects = sim.signal_aspects()
    assert aspects["Home_UP_ST_A1"] == "green"
    assert sim.train_signal_status(routed, aspects) == ("red", True)
    sim._advance(1.0)
    assert (routed.block_id, routed.line_id) == ("ST_A1_AB", "UP_MAIN")
    assert routed.position == 0.9


def test_realtime_timetable_routes_trains_into_loops():
    sim = SectionSim()
    loop_entries = [e for e in sim.schedule if e.get("loop_station")]
    assert loop_entries
    assert {e["line_id"] for e in loop_entries} == {"UP_MAIN", "DN_MAIN"}
    for entry in loop_entries:
        assert sim._loop_line_for(entry["line_id"], entry["loop_station"]) is not None


def test_realtime_init_places_backfilled_loop_train_on_loop_line(monkeypatch):
    sim = SectionSim()
    sim.trains.clear()
    monkeypatch.setattr(sim, "_wall_minutes", lambda: 600)
    sim.schedule = [
        {
            "train_id": "LBACK",
            "train_type": "PASSENGER",
            "line_id": "UP_MAIN",
            "scheduled_time": "09:56",  # 4 min at 60 km/h -> 1 block (ST_A1_BC)
            "speed_kmph": 60,
            "delay_min": 0,
            "stops": [],
            "loop_station": "st_a1",
            "_spawned": False,
        }
    ]
    sim._realtime_init()
    assert len(sim.trains) == 1
    train = sim.trains[0]
    assert (train.block_id, train.line_id) == ("ST_A1_BC", "UP_LOOP")
    assert train.loop_taken is True


def test_realtime_init_marks_completed_trains_spawned(monkeypatch):
    sim = SectionSim()
    sim.trains.clear()
    monkeypatch.setattr(sim, "_wall_minutes", lambda: 900)
    sim.schedule = [
        {
            "train_id": "OLD",
            "train_type": "PASSENGER",
            "line_id": "UP_MAIN",
            "scheduled_time": "09:00",
            "speed_kmph": 90,
            "delay_min": 0,
            "stops": [],
            "_spawned": False,
        }
    ]
    sim._realtime_init()
    assert sim.trains == []
    assert sim.schedule[0]["_spawned"] is True
    # A subsequent wall-clock spawn pass must not resurrect the stale train.
    sim._spawn_due_realtime()
    assert sim.trains == []


def test_realtime_init_clears_loop_station_once_passed(monkeypatch):
    sim = SectionSim()
    sim.trains.clear()
    monkeypatch.setattr(sim, "_wall_minutes", lambda: 600)
    sim.schedule = [
        {
            "train_id": "LPASSED",
            "train_type": "PASSENGER",
            "line_id": "UP_MAIN",
            "scheduled_time": "09:52",  # 8 min at 60 km/h -> 2 blocks (past ST_A1_BC)
            "speed_kmph": 60,
            "delay_min": 0,
            "stops": [],
            "loop_station": "st_a1",
            "_spawned": False,
        }
    ]
    sim._realtime_init()
    assert len(sim.trains) == 1
    train = sim.trains[0]
    assert train.line_id == "UP_MAIN"
    assert train.loop_station is None

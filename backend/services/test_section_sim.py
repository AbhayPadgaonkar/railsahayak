from backend.services.section_sim import SectionSim, SimTrain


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

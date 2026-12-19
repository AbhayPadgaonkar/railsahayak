"""Generate an extreme-traffic 24-hour timetable for the prototype line.

The schedule is split across every hour of the day for both UP_MAIN and
DN_MAIN, with heavy peak-period frequencies so the simulator exercises:

* all train types / priorities,
* station stops with a 30-second dwell,
* express trains skipping stations,
* station loop routing,
* busy station blocks that make trains wait at the Outer/Home signals.

The timetable uses ``mode: accelerated``: simulated time runs at
``TIME_SCALE`` (30x wall-clock), so the complete 24-hour day replays in about
48 real minutes and then loops.  Times are stored with second resolution.

Run:  python backend/config/timetables/gen_realtime.py
Writes: backend/config/timetables/realtime_timetable.json
"""
import json
import random
from pathlib import Path

random.seed(20261219)

TYPES = {
    "VANDE_BHARAT": {"speed": 130, "priority": 1},
    "RAJDHANI": {"speed": 110, "priority": 2},
    "SHATABDI": {"speed": 130, "priority": 3},
    "MAIL_EXPRESS": {"speed": 100, "priority": 4},
    "PASSENGER": {"speed": 90, "priority": 5},
    "MEMU": {"speed": 80, "priority": 6},
    "GOODS": {"speed": 60, "priority": 7},
}

# Traversal order of stations for each main line.
LINE_STATIONS = {
    "UP_MAIN": ["st_a1", "st_a2", "st_b1", "st_b2", "st_c1", "st_c2"],
    "DN_MAIN": ["st_c2", "st_c1", "st_b2", "st_b1", "st_a2", "st_a1"],
}

# Stations that actually have a loop line in the direction's yard layout.
LOOP_STATIONS = {
    "UP_MAIN": ["st_a1", "st_a2", "st_b1"],
    "DN_MAIN": ["st_b2", "st_a2", "st_a1"],
}

# Express/premium services stay on the main line; only slower services that
# stop at a loop station may be routed into the loop when overtaken.
LOOP_ELIGIBLE_TYPES = {"MAIL_EXPRESS", "PASSENGER", "MEMU", "GOODS"}

# Headway (in simulated timetable seconds) per hour of the day.
PEAK_HOURS = {7, 8, 9, 10, 17, 18, 19, 20}
SHOULDER_HOURS = {5, 6, 11, 12, 13, 16, 21}
MIDDAY_HOURS = {14, 15}
OFFPEAK_HOURS = {0, 1, 2, 3, 4, 22, 23}

# 30-second station halt, expressed directly in timetable data.
STOP_DWELL_SEC = 30

# Coordinated main-line/loop/outer-wait showcase at the origin station.  Every
# hour three UP trains depart ST_A1 together: a goods train takes the planned
# loop, a stopping MEMU follows on the main line into the station block, and a
# fast non-stopping Vande Bharat queues behind it in the approach block.
SHOWCASE_LOOP_STATION = "st_a1"
SHOWCASE_CLEAR_BEFORE_SEC = 600   # keep the preceding 10 minutes clear
SHOWCASE_CLEAR_AFTER_SEC = 960    # and the following 16 minutes clear


def _band_for_hour(hour: int) -> list[str]:
    if hour in PEAK_HOURS:
        return [
            "VANDE_BHARAT",
            "RAJDHANI",
            "SHATABDI",
            "MAIL_EXPRESS",
            "PASSENGER",
            "PASSENGER",
            "MEMU",
            "MEMU",
            "GOODS",
        ]
    if hour in OFFPEAK_HOURS:
        return [
            "GOODS",
            "GOODS",
            "GOODS",
            "MAIL_EXPRESS",
            "PASSENGER",
            "MEMU",
            "RAJDHANI",
        ]
    return [
        "MAIL_EXPRESS",
        "PASSENGER",
        "PASSENGER",
        "MEMU",
        "GOODS",
        "RAJDHANI",
        "VANDE_BHARAT",
        "SHATABDI",
    ]


def _headway_for_hour(hour: int) -> int:
    if hour in PEAK_HOURS:
        return 720  # 5 trains/hour/direction (line runs at signal capacity)
    if hour in SHOULDER_HOURS:
        return 900  # 4 trains/hour/direction
    if hour in MIDDAY_HOURS:
        return 1200  # 3 trains/hour/direction
    return 1200  # 3 trains/hour/direction (off-peak)


def _hhmmss(total_seconds: int) -> str:
    total_seconds %= 24 * 3600
    hh, rem = divmod(total_seconds, 3600)
    mm, ss = divmod(rem, 60)
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def _stop_block(station_id: str) -> str:
    return f"{station_id.upper()}_BC"


def _choose_stops(line_id: str, train_type: str) -> list[dict]:
    """Choose which stations the train halts at.  Missing stations are skipped."""
    stations = LINE_STATIONS[line_id]
    if train_type in ("VANDE_BHARAT", "RAJDHANI"):
        count = random.choices([0, 1], weights=[85, 15])[0]
    elif train_type == "SHATABDI":
        count = random.choices([0, 1, 2], weights=[60, 30, 10])[0]
    elif train_type == "MAIL_EXPRESS":
        count = random.choices([1, 2, 3], weights=[35, 40, 25])[0]
    elif train_type == "PASSENGER":
        count = random.choices([4, 5, 6], weights=[30, 40, 30])[0]
    elif train_type == "MEMU":
        count = random.choices([2, 3, 4], weights=[25, 45, 30])[0]
    else:  # GOODS
        count = random.choices([0, 1], weights=[70, 30])[0]

    chosen = set(random.sample(stations, min(count, len(stations))))
    # Preserve route order so the dwell is encountered in traversal order.
    return [
        {"block_id": _stop_block(station), "dwell_sec": STOP_DWELL_SEC}
        for station in stations
        if station in chosen
    ]


def _choose_delay() -> int:
    if random.random() < 0.35:
        return random.choices([2, 3, 5, 8, 12], weights=[35, 30, 15, 12, 8])[0]
    return 0


def _showcase_entries() -> list[dict]:
    """Coordinated three-train crossing at ST_A1, once per hour.

    All three leave ST_A1 together.  ``B`` is a goods train planned into the
    station loop; ``A`` is a stopping MEMU on the main line; ``C`` is a fast
    skipping Vande Bharat queued behind ``A``.  In the simulator this produces
    the observable state: ``A`` halted at its 30-second main-line stop, ``B``
    held in the loop yielding to the higher-priority service, and ``C`` waiting
    in the approach block at the Outer/Home signals.
    """
    entries: list[dict] = []
    for hour in range(24):
        when = _hhmmss(hour * 3600)
        entries.append(
            {
                "train_type": "GOODS",
                "line_id": "UP_MAIN",
                "scheduled_time": when,
                "speed_kmph": TYPES["GOODS"]["speed"],
                "delay_min": 0,
                "stops": [
                    {
                        "block_id": _stop_block(SHOWCASE_LOOP_STATION),
                        "dwell_sec": STOP_DWELL_SEC,
                    }
                ],
                "loop_station": SHOWCASE_LOOP_STATION,
            }
        )
        entries.append(
            {
                "train_type": "MEMU",
                "line_id": "UP_MAIN",
                "scheduled_time": when,
                "speed_kmph": TYPES["MEMU"]["speed"],
                "delay_min": 0,
                "stops": [
                    {
                        "block_id": _stop_block(SHOWCASE_LOOP_STATION),
                        "dwell_sec": STOP_DWELL_SEC,
                    }
                ],
            }
        )
        entries.append(
            {
                "train_type": "VANDE_BHARAT",
                "line_id": "UP_MAIN",
                "scheduled_time": when,
                "speed_kmph": TYPES["VANDE_BHARAT"]["speed"],
                "delay_min": 0,
                "stops": [],
            }
        )
    return entries


def _seconds_of_day(hhmmss: str) -> int:
    h, m, s = (int(p) for p in hhmmss.split(":"))
    return h * 3600 + m * 60 + s


def _near_showcase(second: int) -> bool:
    """Whether a time falls in the cleared window around any showcase."""
    for hour in range(24):
        base = hour * 3600
        delta = (second - base + 12 * 3600) % (24 * 3600) - 12 * 3600
        if -SHOWCASE_CLEAR_BEFORE_SEC <= delta <= SHOWCASE_CLEAR_AFTER_SEC:
            return True
    return False


def generate() -> dict:
    trains: list[dict] = []

    for line_id in ("UP_MAIN", "DN_MAIN"):
        # Alternate the two directions by half a headway so they interleave.
        direction_offset = 0 if line_id == "UP_MAIN" else 60

        for hour in range(24):
            headway = _headway_for_hour(hour)
            band = _band_for_hour(hour)
            slots = max(1, 3600 // headway)
            for slot in range(slots):
                center = slot * headway + direction_offset
                jitter = random.uniform(-0.18, 0.18) * headway
                second = hour * 3600 + int(max(0, min(3599, center + jitter)))

                train_type = random.choice(band)
                spec = TYPES[train_type]
                stops = _choose_stops(line_id, train_type)
                loop_station = None
                # Only slower services that actually stop at a station that
                # has a loop are candidates for a loop stop. The simulator
                # takes the loop on demand only when a higher-priority train
                # is actually approaching from behind.
                if train_type in LOOP_ELIGIBLE_TYPES:
                    stopped_stations = {
                        station
                        for station in LOOP_STATIONS[line_id]
                        if any(
                            stop["block_id"] == _stop_block(station)
                            for stop in stops
                        )
                    }
                    if stopped_stations and random.random() < 0.45:
                        loop_station = random.choice(
                            sorted(stopped_stations)
                        )

                entry = {
                    "train_type": train_type,
                    "line_id": line_id,
                    "scheduled_time": _hhmmss(second),
                    "speed_kmph": spec["speed"],
                    "delay_min": _choose_delay(),
                    "stops": stops,
                }
                if loop_station:
                    entry["loop_station"] = loop_station
                    entry["loop_on_demand"] = True
                # Keep the approach to each planned showcase cluster clear on
                # the UP main line so the three-train sequence is repeatable.
                if (
                    line_id == "UP_MAIN"
                    and _near_showcase(second)
                ):
                    continue

                trains.append(entry)

    trains.extend(_showcase_entries())
    # Preserve the B -> A -> C ordering for the showcase entries, which share
    # the same scheduled second; the sort is stable.
    trains.sort(key=lambda e: _seconds_of_day(e["scheduled_time"]))
    for index, entry in enumerate(trains, start=10001):
        entry["train_id"] = str(index)
    return {
        "section_id": "PROTO_LINE",
        "mode": "accelerated",
        "schedule": trains,
    }


if __name__ == "__main__":
    tt = generate()
    out = Path(__file__).resolve().parent / "realtime_timetable.json"
    out.write_text(json.dumps(tt, indent=2), encoding="utf-8")
    entries = tt["schedule"]
    print(f"Generated {len(entries)} trains -> {out}")
    print(
        "  loops:",
        sum(1 for e in entries if e.get("loop_station")),
        "| stopping trains:",
        sum(1 for e in entries if e["stops"]),
    )

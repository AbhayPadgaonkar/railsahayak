import json
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.api.permissions import (
    ControllerSection,
    assert_station_allowed,
    get_controller_section,
)
from backend.services.decision_state import active_decisions
from backend.services.section_sim import (
    AI_YIELD_MAX_MIN,
    ASPECT_SPEED_CAPS,
    section_sim,
)

router = APIRouter()

YARDS_DIR = Path(__file__).resolve().parent.parent / "config" / "yards"

_yard_cache: dict = {}

DEFAULT_STATION = "st_a1"

_SIGNAL_STATE_LABELS = {
    "red": "RED",
    "single_yellow": "YELLOW",
    "double_yellow": "DOUBLE_YELLOW",
    "green": "GREEN",
}


def _effective_max_speed(nominal: int, aspect: str, allowed: bool) -> int:
    """Speed limit currently permitted by the signal aspect.

    A train without movement authority (red signal or a HOLD decision) has a
    permitted speed of zero; yellow aspects cap the nominal speed.
    """
    if not allowed:
        return 0
    cap = ASPECT_SPEED_CAPS.get(aspect)
    return min(nominal, cap) if cap is not None else nominal


def _load_yard(station_id: str) -> dict:
    if station_id not in _yard_cache:
        path = YARDS_DIR / f"{station_id}.json"
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"No yard layout for station '{station_id}'")
        _yard_cache[station_id] = json.loads(path.read_text(encoding="utf-8"))
    return _yard_cache[station_id]


def _section_occupied(section: dict, yard: dict, trains: list) -> bool:
    """Whether a track-circuit section currently contains a train.

    Most sections cover a whole block, so block occupancy is enough.  A block
    may also be split into several sections (for example the leftmost entry
    stretch at x=0..100 and x=100..300).  In that case use the train's
    interpolated position along the block to mark only the section it is in.
    """
    block_id = section["block"]
    line_id = section["line"]
    block = next(
        (b for b in yard.get("blocks", []) if b.get("id") == block_id), None
    )
    if block is None:
        return False
    span = next(
        (s for s in block.get("lines", []) if s.get("line") == line_id),
        None,
    )
    if span is None:
        return False

    line = next(
        (l for l in yard.get("lines", []) if l.get("id") == line_id), None
    )
    is_dn = (line or {}).get("direction") == "DN" or line_id.startswith("DN_")
    span_from = float(span["from_x"])
    span_to = float(span["to_x"])
    sec_from = float(section["from_x"])
    sec_to = float(section["to_x"])

    for train in trains:
        if train.block_id != block_id or train.line_id != line_id:
            continue
        position = min(max(float(train.position), 0.0), 1.0)
        x = (
            span_to - position * (span_to - span_from)
            if is_dn
            else span_from + position * (span_to - span_from)
        )
        if sec_from <= x < sec_to:
            return True
        # A train at the downstream end of its block still occupies the last
        # section touching that endpoint.
        if x >= span_to - 1e-9 and abs(sec_to - span_to) < 1e-9:
            return True
    return False


def _station_blocks(station_id: str) -> set:
    return {b["id"] for b in _load_yard(station_id).get("blocks", [])}


def _runtime_flags(sim, aspect: str) -> dict:
    """Derived live states shown as badges in the station yard.

    * ``in_loop``: the train is physically on a station loop line.
    * ``loop_waiting``: the loop train is halted or yielding to a
      higher-priority main-line service before rejoining.
    * ``waiting_at_outer``: a main-line train is held red in the approach
      block immediately before a station block (Outer/Home signals).
    """
    in_loop = section_sim._is_loop_line(sim.line_id)
    next_block = (
        None
        if in_loop
        else section_sim._next_block_after(sim.line_id, sim.block_id)
    )
    waiting_at_outer = bool(
        not in_loop
        and aspect == "red"
        and next_block is not None
        and next_block.endswith("_BC")
    )
    yielding = bool(
        in_loop
        and sim._ai_yield_min < AI_YIELD_MAX_MIN
        and section_sim._should_yield_in_loop(sim)
    )
    return {
        "in_loop": in_loop,
        "loop_waiting": bool(in_loop and (sim.dwelling or yielding)),
        "waiting_at_outer": waiting_at_outer,
    }


def _live_trains_for_station(station_id: str):
    """Return all trains currently inside this station's blocks.

    Merges decision-tracked trains (which carry G&SR fields like
    allow_movement, max_speed, signal_state) with timetable-driven sim
    trains that haven't been through the decision engine yet. Each train
    appears exactly once — decision state wins when available."""
    station_blocks = _station_blocks(station_id)
    sim_by_id = {t.train_id: t for t in section_sim.trains}
    aspects = section_sim.signal_aspects()
    seen: set[str] = set()

    for decision in active_decisions():
        sim = sim_by_id.get(decision["train_id"])
        block_id = sim.block_id if sim else decision["block_id"]
        line_id = sim.line_id if sim else decision["line_id"]
        if block_id not in station_blocks:
            continue
        seen.add(decision["train_id"])
        if sim is None:
            # The decision references a block the sim could not seed (for
            # example because it is already occupied by another train).
            # Never render its stale snapshot as a phantom duplicate train.
            continue
        aspect, _held = section_sim.train_signal_status(sim, aspects)
        nominal = decision.get("max_speed") or sim.speed_kmph
        decision_allows = bool(decision.get("allow_movement", True))
        allowed = decision_allows and aspect != "red"
        stopped = sim.dwelling
        flags = _runtime_flags(sim, aspect)
        yield {
            **decision,
            "block_id": block_id,
            "line_id": line_id,
            "position": sim.position,
            "speed_kmph": 0 if (stopped or not allowed) else sim.speed_kmph,
            "train_type": sim.train_type,
            # Live signal/occupancy state always wins over the stored
            # decision snapshot, which can be up to the TTL old.
            "allow_movement": allowed,
            "signal_state": _SIGNAL_STATE_LABELS.get(aspect, "GREEN"),
            "max_speed": _effective_max_speed(nominal, aspect, allowed),
            "stopped": stopped,
            "dwell_remaining_sec": (
                sim.dwell_remaining_sec if stopped else 0.0
            ),
            **flags,
        }

    for t in section_sim.trains:
        if t.train_id in seen:
            continue
        if t.block_id not in station_blocks:
            continue
        aspect, _held = section_sim.train_signal_status(t, aspects)
        allowed = aspect != "red"
        stopped = t.dwelling
        flags = _runtime_flags(t, aspect)
        yield {
            "train_id": t.train_id,
            "train_type": t.train_type,
            "block_id": t.block_id,
            "line_id": t.line_id,
            "position": t.position,
            "speed_kmph": 0 if (stopped or not allowed) else t.speed_kmph,
            "allow_movement": allowed,
            "max_speed": _effective_max_speed(t.speed_kmph, aspect, allowed),
            "signal_state": _SIGNAL_STATE_LABELS.get(aspect, "GREEN"),
            "stopped": stopped,
            "dwell_remaining_sec": (
                t.dwell_remaining_sec if stopped else 0.0
            ),
            **flags,
        }


@router.get("/sensors")
def get_sensor_snapshot(
    section: Annotated[ControllerSection, Depends(get_controller_section)],
    station: str = Query(default=DEFAULT_STATION),
):
    assert_station_allowed(station, section)
    section_sim.tick()
    yard = _load_yard(station)
    sections = yard.get("sections", [])
    occupied_keys = section_sim.occupied_lines()

    zones = {
        section["id"]: _section_occupied(section, yard, section_sim.trains)
        for section in sections
    }

    def _is_occupied(block_id: str, line_id: str) -> bool:
        return f"{block_id}|{line_id}" in occupied_keys

    # Live 4-aspect signal aspects are computed by the section simulator from
    # actual train progress along each line (the same aspects that govern
    # train movement), then loop interlocking is layered on top below.
    live_aspects = section_sim.signal_aspects()
    signals = {
        signal["id"]: live_aspects.get(signal["id"], "green")
        for signal in yard.get("signals", [])
    }

    # --- Loop signal interlocking ---
    # Each loop has a single departure signal at its exit end. Home authorises
    # the route into the loop (main or loop), so no separate loop entry signal
    # exists. The loop departure signal can only clear when:
    #   1. a train is standing in the loop block,
    #   2. the main-line block the loop merges into is clear, and
    #   3. the corresponding main-line Starter is not red.
    # Its aspect then mirrors the main Starter, so the loop departure shows the
    # same 4-aspect indication as the main line it is joining.
    yard_blocks = yard.get("blocks", [])
    yard_signals = yard.get("signals", [])
    yard_turnouts = yard.get("turnouts", [])

    def _block_at(line_id, x):
        for blk in yard_blocks:
            for ln in blk.get("lines", []):
                if ln["line"] == line_id and ln["from_x"] <= x <= ln["to_x"]:
                    return blk["id"]
        return None

    def _loop_end(turnout, loop_line):
        return turnout["from_x"] if turnout["from_line"] == loop_line else turnout["to_x"]

    def _main_end(turnout, main_line):
        return turnout["to_x"] if turnout["to_line"] == main_line else turnout["from_x"]

    for sig in yard_signals:
        sid = sig["id"]
        if "Loop" not in sid:
            continue

        direction = "UP" if "UP" in sid else "DN"
        loop_line = sig["line"]
        loop_x = sig["at_x"]
        main_line = f"{direction}_MAIN"

        # The two turnouts at the ends of this loop tell us where a train
        # leaving the loop rejoins the main line. The departure end is the
        # high-x end for UP traffic and the low-x end for DN traffic.
        loop_turnouts = [
            t
            for t in yard_turnouts
            if loop_line in (t["from_line"], t["to_line"])
            and main_line in (t["from_line"], t["to_line"])
        ]
        if not loop_turnouts:
            signals[sid] = "red"
            continue
        pick = max if direction == "UP" else min
        exit_turnout = pick(loop_turnouts, key=lambda t: _loop_end(t, loop_line))
        merge_x = _main_end(exit_turnout, main_line)

        # Step just past the merge point, in the direction of travel, to find
        # the main-line block the train is joining.
        probe_x = merge_x + 1 if direction == "UP" else merge_x - 1
        merge_block = _block_at(main_line, probe_x)
        loop_block = _block_at(loop_line, loop_x)

        train_in_loop = _is_occupied(loop_block, loop_line) if loop_block else False
        main_clear = (
            not _is_occupied(merge_block, main_line) if merge_block else False
        )

        # Pattern: Loop_Starter_UP_ST_A1 -> station suffix ST_A1
        station_suffix = "_".join(sid.split("_")[3:])
        starter_aspect = signals.get(f"Starter_{direction}_{station_suffix}", "red")

        if not train_in_loop or not main_clear or starter_aspect == "red":
            signals[sid] = "red"
        else:
            signals[sid] = starter_aspect

    return {
        "station_id": yard["station_id"],
        "zones": zones,
        "signals": signals,
        "trains": list(_live_trains_for_station(station)),
    }
import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from backend.engine.train_movement import advance_train
from backend.services.decision_state import active_decisions

BLOCK_LENGTH_KM = 4.0
TIME_SCALE = 0.5  # real seconds -> sim minutes (loop mode only)

# Speed caps applied when the next signal ahead is restrictive. A red signal
# stops the train outright (see _advance); yellow aspects allow movement at
# caution speed only.
ASPECT_SPEED_CAPS = {
    "red": 0,
    "single_yellow": 30,
    "double_yellow": 50,
}

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
YARDS_DIR = CONFIG_DIR / "yards"
TIMETABLES_DIR = CONFIG_DIR / "timetables"


@dataclass
class SimStop:
    block_id: str
    dwell_min: float


@dataclass
class SimTrain:
    train_id: str
    block_id: str
    line_id: str
    position: float  # 0.0 = start of block, 1.0 = clear
    speed_kmph: int
    train_type: str = "PASSENGER"
    stops: list[SimStop] = field(default_factory=list)
    _dwelled: set[str] = field(default_factory=set)
    _dwell_remaining: float = 0.0
    # Station whose loop line this train is routed into when it reaches the
    # station's station block (e.g. ST_A1_BC). The train runs on the loop line
    # for that block and rejoins the main line at the next main-line block.
    loop_station: str | None = None
    loop_taken: bool = False


def _hhmm_to_minutes(t: str) -> int:
    """Convert 'HH:MM' to minutes since midnight."""
    h, m = t.split(":")
    return int(h) * 60 + int(m)


class SectionSim:
    """In-memory live section driven by a JSON timetable.

    Supports two modes controlled by the timetable's ``mode`` field:

    **loop** (default):
        Trains spawn when the sim clock reaches their entry_min.  The
        schedule loops so the map stays live indefinitely.

    **realtime**:
        The sim clock is wall-clock time (system time).  Trains are
        scheduled by HH:MM and enter the line at that time of day.
        On startup, trains whose schedule time has already passed *but
        whose travel would not yet be complete* are placed partway along
        the line so the map is populated immediately.
    """

    def __init__(
        self,
        line_config: str = "sections.json",
        timetable_id: str = "realtime_timetable",
    ):
        line_cfg = json.loads(
            (CONFIG_DIR / line_config).read_text(encoding="utf-8")
        )
        self.line_order: list[str] = line_cfg["line_order"]
        self.line_id = line_cfg.get("line_id", "PROTO_LINE")
        self.line_name = line_cfg.get("line_name", "Prototype line")
        self.sections: list[dict] = line_cfg.get("sections", [])

        yards = [
            json.loads((YARDS_DIR / f"{sid}.json").read_text(encoding="utf-8"))
            for sid in self.line_order
        ]

        self.lines: dict[str, dict] = {}
        for yard in yards:
            for l in yard["lines"]:
                if l["id"] not in self.lines:
                    self.lines[l["id"]] = {"direction": l.get("direction", "UP")}

        self.blocks: dict[str, dict] = {}
        self._block_station: dict[str, str] = {}
        for station_id, yard in zip(self.line_order, yards):
            for b in yard["blocks"]:
                self.blocks[b["id"]] = {
                    "lines": {s["line"]: (s["from_x"], s["to_x"]) for s in b["lines"]},
                    "next_blocks": b.get("next_blocks", []),
                }
                self._block_station[b["id"]] = station_id

        self.sequence: dict[str, list[str]] = {}
        for line_id in self.lines:
            self.sequence[line_id] = self._build_sequence(line_id)
        # Progress coordinates must increase in the direction of travel, so
        # DN lines use the reversed traversal order rather than sequence order.
        self._traversal_index: dict[str, dict[str, int]] = {
            line_id: {
                block_id: i for i, block_id in enumerate(self._traversal(line_id))
            }
            for line_id in self.lines
        }

        # Signals loaded from all station yards, positioned as a progress
        # coordinate along each line's traversal order (one coordinate per
        # block, increasing in the direction of travel).
        self.signals: dict[str, dict] = self._build_signals(yards)
        self._signals_by_line: dict[str, list[dict]] = {}
        for sig in self.signals.values():
            self._signals_by_line.setdefault(sig["line_id"], []).append(sig)
        for sigs in self._signals_by_line.values():
            sigs.sort(key=lambda s: s["progress"])

        timetable = json.loads(
            (TIMETABLES_DIR / f"{timetable_id}.json").read_text(encoding="utf-8")
        )
        self.mode: str = timetable.get("mode", "loop")

        if self.mode == "realtime":
            self.schedule = sorted(
                timetable["schedule"],
                key=lambda e: _hhmm_to_minutes(e["scheduled_time"]),
            )
            self._schedule_minutes: dict[int, list[dict]] = {}
            for entry in self.schedule:
                sm = _hhmm_to_minutes(entry["scheduled_time"])
                self._schedule_minutes.setdefault(sm, []).append(entry)
            self._scheduled_minute_set = sorted(self._schedule_minutes.keys())
        else:
            self.schedule = sorted(
                timetable["schedule"], key=lambda e: e["entry_min"]
            )

        for entry in self.schedule:
            entry["_spawned"] = False

        self.trains: list[SimTrain] = []
        self._elapsed_min = 0.0
        self._last_tick = time.monotonic()
        self._completed_trains = 0

        # Realtime: back-fill trains already on the line at startup
        if self.mode == "realtime":
            self._realtime_init()

    # ---------- geometry ----------

    def _build_sequence(self, line_id: str) -> list[str]:
        blocks_with_line = [
            bid for bid, blk in self.blocks.items() if line_id in blk["lines"]
        ]
        by_station: dict[str, list[str]] = {sid: [] for sid in self.line_order}
        for bid in blocks_with_line:
            by_station[self._block_station[bid]].append(bid)

        seq: list[str] = []
        for sid in self.line_order:
            ordered = sorted(
                by_station[sid],
                key=lambda b: self.blocks[b]["lines"][line_id][0],
            )
            seq.extend(ordered)
        return seq

    def _traversal(self, line_id: str) -> list[str]:
        seq = self.sequence.get(line_id, [])
        direction = self.lines.get(line_id, {}).get("direction")
        # Loop lines are stored with direction COMMON, but DN_LOOP runs in the
        # DN direction (high x -> low x) just like DN_MAIN.
        if direction == "DN" or line_id.startswith("DN_"):
            return list(reversed(seq))
        return seq

    def _traversal_len(self, line_id: str) -> int:
        return len(self._traversal(line_id))

    def _next_block(self, train: SimTrain) -> str | None:
        return self._next_block_after(train.line_id, train.block_id)

    def _next_block_after(self, line_id: str, block_id: str) -> str | None:
        seq = self._traversal(line_id)
        try:
            i = seq.index(block_id)
        except ValueError:
            return None
        return seq[i + 1] if i + 1 < len(seq) else None

    # ---------- loop routing ----------

    @staticmethod
    def _is_loop_line(line_id: str) -> bool:
        return line_id.endswith("_LOOP")

    @staticmethod
    def _main_line_for_loop(loop_line: str) -> str:
        return f"{loop_line.split('_', 1)[0]}_MAIN"

    def _loop_line_for(self, main_line: str, station_id: str) -> str | None:
        direction = main_line.split("_", 1)[0]
        loop_line = f"{direction}_LOOP"
        if loop_line not in self.lines:
            return None
        if any(
            loop_line in blk["lines"]
            for bid, blk in self.blocks.items()
            if self._block_station.get(bid) == station_id
        ):
            return loop_line
        return None

    def _loop_block(self, station_id: str, loop_line: str) -> str | None:
        for bid, blk in self.blocks.items():
            if self._block_station.get(bid) == station_id and loop_line in blk["lines"]:
                return bid
        return None

    def _next_route(self, train: SimTrain) -> tuple[str, str] | None:
        """Return ``(next_block_id, next_line_id)`` for the train.

        On a loop line the train stays local to its station: it traverses the
        station's loop block and rejoins the main line at the next main-line
        block after that station block. On main lines the next block is the
        normal traversal successor, except a train scheduled to take a loop is
        switched onto the loop line for its loop station's station block.
        """
        if self._is_loop_line(train.line_id):
            main_line = self._main_line_for_loop(train.line_id)
            seq = self._traversal(main_line)
            if train.block_id not in seq:
                return None
            i = seq.index(train.block_id)
            if i + 1 >= len(seq):
                return None
            return seq[i + 1], main_line

        next_block = self._next_block_after(train.line_id, train.block_id)
        if next_block is None:
            return None
        if train.loop_station and not train.loop_taken:
            station = self._block_station.get(next_block)
            if station == train.loop_station:
                loop_line = self._loop_line_for(train.line_id, station)
                loop_block = (
                    self._loop_block(station, loop_line) if loop_line else None
                )
                # The loop shares the station block id (e.g. ST_A1_BC) with
                # the main line; switch lines for that block.
                if loop_line and loop_block == next_block:
                    return loop_block, loop_line
        return next_block, train.line_id

    # ---------- signals ----------

    def _build_signals(self, yards: list[dict]) -> dict[str, dict]:
        signals: dict[str, dict] = {}
        for station_id, yard in zip(self.line_order, yards):
            for sig in yard.get("signals", []):
                line_id = sig.get("line", sig.get("line_id"))
                at_x = sig.get("at_x")
                if line_id not in self.sequence or at_x is None:
                    continue
                progress = self._line_progress_for_point(yard, line_id, at_x)
                if progress is None:
                    continue
                sid = sig["id"]
                if "Loop" in sid:
                    role = "loop"
                elif "Outer_Warner" in sid:
                    role = "distant"
                else:
                    role = "stop"

                loop_meta: dict = {}
                if role == "loop":
                    loop_meta = self._loop_signal_metadata(yard, line_id, sid)

                is_boundary = abs(progress - round(progress)) < 1e-6
                if is_boundary:
                    block_idx = int(round(progress))
                    local_frac = 0.0
                    protected_idx = block_idx
                else:
                    block_idx = int(math.floor(progress))
                    local_frac = progress - block_idx
                    # Home/Starter sit on a block boundary. Advance Starter is
                    # inside the station's last block but protects the block
                    # after it, so the first whole block at/after the signal is
                    # its protected block.
                    protected_idx = int(math.ceil(progress - 1e-9))

                signals[sid] = {
                    "id": sid,
                    "station_id": station_id,
                    "line_id": line_id,
                    "at_x": at_x,
                    "progress": progress,
                    "role": role,
                    "block_idx": block_idx,
                    "local_frac": local_frac,
                    "protected_idx": protected_idx,
                    **loop_meta,
                }
        return signals

    @staticmethod
    def _yard_block_at(yard: dict, line_id: str, x: float) -> str | None:
        for block in yard.get("blocks", []):
            for span in block.get("lines", []):
                if (
                    span["line"] == line_id
                    and span["from_x"] <= x <= span["to_x"]
                    and span["to_x"] > span["from_x"]
                ):
                    return block["id"]
        return None

    def _loop_signal_metadata(
        self, yard: dict, loop_line: str, sig_id: str
    ) -> dict:
        """Resolve the station-local blocks a loop departure signal controls.

        A loop signal is local to one station: it clears when a train is in
        that station's loop block and the main-line block the loop merges into
        is clear (its aspect then mirrors the main-line Starter).
        """
        direction = "UP" if loop_line.startswith("UP") else "DN"
        main_line = self._main_line_for_loop(loop_line)
        loop_block = next(
            (
                block["id"]
                for block in yard.get("blocks", [])
                for span in block.get("lines", [])
                if span["line"] == loop_line
            ),
            None,
        )

        def loop_end(t: dict) -> float:
            return t["from_x"] if t["from_line"] == loop_line else t["to_x"]

        def main_end(t: dict) -> float:
            return t["to_x"] if t["to_line"] == main_line else t["from_x"]

        loop_turnouts = [
            t
            for t in yard.get("turnouts", [])
            if loop_line in (t["from_line"], t["to_line"])
            and main_line in (t["from_line"], t["to_line"])
        ]
        merge_block = None
        if loop_turnouts:
            pick = max if direction == "UP" else min
            exit_turnout = pick(loop_turnouts, key=loop_end)
            merge_x = main_end(exit_turnout)
            probe_x = merge_x + 1 if direction == "UP" else merge_x - 1
            merge_block = self._yard_block_at(yard, main_line, probe_x)

        suffix = "_".join(sig_id.split("_")[3:])
        return {
            "main_line": main_line,
            "loop_block": loop_block,
            "merge_block": merge_block,
            "main_starter": f"Starter_{direction}_{suffix}",
        }

    def _line_progress_for_point(
        self, yard: dict, line_id: str, x: float
    ) -> float | None:
        direction = self.lines.get(line_id, {}).get("direction", "UP")
        index = self._traversal_index.get(line_id, {})
        for block in yard.get("blocks", []):
            block_idx = index.get(block["id"])
            if block_idx is None:
                continue
            for span in block.get("lines", []):
                if span["line"] != line_id:
                    continue
                fx, tx = span["from_x"], span["to_x"]
                if fx <= x <= tx and tx > fx:
                    is_dn = direction == "DN" or line_id.startswith("DN_")
                    frac = (tx - x) / (tx - fx) if is_dn else (x - fx) / (tx - fx)
                    return block_idx + frac
        return None

    def train_progress(self, train: SimTrain) -> float | None:
        """Position of a train along its line traversal, in block units.

        Position 0.0 of block index ``i`` maps to ``i``; position 1.0 stays
        just inside the block (``i + 1 - eps``) so a train waiting at a
        boundary is not treated as occupying the next block.
        """
        index = self._traversal_index.get(train.line_id, {})
        block_idx = index.get(train.block_id)
        if block_idx is None:
            return None
        pos = min(max(train.position, 0.0), 1.0 - 1e-6)
        return block_idx + pos

    def _block_at_index(self, line_id: str, index: int) -> str | None:
        seq = self._traversal(line_id)
        if 0 <= index < len(seq):
            return seq[index]
        return None

    def _signal_aspect(self, info: dict) -> str:
        line_id = info["line_id"]
        if info["role"] == "loop":
            # Loop departure is station-local: clear only when a train is in
            # this station's loop block and the main-line merge block is clear;
            # otherwise mirror the main-line Starter (red if it is red).
            loop_block = info.get("loop_block")
            merge_block = info.get("merge_block")
            if not loop_block or not merge_block:
                return "red"
            train_in_loop = any(
                t.line_id == line_id and t.block_id == loop_block
                for t in self.trains
            )
            merge_occupied = any(
                t.line_id == info["main_line"] and t.block_id == merge_block
                for t in self.trains
            )
            starter = self.signals.get(info.get("main_starter", ""))
            starter_aspect = self._signal_aspect(starter) if starter else "red"
            if not train_in_loop or merge_occupied or starter_aspect == "red":
                return "red"
            return starter_aspect

        seq = self._traversal(line_id)
        line_trains = [t for t in self.trains if t.line_id == line_id]

        def block_occupied(index: int) -> bool:
            block_id = self._block_at_index(line_id, index)
            return block_id is not None and any(
                t.block_id == block_id for t in line_trains
            )

        if info["role"] == "distant":
            # Outer Warner is a distant signal inside its block: first look at
            # the remaining stretch of the present block ahead of the signal,
            # then at the next two whole blocks.
            block_idx = info["block_idx"]
            block_id = self._block_at_index(line_id, block_idx)
            local_frac = info["local_frac"]
            if block_id is not None and any(
                t.block_id == block_id and t.position > local_frac + 1e-9
                for t in line_trains
            ):
                return "red"
            if block_occupied(block_idx + 1):
                return "single_yellow"
            if block_occupied(block_idx + 2):
                return "double_yellow"
            return "green"

        # Stop signals (Home, Starter, Advance Starter): red when the first
        # block they protect is occupied. Interior stop signals (Advance
        # Starter inside the last block) are also red while a train is ahead
        # of them in the tail of that same block.
        protected = info["protected_idx"]
        if block_occupied(protected):
            return "red"
        if info["local_frac"] > 1e-9:
            block_id = self._block_at_index(line_id, info["block_idx"])
            local_frac = info["local_frac"]
            if block_id is not None and any(
                t.block_id == block_id and t.position > local_frac + 1e-9
                for t in line_trains
            ):
                return "red"
        if block_occupied(protected + 1):
            return "single_yellow"
        if block_occupied(protected + 2):
            return "double_yellow"
        return "green"

    def signal_aspects(self) -> dict[str, str]:
        return {sid: self._signal_aspect(info) for sid, info in self.signals.items()}

    def _next_signal_ahead(self, train: SimTrain) -> dict | None:
        progress = self.train_progress(train)
        if progress is None:
            return None
        for sig in self._signals_by_line.get(train.line_id, []):
            if sig["progress"] > progress + 1e-9:
                return sig
        return None

    def train_signal_status(
        self, train: SimTrain, aspects: dict[str, str] | None = None
    ) -> tuple[str, bool]:
        """Return ``(aspect of next signal, held)``.

        A red aspect means the train is held immediately: it has no authority
        to move past its current position until the signal clears. Yellow
        aspects allow movement but ``_advance`` caps the speed.
        """
        sig = self._next_signal_ahead(train)
        if sig is None:
            return "green", False
        if aspects is None:
            aspects = self.signal_aspects()
        aspect = aspects.get(sig["id"], "green")
        # A train routed into a loop needs the loop block (and the shared
        # station throat on its current main line) clear before it can pass
        # its Home signal. The main-line Home aspect only looks at main-line
        # occupancy, so enforce the loop target here per train.
        route = self._next_route(train)
        if route is not None and sig.get("role") == "stop":
            next_block, next_line = route
            if (
                self._is_loop_line(next_line)
                and next_line != train.line_id
                and (
                    not self._is_block_free(next_block, next_line)
                    or not self._is_block_free(next_block, train.line_id)
                )
            ):
                aspect = "red"
        return aspect, aspect == "red"

    # ---------- occupancy ----------

    def _occupied(self, block_id: str, line_id: str) -> bool:
        return any(
            t.block_id == block_id and t.line_id == line_id for t in self.trains
        )

    def _is_block_free(self, block_id: str, line_id: str) -> bool:
        return not self._occupied(block_id, line_id)

    def occupied_lines(self) -> set[str]:
        return {f"{t.block_id}|{t.line_id}" for t in self.trains}

    # ---------- wall-clock helpers ----------

    @staticmethod
    def _wall_minutes() -> int:
        """Current time as minutes since midnight (local)."""
        now = datetime.now()  # noqa: DTZ005 — local wall-clock, no tz needed
        return now.hour * 60 + now.minute

    def _travel_minutes(self, entry: dict) -> float:
        """Estimated total travel time in sim-minutes for an entry."""
        speed = entry.get("speed_kmph", 90)
        total_blocks = self._traversal_len(entry["line_id"])
        if speed <= 0:
            return float("inf")
        return (total_blocks * BLOCK_LENGTH_KM / speed) * 60

    # ---------- realtime init ----------

    def _realtime_init(self):
        """On startup, spawn trains that should already be on the line.

        For each scheduled entry whose time has passed, if the current
        wall-clock time is still within the train's travel window, place
        it partway along its route proportional to how much time has
        elapsed since its scheduled departure."""
        now_min = self._wall_minutes()
        for entry in self.schedule:
            sched_min = _hhmm_to_minutes(entry["scheduled_time"])
            delay = entry.get("delay_min", 0)
            effective_min = sched_min + delay

            # Skip future trains — they'll spawn via _spawn_due
            if effective_min > now_min:
                continue

            # Skip trains that have already completed their journey. Mark
            # them spawned so _spawn_due_realtime does not resurrect stale
            # entries from earlier in the day.
            travel = self._travel_minutes(entry)
            if now_min > effective_min + travel + 5:
                entry["_spawned"] = True
                continue

            # Skip if already spawned
            if any(t.train_id == entry["train_id"] for t in self.trains):
                continue

            # Calculate how far along the route the train should be
            elapsed = now_min - effective_min
            total_blocks = self._traversal_len(entry["line_id"])
            blocks_per_min = entry.get("speed_kmph", 90) / (BLOCK_LENGTH_KM * 60)
            blocks_advanced = int(elapsed * blocks_per_min)
            blocks_advanced = min(blocks_advanced, total_blocks - 1)

            seq = self._traversal(entry["line_id"])
            head = seq[blocks_advanced] if blocks_advanced < len(seq) else seq[-1]

            line_id = entry["line_id"]
            loop_station = entry.get("loop_station")
            loop_taken = False
            if loop_station:
                loop_line = self._loop_line_for(line_id, loop_station)
                loop_block = (
                    self._loop_block(loop_station, loop_line) if loop_line else None
                )
                if loop_line and loop_block in seq:
                    loop_idx = seq.index(loop_block)
                    if blocks_advanced > loop_idx:
                        # The train has already passed its loop station.
                        loop_station = None
                    elif blocks_advanced == loop_idx:
                        # Caught by the back-fill while traversing the loop.
                        head, line_id = loop_block, loop_line
                        loop_taken = True
                else:
                    loop_station = None

            # Never place two trains in the same block on the same line. A
            # train placed in a loop also shares the station throat block.
            if not self._is_block_free(head, line_id) or (
                line_id != entry["line_id"]
                and not self._is_block_free(head, entry["line_id"])
            ):
                entry["_spawned"] = True
                continue

            entry["_spawned"] = True
            self.trains.append(
                SimTrain(
                    train_id=entry["train_id"],
                    block_id=head,
                    line_id=line_id,
                    position=0.0,
                    speed_kmph=entry["speed_kmph"],
                    train_type=entry.get("train_type", "PASSENGER"),
                    stops=[
                        SimStop(s["block_id"], s["dwell_min"])
                        for s in entry.get("stops", [])
                    ],
                    loop_station=loop_station,
                    loop_taken=loop_taken,
                )
            )

    # ---------- scheduling ----------

    def _spawn_due(self):
        if self.mode == "realtime":
            self._spawn_due_realtime()
        else:
            self._spawn_due_loop()

    def _spawn_due_realtime(self):
        now_min = self._wall_minutes()
        for entry in self.schedule:
            if entry["_spawned"]:
                continue
            sched_min = _hhmm_to_minutes(entry["scheduled_time"])
            delay = entry.get("delay_min", 0)
            if now_min < sched_min + delay:
                continue
            seq = self._traversal(entry["line_id"])
            if not seq:
                entry["_spawned"] = True
                continue
            if any(t.train_id == entry["train_id"] for t in self.trains):
                entry["_spawned"] = True
                continue
            head = seq[0]
            if self._occupied(head, entry["line_id"]):
                continue
            loop_station = entry.get("loop_station")
            if loop_station and not self._loop_line_for(entry["line_id"], loop_station):
                loop_station = None
            entry["_spawned"] = True
            self.trains.append(
                SimTrain(
                    train_id=entry["train_id"],
                    block_id=head,
                    line_id=entry["line_id"],
                    position=0.0,
                    speed_kmph=entry["speed_kmph"],
                    train_type=entry.get("train_type", "PASSENGER"),
                    stops=[
                        SimStop(s["block_id"], s["dwell_min"])
                        for s in entry.get("stops", [])
                    ],
                    loop_station=loop_station,
                )
            )

    def _spawn_due_loop(self):
        for entry in self.schedule:
            if entry["_spawned"]:
                continue
            due_min = entry["entry_min"] + entry.get("delay_min", 0)
            if self._elapsed_min < due_min:
                continue
            seq = self._traversal(entry["line_id"])
            if not seq:
                entry["_spawned"] = True
                continue
            if any(t.train_id == entry["train_id"] for t in self.trains):
                entry["_spawned"] = True
                continue
            head = seq[0]
            if self._occupied(head, entry["line_id"]):
                continue
            loop_station = entry.get("loop_station")
            if loop_station and not self._loop_line_for(entry["line_id"], loop_station):
                loop_station = None
            entry["_spawned"] = True
            self.trains.append(
                SimTrain(
                    train_id=entry["train_id"],
                    block_id=head,
                    line_id=entry["line_id"],
                    position=0.0,
                    speed_kmph=entry["speed_kmph"],
                    train_type=entry.get("train_type", "PASSENGER"),
                    stops=[
                        SimStop(s["block_id"], s["dwell_min"])
                        for s in entry.get("stops", [])
                    ],
                    loop_station=loop_station,
                )
            )

    def _loop_reset(self):
        if self.mode == "loop" and not self.trains and all(
            e["_spawned"] for e in self.schedule
        ):
            self._elapsed_min = 0.0
            self._completed_trains = 0
            for entry in self.schedule:
                entry["_spawned"] = False

    # ---------- decision steering ----------

    def _decision_map(self) -> dict[str, dict]:
        return {d["train_id"]: d for d in active_decisions()}

    def _seed_from_decisions(self, decisions: dict[str, dict]):
        for decision in decisions.values():
            train_id = decision["train_id"]
            if any(t.train_id == train_id for t in self.trains):
                continue
            block_id = decision["block_id"]
            line_id = decision["line_id"]
            if block_id not in self.blocks:
                continue
            if line_id not in self.lines:
                continue
            seq = self._traversal(line_id)
            if not seq:
                continue
            if not self._is_block_free(block_id, line_id):
                continue
            speed = decision.get("max_speed") or 90
            loop_station = decision.get("loop_station")
            if loop_station and not self._loop_line_for(line_id, loop_station):
                loop_station = None
            self.trains.append(
                SimTrain(
                    train_id=train_id,
                    block_id=block_id,
                    line_id=line_id,
                    position=0.0,
                    speed_kmph=speed,
                    loop_station=loop_station,
                    loop_taken=self._is_loop_line(line_id),
                )
            )

    def train_type(self, train_id: str) -> str:
        for t in self.trains:
            if t.train_id == train_id:
                return t.train_type
        return "PASSENGER"

    # ---------- advancement ----------

    def _advance(self, delta_min: float):
        self._elapsed_min += delta_min
        self._spawn_due()
        decisions = self._decision_map()
        self._seed_from_decisions(decisions)
        aspects = self.signal_aspects()

        for train in list(self.trains):
            decision = decisions.get(train.train_id)

            if decision and not decision["allow_movement"]:
                train.position = min(train.position, 1.0)
                continue

            if train._dwell_remaining > 0:
                train._dwell_remaining -= delta_min
                if train._dwell_remaining <= 0:
                    train._dwell_remaining = 0.0
                continue

            if train.speed_kmph <= 0:
                continue
            effective_speed = train.speed_kmph
            if decision and decision.get("max_speed"):
                effective_speed = min(train.speed_kmph, decision["max_speed"])

            # Obey the next signal ahead: a red aspect holds the train where
            # it is (no movement past the signal); yellow aspects allow
            # movement only at the capped caution speed.
            aspect, _held = self.train_signal_status(train, aspects)
            if aspect == "red":
                continue
            if aspect in ASPECT_SPEED_CAPS:
                effective_speed = min(
                    effective_speed, ASPECT_SPEED_CAPS[aspect]
                )

            saved_speed = train.speed_kmph
            train.speed_kmph = effective_speed
            advance_train(train, delta_min, BLOCK_LENGTH_KM)
            train.speed_kmph = saved_speed

            if train.position < 1.0:
                continue

            train.position = 1.0

            for stop in train.stops:
                if stop.block_id == train.block_id and stop.block_id not in train._dwelled:
                    train._dwelled.add(stop.block_id)
                    train._dwell_remaining = stop.dwell_min
                    break
            if train._dwell_remaining > 0:
                continue

            route = self._next_route(train)
            if route is None:
                self.trains.remove(train)
                self._completed_trains += 1
                continue
            next_block, next_line = route
            entering_loop = (
                self._is_loop_line(next_line) and next_line != train.line_id
            )
            if entering_loop:
                # Entering a loop uses the station throat on the main line as
                # well as the loop block, so both must be clear.
                target_free = self._is_block_free(
                    next_block, next_line
                ) and self._is_block_free(next_block, train.line_id)
            else:
                target_free = self._is_block_free(next_block, next_line)
            if target_free:
                if entering_loop:
                    train.loop_taken = True
                train.block_id = next_block
                train.line_id = next_line
                train.position = 0.0

        self._loop_reset()

    def tick(self):
        now = time.monotonic()
        delta_sec = now - self._last_tick
        self._last_tick = now
        if delta_sec > 0:
            self._advance(delta_sec * TIME_SCALE)


section_sim = SectionSim()

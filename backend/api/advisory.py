from types import SimpleNamespace
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.ai.conflict_detector import detect_conflicts
from backend.api.permissions import (
    ControllerSection,
    assert_decision_allowed,
    get_controller_section,
)
from backend.domain.trains import TrainType, build_train_profile
from backend.ml.delay_predictor import DelayPredictor
from backend.ml.feature_builder import build_delay_features
from backend.services.decision_service import (
    Gradient,
    SectionDecisionRequest,
    SectionDecisionResponse,
    SystemContext,
    make_decision,
)
from backend.services.decision_service import (
    TrainRequest as DecisionTrainRequest,
)
from backend.services.decision_state import record_action
from backend.services.section_sim import section_sim

router = APIRouter()

predictor = DelayPredictor()


class DelayPrediction(BaseModel):
    train_id: str
    train_type: str
    predicted_delay_min: float


class Advisory(BaseModel):
    id: str
    title: str
    priority: str
    location: str
    duration: str
    description: str
    affected_trains: list[str]
    strategies: list[str]
    section_id: str | None = None
    section_name: str | None = None


class AdvisoryResponse(BaseModel):
    advisories: list[Advisory]


STRATEGY_LABELS = {
    "PRIORITY_ORDER": "Apply Priority Ordering",
    "HOLD_LOWER_PRIORITY": "Hold Lower-Priority Train",
    "HOLD_LOW_PRIORITY": "Hold Low-Priority Train",
    "AVOID_STOP": "Avoid Stopping on Gradient",
    "PRIORITY_PASS": "Give Priority Pass",
    "PASS_HIGH_PRIORITY": "Pass High-Priority Train",
}

# Mock gradient profile per block id (preserved from the single-section demo,
# applied per station so the line coverage stays uniform). Keyed by the
# per-station middle block; other blocks are gradient-flat.
_GRADIENTS = {
    "AB": {"value": 150, "direction": "UP"},
    "BC": {"value": 300, "direction": "UP"},
    "CD": {"value": 400, "direction": "DOWN"},
}


def _gradient_for(block_id: str) -> dict | None:
    """Map a live block id (e.g. ST_B1_BC) to its gradient metadata."""
    for suffix, meta in _GRADIENTS.items():
        if block_id.endswith(f"_{suffix}"):
            return meta
    return None


def _live_roster() -> list[dict]:
    """Live trains on the line as advisory roster entries (block/line/speed)."""
    return [
        {
            "train_id": t.train_id,
            "train_type": t.train_type,
            "sectional_speed": t.speed_kmph,
            "block_id": t.block_id,
            "line_id": t.line_id,
        }
        for t in section_sim.trains
    ]


def _section_of(block_id: str) -> dict | None:
    """Controller territory owning the block (via station -> sections.json)."""
    station = section_sim._block_station.get(block_id)
    if not station:
        return None
    for sec in section_sim.sections:
        if station in sec["stations"]:
            return sec
    return None


@router.get("/predict-delay", response_model=DelayPrediction)
def predict_delay(
    train_id: str = "T",
    train_type: str = "PASSENGER",
    sectional_speed: int = 100,
    gradient_value: int | None = None,
    condition: str | None = None,
):
    profile = build_train_profile(
        train_id=train_id,
        train_type=TrainType[train_type],
        max_speed=sectional_speed,
    )
    gradient = (
        SimpleNamespace(value=gradient_value) if gradient_value is not None else None
    )
    features = build_delay_features(profile, gradient, condition=condition)
    delay = predictor.predict(features)
    return DelayPrediction(
        train_id=train_id,
        train_type=train_type,
        predicted_delay_min=round(delay, 1),
    )


@router.get("/advisory", response_model=AdvisoryResponse)
def get_advisories(
    section: Annotated[ControllerSection, Depends(get_controller_section)],
):
    advisories = _build_advisories()
    scoped = [a for a in advisories if a.section_id == section.section_id]
    return AdvisoryResponse(advisories=scoped)


def _build_advisories() -> list[Advisory]:
    section_sim.tick()  # advance the line sim so the roster reflects live trains
    roster = _live_roster()
    if not roster:
        return []

    # Only compare trains currently inside the same section. Once a train
    # passes through a section it leaves that section's roster, so any
    # advisory referencing it disappears from that controller's feed.
    sections_in_play: list[tuple[dict, list[dict]]] = []
    by_section: dict[str, list[dict]] = {}
    for entry in roster:
        section = _section_of(entry["block_id"])
        if not section:
            continue
        sec_id = section["section_id"]
        if sec_id not in by_section:
            by_section[sec_id] = []
            sections_in_play.append((section, by_section[sec_id]))
        by_section[sec_id].append(entry)

    advisories: list[Advisory] = []
    for section, entries in sections_in_play:
        profiles = []
        intended_blocks = {}
        gradients = {}

        for entry in entries:
            profile = build_train_profile(
                train_id=entry["train_id"],
                train_type=TrainType[entry["train_type"]],
                max_speed=entry["sectional_speed"],
            )
            profiles.append(profile)
            intended_blocks[entry["train_id"]] = entry["block_id"]
            gradient = _gradient_for(entry["block_id"])
            if gradient:
                gradients[entry["block_id"]] = gradient

        conflicts = detect_conflicts(
            train_profiles=profiles,
            intended_blocks=intended_blocks,
            gradients=gradients,
        )

        section_id = section["section_id"]
        section_name = f"{section['name']} ({section['controller_id']})"
        for conflict in conflicts:
            primary = conflict.affected_trains[0]
            block = intended_blocks.get(primary, "")

            gradient_meta = _gradient_for(block)
            delay = predict_delay(
                train_id=primary,
                train_type=_train_type_of(profiles, primary),
                sectional_speed=_speed_of(profiles, primary),
                gradient_value=(gradient_meta.get("value") if gradient_meta else None),
            ).predicted_delay_min

            title = STRATEGY_LABELS.get(
                conflict.suggested_strategies[0]
                if conflict.suggested_strategies
                else "",
                conflict.conflict_type.value,
            )
            location = ", ".join(
                dict.fromkeys(
                    intended_blocks.get(t, block) for t in conflict.affected_trains
                )
            )
            description = (
                f"{conflict.description} (trains: {', '.join(conflict.affected_trains)}). "
                f"Recommended: {', '.join(conflict.suggested_strategies) or 'monitor'}."
            )

            advisories.append(
                Advisory(
                    id=f"advisory-{len(advisories) + 1}",
                    title=title,
                    priority=conflict.risk_level.value,
                    location=location,
                    duration=f"≈ {delay:.0f} mins predicted delay"
                    if delay > 0
                    else "Ongoing",
                    description=description,
                    affected_trains=conflict.affected_trains,
                    strategies=conflict.suggested_strategies,
                    section_id=section_id,
                    section_name=section_name,
                )
            )

    return advisories


def _train_type_of(profiles, train_id: str) -> str:
    for p in profiles:
        if p.train_id == train_id:
            return p.train_type.name
    return "PASSENGER"


def _speed_of(profiles, train_id: str) -> int:
    for p in profiles:
        if p.train_id == train_id:
            return p.max_permissible_speed
    return 100


# ---------- apply / dismiss ----------


class AdvisoryActionRequest(BaseModel):
    advisory_id: str
    action: str  # "accept" | "dismiss"


class AdvisoryActionResponse(BaseModel):
    advisory_id: str
    action: str
    applied: bool
    decision: SectionDecisionResponse | None = None


_PASS_OR_HOLD_STRATEGIES = {
    "HOLD_LOWER_PRIORITY",
    "HOLD_LOW_PRIORITY",
    "PRIORITY_PASS",
    "PASS_HIGH_PRIORITY",
}


def _roster_map() -> dict[str, dict]:
    return {e["train_id"]: e for e in _live_roster()}


def _train_priority(train_id: str) -> int:
    roster = _roster_map()
    entry = roster.get(train_id)
    if not entry:
        return 99
    profile = build_train_profile(
        train_id=entry["train_id"],
        train_type=TrainType[entry["train_type"]],
        max_speed=entry["sectional_speed"],
    )
    return profile.priority


def _next_block_id(block_id: str, line_id: str) -> str | None:
    return section_sim._next_block_after(line_id, block_id)


def _build_apply_request(advisory: Advisory) -> SectionDecisionRequest:
    roster = _roster_map()
    entries = {tid: roster[tid] for tid in advisory.affected_trains if tid in roster}
    if not entries:
        raise HTTPException(
            status_code=409, detail="Affected trains are no longer on the line"
        )
    strategies = set(advisory.strategies)

    signals = {tid: "GREEN" for tid in entries}
    # Only multi-train advisories (block contention / crossing conflicts)
    # legitimately hold a train. AVOID_STOP / PRIORITY_PASS on a lone goods
    # train mean "keep it rolling", not "hold it".
    if len(entries) > 1 and strategies & _PASS_OR_HOLD_STRATEGIES:
        lowest = max(entries, key=lambda tid: _train_priority(tid))
        signals[lowest] = "RED"

    trains = []
    for tid, entry in entries.items():
        gradient = None
        g = _gradient_for(entry["block_id"])
        if g:
            gradient = Gradient(value=g["value"], direction=g["direction"])
        trains.append(
            DecisionTrainRequest(
                train_id=tid,
                train_type=entry["train_type"],
                block_id=entry["block_id"],
                line_id=entry["line_id"],
                next_block_id=_next_block_id(entry["block_id"], entry["line_id"]),
                signal_state=signals[tid],
                sectional_speed=entry["sectional_speed"],
                scheduled_time=1000,
                current_time=1000,
                gradient=gradient,
                condition=None,
                has_written_authority=False,
            )
        )

    return SectionDecisionRequest(
        trains=trains,
        context=SystemContext(
            occupied_lines=[],
            occupied_turnouts=[],
            fouling_segments=[],
            disaster_active=False,
        ),
    )


@router.post("/advisory/apply", response_model=AdvisoryActionResponse)
def apply_advisory(
    payload: AdvisoryActionRequest,
    section: Annotated[ControllerSection, Depends(get_controller_section)],
):
    advisories = {a.id: a for a in _build_advisories()}
    advisory = advisories.get(payload.advisory_id)
    if not advisory:
        raise HTTPException(status_code=404, detail=f"Unknown advisory '{payload.advisory_id}'")

    if advisory.section_id != section.section_id:
        raise HTTPException(
            status_code=403,
            detail="Advisory belongs to a different section",
        )

    if payload.action == "dismiss":
        record_action("advisory_dismiss", {"advisory_id": advisory.id})
        return AdvisoryActionResponse(
            advisory_id=advisory.id,
            action="dismiss",
            applied=True,
        )

    if payload.action != "accept":
        raise HTTPException(status_code=422, detail="action must be 'accept' or 'dismiss'")

    request = _build_apply_request(advisory)
    assert_decision_allowed(request, section)
    decision = make_decision(request)
    record_action(
        "advisory_accept",
        {
            "advisory_id": advisory.id,
            "trains": [d.train_id for d in decision.decisions],
        },
    )
    return AdvisoryActionResponse(
        advisory_id=advisory.id,
        action="accept",
        applied=True,
        decision=decision,
    )

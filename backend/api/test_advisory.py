from types import SimpleNamespace

from backend.api import advisory
from backend.services.section_sim import SimTrain, section_sim


def _setup(monkeypatch, trains: list[SimTrain]):
    monkeypatch.setattr(section_sim, "tick", lambda: None)
    monkeypatch.setattr(section_sim, "trains", trains)
    monkeypatch.setattr(
        advisory,
        "predict_delay",
        lambda **_: SimpleNamespace(predicted_delay_min=1.0),
    )


def test_crossing_conflict_is_not_shared_across_sections(monkeypatch):
    _setup(
        monkeypatch,
        [
            SimTrain("A1", "ST_A1_BC", "UP_MAIN", 0.5, 90, train_type="PASSENGER"),
            SimTrain(
                "C1", "ST_C1_DE", "UP_MAIN", 0.5, 110, train_type="VANDE_BHARAT"
            ),
        ],
    )

    assert advisory._build_advisories() == []


def test_crossing_conflict_stays_within_its_section(monkeypatch):
    _setup(
        monkeypatch,
        [
            SimTrain("P1", "ST_A1_BC", "UP_MAIN", 0.5, 90, train_type="PASSENGER"),
            SimTrain(
                "V1", "ST_A1_CD", "UP_MAIN", 0.5, 110, train_type="VANDE_BHARAT"
            ),
        ],
    )

    advisories = advisory._build_advisories()

    assert len(advisories) == 1
    assert advisories[0].section_id == "A"
    assert set(advisories[0].affected_trains) == {"P1", "V1"}


def test_advisory_disappears_from_section_after_train_passes_through(monkeypatch):
    goods = SimTrain("G1", "ST_A1_AB", "UP_MAIN", 0.5, 60, train_type="GOODS")
    _setup(monkeypatch, [goods])

    first = advisory._build_advisories()
    assert [(a.section_id, a.affected_trains) for a in first] == [("A", ["G1"])]

    # The train moves on into Section B; Section A must no longer see it.
    goods.block_id = "ST_B1_AB"
    second = advisory._build_advisories()
    assert [(a.section_id, a.affected_trains) for a in second] == [("B", ["G1"])]
    assert [a for a in second if a.section_id == "A"] == []

"""Stage 6 without Docker: heat balance, root-cause ranking, time to trip, safe actions, report.

Same steady production runs of the twin as tests/test_detection.py (no PLC, fixed
commands), so the burner command stays where it is even when the zone overheats.
"""

import re

import pytest

import settings
from detective.detector import detect, first_warning
from detective.diagnosis import SAFE_ACTION_FOR, advise, rank_components, time_to_trip
from detective.report import fault_report
from detective.residuals import compute_residuals, residual_alarms
from tests.test_detection import model, production_run  # noqa: F401  (model is a fixture)

FAULT_AT_S = 120.0


def diagnose_at_first_warning(model, run):
    result = detect(run, model)
    first = first_warning(result, after_s=FAULT_AT_S)
    assert first is not None, "no warning"
    return result, first[0], advise(run, result, model, first[0])


def test_heat_balance_explains_a_healthy_zone(model):
    run = production_run(31, 20, firing_move_at_s=800.0)
    flags = residual_alarms(compute_residuals(run, model["residual"]), model["residual"])
    for n in (1, 2, 3):
        assert not flags[f"T{n} vs heat balance"].any()


def test_heat_balance_sides_with_the_healthy_thermocouples_when_one_drifts(model):
    run = production_run(32, 16, faults={"thermocouple_drift": (FAULT_AT_S, 1.0)})
    flags = residual_alarms(compute_residuals(run, model["residual"]), model["residual"])
    assert flags["T3 vs heat balance"].any()
    assert not flags["T1 vs heat balance"].any() and not flags["T2 vs heat balance"].any()


def test_a_real_over_temperature_agrees_with_the_heat_balance(model):
    """Stuck gas valve: the zone really heats up. All three thermocouples rise together
    and the heat balance (with the burner's real firing) explains the rise."""
    run = production_run(33, 16, faults={"burner_valve_stuck": (FAULT_AT_S, 1.0)})
    residuals = compute_residuals(run, model["residual"])
    flags = residual_alarms(residuals, model["residual"])
    assert run["HeatingZone/T2"].iloc[-1] > 190.0            # really hotter
    for n in (1, 2, 3):
        assert not flags[f"T{n} vs heat balance"].any()
        assert not flags[f"T{n} vs other thermocouples"].any()
    assert flags["burner firing vs command"].any()


def test_drifting_thermocouple_is_ranked_first_with_heat_balance_evidence(model):
    run = production_run(34, 16, faults={"thermocouple_drift": (FAULT_AT_S, 1.0)})
    result, at_s, advice = diagnose_at_first_warning(model, run)
    # The heat balance needs its 10 minute horizon behind it (here from the start of the run)
    later = rank_components(run, result, model, max(at_s + 240.0, 800.0))
    assert advice["ranking"][0]["component"] == "thermocouple T3"
    assert later[0]["component"] == "thermocouple T3"
    assert "the sensor is wrong, not the zone" in later[0]["evidence"]
    assert advice["safe_action"] == 0          # nothing to do while running: the interlock still watches


def test_stuck_burner_valve_is_ranked_burner_not_thermocouple(model):
    run = production_run(35, 16, faults={"burner_valve_stuck": (FAULT_AT_S, 1.0)})
    _, _, advice = diagnose_at_first_warning(model, run)
    assert advice["ranking"][0]["component"] == "burner gas valve"
    assert "thermocouple" not in advice["ranking"][0]["component"]
    assert advice["safe_action"] == 3          # controlled stop: the burner is disabled and its safety valve shuts


def test_suspects_have_evidence_and_a_check(model):
    run = production_run(36, 26, faults={"bearing_wear": (FAULT_AT_S, 1.0)})     # the bearing wears over 25 min
    _, _, advice = diagnose_at_first_warning(model, run)
    # Up to three, and only components something points at, each with numbers and a check
    assert 1 <= len(advice["ranking"]) <= 3
    assert advice["ranking"][0]["component"] == "fan motor bearing"
    for entry in advice["ranking"]:
        assert entry["score"] > 0 and entry["check"]
        assert re.search(r"\d", entry["evidence"])


def test_time_to_trip_follows_the_trend_of_the_drifting_sensor(model):
    """T3 drifts upward at a steady rate; the estimate must match when it really crosses the trip limit."""
    run = production_run(37, 22, faults={"thermocouple_drift": (FAULT_AT_S, 1.0)})
    at_s = FAULT_AT_S + 6 * 60
    estimate = time_to_trip(run, detect(run, model), 3, at_s)["minutes"]
    t3 = run.set_index("sim_time_s")["HeatingZone/T3"].rolling(10, min_periods=1).mean()
    crossing_s = t3[(t3.index > at_s) & (t3 >= settings.ZONE_OVERTEMP_TRIP_C)].index.min()
    actual = (crossing_s - at_s) / 60.0
    assert estimate == pytest.approx(actual, rel=0.2)


def test_safe_actions_are_only_ones_the_plc_knows():
    assert set(SAFE_ACTION_FOR) == set(settings.ADVICE_COMPONENTS) - {0}
    assert set(SAFE_ACTION_FOR.values()) <= set(settings.ADVICE_SAFE_ACTIONS)
    assert SAFE_ACTION_FOR[4] == 1 and SAFE_ACTION_FOR[7] == 2 and SAFE_ACTION_FOR[8] == 3


def test_fault_report_has_the_five_parts(model):
    run = production_run(38, 26, faults={"bearing_wear": (FAULT_AT_S, 1.0)})
    _, at_s, advice = diagnose_at_first_warning(model, run)
    text = fault_report(advice, {"machine_state": "RUNNING", "first_method": "physics residual",
                                 "first_clue": "fan current vs fan law"},
                        [(at_s + 5, "PLC raised the advisory alarm (low priority)")], at_s)
    for heading in ("## What happened", "## Evidence", "## Likely cause", "## What to check", "## What the PLC did"):
        assert heading in text
    assert "fan motor bearing" in text

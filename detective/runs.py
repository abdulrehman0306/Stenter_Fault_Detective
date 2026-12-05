"""Record runs of the whole machine (twin + real PLC), for training and testing the Fault Detective.

Every run starts a fresh Docker stack with the twin and the PLC both running
SPEED_FACTOR times faster than real time (see plc/speed_patch.py), so PLC
timers and the PI controller keep their real behaviour relative to the
machine. Each run has its own twin seed.

What is recorded is exactly what the OPC UA gateway publishes: the PLC's tags
(gateway/tags.py), under the same names. Two more columns come from the twin
and are only used to judge the results, never by the detector:
    sim_time_s      the twin's simulated time (the time axis)
    active_faults   which simulated faults are active (the answer key)

Kinds of run:
    healthy   cold or warm start, heat-up, production with the operator changing
              the chain speed (and sometimes holding production), then a stop
    fault     one simulated fault, run like the Stage 3 baseline, until the PLC trips

    python -m detective.runs healthy 101 102 103          healthy runs with these seeds
    python -m detective.runs fault thermocouple_drift 301 one fault run
    python -m detective.runs speedcheck                   the Stage 3 faults again, at SPEED_FACTOR

Writes results/stage5/runs/<kind>_<name>_seed<seed>.csv (git-ignored) and a line
per run in results/stage5/runs/index.json.
"""

import json
import random
import sys
import time
from pathlib import Path

import pandas as pd

import settings
from gateway.tags import BIT_BASE, MW_BASE, decode_all, read_ranges
from plc import stack
from plc.link import MW_CHAIN_SPEED_SP

SPEED_FACTOR = 10
SAMPLE_EVERY_SIM_S = 1.0
RUNS_DIR = Path(__file__).resolve().parent.parent / "results" / "stage5" / "runs"
INDEX_FILE = RUNS_DIR / "index.json"

WARM_START_ZONE_C = 176.0
PRODUCTION_BEFORE_FAULT_S = 120.0
SEVERITY = 1.0

# How each fault run is started (as in the Stage 3 baseline)
FAULT_SCENARIOS = {
    "thermocouple_failure": dict(warm_start=False, inject="power_on"),
    "thermocouple_drift": dict(warm_start=True, inject="running"),
    "bearing_wear": dict(warm_start=True, inject="running"),
    "contactor_chatter": dict(warm_start=True, inject="running"),
    "sticky_damper": dict(warm_start=True, inject="starting"),
    "chain_desync": dict(warm_start=True, inject="running"),
    "burner_valve_stuck": dict(warm_start=True, inject="running"),
}


def read_plc_tags(client):
    """The same reads the OPC UA gateway makes, with a plain (not async) client.

    Output: dict OPC UA path -> value.
    """
    raw = {}
    for area, (first, count) in read_ranges().items():
        if area == "IX":
            reply = client.read_discrete_inputs(BIT_BASE + first, count=count)
        elif area == "QX":
            reply = client.read_coils(BIT_BASE + first, count=count)
        elif area == "IW":
            reply = client.read_input_registers(first, count=count)
        elif area == "QW":
            reply = client.read_holding_registers(first, count=count)
        else:
            reply = client.read_holding_registers(MW_BASE + first, count=count)
        if reply.isError():
            raise ConnectionError(f"PLC read of {area} failed: {reply}")
        values = reply.bits if area in ("IX", "QX") else reply.registers
        raw[area] = {first + i: values[i] for i in range(count)}
    return decode_all(raw)


class Recorder:
    """Samples the PLC tags once per simulated second and notes events, in simulated time."""

    def __init__(self, link):
        self.link = link
        self.rows = []
        self.events = []

    def sample(self):
        twin = self.link.twin_readings()
        row = {"sim_time_s": twin["sim_time_s"], "active_faults": " ".join(twin["active_faults"])}
        row.update(read_plc_tags(self.link.plc))
        self.rows.append(row)
        return row

    def now_s(self):
        return self.link.twin_readings()["sim_time_s"]

    def note(self, text):
        sim_time_s = self.now_s()
        self.events.append((round(sim_time_s, 1), text))
        print(f"  sim {sim_time_s / 60:6.1f} min  {text}", flush=True)
        return sim_time_s

    def record_until(self, condition, max_sim_s):
        """Sample until condition(row) is true or max_sim_s simulated seconds passed. Output: True if it happened."""
        end_s = self.now_s() + max_sim_s
        while True:
            row = self.sample()
            if condition(row):
                return True
            if row["sim_time_s"] >= end_s:
                return False
            time.sleep(SAMPLE_EVERY_SIM_S / SPEED_FACTOR)

    def record_for(self, sim_s):
        self.record_until(lambda row: False, sim_s)


def state_is(*names):
    return lambda row: row["Machine/StateName"] in names


def fresh_stack(seed):
    """Start the stack from scratch with this twin seed. Output: a connected PlantLink."""
    result = stack.compose("up", "-d", "--build", "--force-recreate", speed_factor=SPEED_FACTOR,
                           plc_speed_factor=SPEED_FACTOR, extra_env={"TWIN_SEED": str(seed)})
    if result.returncode != 0:
        raise SystemExit(result.stderr)
    link = stack.wait_until_ready(120)
    if link is None:
        raise SystemExit("PLC did not come up with a healthy link to the twin")
    return link


def press_start(link, rec):
    link.command("reset")
    rec.record_until(state_is("IDLE"), 10)
    link.command("start")


def run_healthy(seed):
    """A normal day: cold start, production with operator changes, stop. Output: (recorder, summary)."""
    plan = random.Random(seed)       # the operator's choices, different for every seed
    print(f"\nhealthy run, seed {seed}", flush=True)
    link = fresh_stack(seed)
    rec = Recorder(link)
    rec.record_for(5)
    # Half of the days start with a machine still warm from an earlier shift
    # (the fault runs start warm too, so warm starts must be part of "healthy").
    warm_start = plan.random() < 0.5
    if warm_start:
        link.set_zone_temp(WARM_START_ZONE_C)
    start_s = rec.note("operator presses start" + (" (warm start)" if warm_start else " (cold machine)"))
    press_start(link, rec)
    if not rec.record_until(state_is("RUNNING", "FAULT"), 45 * 60) or rec.rows[-1]["Machine/StateName"] != "RUNNING":
        raise SystemExit(f"seed {seed}: machine did not reach RUNNING")
    rec.note("PLC: zone at temperature, chain started (RUNNING)")

    # Production: a few operator actions at random moments
    production_s = plan.uniform(25, 35) * 60
    actions = sorted(plan.uniform(2, production_s / 60 - 3) * 60 for _ in range(plan.randint(1, 3)))
    hold_at_s = plan.uniform(5, production_s / 60 - 5) * 60 if plan.random() < 0.5 else None
    elapsed_s = 0.0
    events = [(at_s, "speed") for at_s in actions] + ([(hold_at_s, "hold")] if hold_at_s else [])
    for at_s, action in sorted(events):
        rec.record_for(at_s - elapsed_s)
        elapsed_s = at_s
        if action == "speed":
            speed_m_per_min = round(plan.uniform(25, 40), 1)
            link.write_mw(MW_CHAIN_SPEED_SP, int(round(speed_m_per_min * 100)))
            rec.note(f"operator sets chain speed {speed_m_per_min} m/min")
        else:
            hold_s = plan.uniform(2, 4) * 60
            link.command("hold")
            rec.note("operator holds production")
            rec.record_for(hold_s)
            link.command("start")
            rec.note("operator resumes production")
            elapsed_s += hold_s
    rec.record_for(max(production_s - elapsed_s, 0))

    link.command("stop")
    rec.note("operator presses stop")
    stopped = rec.record_until(state_is("STOPPED", "FAULT"), 45 * 60)
    end_state = rec.rows[-1]["Machine/StateName"]
    rec.note(f"machine {end_state}")
    summary = {"kind": "healthy", "name": "healthy", "seed": seed, "start_s": start_s,
               "ended_in": end_state if stopped else "time limit", "tripped": end_state == "FAULT",
               "events": rec.events}
    link.close()
    return rec, summary


def run_fault(fault, seed):
    """One simulated fault until the PLC trips (as in Stage 3). Output: (recorder, summary)."""
    scenario = FAULT_SCENARIOS[fault]
    print(f"\n{fault}, seed {seed}", flush=True)
    link = fresh_stack(seed)
    rec = Recorder(link)
    rec.record_for(5)
    if scenario["warm_start"]:
        link.set_zone_temp(WARM_START_ZONE_C)
    fault_start_s = None
    if scenario["inject"] == "power_on":
        fault_start_s = rec.now_s()
        link.inject_fault(fault, fault_start_s, SEVERITY)
        rec.note(f"simulated fault present from power on: {fault}")
    start_s = rec.note("operator presses start" + (" (warm start)" if scenario["warm_start"] else " (cold machine)"))
    press_start(link, rec)

    if scenario["inject"] == "starting":
        rec.record_until(lambda row: row["ExhaustDamper/Position"] >= settings.RUN_HEATUP_DAMPER_PCT - 1.0, 120)
        rec.record_for(30)
        fault_start_s = rec.note(f"simulated fault starts: {fault}")
        link.inject_fault(fault, fault_start_s, SEVERITY)
    elif scenario["inject"] == "running":
        rec.record_until(state_is("RUNNING", "FAULT"), 45 * 60)
        if rec.rows[-1]["Machine/StateName"] != "RUNNING":
            raise SystemExit(f"{fault}: machine did not reach RUNNING")
        rec.note("PLC: zone at temperature, chain started (RUNNING)")
        rec.record_for(PRODUCTION_BEFORE_FAULT_S)
        fault_start_s = rec.note(f"simulated fault starts: {fault}")
        link.inject_fault(fault, fault_start_s, SEVERITY)

    tripped = rec.record_until(state_is("FAULT"), 60 * 60)
    summary = {"kind": "fault", "name": fault, "seed": seed, "severity": SEVERITY, "start_s": start_s,
               "fault_start_s": fault_start_s, "tripped": tripped}
    if tripped:
        trip_row = rec.rows[-1]
        trip_s = rec.note(f"PLC trips: {trip_row['Machine/TripName']}")
        summary.update({"trip_s": trip_s, "plc_trip_cause": trip_row["Machine/TripName"],
                        "minutes_from_fault_start_to_trip": round((trip_s - fault_start_s) / 60.0, 1)})
        rec.record_for(60)
    else:
        rec.note("no trip within the time limit")
    summary["events"] = rec.events
    link.close()
    return rec, summary


def save(rec, summary):
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    file_name = f"{summary['kind']}_{summary['name']}_seed{summary['seed']}.csv"
    pd.DataFrame(rec.rows).to_csv(RUNS_DIR / file_name, index=False)
    index = json.loads(INDEX_FILE.read_text(encoding="utf-8")) if INDEX_FILE.exists() else {}
    summary["file"] = file_name
    index[file_name] = summary
    INDEX_FILE.write_text(json.dumps(index, indent=2), encoding="utf-8")


def main():
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    kind = args[0]
    if kind == "healthy":
        jobs = [("healthy", None, int(seed)) for seed in args[1:]]
    elif kind == "fault":
        fault = args[1]
        if fault not in FAULT_SCENARIOS:
            raise SystemExit(f"unknown fault {fault}; known: {list(FAULT_SCENARIOS)}")
        jobs = [("fault", fault, int(seed)) for seed in args[2:]]
    elif kind == "speedcheck":
        # The Stage 3 baseline used the default seed
        jobs = [("fault", fault, settings.RANDOM_SEED) for fault in FAULT_SCENARIOS]
    else:
        raise SystemExit(__doc__)

    for job_kind, fault, seed in jobs:
        rec, summary = run_healthy(seed) if job_kind == "healthy" else run_fault(fault, seed)
        if kind == "speedcheck":
            summary["kind"] = "speedcheck"
        save(rec, summary)
    stack.compose("stop")


if __name__ == "__main__":
    main()

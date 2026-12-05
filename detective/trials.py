"""Stage 6: fault runs with the Fault Detective live in the loop.

Each trial is a fault run as in Stage 5 (same fault, same seed, same start),
but now:
  - the advisor reads the machine through the OPC UA gateway and writes its
    advice back through the gateway, as it would on a real machine
  - a simulated operator, at the HMI, acknowledges the advisory alarm and
    accepts the suggested safe action OPERATOR_RESPONSE_S after the PLC offers it
  - the run ends at the PLC trip, at a normal stop, or after TRIAL_LIMIT_S

The question: with the advice accepted, does the trip come later, or not at all?

    python -m detective.trials bearing_wear 301 302 303
    python -m detective.trials all 301

Writes results/stage6/trials/<fault>_seed<seed>/ (the samples as CSV, the
fault reports) and a line per trial in results/stage6/trials/index.json.
"""

import json
import sys
from pathlib import Path

import pandas as pd

import settings

from detective.advisor import RESULTS_DIR, Advisor, GatewayClient, load_or_fit_model
from detective.runs import FAULT_SCENARIOS, INDEX_FILE as STAGE5_INDEX, SEVERITY, SPEED_FACTOR, Recorder, \
    press_start, state_is, WARM_START_ZONE_C, PRODUCTION_BEFORE_FAULT_S
from plc import stack
from plc.link import ALARMS

TRIALS_DIR = RESULTS_DIR / "trials"
TRIALS_INDEX = TRIALS_DIR / "index.json"
OPERATOR_RESPONSE_S = 60.0     # simulated seconds from the PLC offering the action to the operator accepting it
TRIAL_LIMIT_S = 90 * 60.0      # after the fault starts
GATEWAY_POLL_S = 0.05          # real seconds: 0.5 simulated seconds at SPEED_FACTOR 10
ADVICE_ALARM = [n for n, (name, _, _) in ALARMS.items() if name == "FaultDetectiveAdvice"][0]


class TrialRecorder(Recorder):
    """Samples through the OPC UA gateway, feeds the advisor and plays the operator."""

    def __init__(self, link, gateway, advisor):
        super().__init__(link)
        self.gateway = gateway
        self.advisor = advisor
        self.waiting_since_s = None
        self.accepted_s = None

    def sample(self):
        twin = self.link.twin_readings()
        row = {"sim_time_s": twin["sim_time_s"], "active_faults": " ".join(twin["active_faults"])}
        row.update(self.gateway.read_all())
        self.rows.append(row)
        codes = self.advisor.add(row)
        if codes is not None:
            self.gateway.write_advice(*codes)
            self.note(f"Fault Detective advice {codes}")
        self.play_operator(row)
        return row

    def play_operator(self, row):
        """The operator sees the advisory alarm, reads the advice and accepts it after a while."""
        if row["Advice/SafeActionStatus"] == 1:          # waiting for the operator
            if self.waiting_since_s is None:
                self.waiting_since_s = row["sim_time_s"]
            elif row["sim_time_s"] - self.waiting_since_s >= OPERATOR_RESPONSE_S and self.accepted_s is None:
                self.link.acknowledge_alarm(ADVICE_ALARM)
                self.link.accept_advice()
                self.accepted_s = self.note(f"operator acknowledges the advisory alarm and accepts: "
                                            f"{row['Advice/SafeActionText']}")
        else:
            self.waiting_since_s = None


def start_stack(seed):
    result = stack.compose("up", "-d", "--build", "--force-recreate", speed_factor=SPEED_FACTOR,
                           plc_speed_factor=SPEED_FACTOR,
                           extra_env={"TWIN_SEED": str(seed), "GATEWAY_POLL_INTERVAL_S": str(GATEWAY_POLL_S)})
    if result.returncode != 0:
        raise SystemExit(result.stderr)
    link = stack.wait_until_ready(120)
    if link is None:
        raise SystemExit("PLC did not come up with a healthy link to the twin")
    return link


def baseline_minutes(fault, seed):
    """Minutes from fault start to trip in the Stage 5 run without advice (same fault and seed), or None."""
    if not STAGE5_INDEX.exists():
        return None
    index = json.loads(STAGE5_INDEX.read_text(encoding="utf-8"))
    summary = index.get(f"fault_{fault}_seed{seed}.csv")
    return summary.get("minutes_from_fault_start_to_trip") if summary else None


def run_trial(fault, seed, model):
    """One trial on a fresh stack. Output: the summary (also saved in the index)."""
    gateway = GatewayClient()
    try:
        return trial_steps(fault, seed, model, gateway)
    finally:
        gateway.close()


def trial_steps(fault, seed, model, gateway):
    scenario = FAULT_SCENARIOS[fault]
    out_dir = TRIALS_DIR / f"{fault}_seed{seed}"
    print(f"\ntrial: {fault}, seed {seed}", flush=True)
    link = start_stack(seed)
    gateway.connect()
    gateway.write_advice(0, 0, 0)
    advisor = Advisor(model, out_dir, run_name=f"simulated {fault.replace('_', ' ')}, seed {seed}")
    rec = TrialRecorder(link, gateway, advisor)

    rec.record_for(5)
    if scenario["warm_start"]:
        link.set_zone_temp(WARM_START_ZONE_C)
    fault_start_s = None
    if scenario["inject"] == "power_on":
        fault_start_s = rec.now_s()
        link.inject_fault(fault, fault_start_s, SEVERITY)
    press_start(link, rec)
    if scenario["inject"] == "starting":
        rec.record_until(lambda row: row["ExhaustDamper/Position"] >= settings.RUN_HEATUP_DAMPER_PCT - 1.0, 120)
        rec.record_for(30)
        fault_start_s = rec.note(f"simulated fault starts: {fault}")
        link.inject_fault(fault, fault_start_s, SEVERITY)
    elif scenario["inject"] == "running":
        rec.record_until(state_is("RUNNING", "FAULT"), 45 * 60)
        rec.record_for(PRODUCTION_BEFORE_FAULT_S)
        fault_start_s = rec.note(f"simulated fault starts: {fault}")
        link.inject_fault(fault, fault_start_s, SEVERITY)

    rec.record_until(state_is("FAULT", "STOPPED"), TRIAL_LIMIT_S)
    end = rec.rows[-1]
    end_s = rec.note(f"end: {end['Machine/StateName']} {end['Machine/TripName'] if end['Machine/StateName'] == 'FAULT' else ''}")
    rec.record_for(30)          # let the report collect the last PLC events
    gateway.write_advice(0, 0, 0)

    first_advice = next(((s, t) for s, t in rec.events if t.startswith("Fault Detective advice")), None)
    summary = {
        "fault": fault, "seed": seed, "fault_start_s": fault_start_s,
        "first_advice_minutes_after_fault_start": (round((first_advice[0] - fault_start_s) / 60.0, 1)
                                                   if first_advice else None),
        "first_advice": first_advice[1] if first_advice else None,
        "accepted_minutes_after_fault_start": (round((rec.accepted_s - fault_start_s) / 60.0, 1)
                                               if rec.accepted_s else None),
        "ended_in": end["Machine/StateName"],
        "trip_cause": end["Machine/TripName"] if end["Machine/StateName"] == "FAULT" else None,
        "minutes_fault_start_to_end": round((end_s - fault_start_s) / 60.0, 1),
        "baseline_minutes_fault_start_to_trip": baseline_minutes(fault, seed),
        "reports": sorted(p.name for p in out_dir.glob("fault_report_*.md")),
        "events": rec.events,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rec.rows).to_csv(out_dir / "samples.csv", index=False)
    index = json.loads(TRIALS_INDEX.read_text(encoding="utf-8")) if TRIALS_INDEX.exists() else {}
    index[f"{fault}_seed{seed}"] = summary
    TRIALS_INDEX.write_text(json.dumps(index, indent=2), encoding="utf-8")
    link.close()
    return summary


def main():
    args = sys.argv[1:]
    if len(args) < 2:
        raise SystemExit(__doc__)
    faults = list(FAULT_SCENARIOS) if args[0] == "all" else [args[0]]
    model = load_or_fit_model()
    for fault in faults:
        for seed in args[1:]:
            summary = run_trial(fault, int(seed), model)
            print({k: v for k, v in summary.items() if k != "events"}, flush=True)
    stack.compose("stop")


if __name__ == "__main__":
    main()

"""Stage 6: the Fault Detective running live, next to the machine.

It reads every tag from the OPC UA gateway, runs the detector on the recent
past, and when it warns:
  - writes the three advice codes through the gateway (the advice user, from .env)
  - writes a fault report (Markdown) for the maintenance team
It never writes anything else. The PLC shows the advice as a low priority
alarm and applies a safe action only if the program allows it and the
operator accepts it.

    python -m detective.advisor          run against the stack on this computer

The detector model is learned once from the healthy training runs and kept in
results/stage6/detector_model.pkl (git-ignored); see load_or_fit_model.
"""

import os
import pickle
import time
from pathlib import Path

import pandas as pd
from asyncua import ua
from asyncua.sync import Client

import settings
from detective.detector import detect, fit
from detective.diagnosis import advise
from detective.report import clock_text, fault_report
from gateway.tags import ADVICE_TAGS, DERIVED_TAGS, TAGS, TEXT_TAGS

RESULTS_DIR = Path(__file__).resolve().parent.parent / "results" / "stage6"
MODEL_FILE = RESULTS_DIR / "detector_model.pkl"
OPCUA_URL = f"opc.tcp://127.0.0.1:{settings.OPCUA_PORT}/stenter/"

HISTORY_S = 1800.0          # the detector looks at the last 30 minutes (longest window: heat balance 10 min)
CHECK_EVERY_S = 10.0        # simulated seconds between detector runs
CLEAR_AFTER_S = 120.0       # no warning flag for this long: the advice is withdrawn
REQUEST_TIMEOUT_S = 15.0    # OPC UA request timeout, real seconds

ALL_PATHS = ([tag.path for tag in TAGS] + [path for path, _, _ in TEXT_TAGS]
             + [path for path, _, _, _ in DERIVED_TAGS])
ADVICE_PATHS = list(ADVICE_TAGS)


def load_or_fit_model(training_runs=None):
    """The detector model: from the file, or learned from the training runs and saved."""
    if MODEL_FILE.exists():
        return pickle.loads(MODEL_FILE.read_bytes())
    if training_runs is None:
        from detective.evaluate import TRAIN_SEEDS, load_runs
        training_runs = [run for summary, run in load_runs()
                         if summary["kind"] == "healthy" and summary["seed"] in TRAIN_SEEDS]
    model = fit(training_runs)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    MODEL_FILE.write_bytes(pickle.dumps(model))
    return model


def read_env_file():
    """Values from .env (KEY=value lines), without adding a package for it. Environment wins."""
    values = {}
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    values.update({k: v for k, v in os.environ.items() if k.startswith("OPCUA_")})
    return values


class GatewayClient:
    """Reads all tags and writes the advice, through the OPC UA gateway only."""

    def __init__(self, url=OPCUA_URL, user=None, password=None):
        env = read_env_file()
        self.url = url
        self.user = user or env.get("OPCUA_ADVICE_USER", "")
        self.password = password or env.get("OPCUA_ADVICE_PASSWORD", "")
        self.client = None

    def connect(self, timeout_s=60):
        """Connect with a new client (a client that was disconnected cannot be used again)."""
        deadline = time.monotonic() + timeout_s
        while True:
            # Replies may come late while the detector is busy: allow 15 s, not the default 4 s
            self.client = Client(self.url, timeout=REQUEST_TIMEOUT_S)
            self.client.set_user(self.user)
            self.client.set_password(self.password)
            try:
                self.client.connect()
                break
            except Exception:
                self.close()
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)
        ns = self.client.get_namespace_index(settings.OPCUA_NAMESPACE_URI)
        self.nodes = {path: self.client.get_node(ua.NodeId("Stenter.Section1." + path.replace("/", "."), ns))
                      for path in ALL_PATHS}
        self.read_list = [self.nodes[path] for path in ALL_PATHS]

    def with_reconnect(self, action):
        """Do an OPC UA call; if the connection was lost (gateway restart, a reply
        that came too late), connect again and try once more."""
        try:
            return action()
        except (ConnectionError, TimeoutError, ua.UaError) as error:
            print(f"OPC UA connection lost ({error}), connecting again", flush=True)
            self.close()
            self.connect()
            return action()

    def read_all(self):
        """All tags in one OPC UA read. Output: dict path -> value."""
        return self.with_reconnect(lambda: dict(zip(ALL_PATHS, self.client.read_values(self.read_list))))

    def write_advice(self, warning_code, component, safe_action):
        def write():
            for path, code in zip(ADVICE_PATHS, (warning_code, component, safe_action)):
                self.nodes[path].write_value(ua.DataValue(ua.Variant(int(code), ua.VariantType.Int16)))
        self.with_reconnect(write)

    def close(self):
        """Disconnect; this also stops the client's own thread, even if the connection is already gone."""
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:
                pass
            self.client = None


class Advisor:
    """Keeps the recent history, runs the detector, decides the advice and keeps the reports.

    Feed it one sample at a time (dict path -> value plus "sim_time_s"); it
    returns the advice codes to write when they change, else None.
    """

    def __init__(self, model, report_dir, run_name=""):
        self.model = model
        self.report_dir = Path(report_dir)
        self.run_name = run_name
        self.rows = []
        self.last_check_s = None
        self.last_flag_s = None
        self.codes = (0, 0, 0)
        self.episode = None         # the current warning: advice, report file and PLC events
        self.episodes = []
        self.last_plc = {}

    def add(self, row):
        self.rows.append(row)
        now_s = row["sim_time_s"]
        self.note_plc_changes(row)
        while self.rows and self.rows[0]["sim_time_s"] < now_s - HISTORY_S:
            self.rows.pop(0)
        if self.last_check_s is not None and now_s - self.last_check_s < CHECK_EVERY_S:
            return None
        self.last_check_s = now_s
        return self.check(now_s)

    def check(self, now_s):
        run = pd.DataFrame(self.rows)
        result = detect(run, self.model)
        flags = result["flags"]
        flagged_now = bool(flags.iloc[-1].any()) if len(flags) else False
        if flagged_now:
            self.last_flag_s = now_s
        if flagged_now and self.run_is_running():
            advice = advise(run, result, self.model, now_s)
            codes = (advice["warning_code"], advice["component"], advice["safe_action"])
            if self.episode is None:
                first = [clue for clue in result["clues"] if clue[0] >= now_s - CHECK_EVERY_S - 1] or result["clues"][-1:]
                self.episode = {"start_s": now_s, "advice": advice, "events": [],
                                "what": {"machine_state": self.rows[-1]["Machine/StateName"],
                                         "first_method": first[0][1] if first else "detector",
                                         "first_clue": first[0][2] if first else "several signals",
                                         "run_name": self.run_name,
                                         "first_level": settings.ADVICE_WARNING_CODES[codes[0]]},
                                "file": self.report_dir / f"fault_report_{int(now_s)}.md"}
                self.episodes.append(self.episode)
            else:
                # The report always shows the latest evidence and estimate
                self.episode["advice"] = advice
                if codes != self.codes:
                    self.event(now_s, f"Fault Detective advice updated: {settings.ADVICE_WARNING_CODES[codes[0]]}, "
                                      f"{settings.ADVICE_COMPONENTS[codes[1]]}, {settings.ADVICE_SAFE_ACTIONS[codes[2]]}")
            self.write_report()
        elif (self.last_flag_s is not None and now_s - self.last_flag_s > CLEAR_AFTER_S
              and not self.rows[-1]["Advice/SafeActionInForce"]):
            # Withdrawn only when no safe action is in force: an accepted action changes
            # the machine (a slower fan, a slower chain), which can hide the evidence for
            # a while, but the reason for the action is still there.
            codes = (0, 0, 0)
            if self.episode is not None:
                self.event(now_s, "Fault Detective withdrew its advice (no warning for 2 minutes)")
                self.episode = None
        else:
            return None
        if codes != self.codes:
            self.codes = codes
            return codes
        return None

    def run_is_running(self):
        """Advice only while the machine is producing or about to (not after a trip or stop)."""
        return self.rows[-1]["Machine/StateName"] in ("STARTING", "RUNNING", "HELD")

    def note_plc_changes(self, row):
        """Record what the PLC did, in plain words, for the report of the current warning."""
        changes = []
        def changed(path):
            return path in self.last_plc and row[path] != self.last_plc[path]
        if changed("Alarms/FaultDetectiveAdvice/Active") and row["Alarms/FaultDetectiveAdvice/Active"]:
            changes.append("PLC raised the advisory alarm (low priority), PLC time stamp "
                           f"{clock_text(row['Alarms/FaultDetectiveAdvice/ActiveSince'])}")
        if changed("Advice/SafeActionStatus"):
            changes.append(f"PLC safe action status: {row['Advice/SafeActionStatusText']}")
        if changed("Advice/SafeActionInForce") and row["Advice/SafeActionInForce"]:
            changes.append(f"operator accepted, PLC applies: {row['Advice/SafeActionInForceText']}")
        if changed("Alarms/FanCurrentWarning/Active") and row["Alarms/FanCurrentWarning/Active"]:
            changes.append("PLC raised the fan current warning (medium priority)")
        if changed("Machine/StateName"):
            if row["Machine/StateName"] == "FAULT":
                changes.append(f"PLC tripped: {row['Machine/TripName']} (high priority alarm)")
            else:
                changes.append(f"machine state {row['Machine/StateName']}")
        self.last_plc = {path: row[path] for path in row}
        for text in changes:
            self.event(row["sim_time_s"], text)

    def event(self, time_s, text):
        if self.episode is not None:
            self.episode["events"].append((time_s, text))
            self.write_report()
        elif self.episodes and time_s - self.episodes[-1]["start_s"] < HISTORY_S:
            # Still worth adding to the last report (for example the trip after the advice was withdrawn)
            self.episodes[-1]["events"].append((time_s, text))
            self.write_report(self.episodes[-1])

    def write_report(self, episode=None):
        episode = episode or self.episode
        self.report_dir.mkdir(parents=True, exist_ok=True)
        episode["file"].write_text(fault_report(episode["advice"], episode["what"], episode["events"],
                                                episode["start_s"]), encoding="utf-8")


def main():
    """Run live against the stack on this computer until stopped with Ctrl+C."""
    model = load_or_fit_model()
    gateway = GatewayClient()
    gateway.connect()
    advisor = Advisor(model, RESULTS_DIR / "reports")
    started = time.monotonic()
    print("Fault Detective advisor running; Ctrl+C to stop", flush=True)
    try:
        while True:
            row = gateway.read_all()
            # Live there is no simulated time to read: the PLC clock is the time axis
            row["sim_time_s"] = row.get("Machine/PlcClock", time.monotonic() - started)
            codes = advisor.add(row)
            if codes is not None:
                gateway.write_advice(*codes)
                print(f"advice {codes}", flush=True)
            time.sleep(1.0)
    except KeyboardInterrupt:
        gateway.write_advice(0, 0, 0)
    finally:
        gateway.close()


if __name__ == "__main__":
    main()

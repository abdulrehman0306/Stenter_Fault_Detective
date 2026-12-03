# Stenter_Fault_Detective

**Work in progress.** Built in stages; this page grows with each stage.

Software that watches one section of a textile stenter, notices a developing fault before the machine trips, names the most likely cause with its evidence, and leaves the PLC in full control of the machine.

The machine, its faults and all data in this project are **simulated**.

## The real story

At a textile mill where I worked, a stenter (a machine that dries and stretches fabric) started normally and then tripped after 2 to 3 minutes, again and again. I traced it with the single line diagram, checking every contactor, relay and output one by one, until I found a small sensor that failed as it warmed up. It took hours.

This project rebuilds one section of such a machine and shows how software could have named the failing sensor before the trip.

## Stage 1: the machine twin

A physical simulation of one stenter dryer section in Python, running on its own with a simulated clock. Later it plays the field devices for the PLC over Modbus TCP.

![A healthy start-up, production and cool-down](results/stage1/healthy_run.png)

*One healthy run (simulated). The fan starts, the burner heats the zone at full fire, fabric starts when the zone is at 180 C, the operator raises the chain speed once, and at the end the burner stops and the fan runs on while the zone cools.*

### What is modelled

| Part | Model in plain words |
|---|---|
| Circulation fan | 15 kW, 4-pole induction motor on a VFD with a ramp. The fan needs torque that grows with speed squared and with air density. Current = fixed magnetising part plus a part that grows with torque. Winding temperature follows the losses slowly. |
| Heating zone | 250 kW modulating burner. The zone is one lump of steel, insulation and air. Heat in: burner and fan. Heat out: exhaust air (set by the damper), walls, and the wet fabric. |
| Thermocouples T1, T2, T3 | Three sensors in the same zone, each at a slightly different spot and with its own response time. Healthy, their 10 s averages agree within 3 C. |
| Chain conveyor | Left and right chain on their own drives (master and follower), chain tension from pretension plus drag. |
| Exhaust damper | Electric actuator that moves at a fixed speed towards its command. |
| Door switch, emergency stop | Digital inputs. |

Every sensor has measurement noise, and every run uses a fixed random seed, so the same run always gives the same numbers. All values are in [settings.py](settings.py).

### Time constants

| What | How fast | Why |
|---|---|---|
| Fan speed | 30 s ramp from 0 to 50 Hz | The heavy fan wheel needs extra torque to speed up. A slower ramp keeps the start current below rated current. |
| Burner firing | about 8 s | Gas valve actuator and flame |
| Thermocouple | 12 to 15 s | The sensor tip must warm up itself |
| Damper | about 67 s from closed to open | Electric actuator speed |
| Zone temperature | about 29 min in production, about 26 min when cooling with the damper open | Heat capacity divided by the heat losses per degree |
| Fan winding temperature | 30 min | Mass of the motor |

### What the healthy run shows

- The zone reaches its set point and fabric starts about 18 minutes after the burner is lit.
- The fan current peaks at 98 % of rated current at the end of the start ramp (cold, dense air plus the torque to speed up the wheel), then falls from about 21 A to about 16 A as the air heats up, because hot air is thinner. When the zone cools at the end, the current rises again.
- In production the burner fires at about 51 % at 30 m/min and about 60 % at 40 m/min: more fabric per minute takes more heat.

![Fan start on the VFD ramp](results/stage1/fan_start.png)

## Stage 2: the PLC and the Modbus link

```
 Machine twin (Python)  <-- Modbus TCP, polled every 100 ms -->  OpenPLC Runtime (Docker)
 field device                                                    Structured Text program
 sensors, actuators,                                             states, interlocks,
 hardwired safety relay                                          zone temperature PI
```

The twin now runs as a Modbus TCP field device, like a remote I/O station. OpenPLC polls it as a "slave device" and runs the program in [plc/program/stenter.st](plc/program/stenter.st) every 50 ms. The PLC owns the machine states, all interlocks and the zone temperature controller (PI with output limits and anti-windup). The twin only models the machine.

The whole program is written in Structured Text. OpenPLC Runtime compiles only Structured Text (ladder diagrams need the graphical OpenPLC Editor), so the motor start and interlock logic is written as plain boolean statements that read like ladder rungs: each output is its request AND-ed with its permissives.

The emergency stop is hardwired in the twin: a latching safety relay cuts the fan drive, both chain drives and the burner's gas valve directly, independent of the PLC, and only a manual safety reset brings it back. The PLC reads the e-stop and the relay status for its states.

### How OpenPLC maps Modbus registers to PLC addresses

OpenPLC polls the twin and copies its registers into fixed PLC addresses, starting at 100 for slave devices:

| Twin register (Modbus) | PLC address | Used for |
|---|---|---|
| Discrete inputs 0-3 | `%IX100.0` - `%IX100.3` | fan running, door closed, e-stop released, safety relay ok |
| Coils 0-2 | `%QX100.0` - `%QX100.2` | fan run, burner enable, chain run |
| Input registers 0-11 | `%IW100` - `%IW111` | speeds, current, temperatures (x 10 or x 100), heartbeat |
| Holding registers 0-3 | `%QW100` - `%QW103` | fan speed, burner firing, chain speed, damper command |

OpenPLC's own Modbus server (for the OPC UA gateway and the tests) gives access to `%MW0..` at holding register 1024 and up: operator commands (start, stop, reset, hold), status (state, first-out trip code, warnings) and, from Stage 4, the advice block (`%MW20..%MW26`).

### Machine states and interlocks

States follow the ideas of ISA-88 / PackML (not certified): STOPPED, IDLE, STARTING, RUNNING, HELD, STOPPING, FAULT.

| Interlock | Trips when | Protects |
|---|---|---|
| Emergency stop | e-stop pressed or safety relay off | people |
| Door open | chamber door open | a person inside the chamber |
| Fan current | above 110 % of rated for 2 s: warning only; above 125 % for 1 s: trip | motor winding |
| Over-temperature | any one thermocouple above 210 C | fabric and chamber |
| Chain mismatch | left and right chain differ by more than 1.5 m/min for 3 s | fabric, chain |
| Damper | more than 10 % from its command for 90 s | drying, energy |
| Fan not at speed, fan feedback lost | fan does not reach speed in 60 s, or run feedback missing for 2 s | burner without air flow |
| Field I/O comms lost | twin heartbeat not changing for 2 s | running blind |

After a trip the burner and chain stop at once. The fan runs on to cool the chamber, unless the fan, a person or the e-stop is the reason for the trip.

### A normal day and an emergency stop, run by the PLC

![The PLC runs the twin through start, production and stop](results/stage2/plc_normal_day.png)

*The real OpenPLC program runs the twin in real time (simulated machine). The PLC heats the zone, waits one minute at temperature, starts the chain, and after the stop lets the fan run on until the zone is below 80 C. In production the PLC's PI held the zone at 178.4 C on average (177.4 to 179.5 C).*

![Emergency stop while running](results/stage2/plc_emergency_stop.png)

*E-stop while running. The hardwired safety relay cuts the fan drive, the chain drives and the burner at once. The chain stops within about 2 seconds, the heavy fan wheel coasts down (about 2 minutes to below 50 rpm), and the PLC goes to FAULT with the first-out cause "emergency stop". Pulling the e-stop out again is not enough: the PLC refuses its reset until the safety relay has been reset by hand and the fan stands still.*

### What live testing revealed

- **A faster simulated clock changes the control loop.** Running the twin 10 times faster than real time left the zone about 4 C below its set point, because the PLC's PI integrates on its own real-time clock while the heat moved 10 times faster. The interlock tests still use the faster clock (they check limits, not control quality) and hold the simulated zone at the set point while the PLC waits for "at temperature"; the demo above runs in real time.
- **A one-shot reset can be lost.** OpenPLC sees the twin through a 100 ms poll. A reset pressed in the same instant as the safety reset was correctly refused, because the PLC still saw the relay as off. Operator, demo and tests now wait until the PLC shows no active interlock.
- **The fan wheel must keep coasting after a safety reset.** A first version of the twin stopped the wheel at once when the drive got its power back. The twin now keeps coasting without a run command, and catches the turning wheel at its present speed when a run command comes (a "flying restart").

## Stage 3: simulated faults and the reactive baseline

The twin can now be given six faults. All of them are **simulated**. Each one has a start time (simulated seconds) and a severity from 0 to 1. At severity 1 the fault behaves as the values in [settings.py](settings.py) describe; at 0.5 it develops half as fast or is half as bad.

| Fault | What happens in the twin | What severity scales |
|---|---|---|
| Thermocouple failure (the real fault) | A bad contact in the hot junction of T3. While cold, T3 reads correctly. Above 140 C at the sensor tip, its reading turns erratic, more so as it gets hotter. Higher still, the contact opens for a moment now and then, and the input card then reads 400 C, the top of its range (upscale burnout). The zone itself is not affected. | size of the erratic error and how often the contact opens |
| Thermocouple drift | T3 reads too high, by 2 C more every minute. | drift rate |
| Bearing wear | Friction in the fan motor bearing grows over 25 minutes, so current and winding temperature creep up. Then the bearing seizes within 20 s. | how fast it wears out |
| Contactor chatter | The line contactor on the fan VFD's supply drops out for short moments, more often and for longer as the fault develops. Each drop-out is an undervoltage for the VFD: its output stops, the fan wheel coasts, the run feedback drops, and the VFD catches the turning wheel again when the power comes back (flying restart). | how fast it gets worse |
| Sticky damper | The damper linkage sticks: the actuator does not move for errors smaller than 20 %, and moves at half speed otherwise. | stick band and slowdown |
| Chain desync | The follower (right) chain drive slips behind the master, 0.5 % more every minute. | slip rate |

A fault is switched on in two ways:

- before the twin starts, in `INJECTED_FAULTS` in [settings.py](settings.py), for example `{"thermocouple_drift": (600.0, 1.0)}`;
- while the twin runs, through its fault registers (Modbus holding registers 150 and up, four per fault: command, start time as two words, severity x 1000). From Python: `PlantLink().inject_fault("bearing_wear", start_s, 1.0)` and `remove_fault(...)`.

The twin prints `SIMULATED FAULT injected` or `removed` when this happens, and an input register shows which faults are active. The PLC does not read that register: it only sees the sensors, as on a real machine.

Faults draw their own random numbers. The healthy sensor noise is therefore the same with and without a fault, and a test can compare a faulty run with a healthy run value by value. Any difference is the fault.

### The reactive baseline: what the PLC alone does

Each fault was run once at severity 1 against the real OpenPLC program, in real time, with no Fault Detective. The faults that act in production were started 5 minutes after the operator pressed start, with the zone already hot. The thermocouple failure was present from power-on with a cold machine, as in the real story. The run was recorded until the PLC tripped.

| Simulated fault (true cause) | PLC first-out trip | PLC state | Trip after fault start | PLC warning before the trip |
|---|---|---|---|---|
| Thermocouple failure: bad contact in the hot junction of T3 | over-temperature | STARTING | 17.6 min | no |
| Thermocouple drift: T3 reads too high | over-temperature | RUNNING | 21.5 min | no |
| Bearing wear: fan motor bearing worn, then seized | fan overcurrent | RUNNING | 25.3 min | yes, 2 s before the trip |
| Contactor chatter: line contactor of the fan VFD | fan run feedback lost | RUNNING | 10.7 min | no |
| Sticky damper: damper linkage sticking | damper not following | RUNNING | 3.6 min | no |
| Chain desync: follower drive slipping | chain speed mismatch | RUNNING | 10.8 min | no |

The PLC caught every fault, as it should: it protects the machine. But its alarm names the **symptom**, not the cause, and five of the six trips came with no warning at all.

![Thermocouple failure, PLC only](results/stage3/reactive_thermocouple_failure.png)

*The real fault, simulated, PLC only. The zone heats normally. Near the end of the heat-up T3 starts to jump about while T1 and T2 stay smooth; it first differed from them by more than 5 C about 3 minutes before the trip. Then the contact opened, T3 read 400 C, and the PLC tripped at once with "over-temperature" while the zone was at about 174 C. A technician reading that alarm would look for a burner or control problem.*

What the other runs show:

- **Thermocouple drift.** The PLC controls the average of the three thermocouples, so as T3 read higher it turned the burner down. When it tripped on "over-temperature", T1 and T2 read about 166 C: the real zone was about 14 C *below* its set point, not above it. Averaged over 10 s, T3 already differed from the other two by more than 3 C (the limit for healthy sensors) about 1.5 minutes after the drift began, some 20 minutes before the trip.
- **Bearing wear.** The fan current rose slowly from 16.0 A to about 17.2 A, far below the 110 % warning (31.4 A). The only warning came when the bearing seized, 2 s before the overcurrent trip. The winding temperature in this run rises mainly because the motor was started from cold; the wear adds to that rise, but no PLC interlock watches the winding.
- **Contactor chatter.** 25 drop-outs of the fan run feedback, from 0.2 s to about 2 s long, came and went before one lasted long enough to trip. The fan speed dipped each time and the VFD caught the wheel again. The PLC only sees the feedback missing for 2 s, so it named "fan run feedback lost"; the contactor is not on any alarm.
- **Sticky damper.** The damper did not move from 25 % to the production position of 40 %. The PLC tripped 90 s after it commanded 40 %, as designed.
- **Chain desync.** The gap between the two chains grew steadily. Its 10 s average reached half the trip limit about 5 minutes after the fault began, and the PLC tripped after about 11 minutes.

The plots for every fault are in [results/stage3](results/stage3). This is the reference for the later stages: the Fault Detective has to name the cause, and do it before these trips.

## Stage 4: the OPC UA gateway

```
 Twin  <-- Modbus TCP -->  PLC (OpenPLC)  <-- Modbus TCP -->  OPC UA gateway  <-- OPC UA -->  Fault Detective, HMI,
                                           polled every 0.2 s  (asyncua)                     any OPC UA client
                                           advice block only <--
```

The gateway ([gateway/server.py](gateway/server.py)) reads the PLC through OpenPLC's Modbus server and publishes every value as an OPC UA variable, in engineering units, with a time stamp and a quality. It talks only to the PLC, never to the twin: clients see the machine as the PLC sees it. The twin's simulated time and its list of active faults (the answer key) are not in the address space.

### The address space

Everything sits below `Objects / Stenter / Section1`, one object per machine part. This is the tree as an OPC UA client sees it (printed by `python -m gateway.browse`):

```
Stenter
    Section1
        Fan              SpeedFeedback (rpm), MotorCurrent (A), WindingTemperature (°C),
                         RunningFeedback, RunCommand, SpeedCommand (%)
        HeatingZone      T1, T2, T3 (°C), ControlledTemperature (°C), BurnerOutput (%),
                         BurnerFiringCommand (%), BurnerFiringFeedback (%), BurnerEnable
        ExhaustDamper    Position (%), Command (%)
        ChainConveyor    LeftSpeed, RightSpeed (m/min), Tension (kN), RunCommand, SpeedCommand (m/min)
        Safety           DoorClosed, EStopReleased, SafetyRelayOk
        Machine          State, StateName, TripCode, TripName, WarningBits, InterlockBits, FieldIoHeartbeat
        Advice           WarningCode, SuspectedComponent, SafeAction       (writable)
                         ...SeenByPlc (the PLC's echo), ...Text (the codes in words)
```

Every node has a readable node id such as `ns=2;s=Stenter.Section1.Fan.MotorCurrent`. Analog values use the standard `AnalogItemType`, with their unit (UNECE code, as OPC UA expects) and their normal range as properties. The whole tag table, PLC address and scaling of each value, is in [gateway/tags.py](gateway/tags.py).

### OPC UA and Modbus registers, side by side

| | Modbus registers | OPC UA |
|---|---|---|
| What a value is | a 16-bit number at an address, like `%IW101` = 2843 | a node with a name, a data type and a place in a tree: `Section1/Fan/MotorCurrent` = 28.43 |
| Meaning | only in the documentation: which address, which scale, which unit | carried by the server: description, unit, range, data type |
| Finding values | you must know the addresses | a client browses the tree and finds them |
| Quality and time | none: an old value looks the same as a live one | every value has a status code and a source time stamp |
| Getting changes | the client polls | the client can subscribe and is told when a value changes |
| Security | none in the protocol | encrypted and signed connections, certificates, user logins, per-node access rights |

In this project Modbus stays where it belongs, between the PLC and its field I/O. OPC UA is the clean, self-describing layer above the PLC for everything that only reads the machine or gives advice.

### Quality when the PLC is lost

If the gateway cannot read the PLC, every value turns into an empty value with the quality `BadCommunicationError`, following the OPC UA rule that a Bad value has no usable content. A client can never mistake an old value for a live one.

### Security

The gateway has two endpoints at `opc.tcp://localhost:4840/stenter/`, published only on this computer:

- **None**: no encryption, for browsing with any OPC UA tool.
- **Basic256Sha256, Sign & Encrypt**: signed and encrypted with the gateway's certificate.

Anonymous clients may browse, read and subscribe, but cannot write anything. Only one user may write, and only the three advice variables: the user and password come from the git-ignored `.env` (see `.env.example`). The password is not sent as plain text even over the None endpoint: the gateway asks clients to encrypt it with the gateway's certificate, and OPC UA clients do so. Without a password in `.env`, nobody can write.

The gateway makes its own self-signed certificate on first start and keeps it in a Docker volume; certificates and keys are never committed. A real plant would add a list of trusted client certificates; this gateway accepts any client certificate.

### The advice path to the PLC

Advice written in OPC UA goes to three PLC words (`%MW20..%MW22`). The gateway checks each value against the known codes in [settings.py](settings.py) and refuses anything else. These three words are the only thing the gateway can write in the PLC; a test checks that every other PLC register and every output stays untouched.

For now the PLC only reads the advice and echoes it into `%MW24..%MW26`, which the gateway publishes as `...SeenByPlc`. This proves the whole path, OPC UA to PLC and back. Whether the PLC accepts a safe action, inside its own limits, comes in Stage 6.

### What live testing revealed

- **A Bad value must be empty.** A first version kept the last value next to the Bad quality. The OPC UA rule (and asyncua) say a Bad value carries no content, so the test expectation was wrong, not the server. The gateway now publishes an empty value with the quality, which is safer: no client can use a stale number by mistake.
- **Retries hide a lost PLC.** The Modbus client library retries each request 3 times by default, so a PLC that stopped answering was only noticed after about 4 s. The gateway's poll loop already asks again every 0.2 s, so the client now does not retry, and a lost PLC shows as Bad after about 1 s.
- **The certificate must name the host the client uses.** A container gets a new random host name every time it is recreated, so the first certificate named a host nobody connects to and was made again on every start. The gateway container now has a fixed host name, and its certificate names both that and `localhost`.

## How to run

```
pip install -r requirements.txt
python -m twin.run_healthy                      # Stage 1: the twin on its own
cp .env.example .env                            # then choose your own advice password
docker compose up -d --build                    # twin + OpenPLC + OPC UA gateway
python -m gateway.browse                        # Stage 4: print the OPC UA address space
python -m plc.reactive_baseline                 # Stage 3: every fault, PLC only, real time
python -m plc.reactive_baseline sticky_damper   # Stage 3: one fault
python -m pytest -m "not plc"                   # quick tests, no Docker
python -m pytest                                # all tests, starts Docker itself
```

The reactive baseline starts a fresh stack for each fault and runs it in real time, because a faster clock changes the PLC's control loop (see Stage 2). A full run of all six faults takes a long time; `--plot-only` redraws the plots from the saved tables.

The OpenPLC web page is at http://localhost:8080 (OpenPLC's default login). The OPC UA gateway is at `opc.tcp://localhost:4840/stenter/`; any OPC UA client (for example UaExpert) can browse it anonymously. For tests and demos the twin can run faster than real time: `TWIN_SPEED_FACTOR=10`. The PLC's own timers always run in real time.

## Project layout

```
settings.py               all machine values in one place
twin/fan.py               circulation fan and motor
twin/heating_zone.py      burner, zone temperature, damper, thermocouples
twin/conveyor.py          left and right chain
twin/safety_relay.py      hardwired e-stop circuit
twin/machine.py           the whole section: state, commands, sensors with noise
twin/faults.py            the six simulated faults
twin/field_io.py          Modbus register map of the twin
twin/field_server.py      the twin as a Modbus TCP field device
twin/stage1_sequence.py   stand-in start and stop sequence (Stage 1 only)
twin/run_healthy.py       runs a healthy day and writes the results
plc/program/stenter.st    the PLC program (Structured Text)
plc/Dockerfile            OpenPLC Runtime with the program compiled in
plc/configure_openplc.py  registers the program and the twin as slave device
plc/link.py               talks to the PLC and the twin from outside (tests, demo)
plc/stack.py              starts and stops the Docker stack from Python
plc/demo_stage2.py        normal day and emergency stop demo
plc/reactive_baseline.py  runs each fault with the PLC alone and records the trip
gateway/tags.py           which PLC address becomes which OPC UA variable
gateway/server.py         the OPC UA gateway (asyncua)
gateway/browse.py         prints the address space as a client sees it
tests/                    pytest checks
```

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

OpenPLC's own Modbus server (for the OPC UA gateway and the tests) gives access to `%MW0..` at holding register 1024 and up: operator commands (start, stop, reset, hold), status (state, first-out trip code, warnings) from Stage 4, the advice block (`%MW20..%MW26`), from Stage 5 a log of the last 8 state changes (`%MW30..%MW38`), and from Stage 6 the operator's advice and alarm commands (`%MW4`, `%MW7`, `%MW8`), the safe action status (`%MW23`, `%MW27`), the PLC clock (`%MW28..%MW29`) and 11 alarms of 4 words each (`%MW40..%MW83`).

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

- **A faster simulated clock changes the control loop.** Running the twin 10 times faster than real time left the zone about 4 C below its set point, because the PLC's PI integrates on its own real-time clock while the heat moved 10 times faster. The interlock tests still use the faster clock (they check limits, not control quality) and hold the simulated zone at the set point while the PLC waits for "at temperature"; the demo above runs in real time. (Stage 5 removes this limit by speeding up the PLC as well.)
- **A one-shot reset can be lost.** OpenPLC sees the twin through a 100 ms poll. A reset pressed in the same instant as the safety reset was correctly refused, because the PLC still saw the relay as off. Operator, demo and tests now wait until the PLC shows no active interlock.
- **The fan wheel must keep coasting after a safety reset.** A first version of the twin stopped the wheel at once when the drive got its power back. The twin now keeps coasting without a run command, and catches the turning wheel at its present speed when a run command comes (a "flying restart").

## Stage 3: simulated faults and the reactive baseline

The twin can now be given six faults (a seventh, the stuck burner valve, was added in Stage 6). All of them are **simulated**. Each one has a start time (simulated seconds) and a severity from 0 to 1. At severity 1 the fault behaves as the values in [settings.py](settings.py) describe; at 0.5 it develops half as fast or is half as bad.

| Fault | What happens in the twin | What severity scales |
|---|---|---|
| Thermocouple failure (the real fault) | A bad contact in the hot junction of T3. While cold, T3 reads correctly. Above 140 C at the sensor tip, its reading turns erratic, more so as it gets hotter. Higher still, the contact opens for a moment now and then, and the input card then reads 400 C, the top of its range (upscale burnout). The zone itself is not affected. | size of the erratic error and how often the contact opens |
| Thermocouple drift | T3 reads too high, by 2 C more every minute. | drift rate |
| Bearing wear | Friction in the fan motor bearing grows over 25 minutes, so current and winding temperature creep up. Then the bearing seizes within 20 s. | how fast it wears out |
| Contactor chatter | The line contactor on the fan VFD's supply drops out for short moments, more often and for longer as the fault develops. Each drop-out is an undervoltage for the VFD: its output stops, the fan wheel coasts, the run feedback drops, and the VFD catches the turning wheel again when the power comes back (flying restart). | how fast it gets worse |
| Sticky damper | The damper linkage sticks: the actuator does not move for errors smaller than 20 %, and moves at half speed otherwise. | stick band and slowdown |
| Chain desync | The follower (right) chain drive slips behind the master, 0.5 % more every minute. | slip rate |
| Burner valve stuck (Stage 6) | The modulating gas valve sticks open: the burner fires at least 70 % whatever the PLC asks, so the zone really overheats and all three thermocouples agree. The safety gas valve still shuts when the PLC disables the burner. | the lowest firing it sticks at |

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

## Stage 5: the Fault Detective

The Fault Detective watches the PLC's tags and warns before a trip. It has two methods, both trained on **healthy runs only**:

- **Physics residuals.** Each sensor is compared with what it should read. A residual is "measured minus expected". The expected value comes from physics or from the neighbouring sensors, never from the fault. On a healthy machine each residual stays inside a narrow band; a developing fault pushes it out.
- **An Isolation Forest** (scikit-learn). It is told nothing about physics. It learns which combinations of simple features (averages and spreads over the last minute) are normal, and flags windows that look like no healthy window.

Both only use data up to the moment they judge, as they would live. A test checks this: what the detector says at a moment does not change when later data arrives.

### Running the PLC and the twin 10 times faster

Training and testing needs many runs of the whole machine with the real PLC. In real time that is far too slow, and Stage 2 showed that speeding up only the twin changes the PLC's control loop. So now the PLC runs faster too.

OpenPLC does not read the computer clock for its timers. Each scan it adds the task interval (50 ms) to the PLC's own time, and the PI controller also integrates 50 ms per scan. [plc/speed_patch.py](plc/speed_patch.py) changes two lines of OpenPLC during the Docker build: the pause between scans and the pause between polls of the twin are divided by `PLC_SPEED_FACTOR`. With `PLC_SPEED_FACTOR=10` and `TWIN_SPEED_FACTOR=10`, the twin, the PLC timers and the PI all run 10 times faster together. Without the variable, OpenPLC behaves as before.

To check it, the six Stage 3 fault runs were repeated at 10x with the same seed:

| Simulated fault | PLC trip, real time (Stage 3) | PLC trip, 10x | Trip after fault start, real time | Trip after fault start, 10x |
|---|---|---|---|---|
| Thermocouple failure | over-temperature | over-temperature | 17.6 min | 17.7 min |
| Thermocouple drift | over-temperature | over-temperature | 21.5 min | 21.8 min |
| Bearing wear | fan overcurrent | fan overcurrent | 25.3 min | 25.2 min |
| Contactor chatter | fan run feedback lost | fan run feedback lost | 10.7 min | 12.2 min |
| Sticky damper | damper not following | damper not following | 3.6 min | 3.3 min |
| Chain desync | chain speed mismatch | chain speed mismatch | 10.8 min | 10.9 min |

Every fault ended in the same trip. For the sticky damper the time from RUNNING to the trip was 89.7 s at 10x against 90.1 s in real time; the difference in the table comes from the warm start, which ends at the edge of the 175 C "at temperature" band, where sensor noise decides when the 60 s timer starts. In that run the zone temperature and burner output at 10x followed the real-time run within 0.3 C and about 1 %. Contactor chatter differs because it is decided by single drop-outs: replaying the same seed in the twin alone, two drop-outs lasted exactly 2.00 s, right at the PLC's 2 s limit. In real time one of them tripped; at 10x the PLC tripped on the next drop-out, which lasted 2.20 s.

### Training and test runs never share a seed

| Runs | Seeds | Used for |
|---|---|---|
| 8 healthy runs | 101 to 108 | training (the only data either method learns from) |
| 8 healthy runs | 201 to 208 | test: false alarms |
| 18 fault runs, 3 per fault | 301 to 303 | test: warning time before the PLC trip |

A healthy run is a fresh twin and PLC with its own seed: a cold or warm start, heat-up, 25 to 35 minutes of production in which the operator changes the chain speed one to three times (between 25 and 40 m/min) and sometimes holds production for a few minutes, then a stop. Fault runs are started as in Stage 3, all at severity 1. Each run was recorded once per simulated second, with the gateway's own code that reads and decodes the PLC's registers, so the detector sees the same tags, names and units as an OPC UA client. A warning on a fault run before the fault started would count as a false alarm; there were 0 in 18 fault runs.

### The physics residuals

| Residual | Expected value | Healthy band |
|---|---|---|
| T1, T2, T3 against the other thermocouples | 10 s average of each thermocouple minus the median of the three (they sit in the same zone) | from -2.5 to 2.3 C, depending on the sensor |
| T1, T2, T3 jumpiness | 30 s spread of each thermocouple's difference from the median | up to 1.0 to 1.4 C |
| Fan current against the fan law | torque grows with speed squared and with air density; learned from training: current = 5.73 A + 19.00 A x (speed / 1465 rpm)^2 x density ratio | -0.58 to 0.61 A |
| Fan speed dips | speed below its highest value of the last minute, while the speed command is steady | down to -34 rpm |
| Damper against an actuator model | a healthy actuator moving towards the command at its learned speed (1.45 %/s) | -3.9 to 3.7 % |
| Chain follower against master | gap between the chains in % of the master speed, at a settled speed | -0.85 to 0.90 % |

Each band is the range seen in the training runs, widened by half its width (never narrower than the sensor noise allows). A residual warns when it stays outside its band for 5 samples in a row. Fan speed dips are the exception: a dip lasts a second or two, so they warn when there are 3 separate dips within 5 minutes.

### The Isolation Forest

The forest builds many random trees. Each tree splits the healthy windows at a random feature and a random value, again and again. A window unlike the healthy ones is isolated after only a few splits; a normal one needs many. The average number of splits gives the score.

There is one forest per machine part, each on that part's few features: fan (speed and current average and spread, winding temperature rise, run feedback missing), heating zone (zone temperature, thermocouple spread and how much it varies, burner output), damper (error between command and position, and its spread) and chain (gap and speed). A window is judged every 10 s, over the last 60 s, only in steady operation: fan running at a settled speed and no change of machine state in the window. The threshold of each forest is just below the lowest score of any healthy training window (3319 windows), and the forest warns when 3 windows in a row are below it.

### Results

**False alarms: 0 in 8 unseen healthy runs** (9.0 hours of operation, seeds the detector never saw), and 0 in the 8 training runs. This is a small sample: it shows that the bands and thresholds are not tight enough to fire on normal start-ups, speed changes, holds and stops, not that false alarms can never happen.

**Warning before the PLC trip**, for every fault run:

| Simulated fault | PLC trip | Warning before the trip (seeds 301 / 302 / 303) | First clue | Anomaly model alone |
|---|---|---|---|---|
| Thermocouple failure | over-temperature | 2.8 / 5.2 / 2.9 min | T3 jumpiness (301, 302); the heating-zone forest, on thermocouple spread variation (303) | 2.6 / 5.0 / 2.9 min |
| Thermocouple drift | over-temperature | 20.8 / 20.8 / 20.5 min | T3 against the other thermocouples | 20.3 / 20.4 / 20.2 min |
| Bearing wear | fan overcurrent | 6.0 / 5.8 / 5.9 min | fan current against the fan law | no warning |
| Contactor chatter | fan run feedback lost | 9.9 / 10.5 / 6.7 min | fan current against the fan law (301); fan speed dips (302, 303) | no warning |
| Sticky damper | damper not following | 1.4 / 1.4 / 1.4 min | damper against the actuator model | no warning |
| Chain desync | chain speed mismatch | 8.3 / 8.3 / 8.3 min | chain follower against master | no warning |

Every fault was warned before the trip, and the first clue names the faulty part, not the symptom the PLC trips on. On the thermocouple failure and the drift, the PLC says "over-temperature", the Fault Detective says T3. The warning time is short where the fault itself is fast: the sticky damper only shows when the damper is commanded to a new position, and the PLC trips 90 s later.

![Thermocouple failure, Fault Detective](results/stage5/detect_thermocouple_failure_seed302.png)

*The real fault, simulated (seed 302). T3 starts to jump about late in the heat-up while T1 and T2 stay smooth. Its jumpiness residual (middle) leaves the healthy band and the first warning comes 5.2 minutes before the PLC trips on "over-temperature". The heating-zone forest (bottom) drops below its threshold at almost the same moment, without being told that the three thermocouples should agree.*

The plots for all 18 fault runs are in [results/stage5](results/stage5), and every number above is in [results/stage5/detection.json](results/stage5/detection.json).

### What each method catches that the other misses

**The physics residuals catch a value that is normal on its own but wrong for the situation.** With a worn bearing the fan current was about 0.4 to 0.5 A above normal when the residual warned, and 1.2 to 1.4 A above normal just before the trip. In the healthy training runs the fan current ranged from 15.9 to 21.4 A in steady running (cold air is denser and takes more power), so to the forest the worn bearing's current looks normal. The fan law says it is too high for this speed and this air density, and the residual saw it about 6 minutes before the trip. The same holds for the damper (a normal position, but not where the command sent it) and the chain (two normal speeds, slowly drifting apart). The residuals also judge start-ups and short events: a fan speed dip of a second or two, which the forest never judges because it only looks at steady windows. In these runs the forest gave no warning before the trip for four of the six faults.

**The Isolation Forest catches a combination nobody wrote a rule for.** It found both thermocouple faults almost as early as the residuals (within half a minute, once a little earlier) although nobody told it that three thermocouples in one zone must agree: it only saw that the spread between them had never looked like that on a healthy machine. Its value is for faults nobody has thought of yet, where there is no residual to break. Its weakness is the other side of that: a small change in one signal, inside the normal range of that signal, is not unusual enough. The six simulated faults each have a residual written for them, so these runs cannot show a fault that only the forest catches; that would need a fault outside the list.

### What live testing revealed

- **At 10x the comms watchdog is 10 times more sensitive.** One healthy training run (seed 106) tripped "field I/O comms lost" while stopping. The twin had stalled for about 1.4 s of real time, most likely a pause of the Docker host. The PLC's 2 s comms limit is 0.2 s of real time at 10x. The run was repeated and finished cleanly. Other runs had gaps in the recording of up to 21 s of simulated time without a trip. A trip like this is the simulation, not the machine, and a run with one is not used.
- **The anomaly model was changed twice after seeing the fault results.** The first version judged every window, including start-ups and stops. Those are rare even on a healthy machine, so they gave the lowest training scores and the threshold ended so low that no fault reached it before the trip. The second version only judged steady windows, but used one forest over all 13 features: a tree splits on the changed feature only about once in 13 splits, so a window far off in one signal is hardly easier to isolate. Splitting it into one forest per machine part fixed that for the thermocouple faults. The threshold rule (lowest healthy training score) was never changed, and the false alarm count stayed at 0 in 8 unseen healthy runs.
- **"5 samples in a row" ignored chatter dips.** In one chatter run the first warning came only 0.6 minutes before the trip: each dip was clearly outside the band but too short. Counting dips instead (3 within 5 minutes) moved the warning to 10.5 minutes before the trip. This was also changed after seeing the results.
- **Ramps are not faults.** While the fan or the chains speed up, the motor draws extra current and the two chains are briefly apart, even on a healthy machine. With ramps included, the healthy chain band was about 8.5 % wide. The fan law and chain residuals now only count at a settled speed, and the chain band is under 2 % wide.
- **A test saw state jumps that never happened.** A test samples the PLC state every 50 ms and checks every change against the allowed transitions. In two runs it reported a jump past a state (STOPPED to STARTING, then STARTING to STOPPED). The PLC program cannot make those moves: the sampler had missed a state that lasted a single 50 ms scan (STOPPING ends at once when the zone is already cool). The PLC now logs its last 8 state changes (`%MW30..%MW38`), and the test reads every change from that log instead of guessing from samples.
- **The heat balance was not checked in this stage.** The thermocouple faults were caught by comparing the thermocouples with each other. The heat balance residual was added in Stage 6.

## Stage 6: alarms, advice and diagnosis

Stage 5 warned before every trip. Stage 6 turns the warning into something an operator and a technician can act on, and lets the PLC accept a safe action without ever giving up control:

- the PLC has alarms with priority, time stamp and acknowledgement, following the ideas of ISA-18.2, and shows the Fault Detective's advice as its own low priority alarm;
- the PLC accepts a suggested safe action only if its program allows it in the present state, and only after the operator presses accept;
- the Fault Detective ranks the suspected components with evidence, estimates the time to the trip, and writes a fault report after each warning;
- a heat balance tells a wrong thermocouple from a zone that is really too hot, and a seventh simulated fault (a stuck burner gas valve) gives a real over-temperature to test it on;
- tests prove that no advice can stop an interlock from tripping.

### PLC alarms, following the ideas of ISA-18.2

This follows the ideas of ISA-18.2; it is not a certified implementation. Every alarm is one instance of a small function block (`PlantAlarm` in [plc/program/stenter.st](plc/program/stenter.st)) with four PLC words:

| Word | Meaning |
|---|---|
| status | bit 0 active (the condition is present), bit 1 unacknowledged |
| priority | 1 low, 2 medium, 3 high |
| since hours, since seconds | PLC clock when it last became active |

Each new activation gets a new time stamp and must be acknowledged again. An alarm whose condition goes away before anyone acknowledged it stays visible as "returned, unacknowledged" until it is. The PLC clock counts the PLC's own 50 ms scans, so time stamps follow the PLC even when the simulation runs faster than real time.

| No. | Alarm | Priority |
|---|---|---|
| 1 to 9 | the interlocks: emergency stop, door open, fan overcurrent, over-temperature, chain speed mismatch, damper not following, fan not at speed, fan run feedback lost, field I/O comms lost | high |
| 10 | fan motor current above 110 % (warning, no trip) | medium |
| 11 | Fault Detective advice | low |

State-based suppression: with the machine STOPPED, an open door or a pressed e-stop is normal (maintenance), so the trip alarms are suppressed. Lost field I/O is always an alarm. The operator acknowledges one alarm by writing its number to `%MW8`, or all with 99. In OPC UA each alarm is a folder `Alarms/<Name>` with its words, the priority as text, and three values worked out by the gateway: `Active`, `Unacknowledged` and `ActiveSince` (seconds of PLC clock).

### Advice and the safe actions the PLC may accept

The Fault Detective writes three codes through the gateway (warning level, suspected component, suggested safe action). The PLC treats them as information:

- Any valid advice raises alarm 11 (low priority). Codes outside the known ranges are ignored, also when they reach the PLC without the gateway's checks.
- A suggested safe action is only offered if it fits the present state. The PLC shows its decision in `%MW27`: no action suggested, waiting for the operator, accepted and in force, or not allowed in this state.
- Nothing changes until the operator presses accept (`%MW4`). The action then holds until the operator ends it (`%MW7`) or the machine stops, trips or goes idle.

| Safe action | Allowed in | What the PLC does |
|---|---|---|
| reduce fan speed | RUNNING, HELD | fan speed command to 75 % (still enough air for the burner) |
| reduce chain speed | RUNNING | chain speed command to 20 m/min |
| controlled stop | STARTING, RUNNING, HELD | the same stop as the operator's stop button: burner off, fan runs on to cool |

A speed is only ever lowered: the PLC takes the smaller of the operator's speed and the limit (`MIN(...)`), never a value from the advice.

### No advice can block an interlock

The golden rule: the Fault Detective never writes outputs and never overrides an interlock. Two kinds of test check it.

[tests/test_advice_cannot_block_interlocks.py](tests/test_advice_cannot_block_interlocks.py) reads the Structured Text itself, so it covers every value, not only the ones a live test tries:

- the interlock section reads no advice value;
- the trip into FAULT does not depend on advice, and runs after the advice handling and before the state logic, in every state;
- the output permissives (fan, burner, chain) read no advice value;
- advice values reach only the variables of the advice handling, and the speed commands only through `MIN(...)`.

The test was checked by planting three violations in a copy of the program: an over-temperature interlock that only counts with no safe action suggested, a trip into FAULT that waits while an action is in force, and a burner permissive that lets an "alarm" advice override a trip. Each one was caught by two of the six tests.

There is one indirect path, and the test pins it down as the only one: the "fan not at speed" interlock asks for 95 % of the speed the fan is commanded to, so with the reduced fan speed accepted it asks for 95 % of 75 %. That is the same rule as for any speed the PLC sets, and the interlock still trips.

[tests/test_plc_interlocks.py](tests/test_plc_interlocks.py) does the same on the running PLC: with each of the three safe actions accepted, and with nonsense codes, it forces an over-temperature, a fan overcurrent and a chain mismatch. Before forcing the trip it checks that the advice really is in the PLC and the action really is in force. All 11 combinations tripped within 5 s (the 12th, a chain mismatch after an accepted stop, cannot be provoked: the chain is already off).

### The heat balance: a wrong sensor or a hot zone?

The zone temperature changes with the heat that goes in and out:

    dT/dt = b x burner firing + f x (fan speed)^3 - (w + d x damper + v x chain speed) x (T - ambient)

burner and fan power in, walls, exhaust and fabric out. The five coefficients are learned from the healthy training runs only. Every term has a known sign, so the fit keeps all of them at zero or above (non-negative least squares); a plain fit gave a negative wall loss on short test data, which fits the numbers and makes no physical sense. For each moment the Fault Detective starts from the median thermocouple 10 minutes earlier and steps this balance forward with the measured burner firing, fan speed, damper and chain speed. Each thermocouple is then compared with that temperature.

![Drift against stuck valve](results/stage6/heat_balance_drift_vs_stuck_valve.png)

| Recorded fault runs (seeds 301 to 303) | T1 and T2 against the heat balance, before the trip | T3 against the heat balance, before the trip |
|---|---|---|
| Thermocouple drift | -1.5 to -0.1 C, never out of band | 42.0 to 42.5 C above it, out of band 5.8 to 6.0 min after the drift started |
| Burner valve stuck (zone really overheats) | -1.3 to 0.2 C, never out of band | -0.5 to -0.4 C, never out of band |
| Thermocouple failure (erratic, then open) | -0.6 to 1.3 C, never out of band | out of band in 2 of 3 runs, 16.2 and 16.9 min after the fault started |

So the heat balance does tell the two apart: with a drifting T3 it agrees with T1 and T2 and puts T3 42 C away from what the burner can explain; with a stuck valve all three thermocouples agree with it while the zone climbs to the trip. Without it, three thermocouples that agree could in principle all be wrong together (a common cold junction or input card); the heat balance checks them against the energy that went in.

What it did not do: in these runs it never warned earlier than comparing the thermocouples with each other, and it says little about the erratic thermocouple, whose errors average out. It needs 10 minutes of history, so it is not available in the first 10.5 minutes after power-up, and in these runs the faults start 5 to 6 minutes after power-up. On a machine that runs all day this is a short gap after each start.

### The burner, and a seventh fault

A second new residual compares the burner's firing feedback with the PLC's firing command through the normal lag of the valve and flame (learned from training: 9 s; the twin uses 8 s, sampled once per second). The new simulated fault, a modulating gas valve stuck open at 70 % firing, gives a real over-temperature: the PLC lowers its command to 0, the burner keeps firing, and the zone heats up until the over-temperature interlock trips about 25 minutes later.

![Stuck burner valve](results/stage6/detect_burner_valve_stuck_seed301.png)

*The PLC's command (blue) falls to 0 while the firing (orange) stays at 70 %. The residual leaves its healthy band within seconds. The heating-zone anomaly model never flags it: its burner feature is the PLC's command, which looks normal.*

### Detection with the Stage 6 changes

The detector was retrained with the two new residuals and the fixes listed under "What live testing revealed" below, on the same training runs. Same test runs as Stage 5, plus the three stuck valve runs:

**False alarms: 0 in 8 unseen healthy runs** (9.0 hours of operation), and 0 in the 8 training runs. Still a small sample.

| Simulated fault | Warning before the trip, Stage 5 (seeds 301 / 302 / 303) | Stage 6 | First clue, Stage 6 |
|---|---|---|---|
| Thermocouple failure | 2.8 / 5.2 / 2.9 min | 2.8 / 5.2 / 2.9 min | T3 jumpiness (301, 302); the heating-zone forest (303) |
| Thermocouple drift | 20.8 / 20.8 / 20.5 min | 20.8 / 20.8 / 20.5 min | T3 against the other thermocouples |
| Bearing wear | 6.0 / 5.8 / 5.9 min | 9.4 / 9.9 / 9.5 min | fan current against the fan law |
| Contactor chatter | 9.9 / 10.5 / 6.7 min | 10.1 / 10.5 / 11.0 min | burner firing below its command (301, 303); fan speed dips (302) |
| Sticky damper | 1.4 / 1.4 / 1.4 min | 1.4 / 1.4 / 1.4 min | damper against the actuator model |
| Chain desync | 8.3 / 8.3 / 8.3 min | 9.6 / 9.5 / 9.5 min | chain follower against master |
| Burner valve stuck | (new) | 24.6 / 24.9 / 24.8 min | burner firing against its command |

The bearing and chain warnings came earlier because their healthy bands got narrower: fan law from -0.58..0.61 A to -0.45..0.40 A, chain from -0.85..0.90 % to -0.52..0.31 %. The old bands had been widened by a few bad samples, see below. All bands are in [results/stage6/diagnosis.json](results/stage6/diagnosis.json). For two chatter runs the first clue is now the burner going out, a side effect of the contactor; the ranking still names the contactor.

### Root-cause ranking

Each residual that is out of its band adds evidence to the component it points at, in proportion to how far out it is (in band half-widths, capped so one wild value cannot drown the rest). The anomaly model adds a little to every component of the part it flags, but only where its own rule fired. The burner residual counts by direction: firing above the command points at the gas valve; firing below the command means the burner went out while the PLC wanted it, which in this machine mostly happens when the fan's line contactor drops out (the PLC only allows the burner with the fan's run feedback on). The report lists up to three suspects, only those with evidence, each with a sentence that has the numbers and what a technician should check.

**Result: the right component was ranked first in 21 of 21 fault runs** at the moment of the first warning, and again 3 minutes later in every run that had not tripped by then.

| Simulated fault | Ranked first (seeds 301 / 302 / 303) | Warning code at the first warning | Suggested safe action |
|---|---|---|---|
| Thermocouple failure | thermocouple T3, all three | alarm (301, 302), watch (303: only the anomaly model had fired) | none |
| Thermocouple drift | thermocouple T3, all three | warning | none |
| Bearing wear | fan motor bearing, all three | warning | reduce fan speed |
| Contactor chatter | fan VFD line contactor, all three | alarm | controlled stop |
| Sticky damper | exhaust damper, all three | alarm | none |
| Chain desync | chain follower drive, all three | warning | reduce chain speed |
| Burner valve stuck | burner gas valve, all three | warning | controlled stop |

For the thermocouples and the damper there is nothing useful to do while running: the PLC's own interlock keeps watching them, and the check waits for the next planned stop.

### Time to trip

The estimate follows the trend of the value that is heading for its trip limit, over the last 2 minutes: the hottest thermocouple towards 210 C, the fan current towards 35.6 A, the chain gap towards 1.5 m/min. For a drifting thermocouple the drift rate is the trend of its gap to the other two (the zone itself also moves). The damper trip is a timer, so its estimate is the time left on it. An erratic thermocouple and a chattering contactor can trip at any moment, and the estimate says so instead of giving a number.

| Simulated fault | Real minutes to trip / estimate, at the first warning | Real / estimate, 3 minutes later |
|---|---|---|
| Thermocouple failure | 2.8 to 5.2 / "at any moment" | |
| Thermocouple drift | 20.5 to 20.8 / 50.2 to 64.8 | 17.5 to 17.8 / 14.3 to 14.7 |
| Bearing wear | 9.4 to 9.9 / 488 to 595 | 6.4 to 6.9 / 349 to 457 |
| Contactor chatter | 10.1 to 11.0 / "at any moment" | |
| Sticky damper | 1.4 / 1.4 | (tripped before) |
| Chain desync | 9.5 to 9.6 / 16.1 to 16.9 | 6.5 to 6.6 / 6.0 to 6.4 |
| Burner valve stuck | 24.6 to 24.9 / no estimate (falling) | 21.6 to 21.9 / 15.0 to 15.6 |

At the first warning the fault has only been visible for a minute or so, and a trend over 2 minutes still includes healthy data; 3 minutes later the estimates for the drift, the chain and the stuck valve are within a few minutes, on the safe (early) side. The bearing estimate is useless and is reported as it is: the current creeps up slowly, then the bearing seizes and trips the overcurrent at once. A trend cannot see a seizure coming; the advice still suggests reducing the fan speed. For the stuck valve, at the first warning the hottest thermocouple was still falling over the last 2 minutes, as it was before the fault, so there was no upward trend yet.

### The fault report

After each warning the Fault Detective writes a short report, like the fault log a maintenance engineer writes for a senior engineer: what happened, the evidence, the likely cause, what to check, and what the PLC did (advisory alarm, the operator's decision, any trip). The live advisor rewrites it as the evidence and the PLC's actions change. One example per fault, from the recorded runs: [results/stage6/example_reports](results/stage6/example_reports).

### The Fault Detective live, with an operator

[detective/trials.py](detective/trials.py) runs each fault again on a fresh stack, with the same seed and start as the recorded runs, but now with the Fault Detective live in the loop. It reads every tag through the OPC UA gateway and writes its advice back through the gateway as the advice user (password from `.env`); it never talks to the PLC directly. A simulated operator at the HMI acknowledges the advisory alarm and accepts the suggested safe action 60 s after the PLC offers it. The PLC decides everything else. 21 trials, 3 per fault (seeds 301 to 303); "without advice" is the recorded run with the same fault and seed.

| Simulated fault | Advice, minutes after the fault started | Suggested, accepted after | Fault start to the end, with advice | Without advice |
|---|---|---|---|---|
| Thermocouple failure | 14.2 / 15.9 / 14.8, "alarm", T3 | nothing to do while running | trip (over-temperature) at 17.1 / 20.1 / 17.2 min | trip at 16.8 / 19.7 / 17.1 min |
| Thermocouple drift | 1.1 / 1.2 / 1.2, "warning", T3 | nothing to do while running | trip (over-temperature) at 21.8 / 21.9 / 21.7 min | trip at 21.8 / 21.8 / 21.6 min |
| Bearing wear | 16.1 / 15.4 / 16.3, "warning", bearing | reduce fan speed, 1.0 to 1.1 min | trip (fan overcurrent) at 25.3 / 25.3 / 25.3 min | trip at 25.2 / 25.3 / 25.3 min |
| Contactor chatter | 1.3 / 3.0 / 1.1, "alarm", contactor | controlled stop, 1.0 to 1.1 min | stopping from 2.1 to 4.1 min, then trip (fan run feedback lost) at 12.5 / 14.1 / 11.9 min | trip at 12.0 / 14.1 / 11.9 min |
| Sticky damper | 2.4 / 2.0 / 2.1, "alarm", damper | nothing to do while running | trip (damper not following) at 3.7 / 3.3 / 3.3 min | trip at 3.3 / 3.4 / 3.2 min |
| Chain desync | 1.4 / 1.5 / 1.6, "warning", chain follower | reduce chain speed, 1.0 to 1.1 min | trip (chain speed mismatch) at 16.4 / 16.1 / 16.0 min | trip at 10.8 / 10.9 / 10.8 min |
| Burner valve stuck | 0.4 / 0.5 / 0.3, "warning", burner gas valve | controlled stop, 1.0 to 1.1 min | **no trip**: normal stop, fully stopped (cooled) at 30.8 / 31.0 / 30.6 min | trip (over-temperature) at 24.9 / 25.2 / 25.1 min |

What the advice changed, fault by fault:

- **Stuck burner valve: the trip was avoided** in all 3 runs. The accepted stop disabled the burner, the safety gas valve shut off the stuck valve, and the fan cooled the zone in a normal stop.
- **Chain desync: the trip came about 5 minutes later.** The slip grows as a percentage of the speed, so at 20 m/min instead of 30 m/min the gap needs longer to reach the 1.5 m/min limit. Time to finish the batch or plan the stop; the interlock still tripped in the end.
- **Contactor chatter: production stopped in order 9.8 to 10.1 minutes before the trip, but the trip still came.** In STOPPING the PLC keeps the fan running to cool the zone, and the chattering contactor tripped "fan run feedback lost" during that run-on, at the same time as without advice. The burner was already off and the chain stopped when it tripped.
- **Bearing wear: no change.** The fan at 75 % draws less current, but the trip comes when the bearing seizes at the end of its life, and that happens at any speed. The advice gave 9.0 to 9.9 minutes of notice to plan a bearing change, but the suggested action did not help. A controlled stop would have been the better advice here; it was not changed after seeing this, to keep the results honest.
- **Thermocouples and damper: same trip, earlier knowledge.** There is no safe action for a sensor or a linkage while running. The operator knew which part to blame, 1.2 to 20.7 minutes before the trip; on the real machine of my story this is the part that took hours.

Each trial left one fault report: [results/stage6/trials](results/stage6/trials).

### What live testing revealed

- **The gateway owns the advice words.** The gateway writes its own advice to the PLC again whenever the PLC's echo differs, so a test that wrote advice straight into the PLC was racing it. Two live tests failed now and then. The PLC tests now start only the twin and the PLC. The race also showed a weakness in the interlock test: it did not check that the advice was really in force before forcing the trip, so a pass could have been without any advice. It now checks the advice words and the action first.
- **A 60 s mean of one or two samples.** The fan law and chain residuals average over the last minute, but only over samples where the fan or chain is steady. When it stops being steady, the window empties sample by sample, and the "mean" ended up as one left-over restart surge. This had widened the healthy bands and made one chatter run look like a worn bearing. A mean now needs at least 30 samples; the same rule keeps the very first seconds of a run from counting as "steady".
- **The fan law only holds for a driven fan.** It now also needs the VFD's run feedback on for the whole minute.
- **A plain least squares heat balance fitted the data with a negative wall loss.** Non-negative least squares keeps it physical.
- **Changed after seeing the results**, all on the diagnosis, not on the detection thresholds: the burner residual counts by direction (it had named the burner for two chatter runs); the trend for the time to trip uses 2 minutes instead of 5, and the drifting thermocouple's gap instead of its reading; an erratic thermocouple counts as "can trip at any moment" when its jumpiness is out of its healthy band (a fixed 5 C before); the anomaly model only counts where its own rule fired.
- **The advisor withdrew its advice while the action it asked for was in force.** After the fan was slowed, the fan law was not judged for a minute, the warning went quiet, and the advisor took its advice back and later raised a new one. It now holds its advice while a safe action is in force.
- **The OPC UA client lost the gateway once**, when a reply came after the client's 4 s limit while the detector was busy. The advisor now reconnects, with a 15 s limit.
- **Two trials tripped on "field I/O comms lost"**, which is the 10x simulation, not the fault: at 10x the PLC's 2 s comms limit is 0.2 s of real time, and the advisor now runs the detector on the same computer every simulated 10 s. Both runs were repeated. On a real machine the advisor would run on its own computer.

## How to run

```
pip install -r requirements.txt
python -m twin.run_healthy                      # Stage 1: the twin on its own
cp .env.example .env                            # then choose your own advice password
docker compose up -d --build                    # twin + OpenPLC + OPC UA gateway
python -m gateway.browse                        # Stage 4: print the OPC UA address space
python -m plc.reactive_baseline                 # Stage 3: every fault, PLC only, real time
python -m plc.reactive_baseline sticky_damper   # Stage 3: one fault
python -m detective.runs healthy 101 102        # Stage 5: record healthy runs (twin + PLC at 10x)
python -m detective.runs fault bearing_wear 301 # Stage 5: record a fault run
python -m detective.evaluate                    # Stage 5: train on seeds 101-199, test on the rest
python -m detective.evaluate_diagnosis          # Stage 6: the same, with ranking, time to trip, reports
python -m detective.trials all 301              # Stage 6: fault runs with the advisor and an operator in the loop
python -m detective.advisor                     # Stage 6: the advisor live against the running stack
python -m pytest -m "not plc"                   # quick tests, no Docker
python -m pytest                                # all tests, starts Docker itself
```

The reactive baseline starts a fresh stack for each fault and runs it in real time (it was made before the PLC speed-up of Stage 5). A full run of all six faults takes a long time; `--plot-only` redraws the plots from the saved tables.

The OpenPLC web page is at http://localhost:8080 (OpenPLC's default login). The OPC UA gateway is at `opc.tcp://localhost:4840/stenter/`; any OPC UA client (for example UaExpert) can browse it anonymously. For tests and demos the twin can run faster than real time: `TWIN_SPEED_FACTOR=10`. Alone, that leaves the PLC in real time; with `PLC_SPEED_FACTOR=10` as well, the whole machine runs 10 times faster (Stage 5).

## Project layout

```
settings.py               all machine values in one place
twin/fan.py               circulation fan and motor
twin/heating_zone.py      burner, zone temperature, damper, thermocouples
twin/conveyor.py          left and right chain
twin/safety_relay.py      hardwired e-stop circuit
twin/machine.py           the whole section: state, commands, sensors with noise
twin/faults.py            the seven simulated faults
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
plc/speed_patch.py        lets OpenPLC run faster than real time, in step with the twin
gateway/tags.py           which PLC address becomes which OPC UA variable
gateway/server.py         the OPC UA gateway (asyncua)
gateway/browse.py         prints the address space as a client sees it
detective/runs.py         records healthy and fault runs of the whole machine
detective/residuals.py    physics residuals and their healthy bands
detective/anomaly.py      Isolation Forests, one per machine part
detective/detector.py     both methods together: warnings and first clue
detective/evaluate.py     trains on healthy runs, tests on other seeds, draws the plots
detective/diagnosis.py    root-cause ranking with evidence, time to trip, advice codes
detective/report.py       the fault report written after each warning
detective/advisor.py      the Fault Detective live: reads and writes through OPC UA only
detective/trials.py       fault runs with the advisor and a simulated operator in the loop
detective/evaluate_diagnosis.py  Stage 6 evaluation on the recorded runs
tests/                    pytest checks
```

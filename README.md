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

## How to run

```
pip install -r requirements.txt
python -m twin.run_healthy
python -m pytest
```

The run writes a table and the plots to `results/stage1/`.

## Project layout

```
settings.py               all machine values in one place
twin/fan.py               circulation fan and motor
twin/heating_zone.py      burner, zone temperature, damper, thermocouples
twin/conveyor.py          left and right chain
twin/machine.py           the whole section: state, commands, sensors with noise
twin/stage1_sequence.py   stand-in start and stop sequence (the PLC takes over in Stage 2)
twin/run_healthy.py       runs a healthy day and writes the results
twin/plots.py             plots
tests/                    pytest checks
```

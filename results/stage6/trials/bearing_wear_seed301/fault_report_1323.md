# Fault report: fan motor bearing suspected

Run time 0:22:04, simulated bearing wear, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: fan current vs fan law.

Latest assessment, at run time 0:27:09. Expected time to a PLC trip if nothing changes: about 238 minutes (fan current trend +0.091 A/min from 13.95 A towards the 35.6 A trip; a bearing that seizes can trip sooner).

## Evidence

1. **fan motor bearing** (evidence score 1.5): Fan motor current is +1.02 A above the fan law for this speed and air temperature (healthy: within 0.40 A), with no change in the load.

No other component shows evidence.

## Likely cause

Fan motor bearing. Fan motor current is +1.02 A above the fan law for this speed and air temperature (healthy: within 0.40 A), with no change in the load.

## What to check

- Listen to and feel the fan motor bearings (noise, heat, vibration), check the grease, and turn the fan by hand at the next stop: it should turn freely.

## What the PLC did

Suggested safe action: reduce fan speed.

- 0:22:09  PLC raised the advisory alarm (low priority), PLC time stamp 0:21:34
- 0:22:09  PLC safe action status: waiting for the operator
- 0:23:12  PLC safe action status: accepted and in force
- 0:23:12  operator accepted, PLC applies: reduce fan speed
- 0:31:19  PLC raised the fan current warning (medium priority)
- 0:31:20  PLC safe action status: not allowed in this state
- 0:31:20  PLC tripped: fan overcurrent (high priority alarm)
- 0:31:21  Fault Detective withdrew its advice (no warning for 2 minutes)
- 0:31:26  PLC safe action status: no action suggested

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

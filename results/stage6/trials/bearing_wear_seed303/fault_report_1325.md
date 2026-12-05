# Fault report: fan motor bearing suspected

Run time 0:22:05, simulated bearing wear, seed 303

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: fan current vs fan law.

Latest assessment, at run time 0:30:56. Expected time to a PLC trip if nothing changes: about 158 minutes (fan current trend +0.136 A/min from 14.26 A towards the 35.6 A trip; a bearing that seizes can trip sooner).

## Evidence

1. **fan motor bearing** (evidence score 4.2): Fan motor current is +2.18 A above the fan law for this speed and air temperature (healthy: within 0.40 A), with no change in the load.

No other component shows evidence.

## Likely cause

Fan motor bearing. Fan motor current is +2.18 A above the fan law for this speed and air temperature (healthy: within 0.40 A), with no change in the load.

## What to check

- Listen to and feel the fan motor bearings (noise, heat, vibration), check the grease, and turn the fan by hand at the next stop: it should turn freely.

## What the PLC did

Suggested safe action: reduce fan speed.

- 0:22:10  PLC raised the advisory alarm (low priority), PLC time stamp 0:21:37
- 0:22:10  PLC safe action status: waiting for the operator
- 0:23:16  PLC safe action status: accepted and in force
- 0:23:16  operator accepted, PLC applies: reduce fan speed
- 0:31:05  PLC raised the fan current warning (medium priority)
- 0:31:06  PLC safe action status: not allowed in this state
- 0:31:06  PLC tripped: fan overcurrent (high priority alarm)
- 0:31:10  PLC raised the fan current warning (medium priority)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

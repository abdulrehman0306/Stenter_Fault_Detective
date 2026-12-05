# Fault report: fan motor bearing suspected

Run time 0:21:01, simulated bearing wear, seed 302

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: fan current vs fan law.

Latest assessment, at run time 0:30:11. Expected time to a PLC trip if nothing changes: about 337 minutes (fan current trend +0.064 A/min from 14.14 A towards the 35.6 A trip; a bearing that seizes can trip sooner).

## Evidence

1. **fan motor bearing** (evidence score 2.0): Fan motor current is +1.24 A above the fan law for this speed and air temperature (healthy: within 0.40 A), with no change in the load.

No other component shows evidence.

## Likely cause

Fan motor bearing. Fan motor current is +1.24 A above the fan law for this speed and air temperature (healthy: within 0.40 A), with no change in the load.

## What to check

- Listen to and feel the fan motor bearings (noise, heat, vibration), check the grease, and turn the fan by hand at the next stop: it should turn freely.

## What the PLC did

Suggested safe action: reduce fan speed.

- 0:21:06  PLC raised the advisory alarm (low priority), PLC time stamp 0:20:30
- 0:21:06  PLC safe action status: waiting for the operator
- 0:22:13  PLC safe action status: accepted and in force
- 0:22:13  operator accepted, PLC applies: reduce fan speed
- 0:31:00  PLC safe action status: not allowed in this state
- 0:31:00  PLC raised the fan current warning (medium priority)
- 0:31:00  PLC tripped: fan overcurrent (high priority alarm)
- 0:31:03  PLC raised the fan current warning (medium priority)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

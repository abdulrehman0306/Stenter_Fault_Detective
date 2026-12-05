# Fault report: fan motor bearing suspected

Run time 0:21:25, recorded run, simulated bearing wear, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: fan current vs fan law.

Latest assessment, at run time 0:21:25. Expected time to a PLC trip if nothing changes: about 488 minutes (fan current trend +0.039 A/min from 16.47 A towards the 35.6 A trip; a bearing that seizes can trip sooner).

## Evidence

1. **fan motor bearing** (evidence score 0.0): Fan motor current is +0.41 A above the fan law for this speed and air temperature (healthy: within 0.40 A), with no change in the load.

No other component shows evidence.

## Likely cause

Fan motor bearing. Fan motor current is +0.41 A above the fan law for this speed and air temperature (healthy: within 0.40 A), with no change in the load.

## What to check

- Listen to and feel the fan motor bearings (noise, heat, vibration), check the grease, and turn the fan by hand at the next stop: it should turn freely.

## What the PLC did

Suggested safe action: reduce fan speed.

- 0:21:25  advisory alarm raised (low priority); waiting for the operator
- 0:30:49  PLC tripped: fan overcurrent (this recorded run had no advisor in the loop; see results/stage6/trials for runs with one)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

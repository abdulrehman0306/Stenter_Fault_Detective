# Fault report: exhaust damper suspected

Run time 0:04:09, simulated sticky damper, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "alarm: trip expected soon". The first clue came from the physics residual: damper position vs actuator model.

Latest assessment, at run time 0:05:24. Expected time to a PLC trip if nothing changes: less than 1 minute (damper 15.0 % from its command for 86 s; the PLC trips after 90 s above 10 %).

## Evidence

1. **exhaust damper** (evidence score 3.0): The damper is -15.5 % away from where a healthy actuator would be (healthy: within 3.7 %).

No other component shows evidence.

## Likely cause

Exhaust damper. The damper is -15.5 % away from where a healthy actuator would be (healthy: within 3.7 %).

## What to check

- Check the exhaust damper linkage and blade bearings for dirt or lint, and that the actuator moves the damper the full stroke by hand-operation.

## What the PLC did

Suggested safe action: none. (Nothing to do while running; check at the next planned stop.)

- 0:04:15  PLC raised the advisory alarm (low priority), PLC time stamp 0:03:43
- 0:05:33  PLC tripped: damper not following (high priority alarm)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

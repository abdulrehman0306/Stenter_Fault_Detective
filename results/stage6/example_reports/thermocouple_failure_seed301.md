# Fault report: thermocouple T3 suspected

Run time 0:14:56, recorded run, simulated thermocouple failure, seed 301

## What happened

While the machine was STARTING, the Fault Detective raised "alarm: trip expected soon". The first clue came from the physics residual: T3 jumpiness.

Latest assessment, at run time 0:14:56. Expected time to a PLC trip if nothing changes: no estimate (T3 is erratic: an open thermocouple reads the top of its range and trips the over-temperature interlock at any moment.).

## Evidence

1. **thermocouple T3** (evidence score 0.7): T3 jumps around the other two by 1.5 C (healthy: up to 1.0 C), while T1 and T2 stay steady.

No other component shows evidence.

## Likely cause

Thermocouple T3. T3 jumps around the other two by 1.5 C (healthy: up to 1.0 C), while T1 and T2 stay steady.

## What to check

- Check thermocouple T3 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.

## What the PLC did

Suggested safe action: none. (Nothing to do while running; check at the next planned stop.)

- 0:14:56  advisory alarm raised (low priority); waiting for the operator
- 0:17:45  PLC tripped: over-temperature (this recorded run had no advisor in the loop; see results/stage6/trials for runs with one)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

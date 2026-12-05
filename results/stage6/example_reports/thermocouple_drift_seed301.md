# Fault report: thermocouple T3 suspected

Run time 0:06:32, recorded run, simulated thermocouple drift, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: T3 vs other thermocouples.

Latest assessment, at run time 0:06:32. Expected time to a PLC trip if nothing changes: about 65 minutes (T3 drifts away from the others at +0.54 C/min and reads 174.8 C, 210 C trips).

## Evidence

1. **thermocouple T3** (evidence score 0.3): T3 reads +1.6 C against the other two thermocouples, which agree with each other.

No other component shows evidence.

## Likely cause

Thermocouple T3. T3 reads +1.6 C against the other two thermocouples, which agree with each other.

## What to check

- Check thermocouple T3 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.

## What the PLC did

Suggested safe action: none. (Nothing to do while running; check at the next planned stop.)

- 0:06:32  advisory alarm raised (low priority); waiting for the operator
- 0:27:20  PLC tripped: over-temperature (this recorded run had no advisor in the loop; see results/stage6/trials for runs with one)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

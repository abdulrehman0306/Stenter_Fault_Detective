# Fault report: thermocouple T3 suspected

Run time 0:17:02, simulated thermocouple failure, seed 302

## What happened

While the machine was STARTING, the Fault Detective raised "alarm: trip expected soon". The first clue came from the anomaly model: unusual heating zone: thermocouple spread variation.

Latest assessment, at run time 0:20:59. Expected time to a PLC trip if nothing changes: no estimate (T3 is erratic: an open thermocouple reads the top of its range and trips the over-temperature interlock at any moment.).

## Evidence

1. **thermocouple T3** (evidence score 21.9): T3 jumps around the other two by 10.0 C (healthy: up to 1.0 C), while T1 and T2 stay steady. The heat balance (burner power and losses) agrees with T1 and T2, not with T3: the sensor is wrong, not the zone.

No other component shows evidence.

## Likely cause

Thermocouple T3. T3 jumps around the other two by 10.0 C (healthy: up to 1.0 C), while T1 and T2 stay steady. The heat balance (burner power and losses) agrees with T1 and T2, not with T3: the sensor is wrong, not the zone.

## What to check

- Check thermocouple T3 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.

## What the PLC did

Suggested safe action: none. (Nothing to do while running; check at the next planned stop.)

- 0:17:18  PLC raised the advisory alarm (low priority), PLC time stamp 0:16:34
- 0:20:59  machine state RUNNING
- 0:21:16  PLC tripped: over-temperature (high priority alarm)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

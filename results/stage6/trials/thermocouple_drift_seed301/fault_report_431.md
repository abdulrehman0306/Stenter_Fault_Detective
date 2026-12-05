# Fault report: thermocouple T3 suspected

Run time 0:07:12, simulated thermocouple drift, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: T3 vs other thermocouples.

Latest assessment, at run time 0:27:52. Expected time to a PLC trip if nothing changes: less than 1 minute (T3 drifts away from the others at +2.20 C/min and reads 208.7 C, 210 C trips).

## Evidence

1. **thermocouple T3** (evidence score 20.1): T3 reads +42.7 C against the other two thermocouples, which agree with each other. The heat balance (burner power and losses) agrees with T1 and T2, not with T3: the sensor is wrong, not the zone.
2. **thermocouple T1** (evidence score 0.3): Only the anomaly model points here: the heating zone has looked unlike any healthy window for at least 30 s (furthest off: thermocouple spread). No physics residual names this component yet.
3. **thermocouple T2** (evidence score 0.3): Only the anomaly model points here: the heating zone has looked unlike any healthy window for at least 30 s (furthest off: thermocouple spread). No physics residual names this component yet.

## Likely cause

Thermocouple T3. T3 reads +42.7 C against the other two thermocouples, which agree with each other. The heat balance (burner power and losses) agrees with T1 and T2, not with T3: the sensor is wrong, not the zone.

## What to check

- Check thermocouple T3 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.
- If that is fine: check thermocouple T1 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.
- If that is fine: check thermocouple T2 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.

## What the PLC did

Suggested safe action: none. (Nothing to do while running; check at the next planned stop.)

- 0:07:16  PLC raised the advisory alarm (low priority), PLC time stamp 0:06:39
- 0:14:51  Fault Detective advice updated: alarm: trip expected soon, thermocouple T3, none
- 0:27:58  PLC tripped: over-temperature (high priority alarm)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

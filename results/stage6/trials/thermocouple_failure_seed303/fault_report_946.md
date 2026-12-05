# Fault report: thermocouple T3 suspected

Run time 0:15:46, simulated thermocouple failure, seed 303

## What happened

While the machine was STARTING, the Fault Detective raised "alarm: trip expected soon". The first clue came from the anomaly model: unusual heating zone: thermocouple spread variation.

Latest assessment, at run time 0:18:04. Expected time to a PLC trip if nothing changes: no estimate (T3 is erratic: an open thermocouple reads the top of its range and trips the over-temperature interlock at any moment.).

## Evidence

1. **thermocouple T3** (evidence score 10.0): T3 jumps around the other two by 4.9 C (healthy: up to 1.0 C), while T1 and T2 stay steady. The heat balance (burner power and losses) agrees with T1 and T2, not with T3: the sensor is wrong, not the zone.
2. **thermocouple T1** (evidence score 0.3): Only the anomaly model points here: the heating zone has looked unlike any healthy window for at least 30 s (furthest off: thermocouple spread variation). No physics residual names this component yet.
3. **thermocouple T2** (evidence score 0.3): Only the anomaly model points here: the heating zone has looked unlike any healthy window for at least 30 s (furthest off: thermocouple spread variation). No physics residual names this component yet.

## Likely cause

Thermocouple T3. T3 jumps around the other two by 4.9 C (healthy: up to 1.0 C), while T1 and T2 stay steady. The heat balance (burner power and losses) agrees with T1 and T2, not with T3: the sensor is wrong, not the zone.

## What to check

- Check thermocouple T3 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.
- If that is fine: check thermocouple T1 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.
- If that is fine: check thermocouple T2 at the next stop: terminals in the head, compensating cable, and compare it with a hand-held probe in the zone.

## What the PLC did

Suggested safe action: none. (Nothing to do while running; check at the next planned stop.)

- 0:15:54  PLC raised the advisory alarm (low priority), PLC time stamp 0:15:19
- 0:18:13  PLC tripped: over-temperature (high priority alarm)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

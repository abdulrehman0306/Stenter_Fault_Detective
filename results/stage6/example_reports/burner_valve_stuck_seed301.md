# Fault report: burner gas valve suspected

Run time 0:06:20, recorded run, simulated burner valve stuck, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: burner firing vs command.

Latest assessment, at run time 0:06:20. Expected time to a PLC trip if nothing changes: no estimate (hottest thermocouple trend -1.57 C/min from 173.5 C towards the 210 C trip).

## Evidence

1. **burner gas valve** (evidence score 0.8): The burner fires at 66 % while the PLC asks for 46 %.

No other component shows evidence.

## Likely cause

Burner gas valve. The burner fires at 66 % while the PLC asks for 46 %.

## What to check

- Check the burner gas valve: does it close when the firing command goes down? Check the actuator linkage and the valve position feedback. Do not restart the burner until it is checked.

## What the PLC did

Suggested safe action: controlled stop.

- 0:06:20  advisory alarm raised (low priority); waiting for the operator
- 0:30:58  PLC tripped: over-temperature (this recorded run had no advisor in the loop; see results/stage6/trials for runs with one)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

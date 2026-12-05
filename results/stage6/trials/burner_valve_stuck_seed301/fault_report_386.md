# Fault report: burner gas valve suspected

Run time 0:06:27, simulated burner valve stuck, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: burner firing vs command.

Latest assessment, at run time 0:07:31. Expected time to a PLC trip if nothing changes: about 52 minutes (hottest thermocouple trend +0.67 C/min from 175.2 C towards the 210 C trip).

## Evidence

1. **burner gas valve** (evidence score 5.3): The burner fires at 70 % while the PLC asks for 43 %.

No other component shows evidence.

## Likely cause

Burner gas valve. The burner fires at 70 % while the PLC asks for 43 %.

## What to check

- Check the burner gas valve: does it close when the firing command goes down? Check the actuator linkage and the valve position feedback. Do not restart the burner until it is checked.

## What the PLC did

Suggested safe action: controlled stop.

- 0:06:31  PLC raised the advisory alarm (low priority), PLC time stamp 0:05:57
- 0:06:31  PLC safe action status: waiting for the operator
- 0:07:35  PLC safe action status: accepted and in force
- 0:07:35  operator accepted, PLC applies: controlled stop
- 0:07:35  machine state STOPPING
- 0:36:53  PLC safe action status: not allowed in this state
- 0:36:53  machine state STOPPED
- 0:36:56  Fault Detective withdrew its advice (no warning for 2 minutes)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

# Fault report: chain follower drive suspected

Run time 0:07:31, simulated chain desync, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: chain follower vs master.

Latest assessment, at run time 0:22:24. Expected time to a PLC trip if nothing changes: less than 1 minute (chain gap trend +0.105 m/min per min from 1.54 m/min towards the 1.5 m/min trip).

## Evidence

1. **chain follower drive** (evidence score 10.0): The follower chain runs 7.70 % behind the master (1.54 m/min at 20.0 m/min; healthy: within 0.31 %).

No other component shows evidence.

## Likely cause

Chain follower drive. The follower chain runs 7.70 % behind the master (1.54 m/min at 20.0 m/min; healthy: within 0.31 %).

## What to check

- Check the follower chain drive: encoder or speed feedback, the coupling, and the chain for a stiff section or a worn sprocket.

## What the PLC did

Suggested safe action: reduce chain speed.

- 0:07:35  PLC raised the advisory alarm (low priority), PLC time stamp 0:07:04
- 0:07:35  PLC safe action status: waiting for the operator
- 0:08:34  Fault Detective advice updated: alarm: trip expected soon, chain follower drive, reduce chain speed
- 0:08:40  PLC safe action status: accepted and in force
- 0:08:40  operator accepted, PLC applies: reduce chain speed
- 0:10:40  Fault Detective advice updated: warning: developing fault, chain follower drive, reduce chain speed
- 0:11:33  Fault Detective advice updated: alarm: trip expected soon, chain follower drive, reduce chain speed
- 0:22:29  PLC safe action status: not allowed in this state
- 0:22:29  PLC tripped: chain speed mismatch (high priority alarm)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

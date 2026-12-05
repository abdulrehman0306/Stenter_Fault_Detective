# Fault report: chain follower drive suspected

Run time 0:07:21, simulated chain desync, seed 303

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: chain follower vs master.

Latest assessment, at run time 0:21:46. Expected time to a PLC trip if nothing changes: less than 1 minute (chain gap trend +0.115 m/min per min from 1.55 m/min towards the 1.5 m/min trip).

## Evidence

1. **chain follower drive** (evidence score 10.0): The follower chain runs 7.63 % behind the master (1.53 m/min at 20.0 m/min; healthy: within 0.31 %).

No other component shows evidence.

## Likely cause

Chain follower drive. The follower chain runs 7.63 % behind the master (1.53 m/min at 20.0 m/min; healthy: within 0.31 %).

## What to check

- Check the follower chain drive: encoder or speed feedback, the coupling, and the chain for a stiff section or a worn sprocket.

## What the PLC did

Suggested safe action: reduce chain speed.

- 0:07:26  PLC raised the advisory alarm (low priority), PLC time stamp 0:06:53
- 0:07:26  PLC safe action status: waiting for the operator
- 0:07:54  Fault Detective advice updated: alarm: trip expected soon, chain follower drive, reduce chain speed
- 0:08:27  PLC safe action status: accepted and in force
- 0:08:27  operator accepted, PLC applies: reduce chain speed
- 0:10:23  Fault Detective advice updated: warning: developing fault, chain follower drive, reduce chain speed
- 0:11:38  Fault Detective advice updated: alarm: trip expected soon, chain follower drive, reduce chain speed
- 0:21:51  PLC safe action status: not allowed in this state
- 0:21:51  PLC tripped: chain speed mismatch (high priority alarm)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

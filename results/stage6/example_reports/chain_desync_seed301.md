# Fault report: chain follower drive suspected

Run time 0:06:48, recorded run, simulated chain desync, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "warning: developing fault". The first clue came from the physics residual: chain follower vs master.

Latest assessment, at run time 0:06:48. Expected time to a PLC trip if nothing changes: about 16 minutes (chain gap trend +0.087 m/min per min from 0.11 m/min towards the 1.5 m/min trip).

## Evidence

1. **chain follower drive** (evidence score 0.1): The follower chain runs 0.35 % behind the master (0.11 m/min at 30.0 m/min; healthy: within 0.31 %).

No other component shows evidence.

## Likely cause

Chain follower drive. The follower chain runs 0.35 % behind the master (0.11 m/min at 30.0 m/min; healthy: within 0.31 %).

## What to check

- Check the follower chain drive: encoder or speed feedback, the coupling, and the chain for a stiff section or a worn sprocket.

## What the PLC did

Suggested safe action: reduce chain speed.

- 0:06:48  advisory alarm raised (low priority); waiting for the operator
- 0:16:24  PLC tripped: chain speed mismatch (this recorded run had no advisor in the loop; see results/stage6/trials for runs with one)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

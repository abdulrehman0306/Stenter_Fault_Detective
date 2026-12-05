# Fault report: fan VFD line contactor suspected

Run time 0:08:50, simulated contactor chatter, seed 302

## What happened

While the machine was RUNNING, the Fault Detective raised "alarm: trip expected soon". The first clue came from the physics residual: burner firing vs command.

Latest assessment, at run time 0:09:54. Expected time to a PLC trip if nothing changes: no estimate (drop-outs are random: the next long one can trip the fan-not-at-speed interlock at any moment).

## Evidence

1. **fan VFD line contactor** (evidence score 1.0): The fan speed dropped 3 times in the last 5 minutes (deepest -48 rpm) while its command was steady: the VFD loses its supply for short moments. The burner went out while the PLC wanted it (-7 % below its command). The PLC only allows the burner with the fan's run feedback on, and a line contactor that drops out removes that feedback for a moment.
2. **burner gas valve** (evidence score 0.4): The burner fired 7 % below the PLC's command while enabled: it went out, or the valve did not open. Check its permissives (fan run feedback) first.

No other component shows evidence.

## Likely cause

Fan VFD line contactor. The fan speed dropped 3 times in the last 5 minutes (deepest -48 rpm) while its command was steady: the VFD loses its supply for short moments. The burner went out while the PLC wanted it (-7 % below its command). The PLC only allows the burner with the fan's run feedback on, and a line contactor that drops out removes that feedback for a moment.

## What to check

- Check the VFD line contactor: coil voltage, its control circuit terminals and the main contacts for burning. Look at the VFD fault log for supply drop-outs.
- If that is fine: check the burner gas valve: does it close when the firing command goes down? Check the actuator linkage and the valve position feedback. Do not restart the burner until it is checked.

## What the PLC did

Suggested safe action: controlled stop.

- 0:08:55  PLC raised the advisory alarm (low priority), PLC time stamp 0:08:20
- 0:08:55  PLC safe action status: waiting for the operator
- 0:09:59  PLC safe action status: accepted and in force
- 0:09:59  operator accepted, PLC applies: controlled stop
- 0:09:59  machine state STOPPING
- 0:19:57  PLC safe action status: not allowed in this state
- 0:19:57  PLC tripped: fan run feedback lost (high priority alarm)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

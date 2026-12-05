# Fault report: fan VFD line contactor suspected

Run time 0:07:31, recorded run, simulated contactor chatter, seed 301

## What happened

While the machine was RUNNING, the Fault Detective raised "alarm: trip expected soon". The first clue came from the physics residual: burner firing vs command.

Latest assessment, at run time 0:07:31. Expected time to a PLC trip if nothing changes: no estimate (drop-outs are random: the next long one can trip the fan-not-at-speed interlock at any moment).

## Evidence

1. **fan VFD line contactor** (evidence score 0.6): The fan speed dropped 1 times in the last 5 minutes (deepest -40 rpm) while its command was steady: the VFD loses its supply for short moments. The burner went out while the PLC wanted it (-6 % below its command). The PLC only allows the burner with the fan's run feedback on, and a line contactor that drops out removes that feedback for a moment.
2. **burner gas valve** (evidence score 0.2): The burner fired 6 % below the PLC's command while enabled: it went out, or the valve did not open. Check its permissives (fan run feedback) first.

No other component shows evidence.

## Likely cause

Fan VFD line contactor. The fan speed dropped 1 times in the last 5 minutes (deepest -40 rpm) while its command was steady: the VFD loses its supply for short moments. The burner went out while the PLC wanted it (-6 % below its command). The PLC only allows the burner with the fan's run feedback on, and a line contactor that drops out removes that feedback for a moment.

## What to check

- Check the VFD line contactor: coil voltage, its control circuit terminals and the main contacts for burning. Look at the VFD fault log for supply drop-outs.
- If that is fine: check the burner gas valve: does it close when the firing command goes down? Check the actuator linkage and the valve position feedback. Do not restart the burner until it is checked.

## What the PLC did

Suggested safe action: controlled stop.

- 0:07:31  advisory alarm raised (low priority); waiting for the operator
- 0:17:34  PLC tripped: fan run feedback lost (this recorded run had no advisor in the loop; see results/stage6/trials for runs with one)

The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower speed or a normal stop, and only after the operator accepts it.

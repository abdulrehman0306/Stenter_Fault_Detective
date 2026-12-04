"""Patch OpenPLC so the whole PLC can run faster than real time, in step with the twin.

Why this works: OpenPLC does not read the computer clock for its timers. Every
scan it adds the task interval (50 ms) to the PLC's own time, and the PI
controller also integrates 50 ms per scan. So if each scan sleeps 10 times
shorter, PLC time, every TON timer and the PI all run 10 times faster
together, exactly like the twin at TWIN_SPEED_FACTOR = 10.

Two places sleep on the real clock, and both are divided by PLC_SPEED_FACTOR:
  core/main.cpp           the pause between scans
  core/modbus_master.cpp  the pause between polls of the twin (slave device)

PLC_SPEED_FACTOR is read from the environment when the PLC starts. Without it,
or with 1, OpenPLC behaves exactly as before.

Run inside the OpenPLC folder during the Docker build:
    python3 speed_patch.py core
"""

import sys
from pathlib import Path

HELPER = """
/* Stenter_Fault_Detective: simulation speed. PLC_SPEED_FACTOR=10 makes every
   real-time pause 10 times shorter, so PLC time runs 10 times faster in step
   with the simulated machine. 1 (or not set) = normal OpenPLC. */
#include <stdlib.h>
static unsigned long long plc_speed_factor(void)
{
    const char *text = getenv("PLC_SPEED_FACTOR");
    long factor = text ? atol(text) : 1;
    return factor >= 1 ? (unsigned long long)factor : 1ULL;
}
"""

# (file, exact text to find, replacement, where to put the helper: after this text)
PATCHES = [
    ("main.cpp",
     "sleep_until(&timer_start, common_ticktime__);",
     "sleep_until(&timer_start, common_ticktime__ / plc_speed_factor());",
     "unsigned long __tick = 0;"),
    ("modbus_master.cpp",
     "sleepms(polling_period);",
     "sleepms(polling_period / plc_speed_factor());",
     "uint16_t polling_period = 100;"),
]


def patch(core_dir):
    for file_name, old, new, helper_after in PATCHES:
        path = Path(core_dir) / file_name
        text = path.read_text()
        # Each text must be there exactly once, or the OpenPLC version has changed.
        for needed in (old, helper_after):
            if text.count(needed) != 1:
                raise SystemExit(f"{file_name}: expected '{needed}' exactly once")
        text = text.replace(old, new).replace(helper_after, helper_after + "\n" + HELPER)
        path.write_text(text)
        print(f"patched {file_name}")


if __name__ == "__main__":
    patch(sys.argv[1])

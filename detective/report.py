"""Stage 6: the automatic fault report, written after each warning.

The same short report a maintenance engineer writes for a senior engineer
after a fault: what happened, the evidence, the likely cause, what to check,
and what the PLC did. Plain Markdown, so it can be read anywhere.
"""

import settings


def clock_text(seconds):
    """Seconds as h:mm:ss."""
    seconds = int(round(seconds))
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def minutes_text(minutes):
    if minutes is None:
        return "no estimate"
    if minutes < 1.0:
        return "less than 1 minute"
    return f"about {minutes:.0f} minutes"


def fault_report(advice, what_happened, plc_events, title_time_s):
    """The report as Markdown text.

    Inputs:
        advice         output of diagnosis.advise at the moment of the warning
        what_happened  dict: machine_state, first_clue, first_method, run_name (optional)
        plc_events     list of (time in s, text) of what the PLC did, in order
        title_time_s   the time the report refers to (simulated seconds of the run)
    """
    top = advice["ranking"][0]
    level = settings.ADVICE_WARNING_CODES[advice["warning_code"]]
    action = settings.ADVICE_SAFE_ACTIONS[advice["safe_action"]]
    trip = advice["time_to_trip"]
    lines = [
        f"# Fault report: {top['component']} suspected",
        "",
        f"Run time {clock_text(title_time_s)}" + (f", {what_happened['run_name']}" if what_happened.get("run_name") else ""),
        "",
        "## What happened",
        "",
        (f"While the machine was {what_happened['machine_state']}, the Fault Detective raised "
         f"\"{what_happened.get('first_level', level)}\". The first clue came from the {what_happened['first_method']}: "
         f"{what_happened['first_clue']}."),
        "",
        (f"Latest assessment, at run time {clock_text(advice['at_s'])}. Expected time to a PLC trip if nothing "
         f"changes: {minutes_text(trip['minutes'])} ({trip['basis']})."),
        "",
        "## Evidence",
        "",
    ]
    for place, entry in enumerate(advice["ranking"], start=1):
        lines.append(f"{place}. **{entry['component']}** (evidence score {entry['score']:.1f}): {entry['evidence']}")
    if len(advice["ranking"]) < 3:
        lines.append("")
        lines.append("No other component shows evidence.")
    lines += [
        "",
        "## Likely cause",
        "",
        f"{top['component'][0].upper()}{top['component'][1:]}. {top['evidence']}",
        "",
        "## What to check",
        "",
        f"- {top['check']}",
    ]
    for entry in advice["ranking"][1:]:
        if entry["score"] > 0:
            lines.append(f"- If that is fine: {entry['check'][0].lower()}{entry['check'][1:]}")
    lines += [
        "",
        "## What the PLC did",
        "",
        f"Suggested safe action: {action}." + ("" if advice["safe_action"] else
                                              " (Nothing to do while running; check at the next planned stop.)"),
        "",
    ]
    for time_s, text in plc_events:
        lines.append(f"- {clock_text(time_s)}  {text}")
    if not plc_events:
        lines.append("- nothing recorded")
    lines += ["", "The PLC's interlocks stayed in charge the whole time: the advice can only ask for a lower "
                  "speed or a normal stop, and only after the operator accepts it.", ""]
    return "\n".join(lines)

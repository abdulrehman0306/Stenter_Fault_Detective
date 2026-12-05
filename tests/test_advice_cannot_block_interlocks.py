"""No advice can ever block an interlock: checked in the real PLC program file.

The live tests (tests/test_plc_interlocks.py) provoke trips with advice
accepted. They can only try some values. This test reads the Structured Text
itself and checks every path an advice value could take, for every value:

1. The interlock conditions (section 3) do not read any advice value. The one
   exception is explained in the test below: the fan-at-speed check follows
   the fan speed command, which an accepted advice may lower to 75 %.
2. The trip into FAULT does not depend on advice, and comes before the state
   logic, in every active state.
3. The output permissives (fan, burner, chain) do not read any advice value.
4. Advice values only reach the few variables of the advice handling, and the
   speed commands only through MIN(...), so a speed can only be lowered.
"""

import re
from pathlib import Path

PLC_PROGRAM = Path(__file__).resolve().parent.parent / "plc" / "program" / "stenter.st"

# Everything that holds advice or comes from it
ADVICE_NAMES = {
    "advice_warning_code", "advice_component", "advice_safe_action", "cmd_accept_advice",
    "cmd_end_advice_action", "accept_advice_request", "end_advice_action_request", "advice_valid",
    "suggested_action", "suggested_action_allowed", "safe_action_in_force", "safe_action_status",
}
# The only variables an advice value may change
MAY_DEPEND_ON_ADVICE = {
    "advice_valid", "suggested_action", "suggested_action_allowed", "safe_action_in_force",
    "safe_action_status", "stop_request", "fan_speed_cmd_pct", "chain_speed_cmd_raw",
    "accept_advice_request", "end_advice_action_request", "cmd_accept_advice", "cmd_end_advice_action",
    "advice_seen_warning_code", "advice_seen_component", "advice_seen_safe_action",
}


def program_body():
    """The main program's statements, without comments."""
    text = PLC_PROGRAM.read_text()
    text = re.sub(r"\(\*.*?\*\)", "", text, flags=re.S)
    start = text.index("PROGRAM StenterSection")
    body = text[start:text.index("END_PROGRAM", start)]
    # Skip the variable declarations: the code starts after the last END_VAR
    return body[body.rindex("END_VAR") + len("END_VAR"):]


def section(title, next_title):
    """Text of one numbered section of the program (comments included, for finding it)."""
    text = PLC_PROGRAM.read_text()
    return text[text.index(title):text.index(next_title)]


def names_in(text):
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))


def assignments_with_conditions(body):
    """Every assignment, with the IF conditions around it.

    Output: list of (assigned variable, right-hand side, list of enclosing conditions).
    """
    results = []
    conditions = []           # stack of the IF / ELSIF conditions we are inside
    for statement in re.split(r";", body):
        text = " ".join(statement.split())
        # Open and close IF blocks that end inside this piece of text. CASE
        # headers, labels ("2:") and END_CASE carry no condition of their own here.
        while True:
            case_part = re.match(r"^(CASE .*? OF\s*|\d+\s*:(?!=)\s*|END_CASE\s*)(.*)$", text)
            if case_part:
                text = case_part.group(2)
                continue
            opening = re.match(r"^(IF|ELSIF)\s+(.*?)\s+THEN\s*(.*)$", text)
            if opening:
                keyword, condition, text = opening.groups()
                if keyword == "ELSIF":
                    # Reached only when the earlier condition was false
                    condition = f"NOT ({conditions.pop()}) AND {condition}"
                conditions.append(condition)
                continue
            if text.startswith("ELSE "):
                conditions.append(f"NOT ({conditions.pop()})")
                text = text[5:]
                continue
            if text.startswith("END_IF"):
                conditions.pop()
                text = text[len("END_IF"):].strip()
                continue
            break
        assignment = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)\s*(?:\(.*\))?\s*:=\s*(.*)$", text)
        if assignment:
            results.append((assignment.group(1), assignment.group(2), list(conditions)))
    return results


def test_interlock_conditions_read_no_advice():
    interlocks = section("===== 3. Interlocks", "===== 3b. Advice")
    assert not names_in(interlocks) & ADVICE_NAMES


def test_the_only_indirect_path_is_the_fan_at_speed_check():
    """The fan must reach 95 % of the speed it is commanded to. An accepted advice
    may lower that command, never below ADVICE_FAN_MIN_SPEED_PCT (75 %, still
    enough air for the burner), so the check then asks for 95 % of 75 %. This is
    the same as for any speed the PLC sets, and the check itself still trips.
    Here we make sure it stays the only such path."""
    interlocks = section("===== 3. Interlocks", "===== 3b. Advice")
    statements = [" ".join(s.split()) for s in re.sub(r"\(\*.*?\*\)", "", interlocks, flags=re.S).split(";")]
    using_speed_command = [s for s in statements if "fan_speed_cmd_pct" in s]
    assert len(using_speed_command) == 1 and using_speed_command[0].startswith("fan_at_speed :=")
    # The speed command is only ever lowered, and never below the PLC's own limit
    assert "MIN(FAN_OPERATING_SPEED_PCT, ADVICE_FAN_MIN_SPEED_PCT)" in PLC_PROGRAM.read_text()


def test_the_trip_into_fault_does_not_depend_on_advice_and_comes_first():
    text = PLC_PROGRAM.read_text()
    trip = re.search(r"IF first_trip_now <> 0 AND machine_state <> STATE_STOPPED AND machine_state <> STATE_FAULT"
                     r" THEN\s+machine_state := STATE_FAULT;\s+trip_code := first_trip_now;\s+END_IF;", text)
    assert trip is not None
    # After the advice handling (so a stop asked by the advice cannot come after it)
    # and before the state logic, which therefore sees FAULT first.
    assert text.index("===== 3b. Advice") < trip.start() < text.index("CASE machine_state OF")


def test_output_permissives_read_no_advice():
    body = program_body()
    for output in ("fan_run_cmd", "burner_enable", "chain_run_cmd"):
        found = [rhs for name, rhs, _ in assignments_with_conditions(body) if name == output]
        assert found, output
        for rhs in found:
            assert not names_in(rhs) & ADVICE_NAMES, output


def test_advice_only_reaches_the_advice_handling():
    for name, rhs, conditions in assignments_with_conditions(program_body()):
        uses_advice = names_in(rhs) & ADVICE_NAMES or any(names_in(c) & ADVICE_NAMES for c in conditions)
        if uses_advice:
            assert name in MAY_DEPEND_ON_ADVICE, f"{name} depends on advice"


def test_speed_commands_are_only_lowered_by_advice():
    for name, rhs, conditions in assignments_with_conditions(program_body()):
        # Only where an accepted action is in force (not the ELSE branch, "NOT (...)")
        if name in ("fan_speed_cmd_pct", "chain_speed_cmd_raw") and any(c.startswith("safe_action_in_force")
                                                                         for c in conditions):
            assert "MIN(" in rhs, name

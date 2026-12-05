(* ===========================================================================
   Stenter dryer section - PLC program (IEC 61131-3 Structured Text, OpenPLC)

   The PLC is in charge of the machine. It owns the machine states, every
   interlock and the zone temperature controller. The machine itself is a
   simulated twin, polled over Modbus TCP like a remote I/O station.

   Machine states follow the ideas of ISA-88 / PackML (not certified):
     2 STOPPED   machine off
     4 IDLE      reset done, ready to start
     3 STARTING  fan up to speed, burner heats the zone, wait at temperature
     6 RUNNING   production: chain runs, temperature controlled
    11 HELD      chain paused, zone kept at temperature
     7 STOPPING  burner off, fan runs on with the damper open until cool
     9 FAULT     an interlock has tripped
   (The numbers are the PackML state numbers.)

   Addresses:
     %IX100.x, %IW100..  inputs from the twin   (OpenPLC slave device poll)
     %QX100.x, %QW100..  outputs to the twin
     %MW0..              operator commands and status (OpenPLC Modbus server,
                         holding register 1024 + n)
   =========================================================================== *)


(* ---------------------------------------------------------------------------
   PI temperature controller with output limits and anti-windup.
   --------------------------------------------------------------------------- *)
FUNCTION_BLOCK ZoneTempPI
  VAR_INPUT
    enable : BOOL;
    setpoint_c : REAL;
    measured_c : REAL;
    gain_pct_per_k : REAL;
    integral_time_s : REAL;
    cycle_time_s : REAL;
    out_min_pct : REAL;
    out_max_pct : REAL;
  END_VAR
  VAR_OUTPUT
    output_pct : REAL;
  END_VAR
  VAR
    integral_pct : REAL;
    error_k : REAL;
    unlimited_pct : REAL;
    output_at_limit : BOOL;
  END_VAR

  IF NOT enable THEN
    (* Burner off: start from zero next time, no stored integral. *)
    integral_pct := 0.0;
    output_pct := 0.0;
  ELSE
    error_k := setpoint_c - measured_c;
    unlimited_pct := gain_pct_per_k * error_k + integral_pct;

    (* Anti-windup: only integrate while the output is not stuck at a limit
       in the direction the error pushes. Otherwise the integral would grow
       during the long heat-up at 100 % and the zone would overshoot. *)
    output_at_limit := (unlimited_pct >= out_max_pct AND error_k > 0.0)
                       OR (unlimited_pct <= out_min_pct AND error_k < 0.0);
    IF NOT output_at_limit THEN
      integral_pct := integral_pct + gain_pct_per_k * error_k * cycle_time_s / integral_time_s;
      integral_pct := LIMIT(out_min_pct, integral_pct, out_max_pct);
    END_IF;

    output_pct := LIMIT(out_min_pct, unlimited_pct, out_max_pct);
  END_IF;
END_FUNCTION_BLOCK


(* ---------------------------------------------------------------------------
   One alarm, following the ideas of ISA-18.2 alarm management.
   An alarm is "active" while its abnormal condition is present. It stays
   "unacknowledged" from the moment it becomes active until the operator
   acknowledges it, even if the condition has gone again in the meantime
   (so a short trip cause is never missed). It leaves the alarm list when it
   is neither active nor unacknowledged.
   --------------------------------------------------------------------------- *)
FUNCTION_BLOCK PlantAlarm
  VAR_INPUT
    condition : BOOL;        (* the abnormal condition is present now *)
    acknowledge : BOOL;      (* the operator acknowledged this alarm in this scan *)
    clock_hours : INT;       (* PLC clock, for the time stamp *)
    clock_seconds : INT;
  END_VAR
  VAR_OUTPUT
    active : BOOL;
    unacknowledged : BOOL;
    status : INT;            (* bit 0 active, bit 1 unacknowledged *)
    since_hours : INT;       (* PLC clock when it last became active *)
    since_seconds : INT;
  END_VAR

  (* Every new activation gets a new time stamp and must be acknowledged again *)
  IF condition AND NOT active THEN
    unacknowledged := TRUE;
    since_hours := clock_hours;
    since_seconds := clock_seconds;
  END_IF;
  active := condition;
  IF acknowledge THEN
    unacknowledged := FALSE;
  END_IF;

  status := 0;
  IF active THEN status := status + 1; END_IF;
  IF unacknowledged THEN status := status + 2; END_IF;
END_FUNCTION_BLOCK


(* ---------------------------------------------------------------------------
   Main program of the dryer section.
   --------------------------------------------------------------------------- *)
PROGRAM StenterSection
  VAR
    (* ----- Inputs from the twin (scaled integers, see twin/field_io.py) ----- *)
    fan_running_fb AT %IX100.0 : BOOL;
    door_closed AT %IX100.1 : BOOL;
    estop_released AT %IX100.2 : BOOL;
    safety_relay_ok AT %IX100.3 : BOOL;

    fan_speed_raw AT %IW100 : INT;       (* rpm *)
    fan_current_raw AT %IW101 : INT;     (* A x 100 *)
    winding_temp_raw AT %IW102 : INT;    (* C x 10 *)
    zone_t1_raw AT %IW103 : INT;         (* C x 10 *)
    zone_t2_raw AT %IW104 : INT;         (* C x 10 *)
    zone_t3_raw AT %IW105 : INT;         (* C x 10 *)
    burner_firing_raw AT %IW106 : INT;   (* % x 10 *)
    chain_left_raw AT %IW107 : INT;      (* m/min x 100 *)
    chain_right_raw AT %IW108 : INT;     (* m/min x 100 *)
    chain_tension_raw AT %IW109 : INT;   (* kN x 100 *)
    damper_pos_raw AT %IW110 : INT;      (* % x 10 *)
    heartbeat_raw AT %IW111 : INT;       (* counts up while the twin is alive *)

    (* ----- Outputs to the twin ----- *)
    fan_run_cmd AT %QX100.0 : BOOL;
    burner_enable AT %QX100.1 : BOOL;
    chain_run_cmd AT %QX100.2 : BOOL;
    fan_speed_cmd_raw AT %QW100 : INT;     (* % x 10 *)
    burner_firing_cmd_raw AT %QW101 : INT; (* % x 10 *)
    chain_speed_cmd_raw AT %QW102 : INT;   (* m/min x 100 *)
    damper_cmd_raw AT %QW103 : INT;        (* % x 10 *)

    (* ----- Operator commands (HMI writes 1, the PLC clears it) ----- *)
    cmd_start AT %MW0 : INT;
    cmd_stop AT %MW1 : INT;
    cmd_reset AT %MW2 : INT;
    cmd_hold AT %MW3 : INT;
    cmd_accept_advice AT %MW4 : INT;       (* operator accepts the suggested safe action *)
    cmd_end_advice_action AT %MW7 : INT;   (* operator ends it: back to normal speeds *)
    cmd_ack_alarm AT %MW8 : INT;           (* alarm number to acknowledge, 99 = all *)
    zone_setpoint_raw AT %MW5 : INT;       (* C x 10, 0 = use the default *)
    chain_speed_sp_raw AT %MW6 : INT;      (* m/min x 100, 0 = use the default *)

    (* ----- Status for HMI, gateway and tests ----- *)
    machine_state AT %MW10 : INT;
    trip_code AT %MW11 : INT;              (* first interlock that tripped, 0 = none *)
    warning_bits AT %MW12 : INT;           (* bit 0: fan current above 110 % *)
    zone_temp_x10 AT %MW13 : INT;          (* controlled zone temperature, C x 10 *)
    burner_output_x10 AT %MW14 : INT;      (* PI output, % x 10 *)
    interlock_bits AT %MW16 : INT;         (* every interlock condition active now, one bit each *)

    (* ----- Advice from the Fault Detective, written by the OPC UA gateway ----- *)
    (* Codes: see ADVICE_* in settings.py. Advice is information only: it is never
       used for an output or an interlock. *)
    advice_warning_code AT %MW20 : INT;
    advice_component AT %MW21 : INT;
    advice_safe_action AT %MW22 : INT;
    (* The same three values as the PLC read them in this scan (for checking the path) *)
    advice_seen_warning_code AT %MW24 : INT;
    advice_seen_component AT %MW25 : INT;
    advice_seen_safe_action AT %MW26 : INT;

    (* ----- State transition log: the last 8 changes, so a client polling now
       and then still sees every one. Entry = old state x 100 + new state,
       slot = count MOD 8. *)
    transition_count AT %MW30 : INT;
    transition_log_0 AT %MW31 : INT;
    transition_log_1 AT %MW32 : INT;
    transition_log_2 AT %MW33 : INT;
    transition_log_3 AT %MW34 : INT;
    transition_log_4 AT %MW35 : INT;
    transition_log_5 AT %MW36 : INT;
    transition_log_6 AT %MW37 : INT;
    transition_log_7 AT %MW38 : INT;

    (* ----- Safe action from the advice, as decided by the PLC ----- *)
    safe_action_in_force AT %MW23 : INT;   (* 0 none, 1 fan reduced, 2 chain reduced, 3 controlled stop given *)
    safe_action_status AT %MW27 : INT;     (* 0 none suggested, 1 waiting for the operator,
                                              2 accepted and in force, 3 not allowed now *)

    (* ----- PLC clock: time since power-up, for the alarm time stamps ----- *)
    clock_hours AT %MW28 : INT;
    clock_seconds AT %MW29 : INT;          (* 0 .. 3599 within the hour *)

    (* ----- Alarms 1 .. 11, four words each from %MW40: status (bit 0 active,
       bit 1 unacknowledged), priority (1 low, 2 medium, 3 high), and the PLC
       clock when it last became active (hours, seconds within the hour) ----- *)
    alarm_estop_status AT %MW40 : INT;
    alarm_estop_priority AT %MW41 : INT;
    alarm_estop_since_hours AT %MW42 : INT;
    alarm_estop_since_seconds AT %MW43 : INT;
    alarm_door_status AT %MW44 : INT;
    alarm_door_priority AT %MW45 : INT;
    alarm_door_since_hours AT %MW46 : INT;
    alarm_door_since_seconds AT %MW47 : INT;
    alarm_overcurrent_status AT %MW48 : INT;
    alarm_overcurrent_priority AT %MW49 : INT;
    alarm_overcurrent_since_hours AT %MW50 : INT;
    alarm_overcurrent_since_seconds AT %MW51 : INT;
    alarm_overtemp_status AT %MW52 : INT;
    alarm_overtemp_priority AT %MW53 : INT;
    alarm_overtemp_since_hours AT %MW54 : INT;
    alarm_overtemp_since_seconds AT %MW55 : INT;
    alarm_chain_status AT %MW56 : INT;
    alarm_chain_priority AT %MW57 : INT;
    alarm_chain_since_hours AT %MW58 : INT;
    alarm_chain_since_seconds AT %MW59 : INT;
    alarm_damper_status AT %MW60 : INT;
    alarm_damper_priority AT %MW61 : INT;
    alarm_damper_since_hours AT %MW62 : INT;
    alarm_damper_since_seconds AT %MW63 : INT;
    alarm_fan_speed_status AT %MW64 : INT;
    alarm_fan_speed_priority AT %MW65 : INT;
    alarm_fan_speed_since_hours AT %MW66 : INT;
    alarm_fan_speed_since_seconds AT %MW67 : INT;
    alarm_fan_feedback_status AT %MW68 : INT;
    alarm_fan_feedback_priority AT %MW69 : INT;
    alarm_fan_feedback_since_hours AT %MW70 : INT;
    alarm_fan_feedback_since_seconds AT %MW71 : INT;
    alarm_comms_status AT %MW72 : INT;
    alarm_comms_priority AT %MW73 : INT;
    alarm_comms_since_hours AT %MW74 : INT;
    alarm_comms_since_seconds AT %MW75 : INT;
    alarm_current_warning_status AT %MW76 : INT;
    alarm_current_warning_priority AT %MW77 : INT;
    alarm_current_warning_since_hours AT %MW78 : INT;
    alarm_current_warning_since_seconds AT %MW79 : INT;
    alarm_advice_status AT %MW80 : INT;
    alarm_advice_priority AT %MW81 : INT;
    alarm_advice_since_hours AT %MW82 : INT;
    alarm_advice_since_seconds AT %MW83 : INT;
  END_VAR

  (* Internal variables (not located, the compiler wants them in their own block) *)
  VAR
    (* ----- Scaled values ----- *)
    fan_speed_rpm : REAL;
    fan_current_a : REAL;
    zone_t1_c : REAL;
    zone_t2_c : REAL;
    zone_t3_c : REAL;
    zone_temp_c : REAL;
    hottest_tc_c : REAL;
    chain_left_m_per_min : REAL;
    chain_right_m_per_min : REAL;
    damper_pos_pct : REAL;
    zone_setpoint_c : REAL;
    chain_speed_sp_m_per_min : REAL;

    (* ----- Commands decided by the state logic ----- *)
    fan_wanted : BOOL;
    burner_wanted : BOOL;
    chain_wanted : BOOL;
    damper_target_pct : REAL;
    fan_speed_cmd_pct : REAL;
    fan_at_speed : BOOL;
    burner_cmd_pct : REAL;

    (* ----- Interlock conditions ----- *)
    estop_active : BOOL;
    door_open : BOOL;
    fan_overcurrent_trip : BOOL;
    overtemp_trip : BOOL;
    chain_mismatch_trip : BOOL;
    damper_fault_trip : BOOL;
    fan_not_at_speed_trip : BOOL;
    fan_feedback_lost_trip : BOOL;
    comms_lost : BOOL;
    first_trip_now : INT;
    fan_stop_on_trip : BOOL;

    (* ----- Requests from the operator commands ----- *)
    start_request : BOOL;
    stop_request : BOOL;
    reset_request : BOOL;
    hold_request : BOOL;
    accept_advice_request : BOOL;
    end_advice_action_request : BOOL;
    ack_alarm_number : INT;

    (* ----- Advice handling ----- *)
    advice_valid : BOOL;                   (* all three advice words hold known codes *)
    suggested_action : INT;                (* the safe action of a valid advice, else 0 *)
    suggested_action_allowed : BOOL;       (* this PLC allows that action in the present state *)

    (* ----- PLC clock (counts scans since power-up) ----- *)
    clock_ms : INT;

    last_heartbeat : INT;
    initialised : BOOL;
    last_logged_state : INT;               (* state at the last logged transition *)
    log_entry : INT;

    (* ----- Timers ----- *)
    current_warning_timer : TON;
    current_trip_timer : TON;
    chain_mismatch_timer : TON;
    damper_error_timer : TON;
    fan_speed_timer : TON;
    fan_feedback_timer : TON;
    comms_timer : TON;
    at_temp_timer : TON;

    zone_pi : ZoneTempPI;

    (* ----- Alarms ----- *)
    alarm_estop : PlantAlarm;
    alarm_door : PlantAlarm;
    alarm_overcurrent : PlantAlarm;
    alarm_overtemp : PlantAlarm;
    alarm_chain : PlantAlarm;
    alarm_damper : PlantAlarm;
    alarm_fan_speed : PlantAlarm;
    alarm_fan_feedback : PlantAlarm;
    alarm_comms : PlantAlarm;
    alarm_current_warning : PlantAlarm;
    alarm_advice : PlantAlarm;
    trip_alarms_enabled : BOOL;
  END_VAR

  VAR CONSTANT
    (* Machine states (PackML numbers) *)
    STATE_STOPPED : INT := 2;
    STATE_STARTING : INT := 3;
    STATE_IDLE : INT := 4;
    STATE_RUNNING : INT := 6;
    STATE_STOPPING : INT := 7;
    STATE_FAULT : INT := 9;
    STATE_HELD : INT := 11;

    (* Trip codes (first-out) *)
    TRIP_ESTOP : INT := 1;
    TRIP_DOOR_OPEN : INT := 2;
    TRIP_FAN_OVERCURRENT : INT := 3;
    TRIP_OVERTEMP : INT := 4;
    TRIP_CHAIN_MISMATCH : INT := 5;
    TRIP_DAMPER_NOT_FOLLOWING : INT := 6;
    TRIP_FAN_NOT_AT_SPEED : INT := 7;
    TRIP_FAN_FEEDBACK_LOST : INT := 8;
    TRIP_FIELD_COMMS_LOST : INT := 10;

    (* Limits and timings (same values as settings.py, checked by a test) *)
    FAN_RATED_CURRENT_A : REAL := 28.5;
    FAN_CURRENT_WARNING_PCT : REAL := 110.0;
    FAN_CURRENT_TRIP_PCT : REAL := 125.0;
    FAN_CURRENT_WARNING_DELAY : TIME := T#2s;
    FAN_CURRENT_TRIP_DELAY : TIME := T#1s;
    FAN_OPERATING_SPEED_PCT : REAL := 90.0;
    FAN_SYNC_SPEED_RPM : REAL := 1500.0;
    FAN_AT_SPEED_PCT_OF_CMD : REAL := 95.0;
    FAN_SPEED_TIMEOUT : TIME := T#60s;
    FAN_FEEDBACK_LOST_DELAY : TIME := T#2s;
    ZONE_SETPOINT_DEFAULT_C : REAL := 180.0;
    ZONE_OVERTEMP_TRIP_C : REAL := 210.0;
    ZONE_AT_TEMP_BAND_C : REAL := 5.0;
    ZONE_AT_TEMP_HOLD : TIME := T#60s;
    FAN_STOP_BELOW_C : REAL := 80.0;
    CHAIN_SPEED_DEFAULT_M_PER_MIN : REAL := 30.0;
    CHAIN_MISMATCH_TRIP_M_PER_MIN : REAL := 1.5;
    CHAIN_MISMATCH_TRIP_DELAY : TIME := T#3s;
    DAMPER_HEATUP_PCT : REAL := 25.0;
    DAMPER_PRODUCTION_PCT : REAL := 40.0;
    DAMPER_COOLDOWN_PCT : REAL := 100.0;
    DAMPER_ERROR_TRIP_PCT : REAL := 10.0;
    DAMPER_ERROR_TRIP_DELAY : TIME := T#90s;
    FIELD_COMMS_TIMEOUT : TIME := T#2s;
    FAN_STOPPED_RPM : REAL := 50.0;

    (* Zone temperature controller *)
    ZONE_PI_GAIN_PCT_PER_K : REAL := 4.0;
    ZONE_PI_INTEGRAL_TIME_S : REAL := 300.0;
    CYCLE_TIME_S : REAL := 0.05;          (* must match the task interval below *)
    CYCLE_TIME_MS : INT := 50;

    (* Safe actions the PLC may accept from the advice, and their limits *)
    ACTION_REDUCE_FAN : INT := 1;
    ACTION_REDUCE_CHAIN : INT := 2;
    ACTION_CONTROLLED_STOP : INT := 3;
    ADVICE_FAN_MIN_SPEED_PCT : REAL := 75.0;          (* enough circulation for the burner *)
    ADVICE_CHAIN_MIN_SPEED_M_PER_MIN : REAL := 20.0;
    ADVICE_MAX_WARNING_CODE : INT := 3;
    ADVICE_MAX_COMPONENT : INT := 8;
    ADVICE_MAX_SAFE_ACTION : INT := 3;

    (* Alarm priorities *)
    PRIORITY_LOW : INT := 1;
    PRIORITY_MEDIUM : INT := 2;
    PRIORITY_HIGH : INT := 3;
    ACK_ALL_ALARMS : INT := 99;
  END_VAR


  (* ===== 0. First scan after power-up: machine is stopped ===== *)
  IF NOT initialised THEN
    machine_state := STATE_STOPPED;
    last_logged_state := STATE_STOPPED;
    trip_code := 0;
    transition_count := 0;
    initialised := TRUE;
  END_IF;

  (* PLC clock: one scan is 50 ms of PLC time. Like a real PLC's clock, but
     counting from power-up. *)
  clock_ms := clock_ms + CYCLE_TIME_MS;
  IF clock_ms >= 1000 THEN
    clock_ms := clock_ms - 1000;
    clock_seconds := clock_seconds + 1;
    IF clock_seconds >= 3600 THEN
      clock_seconds := 0;
      clock_hours := clock_hours + 1;
    END_IF;
  END_IF;


  (* ===== 1. Scale the raw inputs into engineering units ===== *)
  fan_speed_rpm := INT_TO_REAL(fan_speed_raw);
  fan_current_a := INT_TO_REAL(fan_current_raw) / 100.0;
  zone_t1_c := INT_TO_REAL(zone_t1_raw) / 10.0;
  zone_t2_c := INT_TO_REAL(zone_t2_raw) / 10.0;
  zone_t3_c := INT_TO_REAL(zone_t3_raw) / 10.0;
  chain_left_m_per_min := INT_TO_REAL(chain_left_raw) / 100.0;
  chain_right_m_per_min := INT_TO_REAL(chain_right_raw) / 100.0;
  damper_pos_pct := INT_TO_REAL(damper_pos_raw) / 10.0;

  (* The controller uses the average of the three thermocouples. The
     over-temperature trip uses the hottest one: any single thermocouple
     above the limit trips the machine. *)
  zone_temp_c := (zone_t1_c + zone_t2_c + zone_t3_c) / 3.0;
  hottest_tc_c := MAX(zone_t1_c, MAX(zone_t2_c, zone_t3_c));

  (* Set points from the HMI, or the defaults when nothing was written *)
  IF zone_setpoint_raw > 0 THEN
    zone_setpoint_c := INT_TO_REAL(zone_setpoint_raw) / 10.0;
  ELSE
    zone_setpoint_c := ZONE_SETPOINT_DEFAULT_C;
  END_IF;
  IF chain_speed_sp_raw > 0 THEN
    chain_speed_sp_m_per_min := INT_TO_REAL(chain_speed_sp_raw) / 100.0;
  ELSE
    chain_speed_sp_m_per_min := CHAIN_SPEED_DEFAULT_M_PER_MIN;
  END_IF;


  (* ===== 2. Operator commands: take each one and clear it ===== *)
  start_request := cmd_start <> 0;
  stop_request := cmd_stop <> 0;
  reset_request := cmd_reset <> 0;
  hold_request := cmd_hold <> 0;
  accept_advice_request := cmd_accept_advice <> 0;
  end_advice_action_request := cmd_end_advice_action <> 0;
  ack_alarm_number := cmd_ack_alarm;
  cmd_start := 0;
  cmd_stop := 0;
  cmd_reset := 0;
  cmd_hold := 0;
  cmd_accept_advice := 0;
  cmd_end_advice_action := 0;
  cmd_ack_alarm := 0;


  (* ===== 3. Interlocks: each condition and what it protects ===== *)

  (* Field I/O watchdog. Protects against running blind: if the twin's
     heartbeat stops changing, the inputs are old values, not the machine. *)
  comms_timer(IN := heartbeat_raw = last_heartbeat, PT := FIELD_COMMS_TIMEOUT);
  last_heartbeat := heartbeat_raw;
  comms_lost := comms_timer.Q;

  (* Emergency stop. Protects people. The hardwired safety relay has already
     cut the fan drive, the chain drives and the burner; the PLC follows
     with its state. *)
  estop_active := NOT estop_released OR NOT safety_relay_ok;

  (* Chamber door. Protects a person inside the chamber from the fan and the heat. *)
  door_open := NOT door_closed;

  (* Fan motor current. 110 % for 2 s: warning only. 125 % for 1 s: trip.
     Protects the motor winding from overheating (overload). *)
  current_warning_timer(IN := fan_current_a > FAN_RATED_CURRENT_A * FAN_CURRENT_WARNING_PCT / 100.0,
                        PT := FAN_CURRENT_WARNING_DELAY);
  current_trip_timer(IN := fan_current_a > FAN_RATED_CURRENT_A * FAN_CURRENT_TRIP_PCT / 100.0,
                     PT := FAN_CURRENT_TRIP_DELAY);
  fan_overcurrent_trip := current_trip_timer.Q;
  IF current_warning_timer.Q THEN
    warning_bits := 1;
  ELSE
    warning_bits := 0;
  END_IF;

  (* Over-temperature, any thermocouple. Protects the fabric (scorching,
     fire risk) and the chamber. Trips at once, like a temperature limiter. *)
  overtemp_trip := hottest_tc_c > ZONE_OVERTEMP_TRIP_C;

  (* Chain speed mismatch. Protects the fabric from being skewed or torn and
     the chain from jamming when left and right do not run together. *)
  chain_mismatch_timer(IN := chain_run_cmd
                             AND ABS(chain_left_m_per_min - chain_right_m_per_min) > CHAIN_MISMATCH_TRIP_M_PER_MIN,
                       PT := CHAIN_MISMATCH_TRIP_DELAY);
  chain_mismatch_trip := chain_mismatch_timer.Q;

  (* Damper not following its command. Protects the drying: a stuck damper
     either traps the moisture or wastes heat. The delay is longer than a full
     damper stroke, so a normal move never trips it. The target is the one
     set in section 5 of the previous scan, 50 ms ago. *)
  damper_error_timer(IN := ABS(damper_target_pct - damper_pos_pct) > DAMPER_ERROR_TRIP_PCT,
                     PT := DAMPER_ERROR_TRIP_DELAY);
  damper_fault_trip := damper_error_timer.Q;

  (* Fan must reach its speed. Protects the burner: no hot air without air flow. *)
  fan_at_speed := fan_running_fb
                  AND fan_speed_rpm >= FAN_SYNC_SPEED_RPM * fan_speed_cmd_pct / 100.0 * FAN_AT_SPEED_PCT_OF_CMD / 100.0;
  fan_speed_timer(IN := fan_run_cmd AND NOT fan_at_speed, PT := FAN_SPEED_TIMEOUT);
  fan_not_at_speed_trip := fan_speed_timer.Q;

  (* Fan run feedback lost while commanded on. Protects against running the
     burner with a stopped fan (drive fault, contactor dropped out). *)
  fan_feedback_timer(IN := fan_run_cmd AND NOT fan_running_fb, PT := FAN_FEEDBACK_LOST_DELAY);
  fan_feedback_lost_trip := fan_feedback_timer.Q;

  (* Which interlock is active right now. The first one in this list wins. *)
  first_trip_now := 0;
  IF comms_lost THEN first_trip_now := TRIP_FIELD_COMMS_LOST;
  ELSIF estop_active THEN first_trip_now := TRIP_ESTOP;
  ELSIF door_open THEN first_trip_now := TRIP_DOOR_OPEN;
  ELSIF fan_overcurrent_trip THEN first_trip_now := TRIP_FAN_OVERCURRENT;
  ELSIF overtemp_trip THEN first_trip_now := TRIP_OVERTEMP;
  ELSIF fan_feedback_lost_trip THEN first_trip_now := TRIP_FAN_FEEDBACK_LOST;
  ELSIF fan_not_at_speed_trip THEN first_trip_now := TRIP_FAN_NOT_AT_SPEED;
  ELSIF chain_mismatch_trip THEN first_trip_now := TRIP_CHAIN_MISMATCH;
  ELSIF damper_fault_trip THEN first_trip_now := TRIP_DAMPER_NOT_FOLLOWING;
  END_IF;

  (* One bit per active condition, for the HMI and the tests *)
  interlock_bits := 0;
  IF estop_active THEN interlock_bits := interlock_bits + 1; END_IF;
  IF door_open THEN interlock_bits := interlock_bits + 2; END_IF;
  IF fan_overcurrent_trip THEN interlock_bits := interlock_bits + 4; END_IF;
  IF overtemp_trip THEN interlock_bits := interlock_bits + 8; END_IF;
  IF chain_mismatch_trip THEN interlock_bits := interlock_bits + 16; END_IF;
  IF damper_fault_trip THEN interlock_bits := interlock_bits + 32; END_IF;
  IF fan_not_at_speed_trip THEN interlock_bits := interlock_bits + 64; END_IF;
  IF fan_feedback_lost_trip THEN interlock_bits := interlock_bits + 128; END_IF;
  IF comms_lost THEN interlock_bits := interlock_bits + 512; END_IF;


  (* ===== 3b. Advice from the Fault Detective =====
     The advice is information. The PLC alone decides whether the suggested
     safe action is allowed in the present state, and applies it only after
     the operator accepts it, and only within the limits above. Nothing in
     section 3 (the interlocks) reads any advice value, and a controlled stop
     only asks for the normal stop: it can never keep the machine out of FAULT. *)
  advice_valid := advice_warning_code >= 1 AND advice_warning_code <= ADVICE_MAX_WARNING_CODE
                  AND advice_component >= 0 AND advice_component <= ADVICE_MAX_COMPONENT
                  AND advice_safe_action >= 0 AND advice_safe_action <= ADVICE_MAX_SAFE_ACTION;
  IF advice_valid THEN
    suggested_action := advice_safe_action;
  ELSE
    suggested_action := 0;
  END_IF;

  (* Which action fits which state: speeds can only be lowered in production
     (the fan also while held), a stop only from an active state. *)
  suggested_action_allowed :=
      (suggested_action = ACTION_REDUCE_FAN
         AND (machine_state = STATE_RUNNING OR machine_state = STATE_HELD))
      OR (suggested_action = ACTION_REDUCE_CHAIN AND machine_state = STATE_RUNNING)
      OR (suggested_action = ACTION_CONTROLLED_STOP
         AND (machine_state = STATE_STARTING OR machine_state = STATE_RUNNING OR machine_state = STATE_HELD));

  IF accept_advice_request AND suggested_action_allowed AND safe_action_in_force = 0 THEN
    safe_action_in_force := suggested_action;
    IF suggested_action = ACTION_CONTROLLED_STOP THEN
      stop_request := TRUE;           (* the same stop as the operator's stop button *)
    END_IF;
  END_IF;
  IF end_advice_action_request THEN
    safe_action_in_force := 0;
  END_IF;


  (* ===== 4. Machine states ===== *)

  (* Any interlock in an active state trips the machine. The first cause is
     kept (first-out), so the fault finder sees what started it. *)
  IF first_trip_now <> 0 AND machine_state <> STATE_STOPPED AND machine_state <> STATE_FAULT THEN
    machine_state := STATE_FAULT;
    trip_code := first_trip_now;
  END_IF;

  CASE machine_state OF
    2: (* STOPPED *)
      IF reset_request AND first_trip_now = 0 THEN
        machine_state := STATE_IDLE;
      END_IF;

    4: (* IDLE *)
      IF start_request THEN
        machine_state := STATE_STARTING;
      ELSIF stop_request THEN
        machine_state := STATE_STOPPED;
      END_IF;

    3: (* STARTING *)
      IF stop_request THEN
        machine_state := STATE_STOPPING;
      ELSIF at_temp_timer.Q THEN
        machine_state := STATE_RUNNING;
      END_IF;

    6: (* RUNNING *)
      IF stop_request THEN
        machine_state := STATE_STOPPING;
      ELSIF hold_request THEN
        machine_state := STATE_HELD;
      END_IF;

    11: (* HELD *)
      IF stop_request THEN
        machine_state := STATE_STOPPING;
      ELSIF start_request THEN
        machine_state := STATE_RUNNING;
      END_IF;

    7: (* STOPPING *)
      IF zone_temp_c < FAN_STOP_BELOW_C THEN
        machine_state := STATE_STOPPED;
      END_IF;

    9: (* FAULT: reset only when the cause is gone and the fan has stopped *)
      IF reset_request AND first_trip_now = 0 AND fan_speed_rpm < FAN_STOPPED_RPM THEN
        machine_state := STATE_STOPPED;
        trip_code := 0;
      END_IF;
  END_CASE;

  (* A safe action ends with the production it was for: after a stop or a trip
     the next start runs at normal speeds again. *)
  IF machine_state = STATE_STOPPED OR machine_state = STATE_IDLE OR machine_state = STATE_FAULT THEN
    safe_action_in_force := 0;
  END_IF;

  IF safe_action_in_force <> 0 THEN
    safe_action_status := 2;
  ELSIF suggested_action = 0 THEN
    safe_action_status := 0;
  ELSIF suggested_action_allowed THEN
    safe_action_status := 1;
  ELSE
    safe_action_status := 3;
  END_IF;

  (* Log the change, if the state changed in this scan *)
  IF machine_state <> last_logged_state THEN
    log_entry := last_logged_state * 100 + machine_state;
    CASE transition_count MOD 8 OF
      0: transition_log_0 := log_entry;
      1: transition_log_1 := log_entry;
      2: transition_log_2 := log_entry;
      3: transition_log_3 := log_entry;
      4: transition_log_4 := log_entry;
      5: transition_log_5 := log_entry;
      6: transition_log_6 := log_entry;
      7: transition_log_7 := log_entry;
    END_CASE;
    (* Wraps before the INT limit; 32000 is a multiple of 8, so slots stay in step *)
    transition_count := (transition_count + 1) MOD 32000;
    last_logged_state := machine_state;
  END_IF;


  (* ===== 5. What each state wants from the machine ===== *)
  fan_wanted := FALSE;
  burner_wanted := FALSE;
  chain_wanted := FALSE;
  damper_target_pct := 0.0;

  CASE machine_state OF
    3: (* STARTING *)
      fan_wanted := TRUE;
      burner_wanted := TRUE;
      damper_target_pct := DAMPER_HEATUP_PCT;
    6: (* RUNNING *)
      fan_wanted := TRUE;
      burner_wanted := TRUE;
      chain_wanted := TRUE;
      damper_target_pct := DAMPER_PRODUCTION_PCT;
    11: (* HELD *)
      fan_wanted := TRUE;
      burner_wanted := TRUE;
      damper_target_pct := DAMPER_HEATUP_PCT;
    7: (* STOPPING: fan runs on so the hot chamber does not cook the fan
          bearings and the chain with standing heat *)
      fan_wanted := TRUE;
      damper_target_pct := DAMPER_COOLDOWN_PCT;
    9: (* FAULT: burner and chain always off. The fan runs on to cool the
          chamber, unless the fan itself, a person or the e-stop is the reason
          for the trip, or the PLC cannot see the machine. *)
      fan_stop_on_trip := trip_code = TRIP_ESTOP OR trip_code = TRIP_DOOR_OPEN
                          OR trip_code = TRIP_FAN_OVERCURRENT OR trip_code = TRIP_FAN_FEEDBACK_LOST
                          OR trip_code = TRIP_FAN_NOT_AT_SPEED OR trip_code = TRIP_FIELD_COMMS_LOST;
      fan_wanted := NOT fan_stop_on_trip AND zone_temp_c >= FAN_STOP_BELOW_C;
      damper_target_pct := DAMPER_COOLDOWN_PCT;
  END_CASE;


  (* ===== 6. Outputs with their permissives ===== *)

  (* Fan: never against an active e-stop, open door or fan trip. *)
  fan_run_cmd := fan_wanted AND NOT estop_active AND NOT door_open AND NOT fan_overcurrent_trip;
  IF fan_run_cmd THEN
    fan_speed_cmd_pct := FAN_OPERATING_SPEED_PCT;
    (* Accepted safe action: lower fan speed, never below the PLC's own limit *)
    IF safe_action_in_force = ACTION_REDUCE_FAN THEN
      fan_speed_cmd_pct := MIN(FAN_OPERATING_SPEED_PCT, ADVICE_FAN_MIN_SPEED_PCT);
    END_IF;
  ELSE
    fan_speed_cmd_pct := 0.0;
  END_IF;

  (* Burner: only with the fan running at speed and no interlock active. *)
  burner_enable := burner_wanted AND fan_at_speed AND first_trip_now = 0;
  zone_pi(enable := burner_enable,
          setpoint_c := zone_setpoint_c,
          measured_c := zone_temp_c,
          gain_pct_per_k := ZONE_PI_GAIN_PCT_PER_K,
          integral_time_s := ZONE_PI_INTEGRAL_TIME_S,
          cycle_time_s := CYCLE_TIME_S,
          out_min_pct := 0.0,
          out_max_pct := 100.0);
  burner_cmd_pct := zone_pi.output_pct;

  (* Zone at temperature for the hold time: fabric may start. *)
  at_temp_timer(IN := machine_state = STATE_STARTING AND burner_enable
                      AND ABS(zone_temp_c - zone_setpoint_c) <= ZONE_AT_TEMP_BAND_C,
                PT := ZONE_AT_TEMP_HOLD);

  (* Chain: only in production with no interlock active. *)
  chain_run_cmd := chain_wanted AND first_trip_now = 0;

  (* Scale the outputs into the registers *)
  fan_speed_cmd_raw := REAL_TO_INT(fan_speed_cmd_pct * 10.0);
  burner_firing_cmd_raw := REAL_TO_INT(burner_cmd_pct * 10.0);
  IF chain_run_cmd THEN
    (* Accepted safe action: lower chain speed, never below the PLC's own limit *)
    IF safe_action_in_force = ACTION_REDUCE_CHAIN THEN
      chain_speed_cmd_raw := REAL_TO_INT(MIN(chain_speed_sp_m_per_min, ADVICE_CHAIN_MIN_SPEED_M_PER_MIN) * 100.0);
    ELSE
      chain_speed_cmd_raw := REAL_TO_INT(chain_speed_sp_m_per_min * 100.0);
    END_IF;
  ELSE
    chain_speed_cmd_raw := 0;
  END_IF;
  damper_cmd_raw := REAL_TO_INT(damper_target_pct * 10.0);

  (* Status for the HMI *)
  zone_temp_x10 := REAL_TO_INT(zone_temp_c * 10.0);
  burner_output_x10 := REAL_TO_INT(burner_cmd_pct * 10.0);

  (* Advice as the PLC read it in this scan, so the path gateway -> PLC ->
     gateway can be checked end to end. *)
  advice_seen_warning_code := advice_warning_code;
  advice_seen_component := advice_component;
  advice_seen_safe_action := advice_safe_action;


  (* ===== 7. Alarms (following the ideas of ISA-18.2) =====
     Numbers 1 to 9 are the interlocks (high priority), 10 the fan current
     warning (medium), 11 the Fault Detective's advisory alarm (low).
     State-based suppression: with the machine STOPPED, an open door or a
     pressed e-stop is normal (maintenance), not an alarm. Lost field I/O
     is always an alarm. *)
  trip_alarms_enabled := machine_state <> STATE_STOPPED;

  alarm_estop(condition := estop_active AND trip_alarms_enabled,
      acknowledge := ack_alarm_number = 1 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_estop_status := alarm_estop.status;
  alarm_estop_priority := PRIORITY_HIGH;
  alarm_estop_since_hours := alarm_estop.since_hours;
  alarm_estop_since_seconds := alarm_estop.since_seconds;

  alarm_door(condition := door_open AND trip_alarms_enabled,
      acknowledge := ack_alarm_number = 2 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_door_status := alarm_door.status;
  alarm_door_priority := PRIORITY_HIGH;
  alarm_door_since_hours := alarm_door.since_hours;
  alarm_door_since_seconds := alarm_door.since_seconds;

  alarm_overcurrent(condition := fan_overcurrent_trip AND trip_alarms_enabled,
      acknowledge := ack_alarm_number = 3 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_overcurrent_status := alarm_overcurrent.status;
  alarm_overcurrent_priority := PRIORITY_HIGH;
  alarm_overcurrent_since_hours := alarm_overcurrent.since_hours;
  alarm_overcurrent_since_seconds := alarm_overcurrent.since_seconds;

  alarm_overtemp(condition := overtemp_trip AND trip_alarms_enabled,
      acknowledge := ack_alarm_number = 4 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_overtemp_status := alarm_overtemp.status;
  alarm_overtemp_priority := PRIORITY_HIGH;
  alarm_overtemp_since_hours := alarm_overtemp.since_hours;
  alarm_overtemp_since_seconds := alarm_overtemp.since_seconds;

  alarm_chain(condition := chain_mismatch_trip AND trip_alarms_enabled,
      acknowledge := ack_alarm_number = 5 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_chain_status := alarm_chain.status;
  alarm_chain_priority := PRIORITY_HIGH;
  alarm_chain_since_hours := alarm_chain.since_hours;
  alarm_chain_since_seconds := alarm_chain.since_seconds;

  alarm_damper(condition := damper_fault_trip AND trip_alarms_enabled,
      acknowledge := ack_alarm_number = 6 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_damper_status := alarm_damper.status;
  alarm_damper_priority := PRIORITY_HIGH;
  alarm_damper_since_hours := alarm_damper.since_hours;
  alarm_damper_since_seconds := alarm_damper.since_seconds;

  alarm_fan_speed(condition := fan_not_at_speed_trip AND trip_alarms_enabled,
      acknowledge := ack_alarm_number = 7 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_fan_speed_status := alarm_fan_speed.status;
  alarm_fan_speed_priority := PRIORITY_HIGH;
  alarm_fan_speed_since_hours := alarm_fan_speed.since_hours;
  alarm_fan_speed_since_seconds := alarm_fan_speed.since_seconds;

  alarm_fan_feedback(condition := fan_feedback_lost_trip AND trip_alarms_enabled,
      acknowledge := ack_alarm_number = 8 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_fan_feedback_status := alarm_fan_feedback.status;
  alarm_fan_feedback_priority := PRIORITY_HIGH;
  alarm_fan_feedback_since_hours := alarm_fan_feedback.since_hours;
  alarm_fan_feedback_since_seconds := alarm_fan_feedback.since_seconds;

  alarm_comms(condition := comms_lost,
      acknowledge := ack_alarm_number = 9 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_comms_status := alarm_comms.status;
  alarm_comms_priority := PRIORITY_HIGH;
  alarm_comms_since_hours := alarm_comms.since_hours;
  alarm_comms_since_seconds := alarm_comms.since_seconds;

  alarm_current_warning(condition := current_warning_timer.Q,
      acknowledge := ack_alarm_number = 10 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_current_warning_status := alarm_current_warning.status;
  alarm_current_warning_priority := PRIORITY_MEDIUM;
  alarm_current_warning_since_hours := alarm_current_warning.since_hours;
  alarm_current_warning_since_seconds := alarm_current_warning.since_seconds;

  alarm_advice(condition := advice_valid,
      acknowledge := ack_alarm_number = 11 OR ack_alarm_number = ACK_ALL_ALARMS,
      clock_hours := clock_hours, clock_seconds := clock_seconds);
  alarm_advice_status := alarm_advice.status;
  alarm_advice_priority := PRIORITY_LOW;
  alarm_advice_since_hours := alarm_advice.since_hours;
  alarm_advice_since_seconds := alarm_advice.since_seconds;
END_PROGRAM


CONFIGURATION Config0
  RESOURCE Res0 ON PLC
    (* The program runs every 50 ms (the scan cycle). *)
    TASK MainTask(INTERVAL := T#50ms, PRIORITY := 0);
    PROGRAM Inst0 WITH MainTask : StenterSection;
  END_RESOURCE
END_CONFIGURATION

"""Plots of a healthy run. One value type per panel, so no panel has two y-axes."""

import matplotlib

matplotlib.use("Agg")   # write files only, no window
import matplotlib.pyplot as plt

import settings

# Fixed colour per series slot, and quiet greys for text and limit lines
SERIES_COLOURS = ["#257de0", "#f47230", "#00b894"]
TEXT_GREY = "#666666"
LIMIT_GREY = "#444444"
GRID_GREY = "#e5e5e5"

PHASE_LABELS = {
    "fan_start": "fan start",
    "heat_up": "heat-up",
    "production": "production",
    "cool_down": "cool-down",
    "stopped": "stopped",
}


def style_axis(ax, ylabel):
    ax.set_ylabel(ylabel, color=TEXT_GREY)
    ax.grid(True, color=GRID_GREY, linewidth=0.8)
    ax.tick_params(colors=TEXT_GREY)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID_GREY)


def draw_limit(ax, value, label, x_text):
    """A dashed horizontal limit line with its name written on it."""
    ax.axhline(value, color=LIMIT_GREY, linewidth=1.0, linestyle="--")
    ax.text(x_text, value, f" {label}", color=LIMIT_GREY, fontsize=8, va="bottom", ha="left")


def mark_phases(ax, run, write_names):
    """Thin vertical lines where the sequence changes phase."""
    changes = run[run["phase"] != run["phase"].shift()].iloc[1:]
    last_label_min = None
    labels = []   # [time_min, text]; phases closer than 2 min share one label
    for _, row in changes.iterrows():
        ax.axvline(row["time_min"], color=GRID_GREY, linewidth=1.2, zorder=0)
        name = PHASE_LABELS.get(row["phase"], row["phase"])
        if last_label_min is not None and row["time_min"] - last_label_min < 2.0:
            labels[-1][1] += ", " + name
        else:
            labels.append([row["time_min"], name])
            last_label_min = row["time_min"]
    if write_names:
        for time_min, text in labels:
            ax.text(time_min, 1.01, text, transform=ax.get_xaxis_transform(),
                    color=TEXT_GREY, fontsize=8, ha="left", va="bottom")


def plot_healthy_run(run, path):
    """Full healthy run: temperatures, burner and damper, fan, chain."""
    fig, axes = plt.subplots(6, 1, figsize=(11, 15), sharex=True)
    t = run["time_min"]
    x_text = t.iloc[0]

    ax = axes[0]
    for i, name in enumerate(["zone_t1_c", "zone_t2_c", "zone_t3_c"]):
        ax.plot(t, run[name], color=SERIES_COLOURS[i], linewidth=1.2, label=f"T{i + 1}")
    draw_limit(ax, settings.ZONE_SETPOINT_C, "set point", x_text)
    draw_limit(ax, settings.ZONE_OVERTEMP_TRIP_C, "over-temperature trip", x_text)
    ax.set_ylim(0, 240)
    ax.legend(loc="lower center", frameon=False, ncol=3)
    style_axis(ax, "Zone temperature (C)")
    ax.set_title("Healthy run of one dryer section (simulated)", loc="left", pad=22)

    ax = axes[1]
    ax.plot(t, run["burner_firing_fb_pct"], color=SERIES_COLOURS[0], linewidth=1.2, label="burner firing")
    ax.plot(t, run["damper_pos_pct"], color=SERIES_COLOURS[1], linewidth=1.2, label="exhaust damper position")
    ax.set_ylim(-5, 110)
    ax.legend(loc="center right", frameon=False)
    style_axis(ax, "Burner and damper (%)")

    ax = axes[2]
    ax.plot(t, run["fan_current_a"], color=SERIES_COLOURS[0], linewidth=1.2)
    rated_a = settings.FAN_MOTOR_RATED_CURRENT_A
    draw_limit(ax, rated_a * settings.FAN_CURRENT_WARNING_PCT / 100, "110 % warning", x_text)
    draw_limit(ax, rated_a * settings.FAN_CURRENT_TRIP_PCT / 100, "125 % trip", x_text)
    ax.axhline(rated_a, color=GRID_GREY, linewidth=1.0)
    ax.text(x_text, rated_a, " rated", color=TEXT_GREY, fontsize=8, va="bottom")
    ax.set_ylim(0, 40)
    style_axis(ax, "Fan motor current (A)")

    ax = axes[3]
    ax.plot(t, run["fan_winding_temp_c"], color=SERIES_COLOURS[0], linewidth=1.2)
    ax.set_ylim(30, 100)
    style_axis(ax, "Fan winding temp. (C)")

    ax = axes[4]
    ax.plot(t, run["chain_left_m_per_min"], color=SERIES_COLOURS[0], linewidth=1.2, label="left chain")
    ax.plot(t, run["chain_right_m_per_min"], color=SERIES_COLOURS[1], linewidth=1.0,
            linestyle="--", label="right chain")
    ax.set_ylim(-2, 50)
    ax.legend(loc="upper left", frameon=False)
    style_axis(ax, "Chain speed (m/min)")

    ax = axes[5]
    ax.plot(t, run["chain_tension_kn"], color=SERIES_COLOURS[0], linewidth=1.2)
    ax.set_ylim(5, 8.5)
    style_axis(ax, "Chain tension (kN)")
    ax.set_xlabel("Simulated time (min)", color=TEXT_GREY)

    for i, ax in enumerate(axes):
        mark_phases(ax, run, write_names=(i == 0))

    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def plot_fan_start(run, path, first_minutes=3.0):
    """Zoom on the first minutes: the fan ramps up and the current peaks."""
    part = run[run["time_min"] <= first_minutes]
    t_s = part["time_s"]
    fig, axes = plt.subplots(2, 1, figsize=(9, 6), sharex=True)

    ax = axes[0]
    command_rpm = part["fan_speed_cmd_pct"] / 100 * settings.FAN_MOTOR_SYNC_SPEED_RPM
    ax.plot(t_s, command_rpm, color=SERIES_COLOURS[1], linewidth=1.0, linestyle="--", label="speed command")
    ax.plot(t_s, part["fan_speed_fb_rpm"], color=SERIES_COLOURS[0], linewidth=1.2, label="speed feedback")
    ax.legend(loc="lower right", frameon=False)
    style_axis(ax, "Fan speed (rpm)")
    ax.set_title("Fan start on the VFD ramp, cold air (simulated)", loc="left")

    ax = axes[1]
    ax.plot(t_s, part["fan_current_a"], color=SERIES_COLOURS[0], linewidth=1.2)
    rated_a = settings.FAN_MOTOR_RATED_CURRENT_A
    x_text = t_s.iloc[0]
    draw_limit(ax, rated_a * settings.FAN_CURRENT_WARNING_PCT / 100, "110 % warning", x_text)
    draw_limit(ax, rated_a * settings.FAN_CURRENT_TRIP_PCT / 100, "125 % trip", x_text)
    ax.axhline(rated_a, color=GRID_GREY, linewidth=1.0)
    ax.text(x_text, rated_a, " rated", color=TEXT_GREY, fontsize=8, va="bottom")
    ax.set_ylim(0, 40)
    style_axis(ax, "Fan motor current (A)")
    ax.set_xlabel("Simulated time (s)", color=TEXT_GREY)

    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)

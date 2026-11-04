"""Before/after report image for a tuning run."""
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from . import biquad as bq, measure, xover  # noqa: E402

SURFACE, INK, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
NEW, OLD = "#2a78d6", "#a3a29c"
ANGLE_RAMP = {0: "#0d366b", 10: "#1c5cab", 15: "#2a78d6", 30: "#86b6ef"}  # darker = closer to on-axis


def _norm(F, db):
    s = measure.smooth_db(F, db, 1 / 6)
    return s - np.median(s[(F > 300) & (F < 3000)])


def _axes(ax, title, ylim):
    ax.set_xscale("log")
    ax.set_xlim(20, 20000)
    ax.set_ylim(*ylim)
    ax.set_facecolor(SURFACE)
    ax.grid(True, which="major", color=GRID, linewidth=0.8)
    ax.set_title(title, loc="left", color=INK, fontsize=11)
    ax.set_xticks([20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000])
    ax.set_xticklabels(["20", "50", "100", "200", "500", "1k", "2k", "5k", "10k", "20k"])
    ax.tick_params(colors=MUTED, labelsize=8)
    for sp in ax.spines.values():
        sp.set_color(GRID)
    ax.set_ylabel("dB", color=MUTED, fontsize=8)


def plot(path, F, labels, old_sum, new_sum, seat_before, seat_after, target, summary):
    S6 = xover.smoothing_matrix(F, 1 / 6)
    # 1 m measurements only hold above the reflection-free window's limit
    v = F >= summary["valid_above_hz"]
    w = np.ones(len(labels))
    fig, axs = plt.subplots(3, 1, figsize=(8, 10), facecolor=SURFACE)
    lw = summary["listening_window_flatness_db"]

    ax = axs[0]
    _axes(ax, f"{summary.get('speaker_shown', 'speaker').capitalize()} at 1 m, listening window (300 Hz-16 kHz): previous ±{lw['before']:.1f} dB → new ±{lw['after']:.1f} dB",
          (-12, 6))
    for curve, colour, name in ((old_sum, OLD, "Previous tuning"), (new_sum, NEW, "New tuning")):
        lwc = xover.lw_db(S6, curve, w)
        ax.plot(F[v], (lwc - np.median(lwc[(F > 300) & (F < 3000)]))[v], color=colour, linewidth=2, label=name)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK, loc="lower left")

    ax = axs[1]
    _axes(ax, "New tuning in every measured direction (darker = closer to on-axis)", (-15, 6))
    on = xover.sm_db(S6, new_sum[0])
    ref = np.median(on[(F > 300) & (F < 3000)])
    for i, lab in enumerate(labels):
        ang = abs(int(lab.lstrip("HV") or 0))
        ax.plot(F[v], (xover.sm_db(S6, new_sum[i]) - ref)[v], color=ANGLE_RAMP.get(ang, NEW), linewidth=1.5,
                label=("on-axis" if lab == "0" else lab.replace("H", "side ").replace("V", "vert ") + "°"))
    ax.legend(frameon=False, fontsize=7, ncol=4, labelcolor=INK, loc="lower left")

    ax = axs[2]
    rb = summary["room_bass_worst_peak_db"]
    _axes(ax, f"At your seat, all speakers (average of {summary['seat_positions']} spots): worst bass peak "
              f"{rb['before']:+.1f} → {rb['after']:+.1f} dB", (-18, 12))
    lvl = np.median(measure.smooth_db(F, seat_before, 1 / 3)[(F > 200) & (F < 2000)])
    ax.plot(F, measure.smooth_db(F, seat_before, 1 / 3) - lvl, color=OLD, linewidth=2, label="Before room correction")
    ax.plot(F, measure.smooth_db(F, seat_after, 1 / 3) - lvl, color=NEW, linewidth=2, label="After")
    ax.plot(F, target - lvl, color=MUTED, linewidth=1, linestyle="--", label="Target")
    ax.legend(frameon=False, fontsize=9, labelcolor=INK, loc="lower left")

    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor=SURFACE)
    plt.close(fig)

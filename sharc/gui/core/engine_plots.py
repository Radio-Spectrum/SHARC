"""The preview plots, drawn from one engine snapshot (`core.engine_maps`): no free-space or isotropic shortcut.

* Spectrum: the IMT in-band PSD of the transmitted beams after power control, the engine's spectral mask out of band
  (when adjacent-channel interference is on) and the victim band, so the overlap that counts as co-channel is visible.
* Interference by base station: what each active base station delivers to the victim (the engine aggregation run with
  only its paths open), against the victim noise N and the I/N protection level.
* I/N against distance (ground victims): the victim moved away from the network centre along the line through its
  position, with the distance beyond which I/N stays below the protection level.

Pure matplotlib (object API, no pyplot): the Plots dock draws it on a Qt canvas, `figure_export` saves it.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np

DARK = {"bg": "#1B1D20", "fg": "#D6D9DD", "muted": "#8A9098", "grid": "#33373D", "imt": "#E8A13A",
        "victim": "#3AC8E8", "limit": "#E0605A", "ok": "#5DB36A", "noise": "#A0A6AD"}
LIGHT = {"bg": "#FFFFFF", "fg": "#1A1A1A", "muted": "#555555", "grid": "#D0D0D0", "imt": "#C77700",
         "victim": "#1F77B4", "limit": "#C0392B", "ok": "#2E8B57", "noise": "#666666"}

MAX_BARS = 12
LEGEND_ROWS = 1.8           # empty rows under the bars that hold the key of the bar plot


def summary(result: Optional[Dict[str, Any]], threshold_db: Optional[float]) -> Dict[str, Any]:
    """Numbers shown next to the plots (and in the exported figure title)."""
    result = result or {}
    plots = result.get("plots") or {}
    inr = (result.get("victim") or {}).get("inr_db")
    inr = float(inr) if inr is not None and math.isfinite(float(inr)) else None
    model = result.get("model") or {}
    verdict = None
    if inr is not None and threshold_db is not None:
        verdict = inr <= threshold_db
    return {"inr_db": inr, "i_dbm": plots.get("i_dbm"), "noise_dbm": plots.get("noise_dbm"),
            "threshold_db": threshold_db, "meets": verdict, "channel": model.get("channel", ""),
            "link": str(model.get("link", "")).lower(), "victim_antenna": model.get("victim_antenna", ""),
            "system": model.get("system", ""), "seed": model.get("seed"), "n_active_bs": plots.get("n_active_bs"),
            "seconds": model.get("seconds")}


def available(result: Optional[Dict[str, Any]]) -> bool:
    return bool(result and result.get("plots"))


def draw(fig, result: Dict[str, Any], threshold_db: Optional[float] = None, palette: Dict[str, str] = DARK,
         font_pt: float = 7.5, stacked: bool = False) -> List[Any]:
    """Draw the engine plots of `result` on `fig` (cleared first), side by side or `stacked` (one per row, for a
    page). Returns the axes."""
    pal = palette
    fig.clear()
    fig.set_facecolor(pal["bg"])
    plots = (result or {}).get("plots") or {}
    distance = plots.get("distance")
    n = 3 if distance else 2
    axes = fig.subplots(n, 1) if stacked else fig.subplots(1, n)
    for ax in axes:
        _style(ax, pal, font_pt)
    _spectrum(axes[0], plots.get("spectrum") or {}, pal, font_pt)
    _contributions(axes[1], plots, threshold_db, pal, font_pt, ground=bool(distance))
    if distance:
        victim = (result or {}).get("victim") or {}
        _distance(axes[2], distance, victim, threshold_db, pal, font_pt)
    return list(axes)


# ----------------------------------------------------------------------------------------------- helpers
def _style(ax, pal, pt) -> None:
    ax.set_facecolor(pal["bg"])
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(pal["grid"])
    ax.tick_params(colors=pal["muted"], labelsize=pt, length=3)
    ax.grid(True, color=pal["grid"], lw=0.5, alpha=0.8)
    ax.set_axisbelow(True)


def _title(ax, text, pal, pt, sub: str = "") -> None:
    ax.set_title(text, loc="left", color=pal["fg"], fontsize=pt + 1.5, fontweight="semibold", pad=10 if sub else 6)
    if sub:
        ax.text(0.0, 1.005, sub, transform=ax.transAxes, color=pal["muted"], fontsize=pt - 0.5, va="bottom")


def _labels(ax, x, y, pal, pt) -> None:
    ax.set_xlabel(x, color=pal["muted"], fontsize=pt)
    ax.set_ylabel(y, color=pal["muted"], fontsize=pt)


def _legend(ax, pal, pt, loc="best") -> None:
    leg = ax.legend(loc=loc, fontsize=pt - 0.5, frameon=True, fancybox=False, borderpad=0.4, handlelength=1.6)
    leg.get_frame().set_facecolor(pal["bg"])
    leg.get_frame().set_edgecolor(pal["grid"])
    for t in leg.get_texts():
        t.set_color(pal["fg"])


def _empty(ax, text, pal, pt) -> None:
    ax.text(0.5, 0.5, text, transform=ax.transAxes, ha="center", va="center", color=pal["muted"], fontsize=pt,
            wrap=True)
    ax.set_xticks([])
    ax.set_yticks([])


# ----------------------------------------------------------------------------------------------- spectrum
def _spectrum(ax, sp, pal, pt) -> None:
    psd = sp.get("psd_dbm_mhz")
    if not sp or not psd:
        _title(ax, "Spectrum", pal, pt)
        _empty(ax, "No IMT beam transmits in this snapshot", pal, pt)
        return
    f0, b0 = float(sp["imt_freq_mhz"]), float(sp["imt_bw_mhz"])
    fv, bv = float(sp["victim_freq_mhz"]), float(sp["victim_bw_mhz"])
    lo_i, hi_i = f0 - b0 / 2, f0 + b0 / 2
    lo_v, hi_v = fv - bv / 2, fv + bv / 2
    overlap = max(0.0, min(hi_i, hi_v) - max(lo_i, lo_v))

    mask = sp.get("mask") or {}
    mf, mv = np.asarray(mask.get("f_mhz", []), float), np.asarray(mask.get("dbm_mhz", []), float)
    ys = [psd["min"], psd["max"]] + (list(mv[np.isfinite(mv)]) if mv.size else [])
    y_top = max(ys) + 8.0
    y_bot = min(ys) - 12.0

    ax.axvspan(lo_v, hi_v, color=pal["victim"], alpha=0.16, lw=0, label=f"Victim band ({bv:g} MHz)")
    ax.axvline(lo_v, color=pal["victim"], lw=0.8, alpha=0.8)
    ax.axvline(hi_v, color=pal["victim"], lw=0.8, alpha=0.8)
    ax.fill_between([lo_i, hi_i], y_bot, psd["median"], color=pal["imt"], alpha=0.35, lw=0)
    ax.plot([lo_i, lo_i, hi_i, hi_i], [y_bot, psd["median"], psd["median"], y_bot], color=pal["imt"], lw=1.4,
            label="IMT in-band PSD per beam")
    if psd["max"] - psd["min"] > 0.05:
        ax.fill_between([lo_i, hi_i], psd["min"], psd["max"], color=pal["imt"], alpha=0.25, hatch="////", lw=0,
                        label="spread over beams (min to max)")
    if mf.size:
        gap = np.where(np.diff(mf) > 2 * np.median(np.diff(mf)) + 1e-9)[0]
        f_plot, v_plot = mf.copy(), mv.copy()
        if gap.size:
            f_plot = np.insert(f_plot, gap + 1, np.nan)
            v_plot = np.insert(v_plot, gap + 1, np.nan)
        ax.plot(f_plot, v_plot, color=pal["imt"], lw=1.1, ls="--", label="out-of-band (engine spectral mask)")
    if overlap > 0:
        ax.axvspan(max(lo_i, lo_v), min(hi_i, hi_v), ymin=0, ymax=0.04, color=pal["limit"], lw=0)
    elif mf.size:                          # what the mask leaves inside the victim band is what reaches it
        inside = (mf >= lo_v) & (mf <= hi_v) & np.isfinite(mv)
        if inside.any():
            lvl = float(mv[inside].max())
            ax.plot([lo_v, hi_v], [lvl, lvl], color=pal["victim"], lw=2.0, solid_capstyle="butt", zorder=5)
            ax.annotate(f"{lvl:.1f} dBm/MHz\nin the victim band", (fv, lvl), xytext=(0, 10), textcoords="offset points",
                        ha="center", va="bottom", color=pal["victim"], fontsize=pt - 0.5, zorder=6,
                        bbox={"boxstyle": "square,pad=0.2", "fc": pal["bg"], "ec": "none", "alpha": 0.8})

    x_lo = min(lo_i - 0.3 * b0, lo_v - 0.3 * bv, mf.min() if mf.size else lo_i)
    x_hi = max(hi_i + 0.3 * b0, hi_v + 0.3 * bv, mf.max() if mf.size else hi_i)
    ax.set_xlim(x_lo, x_hi)
    ax.set_ylim(y_bot, y_top)
    sub = (f"co-channel overlap {overlap:g} MHz" if overlap > 0 else "no overlap: only adjacent-channel paths") + \
          f" · {sp.get('link', '')}"
    _title(ax, "Spectrum", pal, pt, sub)
    _labels(ax, "Frequency [MHz]", "PSD [dBm/MHz]", pal, pt)
    _legend(ax, pal, pt, loc="best")


# ----------------------------------------------------------------------------------------------- per BS
def _contributions(ax, plots, thr, pal, pt, ground: bool) -> None:
    rows = list(plots.get("contrib") or [])
    noise = plots.get("noise_dbm")
    total = plots.get("i_dbm")
    if not rows:
        _title(ax, "Interference by base station", pal, pt)
        _empty(ax, "No base station reaches the victim in this snapshot", pal, pt)
        return
    rows = rows[:MAX_BARS]
    vals = np.array([r["i_dbm"] for r in rows], float)
    labels = [f"BS {r['bs']}" + (f"  {r['dist_km']:.1f} km" if ground and "dist_km" in r else "") for r in rows]
    y = np.arange(len(rows))
    tot_lin = 10 ** (float(total) / 10) if total is not None else np.sum(10 ** (vals / 10))
    share = 100.0 * 10 ** (vals / 10) / tot_lin

    refs = [v for v in (noise, total, (noise + thr) if (noise is not None and thr is not None) else None)
            if v is not None]
    x_lo = min(list(vals) + refs) - 6.0
    x_hi = max(list(vals) + refs) + 9.0
    ax.barh(y, vals - x_lo, left=x_lo, height=0.62, color=pal["imt"], alpha=0.85)
    for yi, v, s in zip(y, vals, share):
        ax.text(v + 0.6, yi, f"{s:.0f} %" if s >= 0.5 else "<1 %", va="center", color=pal["fg"], fontsize=pt - 1)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=pt - 0.5, color=pal["fg"])
    ax.set_ylim(len(rows) - 0.5 + LEGEND_ROWS, -0.6)        # strongest on top, an empty band below for the key
    ax.set_xlim(x_lo, x_hi)
    if noise is not None:
        ax.axvline(noise, color=pal["noise"], lw=1.0, ls=":", label=f"noise N {noise:.1f} dBm")
        if thr is not None:
            ax.axvline(noise + thr, color=pal["limit"], lw=1.1, ls="--", label=f"I/N = {thr:g} dB")
    if total is not None:
        ax.axvline(total, color=pal["fg"], lw=1.2, label=f"total I {total:.1f} dBm")
    n_act = plots.get("n_active_bs")
    sub = f"top {len(rows)} of {n_act} active base stations" if n_act else f"top {len(rows)}"
    sub += " · share of the total in %"
    _title(ax, "Interference by base station", pal, pt, sub)
    _labels(ax, "Interference at the victim [dBm]", "", pal, pt)
    if ax.get_legend_handles_labels()[0]:  # one row in the band under the bars: it never hides a bar
        leg = ax.legend(loc="lower center", ncol=3, fontsize=pt - 1, frameon=True, fancybox=False, borderpad=0.3,
                        handlelength=1.4, columnspacing=1.0, handletextpad=0.4)
        leg.get_frame().set_facecolor(pal["bg"])
        leg.get_frame().set_edgecolor("none")
        for t in leg.get_texts():
            t.set_color(pal["fg"])


# ----------------------------------------------------------------------------------------------- distance
def crossing_km(r_km, inr_db, thr: float) -> Optional[float]:
    """Distance beyond which I/N stays at or below `thr` along the line (None: it never goes above)."""
    r = np.asarray(r_km, float)
    v = np.array([np.nan if x is None else x for x in inr_db], float)
    above = np.where(np.isfinite(v) & (v > thr))[0]
    if not above.size:
        return None
    i = int(above[-1])
    if i + 1 >= r.size:
        return float(r[-1])
    v0, v1 = v[i], v[i + 1]
    if not np.isfinite(v1) or v1 == v0:
        return float(r[i + 1])
    return float(r[i] + (thr - v0) / (v1 - v0) * (r[i + 1] - r[i]))


def _distance(ax, d, victim, thr, pal, pt) -> None:
    r = np.asarray(d.get("r_km", []), float)
    v = np.array([np.nan if x is None else x for x in d.get("inr_db", [])], float)
    if not r.size or not np.isfinite(v).any():
        _title(ax, "I/N against distance", pal, pt)
        _empty(ax, "No interference along this line", pal, pt)
        return
    ax.plot(r, v, color=pal["victim"], lw=1.6, label="victim I/N (same snapshot)")
    vx, vy = float(victim.get("x_m", 0.0)), float(victim.get("y_m", 0.0))
    rv = math.hypot(vx, vy) / 1000.0
    inr_v = victim.get("inr_db")
    if inr_v is not None and math.isfinite(float(inr_v)):
        ax.plot([rv], [float(inr_v)], "o", ms=5, color=pal["fg"], mec=pal["bg"], zorder=5,
                label=f"victim position: {float(inr_v):+.1f} dB")
    sub = f"victim moved from the network centre along azimuth {d.get('azimuth_deg', 0):g}°"
    if thr is not None:
        ax.axhline(thr, color=pal["limit"], lw=1.1, ls="--", label=f"I/N = {thr:g} dB")
        x = crossing_km(r, v, thr)
        if x is None:
            sub += f" · below {thr:g} dB everywhere"
        elif x >= r[-1]:
            sub += f" · above {thr:g} dB up to {r[-1]:.1f} km"
        else:
            ax.axvline(x, color=pal["limit"], lw=0.8, ls=":")
            ax.annotate(f"{x:.2f} km", (x, thr), xytext=(6, 8), textcoords="offset points", color=pal["limit"],
                        fontsize=pt, fontweight="semibold")
            sub += f" · below {thr:g} dB beyond {x:.2f} km"
    finite = v[np.isfinite(v)]
    lo = min(float(finite.min()), thr if thr is not None else float(finite.min())) - 6.0
    hi = max(float(finite.max()), thr if thr is not None else float(finite.max())) + 6.0
    ax.set_ylim(lo, hi)
    ax.set_xlim(0.0, float(r[-1]))
    _title(ax, "I/N against distance", pal, pt, sub)
    _labels(ax, "Distance from the network centre [km]", "I/N [dB]", pal, pt)
    _legend(ax, pal, pt, loc="best")

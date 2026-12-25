"""Reporting-lag estimation, 'likely incomplete' marking, and automated signal flags.

Signal flags are informational labels. They are not alerts, warnings, or judgments, and the wording used on
the site is fixed in the translation files ("Reported counts are unusually high compared with this place's
recent baseline (method X)").
"""
from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pandas as pd

from .timeseries import period_add, periods_between

LAG_METHOD = {"name": "revision_lag", "version": "2"}
FLAG_METHOD = {"name": "rolling_baseline_c2", "version": "1"}
FLAG_PARAMS = {
    "baseline_n": 7,          # number of baseline periods
    "guard": 2,               # periods skipped between baseline and the tested period
    "k": 3.0,                 # threshold = mean + k * sd
    "min_count": {"W": 20, "M": 30},
    "min_ratio": 2.0,         # value must also be at least this multiple of the baseline mean
    "min_baseline_points": 5,
    "poisson_sd_floor": True,  # sd is never taken below sqrt(mean): protects low counts
    "holiday_iso_weeks": [52, 53, 1],
    "seasonal_window": 2,     # +/- periods around the same time of year
    "seasonal_min_years": 2,
    "seasonal_k": 3.0,
    "lookback_periods": 52,   # how far back flags are computed and published (weekly series: one year)
    "lookback_periods_monthly": 12,   # the same year for monthly series
}
# Overrides used when the flagged quantity is a percentage of samples positive (influenza) rather than a count:
# the value must be at least 10 percent, from a period with at least 50 samples tested. The other rules are
# unchanged (the sd floor of sqrt(mean) then works in percentage points, which keeps small wobbles from flagging).
POSITIVITY_FLAG_PARAMS = {"min_count": {"W": 10.0, "M": 10.0}, "min_specimens": 100, "unit": "percent_positive",
                          "wilson_z": 1.96,  # the lower end of the week's own 95% interval must also clear the threshold
                          "method_version": "2"}


def wilson(k: float, n: float, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a proportion k/n, as fractions."""
    if not n or n <= 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(max(p * (1 - p), 0.0) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def completeness_lag(n_by_period: dict[str, int], edge: str, ptype: str, share: float = 0.9, ref_from: int = 16,
                     ref_to: int = 5, cap: int = 8) -> dict | None:
    """How many of the newest periods still have clearly fewer reporters than usual (``reporter_completeness`` v1).

    "Usual" is the median number of reporting places over the periods ``ref_from`` to ``ref_to`` before the newest
    one. Walking back from the newest period, a period counts as incomplete while it has fewer than ``share`` of
    the usual reporters. The result is the number of such periods (at most ``cap``) and the share seen in the
    first period treated as complete.
    """
    ref = [n_by_period.get(period_add(edge, ptype, -i), 0) for i in range(ref_to, ref_from + 1)]
    ref = [x for x in ref if x > 0]
    if len(ref) < 6:
        return None
    usual = float(np.median(ref))
    if usual < 5:
        return None
    lag = 0
    while lag < cap and n_by_period.get(period_add(edge, ptype, -lag), 0) < share * usual:
        lag += 1
    first_ok = n_by_period.get(period_add(edge, ptype, -lag), 0)
    return {"lag_periods": lag, "usual_reporters": round(usual, 1), "share_required": share,
            "share_at_first_complete": round(first_ok / usual, 3), "method": "reporter_completeness", "method_version": "1"}


# ----------------------------------------------------------------------------- reporting lag

def estimate_lag(history: pd.DataFrame, ptype: str, default_periods: int, snapshot_date: dict[str, dt.date],
                 rel_change: float = 0.05, cap: int = 12, min_values: int = 20, min_bases: int = 2,
                 follow_up_days: dict[str, int] | None = None, look_back_days: int = 180) -> dict:
    """How many of the newest periods still change noticeably after they appear (method ``revision_lag`` v2).

    Earlier snapshots are compared with the newest one. For each age (0 = the newest period the source had at that
    snapshot, 1 = the one before, ...), the changes since then are added up over all countries and divided by the
    total. A period counts as settled at the first age at which that share, and the next one, is below
    ``rel_change``. The lag is the number of younger periods, at least the configured default and at most ``cap``.

    * All values count, also those that never changed.
    * Only periods up to ``cap`` old are compared, so corrections to old data cannot hide recent periods (v1 took
      the age of revised values alone, and corrections to years-old data made it treat 12 weeks as incomplete).
    * Age is counted from the source's newest period, because that is where the lag is applied. v1 counted from the
      calendar date, which added the source's publishing delay a second time.

    A figure that a country reports late for the first time is not a change: thin recent periods are found by
    ``completeness_lag``, which counts countries. A single large country that is always late is not found by either.

    A snapshot is compared once it is ``follow_up_days`` old, one per week. Until ``min_bases`` such snapshots and
    ``min_values`` values per age exist, the configured default is used and the result says so.
    """
    base = {"method": LAG_METHOD["name"], "method_version": LAG_METHOD["version"], "period_type": ptype,
            "n_snapshots": 0, "n_values_compared": 0, "n_revised_points": 0}
    default = {**base, "lag_periods": default_periods, "basis": "configured-default"}
    wait = {"W": 14, "M": 45, **(follow_up_days or {})}.get(ptype)
    if history is None or history.empty or wait is None or not snapshot_date:
        return default
    base["n_snapshots"] = default["n_snapshots"] = int(history["snapshot_id"].nunique())
    newest = max(snapshot_date.values())
    bases, last = [], None
    for sid, d in sorted(snapshot_date.items()):
        if wait <= (newest - d).days <= look_back_days and (last is None or (d - last).days >= 7):
            bases.append(sid)
            last = d
    if len(bases) < min_bases:
        return default
    edge_all = max(history.loc[history["value"].notna(), "period"], default=None)
    if edge_all is None:
        return default
    # nothing older than the oldest period any comparison can use
    oldest = period_add(edge_all, ptype, -(cap + look_back_days // {"W": 7, "M": 28}[ptype] + 2))
    h = history[history["period"] >= oldest].sort_values("snapshot_id", kind="stable")
    now = h.drop_duplicates(["series_id", "period"], keep="last").set_index(["series_id", "period"])["value"]
    moved, total, count = np.zeros(cap + 1), np.zeros(cap + 1), np.zeros(cap + 1, dtype=int)
    n_changed = 0
    for sid in bases:
        then = h[h["snapshot_id"] <= sid].drop_duplicates(["series_id", "period"], keep="last")
        then = then[then["value"].notna()]
        if then.empty:
            continue
        edge = then["period"].max()
        age = then["period"].map({p: periods_between(p, edge, ptype) for p in then["period"].unique()}).to_numpy()
        keep = age <= cap
        v0 = then["value"].to_numpy(dtype=float)[keep]
        v1 = now.reindex(pd.MultiIndex.from_frame(then.loc[keep, ["series_id", "period"]])).fillna(0.0).to_numpy(dtype=float)
        np.add.at(moved, age[keep], np.abs(v1 - v0))
        np.add.at(total, age[keep], np.maximum(np.abs(v1), np.abs(v0)))
        np.add.at(count, age[keep], 1)
        n_changed += int((v1 != v0).sum())
    if (count[default_periods:] < min_values).any():
        return default
    share = np.divide(moved, total, out=np.zeros_like(moved), where=total > 0)
    lag = next((a for a in range(cap) if share[a] < rel_change and share[a + 1] < rel_change), cap)
    return {**base, "n_values_compared": int(count.sum()), "n_revised_points": n_changed, "lag_periods": int(min(max(lag, default_periods), cap)),
            "basis": "estimated-from-revisions", "change_by_age": [round(float(x), 4) for x in share]}


def thin_years(n_by_period: dict[str, int], edge: str, share: float = 0.75, cap: int = 1) -> int:
    """How many of the newest years have clearly fewer reporting places than usual (``thin_years`` v1).

    "Usual" is the median of the five years before each year. When the first few countries of a new year arrive, the
    total of that year must not replace the last full one. Only the newest year is held back (``cap``): a source that has
    lost countries for good must not show an old year for ever.
    """
    lag = 0
    while lag < cap:
        p = period_add(edge, "Y", -lag)
        ref = [n for n in (n_by_period.get(period_add(p, "Y", -i), 0) for i in range(1, 6)) if n > 0]
        if len(ref) < 3 or n_by_period.get(p, 0) >= share * float(np.median(ref)):
            break
        lag += 1
    return lag


def incomplete_from(current: str, ptype: str, lag_periods: int) -> str:
    """First period that is treated as 'likely incomplete': the current period and the ``lag_periods`` before it."""
    return period_add(current, ptype, -lag_periods)


# ----------------------------------------------------------------------------- signal flags

def regular_grid(periods: list[str], values: list[float], ptype: str) -> tuple[list[str], np.ndarray]:
    """Fill gaps so that missing periods are NaN (missing data must look missing, and is never treated as zero)."""
    if not periods:
        return [], np.array([])
    look = dict(zip(periods, values))
    grid = []
    p = min(periods)
    last = max(periods)
    while p <= last:
        grid.append(p)
        p = period_add(p, ptype, 1)
    return grid, np.array([look.get(g, np.nan) for g in grid], dtype=float)


def compute_flags(periods: list[str], values: list[float], ptype: str, incomplete_start: str, seasonal: bool,
                  params: dict | None = None, reported: set[str] | None = None,
                  samples: dict[str, tuple[float, float]] | None = None) -> list[dict]:
    """Rolling-baseline flags for one series (method ``rolling_baseline_c2`` v1, in the spirit of EARS C2).

    A period t is flagged when all of the following hold:
      * it is not 'likely incomplete' and has a reported value of at least ``min_count``;
      * at least ``min_baseline_points`` of the ``baseline_n`` periods ending ``guard``+1 periods before t have values;
      * value > mean + k * sd of that baseline (sd floored at sqrt(mean) so tiny counts cannot trigger),
        and value >= min_ratio * mean;
      * it is not a likely reporting artefact: not a holiday week, and not a value that follows a missing or zero
        period (a typical sign of batch reporting);
      * for seasonal diseases, it also exceeds mean + seasonal_k * sd of the same time of year in earlier years.
    Suppressed candidates are returned too, with ``status`` explaining why, so the decision is inspectable.

    Percentage series (``params['unit'] == 'percent_positive'``) differ in three ways. ``values`` holds only the
    weeks with enough samples, so ``reported`` lists every week that had a report at all: "possible batch reporting"
    is used only after a week with no report, and a candidate that follows a reported week with too few samples
    gets its own reason. A zero in the week before is a real 0%, not a sign of batching. And ``samples`` gives
    (detections, samples) per week so the week's own Wilson interval can be tested: the lower end of that interval
    must also be above the threshold, or the candidate is recorded as within sampling uncertainty.
    """
    P = {**FLAG_PARAMS, **(params or {})}
    if ptype not in P["min_count"]:
        return []
    grid, y = regular_grid(periods, values, ptype)
    n = len(grid)
    out = []
    per_year = 52 if ptype == "W" else 12
    start = max(P["baseline_n"] + P["guard"], n - P["lookback_periods" if ptype == "W" else "lookback_periods_monthly"])
    for t in range(start, n):
        if np.isnan(y[t]) or grid[t] >= incomplete_start:
            continue
        b0, b1 = t - P["guard"] - P["baseline_n"], t - P["guard"]
        base = y[b0:b1]
        ok = base[~np.isnan(base)]
        if len(ok) < P["min_baseline_points"]:
            continue
        mean = float(ok.mean())
        sd = float(ok.std(ddof=1)) if len(ok) > 1 else 0.0
        if P["poisson_sd_floor"]:
            sd = max(sd, math.sqrt(max(mean, 1.0)))
        thr = mean + P["k"] * sd
        if not (y[t] > thr and y[t] >= P["min_count"][ptype] and y[t] >= P["min_ratio"] * mean):
            continue
        status, notes = "flagged", []
        if ptype == "W" and dt.date.fromisoformat(grid[t]).isocalendar()[1] in P["holiday_iso_weeks"]:
            status = "suppressed-holiday-period"
        prev = y[t - 1]
        pct = P.get("unit") == "percent_positive"
        interval = None
        if pct and samples and grid[t] in samples:
            k_, n_ = samples[grid[t]]
            lo, hi = wilson(k_, n_, P.get("wilson_z", 1.96))
            interval = [round(100 * lo, 2), round(100 * hi, 2)]
            if status == "flagged" and 100 * lo <= thr:
                status = "suppressed-within-sampling-uncertainty"
        if status == "flagged" and mean > 0:
            if pct:
                if np.isnan(prev):
                    was_reported = reported is not None and grid[t - 1] in reported
                    status = "suppressed-previous-week-too-few-samples" if was_reported else "suppressed-possible-batch-reporting"
            elif np.isnan(prev) or prev <= 0:   # a negative value is a correction, not activity
                status = "suppressed-possible-batch-reporting"
        seasonal_info = None
        if status == "flagged" and seasonal:
            w = P["seasonal_window"]
            hist = []
            k = 1
            while t - k * per_year - w >= 0:
                seg = y[t - k * per_year - w: t - k * per_year + w + 1]
                seg = seg[~np.isnan(seg)]
                if len(seg):
                    hist.append(float(seg.mean()))
                k += 1
            if len(hist) < P["seasonal_min_years"]:
                status = "suppressed-seasonal-baseline-unavailable"
            else:
                sm = float(np.mean(hist))
                ssd = max(float(np.std(hist, ddof=1)) if len(hist) > 1 else 0.0, math.sqrt(max(sm, 1.0)))
                sthr = sm + P["seasonal_k"] * ssd
                seasonal_info = {"years_used": len(hist), "mean": round(sm, 2), "sd": round(ssd, 2), "threshold": round(sthr, 2)}
                if y[t] <= sthr:
                    status = "suppressed-within-seasonal-range"
        out.append({
            "period": grid[t], "value": float(y[t]), "status": status,
            "baseline_mean": round(mean, 2), "baseline_sd": round(sd, 2), "threshold": round(thr, 2),
            "baseline_periods": [grid[b0], grid[b1 - 1]], "baseline_points": int(len(ok)),
            "seasonal": seasonal_info, "method": FLAG_METHOD["name"], "method_version": P.get("method_version", FLAG_METHOD["version"]),
            **({"interval95": interval} if interval else {}),
        })
    return out


def trend_summary(periods: list[str], values: list[float], ptype: str, incomplete_start: str) -> dict:
    """Latest complete value and change against the previous complete period.

    Periods that are likely incomplete never feed a percentage change or a trend arrow.
    """
    comp = [(p, v) for p, v in zip(periods, values) if p < incomplete_start and v is not None and not (isinstance(v, float) and math.isnan(v))]
    if not comp:
        return {"latest_complete": None}
    p, v = comp[-1]
    res = {"latest_complete": p, "value": v, "change_pct": None, "prev_period": None, "prev_value": None}
    if len(comp) >= 2 and periods_between(comp[-2][0], p, ptype) == 1 and comp[-2][1] and comp[-2][1] >= 10 and v >= 0:
        res["prev_period"] = comp[-2][0]
        res["prev_value"] = comp[-2][1]
        res["change_pct"] = round(100.0 * (v - comp[-2][1]) / comp[-2][1], 1)
    return res

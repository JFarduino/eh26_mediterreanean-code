"""Track -> grid: the ordered list of grid cells crossed by the storm centre.

The track is first densified (linear interpolation to steps of a fraction of a grid
cell) so that no cell crossed by the storm centre is skipped, then every point is
snapped to the nearest cell centre. Consecutive points in the same cell are merged
into one *track pixel*, which keeps the along-track order and records when the storm
centre entered and left the cell (a cell visited twice appears twice, in order).
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .errors import CoverageError, DomainError

log = logging.getLogger(__name__)


def haversine_km(lon1, lat1, lon2, lat2):
    lon1, lat1, lon2, lat2 = map(np.radians, (lon1, lat1, lon2, lat2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def densify_track(track: pd.DataFrame, dlon: float, dlat: float, fraction: float) -> pd.DataFrame:
    """Linearly interpolate lon, lat, time (and pressure) so steps are <= fraction of a grid cell."""
    lon, lat = track.lon.values, track.lat.values
    t = track.time.values.astype("datetime64[ns]").astype("int64").astype("float64")
    n_sub = np.maximum(1, np.ceil(np.maximum(np.abs(np.diff(lon)) / dlon,
                                             np.abs(np.diff(lat)) / dlat) / fraction)).astype(int)
    seg = np.repeat(np.arange(len(n_sub)), n_sub)
    frac = np.concatenate([np.arange(n) / n for n in n_sub])
    out = {"seg": np.r_[seg, len(lon) - 1]}
    for name, v in [("lon", lon), ("lat", lat), ("t", t)] + \
            ([("pressure", track.pressure.values)] if "pressure" in track else []):
        out[name] = np.r_[v[seg] + frac * (v[seg + 1] - v[seg]), v[-1]]
    d = pd.DataFrame(out)
    d["time"] = pd.to_datetime(d.pop("t").round().astype("int64"))
    return d


def track_to_pixels(track: pd.DataFrame, grid_lon: np.ndarray, grid_lat: np.ndarray,
                    fraction: float = 0.25) -> pd.DataFrame:
    """Ordered track pixels of a regular lon/lat grid (both coordinates ascending).

    One row per pixel: grid indices, cell-centre lon/lat, cumulative along-track
    distance (km), entry/exit/passage time (mid-point of the stay in the cell) and,
    if the track has pressure, the minimum pressure while in the cell.
    """
    dlon, dlat = float(np.diff(grid_lon).mean()), float(np.diff(grid_lat).mean())
    d = densify_track(track, dlon, dlat, fraction)
    d["lon_idx"] = np.rint((d.lon - grid_lon[0]) / dlon).astype(int)
    d["lat_idx"] = np.rint((d.lat - grid_lat[0]) / dlat).astype(int)
    inside = d.lon_idx.between(0, len(grid_lon) - 1) & d.lat_idx.between(0, len(grid_lat) - 1)
    if not inside.any():
        raise DomainError(
            f"the track (lon {track.lon.min():.2f}..{track.lon.max():.2f}, "
            f"lat {track.lat.min():.2f}..{track.lat.max():.2f}) never enters the datacube grid "
            f"(lon {grid_lon[0]:.2f}..{grid_lon[-1]:.2f}, lat {grid_lat[0]:.2f}..{grid_lat[-1]:.2f})")
    if (~inside).any():
        log.warning("%d of %d densified track points fall outside the cube and are ignored",
                    int((~inside).sum()), len(d))
    d = d[inside]
    run = ((d.lon_idx.diff() != 0) | (d.lat_idx.diff() != 0)).cumsum()
    agg = {"lon_idx": ("lon_idx", "first"), "lat_idx": ("lat_idx", "first"),
           "time_in": ("time", "min"), "time_out": ("time", "max"), "n_track_points": ("lon", "size")}
    if "pressure" in d:
        agg["pressure_min"] = ("pressure", "min")
    px = d.groupby(run).agg(**agg).reset_index(drop=True)
    px["passage_time"] = px.time_in + (px.time_out - px.time_in) / 2
    px["lon"] = grid_lon[px.lon_idx].astype("float64")
    px["lat"] = grid_lat[px.lat_idx].astype("float64")
    step = haversine_km(px.lon.values[:-1], px.lat.values[:-1], px.lon.values[1:], px.lat.values[1:])
    px["distance_km"] = np.r_[0.0, np.cumsum(step)]
    px.index.name = "pixel"
    return px


def passage_day(t: pd.Series, rule: str = "calendar_day") -> pd.Series:
    """The daily field taken as "the day of passage" for a passage time."""
    if rule == "calendar_day":      # UTC day containing the passage (daily means)
        return t.dt.floor("D")
    if rule == "nearest":           # daily timestamp nearest to the passage time
        return t.dt.round("D")
    if rule == "next_day":          # day after the passage (lagged response)
        return t.dt.floor("D") + pd.Timedelta(days=1)
    raise ValueError(f"unknown passing-day rule {rule!r}")


def analysis_window(track: pd.DataFrame, cube_days: pd.DatetimeIndex,
                    days_before: int, days_after: int) -> pd.DatetimeIndex:
    """Days of the cube to analyse: first track day - days_before ... last track day + days_after.

    Raises CoverageError when the cube holds no field for any day of the storm itself.
    """
    storm_first, storm_last = track.time.iloc[0].floor("D"), track.time.iloc[-1].floor("D")
    day_first = storm_first - pd.Timedelta(days=days_before)
    day_last = storm_last + pd.Timedelta(days=days_after)
    days = cube_days[(cube_days >= day_first) & (cube_days <= day_last)]
    if not ((days >= storm_first) & (days <= storm_last)).any():
        raise CoverageError(
            f"the storm period {storm_first.date()} .. {storm_last.date()} is outside the datacube "
            f"time coverage {cube_days[0].date()} .. {cube_days[-1].date()}")
    if days[0] > day_first or days[-1] < day_last:
        log.warning("analysis window %s .. %s truncated by the cube coverage to %s .. %s",
                    day_first.date(), day_last.date(), days[0].date(), days[-1].date())
    return days

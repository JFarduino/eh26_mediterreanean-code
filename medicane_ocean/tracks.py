"""Storm tracks: read a CSV in any of the project formats into one clean table.

Two layouts exist in ``data/medicanes``:

* 5-minute DeMeTrA track  ``datetime_utc,longitude,latitude``   (ISO 8601 times)
* hourly reference tracks ``time,pres,lon,lat``                 (times as ``YYYYMMDDHH``)

Both are recognised from the header, so no format has to be named.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import pandas as pd

from .errors import TrackError

log = logging.getLogger(__name__)

TIME_COLUMNS = ("datetime_utc", "time", "datetime", "date")
LON_COLUMNS = ("longitude", "lon")
LAT_COLUMNS = ("latitude", "lat")
COMPACT_TIME_FORMATS = {10: "%Y%m%d%H", 12: "%Y%m%d%H%M"}   # digits -> format, times in UTC


def _find(columns: dict, candidates: tuple, what: str, path: Path) -> str:
    for name in candidates:
        if name in columns:
            return columns[name]
    raise TrackError(f"{path}: no {what} column (looked for {', '.join(candidates)}; "
                     f"found {', '.join(columns.values())})")


def _parse_times(values: pd.Series) -> pd.Series:
    """Times as tz-naive UTC. Digit-only stamps (``2021102416``) are read as compact dates."""
    text = values.astype(str).str.strip()
    for digits, fmt in COMPACT_TIME_FORMATS.items():
        if text.str.fullmatch(rf"\d{{{digits}}}").all():
            return pd.to_datetime(text, format=fmt, errors="coerce")
    return pd.to_datetime(values, utc=True, errors="coerce").dt.tz_localize(None)


def load_track(csv_path) -> pd.DataFrame:
    """Read a track CSV and clean it.

    Returns a DataFrame indexed 0..n-1 with columns ``time`` (tz-naive UTC), ``lon``,
    ``lat`` (degrees, longitude in -180..180) and, if the file has one, ``pressure``.
    Rows with a missing time or position and duplicated times are dropped.
    """
    csv_path = Path(csv_path)
    try:
        df = pd.read_csv(csv_path)
    except (OSError, ValueError) as exc:      # missing file, empty file, malformed CSV
        raise TrackError(f"cannot read the track file {csv_path}: {exc}") from exc

    cols = {c.lower().strip(): c for c in df.columns}
    out = pd.DataFrame({
        "time": _parse_times(df[_find(cols, TIME_COLUMNS, "time", csv_path)]),
        "lon": pd.to_numeric(df[_find(cols, LON_COLUMNS, "longitude", csv_path)], errors="coerce"),
        "lat": pd.to_numeric(df[_find(cols, LAT_COLUMNS, "latitude", csv_path)], errors="coerce"),
    })
    pcol = next((c for k, c in cols.items() if k.startswith("pres") or k in ("mslp", "p")), None)
    if pcol is not None:
        out["pressure"] = pd.to_numeric(df[pcol], errors="coerce")

    n0 = len(out)
    # stable sort: of two rows with the same time, the first one in the file is kept
    out = (out.dropna(subset=["time", "lon", "lat"])
              .sort_values("time", kind="stable").drop_duplicates("time").reset_index(drop=True))
    out["time"] = out.time.astype("datetime64[ns]")     # one resolution whatever the input format
    if n0 != len(out):
        log.info("removed %d invalid/duplicate rows", n0 - len(out))
    if len(out) < 2:
        raise TrackError(f"{csv_path}: {len(out)} usable position(s), at least 2 are needed")
    if not (out.lon.between(-180, 360).all() and out.lat.between(-90, 90).all()):
        raise TrackError(f"{csv_path}: coordinates out of range "
                         f"(lon {out.lon.min()}..{out.lon.max()}, lat {out.lat.min()}..{out.lat.max()})")
    out["lon"] = out.lon.where(out.lon <= 180, out.lon - 360)     # 0..360 convention -> -180..180
    return out


def smooth_track(track: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Centred running mean of the positions over a ``minutes``-long window.

    High-frequency tracks detected on satellite imagery jitter around the real path
    at the detection resolution; smoothing removes the back-and-forth steps that
    otherwise inflate the along-track distance. Times and pressure are unchanged.
    """
    if minutes <= 0:
        return track
    positions = track.set_index("time")[["lon", "lat"]].rolling(f"{int(minutes)}min", center=True).mean()
    out = track.copy()
    out["lon"], out["lat"] = positions.lon.values, positions.lat.values
    return out


def track_digest(track: pd.DataFrame) -> str:
    """SHA-256 of a cleaned track: the same for a given set of positions whatever the file
    it was read from, its layout, its line endings or the place it was staged."""
    return hashlib.sha256(track.to_csv(index=False, lineterminator="\n").encode()).hexdigest()


def describe(track: pd.DataFrame, name: str) -> str:
    return (f"{name}: {len(track)} points, {track.time.iloc[0]} -> {track.time.iloc[-1]} UTC, "
            f"median step {track.time.diff().median()}; "
            f"lon {track.lon.min():.2f}..{track.lon.max():.2f}, lat {track.lat.min():.2f}..{track.lat.max():.2f}")

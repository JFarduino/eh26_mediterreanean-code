"""
synthetic.py - OFFLINE TEST DATA ONLY
=====================================

Builds lazy (dask) stand-ins for the two ESA 4DMED / Mediterranean datacubes with
the *same* grid, dimension order, variable names, units, depth sign convention and
chunking as the real GeoZarr stores, plus an approximate Ianos-like track.

It exists so the workflow can be run end to end without network access
(``medicane extract --synthetic``, and the offline tests). The fields are
analytic and only *loosely* realistic (a warm stratified upper ocean with a
storm-induced cooling / mixed-layer deepening / chlorophyll response along the
track). NEVER use results computed from this module for science.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import xarray as xr
import dask.array as da
from scipy.spatial import cKDTree

# --- Real level-0 grid of the ESA Mediterranean cubes (1/24 deg, 378 x 1012) ---
LON = (-6.0625 + np.arange(1012) / 24.0).astype("float32")
LAT = (30.27083397 + np.arange(378) / 24.0).astype("float32")
DEPTH_NEG = -np.arange(3, 151, dtype="float32")          # 4dmed-bp.zarr: -3 ... -150
BIO_CHUNKS = (7, 63, 92, 25)                              # (time, lat, lon, depth)
SURF_CHUNKS = (1, 189, 506)                               # (time, lat, lon)

# Approximate Ianos waypoints (lon, lat, time, pressure) - illustrative only.
_IANOS_WAYPOINTS = [
    ("2020-09-14T23:50", 16.40, 32.40, 1007),
    ("2020-09-15T12:00", 17.10, 33.40, 1005),
    ("2020-09-16T00:00", 17.60, 34.30, 1003),
    ("2020-09-16T12:00", 18.20, 35.20, 1000),
    ("2020-09-17T00:00", 18.90, 36.10, 996),
    ("2020-09-17T12:00", 19.70, 37.00, 990),
    ("2020-09-18T00:00", 20.45, 37.75, 986),
    ("2020-09-18T06:00", 21.00, 37.95, 989),   # landfall W Peloponnese
    ("2020-09-18T18:00", 22.20, 37.30, 995),
    ("2020-09-19T06:00", 23.20, 36.20, 999),
    ("2020-09-19T18:00", 23.80, 34.90, 1002),
    ("2020-09-20T06:00", 24.30, 33.60, 1005),
    ("2020-09-20T18:00", 24.80, 32.60, 1008),
]


def make_synthetic_track(path=None, freq="5min") -> pd.DataFrame:
    """Ianos-like 5-minute track (datetime_utc, longitude, latitude, pressure)."""
    wp = pd.DataFrame(_IANOS_WAYPOINTS, columns=["t", "lon", "lat", "p"])
    wp["t"] = pd.to_datetime(wp["t"], utc=True)
    t = pd.date_range(wp.t.iloc[0], wp.t.iloc[-1], freq=freq)
    x = (wp.t - wp.t.iloc[0]).dt.total_seconds().values
    xi = (t - wp.t.iloc[0]).total_seconds().values
    from scipy.interpolate import PchipInterpolator
    df = pd.DataFrame({
        "datetime_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "longitude": np.round(PchipInterpolator(x, wp.lon)(xi), 3),
        "latitude": np.round(PchipInterpolator(x, wp.lat)(xi), 3),
        "pressure": np.round(PchipInterpolator(x, wp.p)(xi), 1),
    })
    if path is not None:
        df.to_csv(path, index=False)
    return df


def _land_mask() -> np.ndarray:
    try:
        from global_land_mask import globe
        lo, la = np.meshgrid(LON, LAT)
        return globe.is_land(la, lo)
    except Exception:  # crude fallback: north African coast only
        lo, la = np.meshgrid(LON, LAT)
        return la < 31.0 + 0.0 * lo


def _storm_geometry(track: pd.DataFrame):
    """Distance (km) of every grid cell to the track and time of closest approach.

    ``track`` is a cleaned track (columns time, lon, lat) as returned by ``tracks.load_track``.
    """
    tt = track.time
    lat0 = np.deg2rad(36.0)
    xy_tr = np.c_[track.lon.values * 111.2 * np.cos(lat0), track.lat.values * 111.2]
    lo, la = np.meshgrid(LON, LAT)
    xy = np.c_[lo.ravel() * 111.2 * np.cos(lat0), la.ravel() * 111.2]
    d, i = cKDTree(xy_tr).query(xy)
    tca = tt.values[i].astype("datetime64[ns]")
    return d.reshape(lo.shape), tca.reshape(lo.shape)


def _fields(time, lat_i, lon_i, depth_pos, dist, tca, land):
    """Analytic upper-ocean state on a block. Returns dict of 4-D arrays (t, y, x, z)."""
    lo = LON[lon_i][None, None, :, None].astype("float64")
    la = LAT[lat_i][None, :, None, None].astype("float64")
    z = depth_pos[None, None, None, :].astype("float64")
    dd = dist[np.ix_(lat_i, lon_i)][None, :, :, None]
    tc = tca[np.ix_(lat_i, lon_i)][None, :, :, None]
    t = time[:, None, None, None]
    dt_days = (t - tc) / np.timedelta64(1, "D")
    # storm forcing: spatial footprint x (ramp at passage, slow recovery)
    footprint = np.exp(-(dd / 90.0) ** 2)
    ramp = np.clip(dt_days + 0.5, 0, 1)
    recover = np.exp(-np.clip(dt_days, 0, None) / 12.0)
    I = footprint * ramp * recover
    bloom = footprint * np.clip(dt_days - 1.0, 0, None) / 3.0 * np.exp(-np.clip(dt_days - 4, 0, None) / 6.0)
    bloom = np.clip(bloom, 0, 1)
    eddy = np.sin(lo * 1.3) * np.cos(la * 1.7) + 0.5 * np.sin(lo * 2.9 + la * 2.1)
    sst = 25.8 + 0.12 * (lo - 15) - 0.25 * (la - 35) + 0.5 * eddy - 2.4 * I
    mld = 16 + 5 * eddy + 38 * I
    tdeep = 15.6 - 0.8 * (z / 150.0) + 0.05 * (lo - 15)
    thermo = 0.5 * (1 - np.tanh((z - mld) / 14.0))
    temp = tdeep + (sst - tdeep) * thermo + 0.6 * np.exp(-((z - mld - 15) / 25) ** 2) * I
    s_surf = 38.55 + 0.05 * (lo - 15) + 0.08 * eddy + 0.12 * I
    s_deep = 38.85 + 0.03 * (lo - 15)
    sal = s_deep + (s_surf - s_deep) * thermo - 0.15 * np.exp(-((z - 45) / 20) ** 2) * (1 - I)
    dens = 1028.6 - 0.21 * (temp - 15) + 0.78 * (sal - 38.5)
    zdcm = 78 - 6 * eddy - 10 * I
    chl = (0.05 + 0.10 * bloom * thermo
           + (0.32 * (1 - 0.35 * I)) * np.exp(-((z - zdcm) / 18.0) ** 2)
           + 0.02 * np.exp(-z / 150))
    u = (0.18 * np.cos(lo * 1.3) * np.sin(la * 1.7) + 0.25 * I * np.sin(dt_days * 2.0)) * np.exp(-z / 120)
    v = (-0.18 * np.sin(lo * 1.3) * np.cos(la * 1.7) + 0.25 * I * np.cos(dt_days * 2.0)) * np.exp(-z / 120)
    out = dict(TEMP3D=temp, SAL3D=sal, DS3D=dens, CHL3D=chl, UO3D=u, VO3D=v)
    lm = land[np.ix_(lat_i, lon_i)][None, :, :, None]
    for k in out:
        out[k] = np.where(lm, np.nan, np.broadcast_to(out[k], (len(time), len(lat_i), len(lon_i), z.shape[-1]))).astype("float32")
    return out


def open_synthetic_cubes(track: pd.DataFrame, start=None, end=None, margin_days: int = 20):
    """Return (bio_cube, surface_cube) lazily, mimicking group '0' of the real stores.

    ``track`` is a cleaned track (columns time, lon, lat). The cubes cover ``start`` to
    ``end``, by default the storm period with ``margin_days`` on each side. The cubes
    keep the raw conventions of the stores (negative depths): pass them through
    ``cubes.standardise_cube`` like the real ones.
    """
    start = start or track.time.iloc[0].floor("D") - pd.Timedelta(days=margin_days)
    end = end or track.time.iloc[-1].floor("D") + pd.Timedelta(days=margin_days)
    time = pd.date_range(start, end, freq="D").values.astype("datetime64[ns]")
    dist, tca = _storm_geometry(track)
    land = _land_mask()
    depth_pos = -DEPTH_NEG

    shape = (len(time), len(LAT), len(LON), len(DEPTH_NEG))
    bio = {}
    for name in ["TEMP3D", "SAL3D", "DS3D", "CHL3D", "UO3D", "VO3D"]:
        def block(block_info=None, _name=name):
            loc = block_info[None]["array-location"]
            sl = [np.arange(a, b) for a, b in loc]
            return _fields(time[sl[0]], sl[1], sl[2], depth_pos[sl[3]], dist, tca, land)[_name]
        arr = da.map_blocks(block, chunks=da.core.normalize_chunks(BIO_CHUNKS, shape), dtype="float32",
                            name=f"synthetic-{name}")
        bio[name] = (("time", "lat", "lon", "depth"), arr)
    units = dict(TEMP3D="degrees_C", SAL3D="0.001", DS3D="kg m-3", CHL3D="mg m-3", UO3D="m s-1", VO3D="m s-1")
    bio_ds = xr.Dataset(bio, coords=dict(time=time, lat=LAT, lon=LON, depth=DEPTH_NEG))
    for k, u in units.items():
        bio_ds[k].attrs.update(units=u, long_name=f"SYNTHETIC {k}")
    bio_ds.attrs["title"] = "SYNTHETIC TEST CUBE - not real data"

    # surface cube (time, lat, lon), float64 like the real store
    s_shape = (len(time), len(LAT), len(LON))
    surf = {}
    surf_map = {"sos": ("SAL3D", 0), "dos": ("DS3D", 0), "ugos_4dvarnet": ("UO3D", 0), "vgos_4dvarnet": ("VO3D", 0)}
    for name, (src, _) in surf_map.items():
        def sblock(block_info=None, _src=src):
            loc = block_info[None]["array-location"]
            sl = [np.arange(a, b) for a, b in loc]
            f = _fields(time[sl[0]], sl[1], sl[2], depth_pos[:1], dist, tca, land)[_src][..., 0]
            return f.astype("float64")
        surf[name] = (("time", "lat", "lon"), da.map_blocks(sblock, chunks=da.core.normalize_chunks(SURF_CHUNKS, s_shape),
                                                            dtype="float64", name=f"synthetic-{name}"))
    surf_ds = xr.Dataset(surf, coords=dict(time=time, lat=LAT, lon=LON))
    surf_ds["adt_4dvarnet"] = 0.1 * surf_ds["sos"] - 3.86
    surf_ds["water_mask"] = (("lat", "lon"), (~land).astype("uint8"))
    surf_ds.attrs["title"] = "SYNTHETIC TEST CUBE - not real data"
    return bio_ds, surf_ds

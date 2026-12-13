"""Smoke test: can this machine read the EarthCODE 4DMED-Sea cube efficiently?

Opens the depth-resolved store lazily, reads one vertical profile and one small
along-track neighbourhood, and reports how long each step took and how much it
downloaded. Run it before a full extraction: the store is Zarr v3 with sharding,
and if a single profile costs hundreds of megabytes then partial reads of the
shards are not working and a full run would download the whole region.

    python scripts/smoke_remote_read.py

Exit status 0 when every check passes, 1 otherwise.
"""
from __future__ import annotations

import importlib.metadata as md
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

BIO_CUBE_URL = "https://s3.waw4-1.cloudferro.com/EarthCODE/OSCAssets/4dmed/4dmed-bp.zarr/"
CUBE_LEVEL = "0"
VARIABLE = "TEMP3D"

# First track pixel of the committed Ianos run (outputs/ianos/ianos_track_pixels.csv)
# and the temperature the notebook stored for it at 3 m on the first analysis day.
REF_LON, REF_LAT, REF_DAY, REF_TEMP = 16.395838, 32.395836, "2020-09-09", 28.57

N_DAYS = 17          # length of the Ianos analysis window
HALF_WIDTH = 2       # 5 x 5 cells, the largest averaging box of the notebook
MAX_PROFILE_MB = 50  # above this, the read fetched whole shards instead of inner chunks


def rx_bytes() -> int | None:
    """Bytes received on all non-loopback interfaces so far (Linux only)."""
    try:
        lines = Path("/proc/net/dev").read_text().splitlines()[2:]
    except OSError:
        return None
    return sum(int(data.split()[0]) for name, data in (ln.split(":", 1) for ln in lines)
               if name.strip() != "lo")


@contextmanager
def measured(label: str, results: dict):
    rx0, t0 = rx_bytes(), time.perf_counter()
    yield
    seconds = time.perf_counter() - t0
    rx1 = rx_bytes()
    megabytes = None if rx0 is None or rx1 is None else (rx1 - rx0) / 1e6
    results[label] = (seconds, megabytes)
    volume = "volume n/a" if megabytes is None else f"{megabytes:8.1f} MB downloaded"
    print(f"  -> {label}: {seconds:6.1f} s, {volume}")


def coord_name(ds: xr.Dataset, *candidates: str) -> str:
    return next(c for c in candidates if c in ds.coords)


def main() -> int:
    print("versions:", ", ".join(f"{p} {md.version(p)}" for p in
                                 ("xarray", "zarr", "dask", "fsspec", "aiohttp", "numpy")),
          f"| python {sys.version.split()[0]}")
    results: dict = {}
    failures = []

    print("1) open the store lazily (metadata only)")
    with measured("open", results):
        ds = xr.open_zarr(BIO_CUBE_URL, group=CUBE_LEVEL, chunks={}, decode_coords="all")
    lon, lat = coord_name(ds, "lon", "longitude", "x"), coord_name(ds, "lat", "latitude", "y")
    days = pd.DatetimeIndex(ds.time.values).floor("D")
    da = ds[VARIABLE]
    print(f"   sizes {dict(ds.sizes)}")
    print(f"   variables {list(ds.data_vars)}")
    print(f"   time {days[0].date()} -> {days[-1].date()}, "
          f"depth {float(ds.depth.min()):g}..{float(ds.depth.max()):g}, "
          f"{lon} {float(ds[lon].min()):.3f}..{float(ds[lon].max()):.3f}, "
          f"{lat} {float(ds[lat].min()):.3f}..{float(ds[lat].max()):.3f}")
    print(f"   {VARIABLE} dims {da.dims}, dask chunks {da.encoding.get('preferred_chunks')}")

    it = days.get_loc(pd.Timestamp(REF_DAY))
    i = int(np.argmin(np.abs(ds[lon].values - REF_LON)))
    j = int(np.argmin(np.abs(ds[lat].values - REF_LAT)))
    k_top = int(np.argmin(np.abs(ds.depth.values)))

    print(f"2) one vertical profile ({REF_DAY}, {REF_LAT:.3f}N {REF_LON:.3f}E)")
    with measured("profile", results):
        profile = da.isel({"time": it, lat: j, lon: i}).load()
    top = float(profile.isel(depth=k_top))
    print(f"   {profile.sizes['depth']} levels, shallowest = {top:.2f} degC "
          f"(notebook run stored {REF_TEMP:.2f})")
    if abs(top - REF_TEMP) > 0.01:
        failures.append(f"shallowest temperature {top:.3f} differs from the notebook value {REF_TEMP}")
    megabytes = results["profile"][1]
    if megabytes is not None and megabytes > MAX_PROFILE_MB:
        failures.append(f"one profile downloaded {megabytes:.0f} MB: partial shard reads are not working")

    n = 2 * HALF_WIDTH + 1
    print(f"3) along-track neighbourhood: {N_DAYS} days x {n} x {n} cells x all depths")
    with measured("neighbourhood", results):
        block = da.isel({"time": slice(it, it + N_DAYS), lat: slice(j - HALF_WIDTH, j + HALF_WIDTH + 1),
                         lon: slice(i - HALF_WIDTH, i + HALF_WIDTH + 1)}).load()
    print(f"   shape {dict(block.sizes)}, {int(block.notnull().sum())} valid values, "
          f"range {float(block.min()):.2f}..{float(block.max()):.2f} degC")
    if not block.notnull().any():
        failures.append("the neighbourhood holds no valid value")

    seconds, megabytes = results["neighbourhood"]
    if megabytes:
        print(f"throughput on the last read: {megabytes / seconds:.1f} MB/s")
    if failures:
        print("FAILED:", *failures, sep="\n  - ")
        return 1
    print("OK: the cube is readable from here and partial reads work.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

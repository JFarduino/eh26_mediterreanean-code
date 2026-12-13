"""Products of a run: what is written to disk, and how it is read back.

======================================  ==================================================================
``<storm>_track_clean.csv``             cleaned input track
``<storm>_track_pixels.csv``            ordered track pixels with indices, distance, passage time/day
``<storm>_alongtrack_profiles.nc``      along-track dataset (``time x pixel x box x depth``) + diagnostics
``<storm>_level_maps.nc``               horizontal maps over the region at the configured depths
``med_water_mask.nc``                   full-domain water mask (dashboard overview map)
``run_config.json``                     every parameter of the run
======================================  ==================================================================

The file names and variable names are a contract: both dashboards and the figures
step read exactly these files.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from .config import CONFIG_FILE, RunConfig
from .errors import MedicaneError

WATER_MASK_FILE = "med_water_mask.nc"

# Value of the `source_*` attributes of products made from the analytic test cubes.
SYNTHETIC_SOURCE = "SYNTHETIC TEST DATA - not observations"


@dataclass
class Products:
    along: xr.Dataset
    maps: xr.Dataset
    track: pd.DataFrame
    water_mask: xr.DataArray | None
    config: RunConfig

    @property
    def synthetic(self) -> bool:
        """True when the products come from the analytic test cubes and hold no real data."""
        return self.along.attrs.get("source_depth_resolved") == SYNTHETIC_SOURCE


def _clean_attr(v):
    """Make one attribute value NetCDF-safe (the source Zarr stores carry dict/list-of-dict/None attrs)."""
    if v is None:
        return None
    if isinstance(v, (bool, np.bool_)):
        return int(v)
    if isinstance(v, (str, bytes, int, float, np.number)):
        return v
    if isinstance(v, np.ndarray) and v.dtype.kind in "iufSU":
        return v
    if isinstance(v, (list, tuple)) and v and all(isinstance(x, (int, float, np.number)) and not isinstance(x, bool) for x in v):
        return list(v)
    if isinstance(v, (list, tuple)) and v and all(isinstance(x, str) for x in v):
        return json.dumps(list(v))                      # string lists are not portable across netCDF readers
    return json.dumps(v, default=str)                   # dicts, nested/mixed lists, anything else


def sanitize_for_netcdf(ds: xr.Dataset) -> xr.Dataset:
    """Copy of ds with NetCDF-safe attributes and no inherited Zarr encodings."""
    ds = ds.copy()
    ds.attrs = {k: c for k, v in ds.attrs.items() if (c := _clean_attr(v)) is not None}
    for name in ds.variables:
        var = ds[name].variable
        var.attrs = {k: c for k, v in var.attrs.items() if (c := _clean_attr(v)) is not None}
        var.encoding = {}                               # drop Zarr chunk/compressor/fill encodings
    return ds


def write_netcdf(ds: xr.Dataset, path: Path) -> None:
    ds = sanitize_for_netcdf(ds)
    encoding = {v: {"zlib": True, "complevel": 4} for v in ds.data_vars if ds[v].dtype.kind in "fiu"}
    ds.to_netcdf(path, encoding=encoding)


def write_products(out_dir: Path, cfg: RunConfig, track: pd.DataFrame, pixels: pd.DataFrame,
                   along: xr.Dataset, maps: xr.Dataset, water_mask: xr.DataArray | None) -> list[Path]:
    """Write every product of a run into ``out_dir`` and return the paths written."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = cfg.stem
    paths = {name: out_dir / f"{stem}_{name}" for name in
             ("track_clean.csv", "track_pixels.csv", "alongtrack_profiles.nc", "level_maps.nc")}

    track.to_csv(paths["track_clean.csv"], index=False)
    pixels.to_csv(paths["track_pixels.csv"])

    along_out = along.copy()
    along_out["is_ocean"] = along_out.is_ocean.astype("int8")
    write_netcdf(along_out, paths["alongtrack_profiles.nc"])
    write_netcdf(maps, paths["level_maps.nc"])

    written = list(paths.values())
    if water_mask is not None:
        write_netcdf(water_mask.drop_vars("spatial_ref", errors="ignore").to_dataset(name="water_mask"),
                     out_dir / WATER_MASK_FILE)
        written.append(out_dir / WATER_MASK_FILE)
    written.append(cfg.write(out_dir))
    return written


def _find(directory: Path, pattern: str) -> Path:
    hits = sorted(directory.glob(pattern))
    if not hits:
        raise MedicaneError(f"{pattern} not found in {directory} - is this the output directory of an extraction?")
    return hits[0]


def load_products(directory) -> Products:
    """Load the products of an extraction into memory (a few tens of MB)."""
    directory = Path(directory)
    if not directory.is_dir():
        raise MedicaneError(f"products directory {directory} does not exist")
    along = xr.open_dataset(_find(directory, "*_alongtrack_profiles.nc")).load()
    along["is_ocean"] = along.is_ocean.astype(bool)
    maps = xr.open_dataset(_find(directory, "*_level_maps.nc")).load()
    track = pd.read_csv(_find(directory, "*_track_clean.csv"), parse_dates=["time"])
    mask_file = directory / WATER_MASK_FILE
    water_mask = xr.open_dataset(mask_file).water_mask.load() if mask_file.exists() else None
    config_file = directory / CONFIG_FILE
    config = RunConfig.read(config_file) if config_file.exists() else RunConfig()
    return Products(along, maps, track, water_mask, config)

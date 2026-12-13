"""Along-track extraction: vertical profiles around every track pixel, and maps.

Subsetting is done before any data is read: time (the analysis days), depth and space
(track bounding box plus a margin, which also contains every averaging box). The
neighbourhood of every track pixel is then gathered with vectorised (point-wise)
indexing, so dask reads only the chunks that contain those cells. The horizontal maps
are computed in the same ``dask.compute`` call: chunks shared by both are read once.
"""
from __future__ import annotations

import logging
import warnings

import aiohttp
import dask
import numpy as np
import pandas as pd
import xarray as xr
from dask.diagnostics import ProgressBar

from .config import RunConfig
from .cubes import Cubes
from .errors import DomainError, MedicaneError, RemoteAccessError

log = logging.getLogger(__name__)


def stencil_offsets(k: int, shape: str = "square") -> np.ndarray:
    """(n, 2) array of (dy, dx) offsets of the averaging box of half-width k."""
    dy, dx = np.meshgrid(np.arange(-k, k + 1), np.arange(-k, k + 1), indexing="ij")
    keep = np.ones_like(dy, bool) if shape == "square" else (dy ** 2 + dx ** 2 <= k ** 2 + 1e-9)
    return np.c_[dy[keep], dx[keep]]


def _box_members(candidates: np.ndarray, box: np.ndarray) -> np.ndarray:
    """Positions, in the list of candidate offsets, of the offsets that belong to one box."""
    wanted = set(map(tuple, box.tolist()))
    return np.array([i for i, o in enumerate(candidates.tolist()) if tuple(o) in wanted], dtype=int)


def _box_average(stencil: xr.DataArray, members: dict) -> xr.DataArray:
    """NaN-aware mean over each averaging box -> new dimension 'box' (= half-width k)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        out = [stencil.isel(nb=idx).mean("nb", skipna=True) for idx in members.values()]
    return xr.concat(out, dim=pd.Index(list(members), name="box"))


def _compute(*lazy, progress: bool):
    try:
        if progress:
            with ProgressBar(minimum=2):
                return dask.compute(*lazy)
        return dask.compute(*lazy)
    except (OSError, TimeoutError, aiohttp.ClientError) as exc:
        raise RemoteAccessError(f"reading the datacube failed: {type(exc).__name__}: {exc}") from exc


def extract_along_track(cubes: Cubes, pixels: pd.DataFrame, days: pd.DatetimeIndex, cfg: RunConfig,
                        progress: bool = True) -> tuple[xr.Dataset, xr.Dataset]:
    """Read the cubes along the track.

    Returns ``(along, maps)``: the harmonised along-track dataset, dimensions
    ``time x pixel x box x depth`` with the pixel metadata as coordinates, and the
    maps of every variable over the region at the configured depths.
    """
    half_widths = list(cfg.avg_half_widths)
    k_max = max(half_widths)
    bio_cube, surface_cube = cubes.bio, cubes.surface

    # ---- subset: time -> depth -> space (still lazy)
    dlat_deg = float(np.diff(bio_cube.lat.values).mean())
    margin_px = max(k_max, int(np.ceil(cfg.map_margin_deg / dlat_deg)))
    lat_sl = slice(max(0, int(pixels.lat_idx.min()) - margin_px),
                   min(bio_cube.sizes["lat"], int(pixels.lat_idx.max()) + margin_px + 1))
    lon_sl = slice(max(0, int(pixels.lon_idx.min()) - margin_px),
                   min(bio_cube.sizes["lon"], int(pixels.lon_idx.max()) + margin_px + 1))
    bio_sub = (bio_cube.sel(time=days)
                       .sel(depth=slice(0, cfg.max_depth_m))
                       .isel(lat=lat_sl, lon=lon_sl))
    if bio_sub.sizes["depth"] == 0:
        raise MedicaneError(f"no depth level at or above {cfg.max_depth_m} m "
                            f"(the cube starts at {float(bio_cube.depth.min()):g} m)")
    surf_sub = None
    if cubes.surf_vars:         # a run may ask for no surface variable at all
        surf_days = days.intersection(pd.DatetimeIndex(surface_cube.time.values))
        surf_sub = surface_cube.sel(time=surf_days).isel(lat=lat_sl, lon=lon_sl)
    log.info("region: lon %.2f..%.2f lat %.2f..%.2f %s", float(bio_sub.lon[0]), float(bio_sub.lon[-1]),
             float(bio_sub.lat[0]), float(bio_sub.lat[-1]), dict(bio_sub.sizes))
    log.info("lazy volume of the region subset: %.2f GB (only touched chunks are read)", bio_sub.nbytes / 1e9)

    # ---- neighbourhood of every track pixel: the largest box holds all the others
    offsets = stencil_offsets(k_max, "square")
    rel_lat = pixels.lat_idx.values - lat_sl.start
    rel_lon = pixels.lon_idx.values - lon_sl.start
    nb_lat = xr.DataArray(np.clip(rel_lat[:, None] + offsets[None, :, 0], 0, bio_sub.sizes["lat"] - 1),
                          dims=("pixel", "nb"))
    nb_lon = xr.DataArray(np.clip(rel_lon[:, None] + offsets[None, :, 1], 0, bio_sub.sizes["lon"] - 1),
                          dims=("pixel", "nb"))
    members = {k: _box_members(offsets, stencil_offsets(k, cfg.avg_shape)) for k in half_widths}
    box_npix = {k: len(v) for k, v in members.items()}
    log.info("averaging boxes (half-width: n pixels): %s", box_npix)

    # ---- read: one parallel pass per variable
    map_depths = np.unique(bio_sub.depth.sel(depth=list(cfg.map_depths_m), method="nearest").values)
    profiles, maps, n_valid = {}, {}, None
    for src, name in {**cubes.bio_vars, **cubes.surf_vars}.items():
        sub = bio_sub if src in cubes.bio_vars else surf_sub
        stencil_lazy = sub[src].isel(lat=nb_lat, lon=nb_lon)
        map_lazy = sub[src].sel(depth=map_depths) if "depth" in sub[src].dims else sub[src]
        log.info("- %16s -> %s", src, name)
        stencil, maps[name] = _compute(stencil_lazy, map_lazy, progress=progress)
        if stencil.sizes["time"] != len(days):    # a surface variable the store lacks on some days: leave them empty
            stencil, maps[name] = stencil.reindex(time=days), maps[name].reindex(time=days)
        profiles[name] = _box_average(stencil.astype("float32"), members)
        if n_valid is None:                       # valid-neighbour count, once, from the first 3-D variable
            n_valid = xr.concat([stencil.isel(nb=idx).notnull().sum("nb") for idx in members.values()],
                                dim=pd.Index(half_widths, name="box")).isel(depth=0, time=0, drop=True)

    # ---- harmonised along-track dataset
    along = xr.Dataset({k: v.drop_vars(["lat", "lon", "spatial_ref"], errors="ignore") for k, v in profiles.items()})
    along = along.transpose("time", "pixel", "box", *(["depth"] if "depth" in along.dims else []))
    pix_coords = {
        "lon": ("pixel", pixels.lon.values), "lat": ("pixel", pixels.lat.values),
        "lon_idx": ("pixel", pixels.lon_idx.values), "lat_idx": ("pixel", pixels.lat_idx.values),
        "distance_km": ("pixel", pixels.distance_km.values),
        "passage_time": ("pixel", pixels.passage_time.values.astype("datetime64[ns]")),
        "passage_day": ("pixel", pixels.passage_day.values.astype("datetime64[ns]")),
        "time_in": ("pixel", pixels.time_in.values.astype("datetime64[ns]")),
        "time_out": ("pixel", pixels.time_out.values.astype("datetime64[ns]")),
    }
    if "pressure_min" in pixels:
        pix_coords["track_pressure_min"] = ("pixel", pixels.pressure_min.values)
    along = along.assign_coords(pixel=np.arange(len(pixels)), **pix_coords)
    along = along.assign_coords(box_npix=("box", [box_npix[k] for k in half_widths]),
                                n_valid_neighbours=n_valid.astype("int16"))
    along["is_ocean"] = n_valid.sel(box=half_widths[0]) > 0

    n_ocean = int(along.is_ocean.sum())
    log.info("ocean pixels: %d/%d", n_ocean, along.sizes["pixel"])
    if n_ocean == 0:
        raise DomainError("no track pixel has ocean data: the track stays over land or outside the sea mask")
    if cfg.drop_land_pixels:
        along = along.isel(pixel=along.is_ocean.values)

    maps_ds = xr.Dataset({k: v.drop_vars("spatial_ref", errors="ignore").astype("float32") for k, v in maps.items()})
    return along, maps_ds

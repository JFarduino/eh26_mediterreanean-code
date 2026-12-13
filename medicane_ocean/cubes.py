"""Access to the two ESA Mediterranean datacubes (multiscale GeoZarr stores).

Opening is lazy: only coordinates and metadata are downloaded here. The stores are
Zarr v3 with sharding, which needs zarr-python 3 or later.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import aiohttp
import numpy as np
import pandas as pd
import xarray as xr
from zarr.storage import FsspecStore, WrapperStore

from .config import RunConfig
from .errors import MedicaneError, RemoteAccessError

log = logging.getLogger(__name__)

# What an unreachable or unreadable store raises: network and HTTP failures, a missing
# store or group (zarr reports those as KeyError or ValueError subclasses). Programming
# errors such as TypeError are deliberately left out so they are not reported as these.
OPEN_ERRORS = (OSError, TimeoutError, aiohttp.ClientError, KeyError, ValueError)

# Failures of one HTTP request that a new attempt can cure: dropped or reset connections,
# timeouts, 5xx answers. A missing key is not one of them (the store reports it as "no data").
TRANSIENT_ERRORS = (aiohttp.ClientError, TimeoutError, ConnectionError)
READ_ATTEMPTS = 5
FIRST_RETRY_DELAY_S = 1.0       # doubled after every failed attempt


class RetryingStore(WrapperStore):
    """A remote Zarr store whose reads are tried again when the network cuts them.

    An extraction makes thousands of range requests to the object storage. Away from the
    data centre one of them is regularly dropped by the server, and without a retry that
    single failure loses the whole run.
    """

    async def _read(self, request):
        for attempt in range(1, READ_ATTEMPTS + 1):
            try:
                return await request()
            except TRANSIENT_ERRORS as exc:
                if attempt == READ_ATTEMPTS:
                    raise
                delay = FIRST_RETRY_DELAY_S * 2 ** (attempt - 1)
                log.warning("read failed (%s), attempt %d of %d, retrying in %g s",
                            type(exc).__name__, attempt, READ_ATTEMPTS, delay)
                await asyncio.sleep(delay)

    async def get(self, key, prototype, byte_range=None):
        return await self._read(lambda: self._store.get(key, prototype, byte_range))

    async def get_partial_values(self, prototype, key_ranges):
        key_ranges = list(key_ranges)       # may be a one-shot iterable: keep it for the retries
        return await self._read(lambda: self._store.get_partial_values(prototype, key_ranges))


@dataclass
class Cubes:
    """The variables of a run, still lazy, on one shared horizontal grid."""

    bio: xr.Dataset                     # depth-resolved fields (time, lat, lon, depth)
    surface: xr.Dataset                 # surface fields (time, lat, lon)
    water_mask: xr.DataArray | None     # full-domain water mask, loaded, if the surface store has one
    bio_vars: dict                      # cube name -> harmonised name
    surf_vars: dict

    @property
    def days(self) -> pd.DatetimeIndex:
        return pd.DatetimeIndex(self.bio.time.values)


def standardise_cube(ds: xr.Dataset) -> xr.Dataset:
    """Harmonise coordinate names and conventions: lon/lat names, ascending lat, depth positive down."""
    ren = {k: v for k, v in {"longitude": "lon", "latitude": "lat", "x": "lon", "y": "lat"}.items()
           if k in ds.dims or k in ds.coords}
    ds = ds.rename(ren)
    if ds.lat.size > 1 and ds.lat[0] > ds.lat[-1]:
        ds = ds.isel(lat=slice(None, None, -1))
    if "depth" in ds.coords:
        if float(ds.depth.mean()) < 0:            # 4dmed-bp.zarr stores depth as negative metres
            ds = ds.assign_coords(depth=-ds.depth)
        if ds.depth.size > 1 and ds.depth[0] > ds.depth[-1]:
            ds = ds.isel(depth=slice(None, None, -1))
        ds.depth.attrs.update(units="m", positive="down", long_name="depth")
    if "time" in ds.coords:
        ds = ds.assign_coords(time=ds.time.dt.floor("D"))
    return ds


def _chunk_like_store(ds: xr.Dataset) -> xr.Dataset:
    """Give every variable dask chunks equal to the chunks stored in its Zarr array.

    For a sharded array xarray proposes the shards as dask chunks (32 stored chunks each
    in 4dmed-bp.zarr). Point-wise indexing loads every dask chunk it touches whole, so
    the extraction would download each shard the track crosses. With the stored chunks
    it reads only the chunks that contain track cells, through partial shard reads.
    """
    for name in list(ds.data_vars):
        var = ds[name]
        stored = var.encoding.get("chunks")
        ds[name] = var.chunk(dict(zip(var.dims, stored)) if stored else "auto")
    return ds


def open_cube(url: str, level: str = "0") -> xr.Dataset:
    """Open one resolution level (``group``) of a multiscale GeoZarr store, lazily."""
    try:
        # a local path is read as it is; anything with a scheme goes through the retrying store
        source = RetryingStore(FsspecStore.from_url(url, read_only=True)) if "://" in url else url
        ds = xr.open_dataset(source, engine="zarr", group=level, chunks=None, cache=False, decode_coords="all")
    except OPEN_ERRORS as exc:
        raise RemoteAccessError(f"cannot open {url} (group {level!r}): {type(exc).__name__}: {exc}") from exc
    return standardise_cube(_chunk_like_store(ds))


def select_variables(bio_cube: xr.Dataset, surface_cube: xr.Dataset, cfg: RunConfig) -> Cubes:
    """Keep the configured variables of both cubes; names missing from a store are reported and skipped."""
    bio_vars = {k: v for k, v in cfg.bio_variables.items() if k in bio_cube}
    surf_vars = {k: v for k, v in cfg.surface_variables.items() if k in surface_cube}
    for k in surface_cube.data_vars:
        if k.lower().startswith(cfg.optional_surface_prefixes) and k not in surf_vars and \
                set(surface_cube[k].dims) == {"time", "lat", "lon"}:
            surf_vars[k] = k.lower()
    missing = sorted(set(cfg.bio_variables) - set(bio_vars)) + sorted(set(cfg.surface_variables) - set(surf_vars))
    log.info("depth-resolved : %s", bio_vars)
    log.info("surface        : %s", surf_vars)
    if missing:
        log.warning("not found in the cubes (skipped): %s", missing)
    if not bio_vars:
        raise MedicaneError(f"none of the depth-resolved variables {sorted(cfg.bio_variables)} is in the cube "
                            f"(it holds {sorted(bio_cube.data_vars)})")

    same_grid = (bio_cube.lon.shape == surface_cube.lon.shape and bio_cube.lat.shape == surface_cube.lat.shape
                 and np.allclose(bio_cube.lon, surface_cube.lon, atol=1e-4)
                 and np.allclose(bio_cube.lat, surface_cube.lat, atol=1e-4))
    if not same_grid:
        raise MedicaneError("the depth-resolved and surface cubes are not on the same grid - regrid one of them first")

    water_mask = surface_cube["water_mask"].load() if "water_mask" in surface_cube else None
    cubes = Cubes(bio_cube[list(bio_vars)], surface_cube[list(surf_vars)], water_mask, bio_vars, surf_vars)
    log.info("cube %s, time coverage %s -> %s", dict(cubes.bio.sizes), cubes.days[0].date(), cubes.days[-1].date())
    return cubes


def open_cubes(cfg: RunConfig) -> Cubes:
    return select_variables(open_cube(cfg.bio_cube_url, cfg.cube_level),
                            open_cube(cfg.surface_cube_url, cfg.cube_level), cfg)

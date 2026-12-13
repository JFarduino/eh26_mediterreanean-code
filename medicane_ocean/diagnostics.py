"""Derived diagnostics of the along-track profiles, and the storm-relative views.

Computed per profile, i.e. per day, track pixel and averaging box:

=================  ==========================================================================
``speed_geo``      sqrt(u^2 + v^2) of the (box-averaged) geostrophic velocity, per depth
``N2``             Brunt-Vaisala frequency squared, g/rho0 * d(rho)/dz (z positive down)
``mld``            mixed-layer depth: first depth below the reference depth where
                   rho - rho_ref exceeds the threshold (de Boyer Montegut et al., 2004),
                   linearly interpolated; NaN if not reached above the deepest level
``n2_max`` ...     strength and depth of the pycnocline
``strat_index``    rho(z2) - rho(z1), by default 100 m minus 3 m
``sst``            temperature of the shallowest level
``chl_surface``,   chlorophyll at the shallowest level, depth and value of the deep
``dcm_depth`` ...  chlorophyll maximum, depth-integrated chlorophyll (mg m-2)
``gos_speed``      surface geostrophic speed from ``ugos``/``vgos``
=================  ==========================================================================
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import xarray as xr

from .config import RunConfig

INFLUENCE_VARIABLES = ("sst", "mld", "strat_index", "chl_surface", "chl_integrated", "dcm_depth")


def _interp_last(arr, z, z0):
    """Linear interpolation of arr(..., depth) at depth z0."""
    j = np.searchsorted(z, z0)
    j = np.clip(j, 1, len(z) - 1)
    w = (z0 - z[j - 1]) / (z[j] - z[j - 1])
    return arr[..., j - 1] * (1 - w) + arr[..., j] * w


def mixed_layer_depth(rho: xr.DataArray, ref: float = 10.0, thr: float = 0.03) -> xr.DataArray:
    """Mixed-layer depth from density profiles (density-threshold criterion)."""
    z = rho.depth.values
    r = rho.transpose(..., "depth").values
    r_ref = _interp_last(r, z, ref)
    diff = r - r_ref[..., None]
    crossed = (z > ref) & (diff > thr)
    has = crossed.any(-1)
    i = np.argmax(crossed, axis=-1)
    i0 = np.clip(i - 1, 0, len(z) - 1)
    d0, d1 = np.take_along_axis(diff, i0[..., None], -1)[..., 0], np.take_along_axis(diff, i[..., None], -1)[..., 0]
    with np.errstate(divide="ignore", invalid="ignore"):    # profiles that never cross are masked below
        w = np.where(d1 != d0, (thr - d0) / (d1 - d0), 0.0)
    mld = z[i0] + np.clip(w, 0, 1) * (z[i] - z[i0])
    mld = np.where(has & np.isfinite(r_ref), mld, np.nan)
    dims = [d for d in rho.transpose(..., "depth").dims if d != "depth"]
    return xr.DataArray(mld.astype("float32"), dims=dims, coords={d: rho[d] for d in dims},
                        attrs=dict(units="m", long_name=f"mixed-layer depth (Δρ={thr} kg m-3 from {ref:g} m)"))


def add_derived(ds: xr.Dataset, cfg: RunConfig) -> xr.Dataset:
    """Copy of the along-track dataset with the diagnostics listed in the module docstring."""
    ds = ds.copy()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        if {"u_geo", "v_geo"} <= set(ds):
            ds["speed_geo"] = np.hypot(ds.u_geo, ds.v_geo).assign_attrs(units="m s-1", long_name="geostrophic speed")
        if {"ugos", "vgos"} <= set(ds):
            ds["gos_speed"] = np.hypot(ds.ugos, ds.vgos).assign_attrs(units="m s-1", long_name="surface geostrophic speed")
        if "density" in ds:
            rho = ds.density
            ds["N2"] = (cfg.gravity / cfg.rho0 * rho.differentiate("depth")).assign_attrs(
                units="s-2", long_name="buoyancy frequency squared N²")
            ds["mld"] = mixed_layer_depth(rho, cfg.mld_ref_depth_m, cfg.mld_density_threshold)
            n2 = ds.N2.where(ds.depth >= 5)                       # ignore the very top levels
            ds["n2_max"] = n2.max("depth").assign_attrs(units="s-2", long_name="maximum N²")
            ds["n2_max_depth"] = n2.fillna(-np.inf).idxmax("depth").where(n2.notnull().any("depth")).assign_attrs(
                units="m", long_name="depth of maximum N²")
            z1, z2 = cfg.strat_depths_m
            ds["strat_index"] = (rho.sel(depth=z2, method="nearest") - rho.sel(depth=z1, method="nearest")).drop_vars(
                "depth", errors="ignore")
            ds.strat_index.attrs.update(units="kg m-3", long_name=f"stratification index ρ({z2:g} m) − ρ({z1:g} m)")
        if "temperature" in ds:
            ds["sst"] = ds.temperature.isel(depth=0, drop=True).assign_attrs(
                long_name=f"temperature at {float(ds.depth[0]):g} m")
        if "chlorophyll" in ds:
            chl = ds.chlorophyll
            ok = chl.notnull().any("depth")
            ds["chl_surface"] = chl.isel(depth=0, drop=True).assign_attrs(
                long_name=f"chlorophyll-a at {float(ds.depth[0]):g} m")
            ds["dcm_depth"] = chl.fillna(-np.inf).idxmax("depth").where(ok).assign_attrs(
                units="m", long_name="depth of chlorophyll maximum")
            ds["dcm_chl"] = chl.max("depth").assign_attrs(units="mg m-3", long_name="chlorophyll maximum")
            ds["chl_integrated"] = chl.integrate("depth").where(ok).assign_attrs(
                units="mg m-2", long_name=f"chlorophyll-a integrated {float(ds.depth[0]):g}-{float(ds.depth[-1]):g} m")
    return ds


# --------------------------------------------------------------------- storm-relative views
def at_passage(ds: xr.Dataset, day_offset: int = 0):
    """Each pixel's fields on its passage day + ``day_offset`` (NaN if outside the window).

    Returns ``(dataset reduced over time, target day of every pixel)``.
    """
    target = pd.DatetimeIndex(ds.passage_day.values) + pd.Timedelta(days=day_offset)
    days = pd.DatetimeIndex(ds.time.values)
    idx = days.get_indexer(target)
    out = ds.isel(time=xr.DataArray(np.clip(idx, 0, None), dims="pixel"))
    return out.where(xr.DataArray(idx >= 0, dims="pixel")), target


def pre_storm_mean(ds: xr.Dataset) -> xr.Dataset:
    """Per-pixel mean over the analysis days strictly before the pixel's passage day."""
    before = xr.DataArray(pd.DatetimeIndex(ds.time.values).values[:, None] < ds.passage_day.values[None, :],
                          dims=("time", "pixel"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        return ds.where(before).mean("time")


def influence_table(along: xr.Dataset) -> pd.DataFrame:
    """Mean storm-induced change (passage day + 1 minus pre-storm mean) for each averaging box."""
    rows = []
    for k in along.box.values:
        dk = along.sel(box=k)
        after, _ = at_passage(dk, 1)
        base = pre_storm_mean(dk)
        row = {"box (pixels)": int(dk.box_npix)}
        for v in INFLUENCE_VARIABLES:
            if v in dk:
                row[f"Δ {v}"] = float((after[v] - base[v]).mean())
        rows.append(row)
    return pd.DataFrame(rows).set_index("box (pixels)").round(3)

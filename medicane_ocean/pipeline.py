"""The two steps of the workflow: extraction (needs the datacubes) and figures (needs only the products).

Processing order of the extraction, designed to keep reads and memory low:

1. load and clean the track (tiny);
2. open the cubes lazily (only metadata is read);
3. snap the track to the cube grid -> ordered list of track pixels;
4. subset variables -> time -> depth -> space (still lazy);
5. read only the chunks touched by the track neighbourhood and the map depths;
6. add derived diagnostics and store everything to disk.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

import dask
import xarray as xr

from . import __version__
from .config import RunConfig
from .cubes import open_cubes, select_variables, standardise_cube
from .diagnostics import add_derived
from .extract import extract_along_track
from .grid import analysis_window, passage_day, track_to_pixels
from .io import SYNTHETIC_SOURCE, load_products, write_products
from .tracks import describe, load_track, smooth_track, track_digest

log = logging.getLogger(__name__)


def run_extract(cfg: RunConfig, out_dir, synthetic: bool = False, progress: bool = True) -> list[Path]:
    """Collocate the datacubes with the storm track and write the products into ``out_dir``.

    ``synthetic=True`` replaces the remote cubes by analytic stand-ins on the same grid
    (offline tests only; the products are marked as synthetic and hold no real data).
    """
    with dask.config.set(scheduler="threads", num_workers=cfg.dask_num_workers), xr.set_options(keep_attrs=True):
        # `given` is the cleaned input track, stored with the products; `track` is what the
        # pixels are computed from. They differ only when smoothing is on.
        given = load_track(cfg.track_csv)
        track = smooth_track(given, cfg.smooth_track_minutes)
        log.info(describe(given, cfg.storm_name))

        if synthetic:
            from .testing.synthetic import open_synthetic_cubes
            log.warning("SYNTHETIC cubes in use: the products of this run are test data, not observations")
            cubes = select_variables(*map(standardise_cube, open_synthetic_cubes(track)), cfg)
        else:
            cubes = open_cubes(cfg)

        pixels = track_to_pixels(track, cubes.bio.lon.values, cubes.bio.lat.values, cfg.track_densify_fraction)
        pixels["passage_day"] = passage_day(pixels.passage_time, cfg.passing_day_rule)
        days = analysis_window(track, cubes.days, cfg.days_before, cfg.days_after)
        log.info("%d track pixels over %.0f km; %d analysis days: DAY1 = %s ... %s", len(pixels),
                 pixels.distance_km.iloc[-1], len(days), days[0].date(), days[-1].date())

        along, maps = extract_along_track(cubes, pixels, days, cfg, progress=progress)
        along = add_derived(along, cfg)
        source = SYNTHETIC_SOURCE if synthetic else None
        along.attrs.update({
            "title": f"Medicane {cfg.storm_name}: ESA 4DMED-Sea profiles collocated along the storm track",
            "source_depth_resolved": source or cfg.bio_cube_url,
            "source_surface": source or cfg.surface_cube_url,
            "cube_level": cfg.cube_level, "track_file": cfg.track_csv,
            # the path above is only where the file was at run time (a temporary directory under a
            # workflow runner); the digest identifies the positions, stored in <storm>_track_clean.csv
            "track_sha256": track_digest(given),
            "box_definition": f"box=k: mean over (2k+1)^2 pixels ({cfg.avg_shape}) centred on the track pixel, NaN-aware",
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "software": f"medicane-ocean {__version__}",
        })
        maps.attrs.update(along.attrs, title=f"Medicane {cfg.storm_name}: 4DMED-Sea maps around the track")

        written = write_products(Path(out_dir), cfg, given, pixels, along, maps, cubes.water_mask)
    for path in written:
        log.info("%-40s %8.1f MB", path.name, path.stat().st_size / 1e6)
    return written


def run_figures(products_dir, fig_dir, overrides: dict | None = None) -> list[Path]:
    """Draw every static figure of a run from its products directory into ``fig_dir``.

    The parameters come from the ``run_config.json`` of the products; ``overrides``
    replaces some of them (field name -> value).
    """
    from dataclasses import replace

    from .plots import render_all      # imported here so that an extraction never needs matplotlib

    products = load_products(products_dir)
    cfg = replace(products.config, **(overrides or {}))
    with xr.set_options(keep_attrs=True):
        written = render_all(products, Path(fig_dir), cfg)
    log.info("%d files written to %s", len(written), fig_dir)
    return written

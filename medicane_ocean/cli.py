"""Command line of the workflow.

    medicane extract --track data/medicanes/low_res_track/Apollo.csv --out outputs/apollo
    medicane figures --products outputs/apollo --out outputs/apollo/figures
    medicane run     --track data/medicanes/low_res_track/Apollo.csv --out outputs/apollo

``extract`` reads the datacubes along the track and writes the products; ``figures``
draws the static figures from a products directory, without network access; ``run``
does both, with the figures in ``<out>/figures`` as the notebook lays them out.

Exit status: 0 success, 2 bad command line, 3 unusable track file, 4 storm outside the
time coverage of the datacube, 5 track outside its ocean grid, 6 datacube unreachable,
1 any other failure.
"""
from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace
from pathlib import Path

from . import __version__
from .config import AVG_SHAPES, PASSING_DAY_RULES, RunConfig
from .errors import ConfigError, MedicaneError

log = logging.getLogger("medicane_ocean")

# command-line option -> RunConfig field, for the options that only override a default
EXTRACT_OPTIONS = {
    "storm_name": "storm_name", "smooth_track_minutes": "smooth_track_minutes",
    "bio_cube_url": "bio_cube_url", "surface_cube_url": "surface_cube_url", "cube_level": "cube_level",
    "days_before": "days_before", "days_after": "days_after", "max_depth": "max_depth_m",
    "densify_fraction": "track_densify_fraction", "passing_day_rule": "passing_day_rule",
    "drop_land_pixels": "drop_land_pixels", "avg_half_widths": "avg_half_widths", "avg_shape": "avg_shape",
    "default_half_width": "default_half_width", "map_depths": "map_depths_m", "map_margin_deg": "map_margin_deg",
    "workers": "dask_num_workers",
}
FIGURE_OPTIONS = {
    "dpi": "fig_dpi", "variables": "static_variables", "hovmoller_depths": "hovmoller_depths_m",
    "pixel_figures": "display_max_figures", "all_pixel_figures": "save_all_pixel_figures",
}


def _add_extract_options(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("case study")
    g.add_argument("--track", help="track CSV: datetime_utc,longitude,latitude[,pressure] or time(YYYYMMDDHH),pres,lon,lat")
    g.add_argument("--storm-name", help="name used in titles and file names (default: the track file name)")
    g.add_argument("--config", type=Path, help="run_config.json of an earlier run, used for every option not given here")
    g.add_argument("--smooth-track-minutes", type=int, metavar="MIN",
                   help="centred running mean of the track positions over MIN minutes (default: 0, off)")

    g = p.add_argument_group("analysis window")
    g.add_argument("--days-before", type=int, help="days of data before the first track day (default: 5)")
    g.add_argument("--days-after", type=int, help="days after the last track day (default: 7)")
    g.add_argument("--max-depth", type=float, metavar="M", help="deepest level kept, in metres (default: 150)")

    g = p.add_argument_group("track to grid")
    g.add_argument("--densify-fraction", type=float, help="densify the track to this fraction of a grid cell (default: 0.25)")
    g.add_argument("--passing-day-rule", choices=PASSING_DAY_RULES, help="daily field taken as the day of passage")
    g.add_argument("--drop-land-pixels", action="store_true", default=None, help="remove track pixels with no ocean data")

    g = p.add_argument_group("profile averaging and maps")
    g.add_argument("--avg-half-widths", type=int, nargs="+", metavar="K",
                   help="half-widths k of the averaging boxes, (2k+1)^2 pixels each (default: 0 1 2)")
    g.add_argument("--avg-shape", choices=AVG_SHAPES, help="shape of the averaging boxes (default: square)")
    g.add_argument("--default-half-width", type=int, metavar="K", help="box used by the static figures (default: 0)")
    g.add_argument("--map-depths", type=float, nargs="+", metavar="M", help="depths of the horizontal maps (default: 3 10 20 30 50 100)")
    g.add_argument("--map-margin-deg", type=float, help="map extent = track bounding box + this margin (default: 1.0)")

    g = p.add_argument_group("data sources")
    g.add_argument("--bio-cube-url", help="GeoZarr store of the depth-resolved fields")
    g.add_argument("--surface-cube-url", help="GeoZarr store of the surface fields")
    g.add_argument("--cube-level", help='multiscale group: "0" = 1/24 deg (default), "1" = 1/6, "2" = 1/3')
    g.add_argument("--workers", type=int, help="threads for parallel chunk download (default: 16)")
    g.add_argument("--synthetic", action="store_true",
                   help="offline test mode: analytic stand-in cubes instead of the remote ones (no real data)")
    g.add_argument("--no-progress", action="store_true", help="do not draw the download progress bars")


def _add_figure_options(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("figures")
    g.add_argument("--dpi", type=int, help="resolution of the PNG files (default: 150)")
    g.add_argument("--variables", nargs="+", metavar="VAR", help="panels of the section figures "
                   "(default: temperature salinity density chlorophyll)")
    g.add_argument("--hovmoller-depths", type=float, nargs="+", metavar="M", help="depths of the Hovmöller figures (default: 3 30 50 100)")
    g.add_argument("--pixel-figures", type=int, metavar="N", help="number of example track pixels drawn (default: 4)")
    g.add_argument("--all-pixel-figures", action="store_true", default=None,
                   help="also write one figure per ocean track pixel (several minutes)")


def _given(args: argparse.Namespace, options: dict) -> dict:
    """RunConfig fields set on the command line (an option left out keeps its configured value)."""
    return {field: getattr(args, opt) for opt, field in options.items() if getattr(args, opt, None) is not None}


def _extract_config(args: argparse.Namespace) -> RunConfig:
    base = RunConfig.read(args.config) if args.config else RunConfig()
    given = _given(args, EXTRACT_OPTIONS) | _given(args, FIGURE_OPTIONS)
    if args.track:
        given["track_csv"] = args.track
        given.setdefault("storm_name", Path(args.track).stem)
    elif not args.config:
        raise ConfigError("give the storm track with --track (or an earlier run with --config)")
    elif not Path(base.track_csv).exists():
        # The track of the earlier run is no longer where it was (a workflow runner stages its
        # inputs in temporary directories). The cleaned copy stored with the products holds the
        # same positions.
        directory = args.config if args.config.is_dir() else args.config.parent
        kept = sorted(directory.glob("*_track_clean.csv"))
        if kept:
            log.info("track %s not found: using the copy stored with the run, %s", base.track_csv, kept[0])
            given["track_csv"] = str(kept[0])
    return replace(base, **given)


def cmd_extract(args: argparse.Namespace) -> int:
    from .pipeline import run_extract
    run_extract(_extract_config(args), args.out, synthetic=args.synthetic, progress=not args.no_progress)
    return 0


def cmd_figures(args: argparse.Namespace) -> int:
    import matplotlib
    matplotlib.use("Agg")                       # files only: no display is needed
    from .pipeline import run_figures
    run_figures(args.products, args.out, _given(args, FIGURE_OPTIONS))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    import matplotlib
    matplotlib.use("Agg")
    from .pipeline import run_extract, run_figures
    run_extract(_extract_config(args), args.out, synthetic=args.synthetic, progress=not args.no_progress)
    run_figures(args.out, Path(args.out) / "figures", _given(args, FIGURE_OPTIONS))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="medicane", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"medicane-ocean {__version__}")
    parser.add_argument("-q", "--quiet", action="store_true", help="only print warnings and errors")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract", help="read the datacubes along a storm track and write the products")
    _add_extract_options(p)
    p.add_argument("--out", required=True, type=Path, help="directory the products are written to")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("figures", help="draw the static figures from a products directory")
    p.add_argument("--products", required=True, type=Path, help="output directory of an extraction")
    p.add_argument("--out", required=True, type=Path, help="directory the figures are written to")
    _add_figure_options(p)
    p.set_defaults(func=cmd_figures)

    p = sub.add_parser("run", help="extract, then draw the figures into <out>/figures")
    _add_extract_options(p)
    _add_figure_options(p)
    p.add_argument("--out", required=True, type=Path, help="directory of the run (products, and figures/ below it)")
    p.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO, format="%(message)s", stream=sys.stderr)
    try:
        return args.func(args)
    except MedicaneError as exc:
        log.error("error: %s", exc)
        return exc.exit_code


if __name__ == "__main__":
    sys.exit(main())

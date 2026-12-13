"""Run parameters: Section 0 of the notebook as one object.

A run stores its parameters in ``run_config.json`` next to its products, with the
same upper-case keys the notebook writes, so a file written by either can be read
back here and the figures step needs nothing but the products directory.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, fields
from pathlib import Path

from .errors import ConfigError

BIO_CUBE_URL = "https://s3.waw4-1.cloudferro.com/EarthCODE/OSCAssets/4dmed/4dmed-bp.zarr/"
SURFACE_CUBE_URL = "https://s3.waw4-1.cloudferro.com/EarthCODE/OSCAssets/med_cubes/ocean-med-daily-surface-cube.zarr"

# cube variable name -> harmonised name used in the products
BIO_VARIABLES = {
    "TEMP3D": "temperature",   # degC
    "SAL3D": "salinity",       # PSU (units "0.001")
    "DS3D": "density",         # kg m-3
    "CHL3D": "chlorophyll",    # mg m-3
    "UO3D": "u_geo",           # m s-1, eastward geostrophic velocity
    "VO3D": "v_geo",           # m s-1, northward geostrophic velocity
}
SURFACE_VARIABLES = {
    "sos": "sss",                  # 4DMED sea-surface salinity
    "dos": "surface_density",      # 4DMED sea-surface density
    "ugos_4dvarnet": "ugos",       # 4DVarNet (1/8 deg) surface geostrophic velocity, eastward
    "vgos_4dvarnet": "vgos",       # ... northward
    "adt_4dvarnet": "adt",         # absolute dynamic topography
    "sla_4dvarnet": "sla",         # sea-level anomaly
}

PASSING_DAY_RULES = ("calendar_day", "nearest", "next_day")
AVG_SHAPES = ("square", "disk")

CONFIG_FILE = "run_config.json"


@dataclass
class RunConfig:
    """Every parameter of a run. Defaults are those of the hackathon notebook."""

    # ---- case study
    storm_name: str = "Ianos"
    track_csv: str = "data/medicanes/high_res_track/ianos.csv"
    smooth_track_minutes: int = 0       # > 0: centred running mean of the positions (off by default)

    # ---- data sources (EarthCODE object storage)
    bio_cube_url: str = BIO_CUBE_URL
    surface_cube_url: str = SURFACE_CUBE_URL
    cube_level: str = "0"               # GeoZarr multiscale group: "0" = 1/24 deg, "1" = 1/6, "2" = 1/3
    bio_variables: dict = field(default_factory=lambda: dict(BIO_VARIABLES))
    surface_variables: dict = field(default_factory=lambda: dict(SURFACE_VARIABLES))
    # any other surface variable whose name starts with one of these is added if present
    optional_surface_prefixes: tuple = ("mld", "n2", "hs")

    # ---- analysis window
    days_before: int = 5                # days of data before the first track day
    days_after: int = 7                 # days after the last track day (recovery phase)
    max_depth_m: float = 150            # deepest level kept (m, positive down)

    # ---- track -> grid
    track_densify_fraction: float = 0.25   # densify the track to steps of this fraction of a grid cell
    passing_day_rule: str = "calendar_day"
    drop_land_pixels: bool = False

    # ---- horizontal averaging of profiles: half-width k -> (2k+1)^2 pixels
    avg_half_widths: list = field(default_factory=lambda: [0, 1, 2])
    avg_shape: str = "square"
    default_half_width: int = 0         # box used by the static figures

    # ---- derived diagnostics
    mld_ref_depth_m: float = 10.0       # de Boyer Montegut et al. (2004) density criterion
    mld_density_threshold: float = 0.03
    strat_depths_m: tuple = (3.0, 100.0)
    rho0: float = 1025.0
    gravity: float = 9.81

    # ---- horizontal maps for the dashboards
    map_depths_m: list = field(default_factory=lambda: [3, 10, 20, 30, 50, 100])
    map_margin_deg: float = 1.0

    # ---- figures
    fig_dpi: int = 150
    display_max_figures: int = 4        # example track pixels drawn by the per-pixel figure family
    save_all_pixel_figures: bool = False
    static_variables: list = field(default_factory=lambda: ["temperature", "salinity", "density", "chlorophyll"])
    hovmoller_depths_m: list = field(default_factory=lambda: [3, 30, 50, 100])
    hovmoller_variables: list = field(default_factory=lambda: ["temperature", "salinity", "density", "chlorophyll"])

    # ---- performance
    dask_num_workers: int = 16          # threads for parallel chunk download

    def __post_init__(self):
        self.track_csv = str(self.track_csv)
        self.cube_level = str(self.cube_level)
        self.optional_surface_prefixes = tuple(self.optional_surface_prefixes)
        self.strat_depths_m = tuple(self.strat_depths_m)
        self.avg_half_widths = sorted(int(k) for k in self.avg_half_widths)
        if self.passing_day_rule not in PASSING_DAY_RULES:
            raise ConfigError(f"passing_day_rule must be one of {PASSING_DAY_RULES}, got {self.passing_day_rule!r}")
        if self.avg_shape not in AVG_SHAPES:
            raise ConfigError(f"avg_shape must be one of {AVG_SHAPES}, got {self.avg_shape!r}")
        if not self.avg_half_widths or min(self.avg_half_widths) < 0:
            raise ConfigError("avg_half_widths needs at least one non-negative half-width")
        if self.default_half_width not in self.avg_half_widths:
            raise ConfigError(f"default_half_width {self.default_half_width} is not in avg_half_widths "
                             f"{self.avg_half_widths}")
        if self.days_before < 0 or self.days_after < 0:
            raise ConfigError("days_before and days_after cannot be negative")

    @property
    def stem(self) -> str:
        """Prefix of the product files: the storm name, lower case, file-system safe."""
        return re.sub(r"[^a-z0-9]+", "_", self.storm_name.lower()).strip("_") or "storm"

    def to_dict(self) -> dict:
        return {f.name.upper(): getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, values: dict) -> "RunConfig":
        """Build from a mapping with keys in any case; keys this class does not know are ignored."""
        known = {f.name for f in fields(cls)}
        return cls(**{k.lower(): v for k, v in values.items() if k.lower() in known})

    def write(self, directory: Path) -> Path:
        path = Path(directory) / CONFIG_FILE
        path.write_text(json.dumps(self.to_dict(), indent=2, default=str))
        return path

    @classmethod
    def read(cls, path: Path) -> "RunConfig":
        """Read a ``run_config.json``; ``path`` may also be the directory that holds it."""
        path = Path(path)
        if path.is_dir():
            path = path / CONFIG_FILE
        try:
            values = json.loads(path.read_text())
        except (OSError, ValueError) as exc:        # missing or unreadable file, invalid JSON
            raise ConfigError(f"cannot read the run configuration {path}: {exc}") from exc
        if not isinstance(values, dict):
            raise ConfigError(f"{path} does not hold a run configuration (a JSON object is expected)")
        return cls.from_dict(values)

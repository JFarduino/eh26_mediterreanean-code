"""Static figures of the along-track products (Section 2 of the notebook).

Four figure families, each with one panel per variable (y: depth, or date for the
Hovmöller diagrams). Colour scales are fixed per variable across all figures (2nd-98th
percentile of the whole along-track dataset), so days and pixels can be compared
directly. The white line is the mixed-layer depth; on the chlorophyll panel the
dotted line marks the deep chlorophyll maximum. Grey = no ocean data (land).

1. one figure per day: all track pixels' profiles for that day side by side;
2. one figure per track pixel: its daily profiles through the analysis window;
3. "at passage": each pixel's profile taken on its own passage day, with a lagged
   variant and the anomaly relative to the pre-storm mean of the same pixel;
4. along-track Hovmöller diagrams (distance x date) of the column diagnostics and of
   the fields at chosen depths, absolute and as anomalies.
"""
from __future__ import annotations

import logging
from pathlib import Path

import matplotlib.colors as mcolors
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xarray as xr
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.ticker import ScalarFormatter

from .config import RunConfig
from .diagnostics import at_passage, influence_table, pre_storm_mean
from .io import Products

try:
    import cmocean.cm as cmo
except ImportError:  # graceful fallback to matplotlib colormaps
    cmo = None

log = logging.getLogger(__name__)

STORM = "#ff00ff"       # storm passage
LAND = "#cfcfcf"        # land / missing data


def _cmap(name, fallback):
    return getattr(cmo, name) if cmo is not None else plt.get_cmap(fallback)


VAR_STYLE = {
    "temperature": dict(label="Temperature", units="°C", cmap=_cmap("thermal", "inferno")),
    "salinity": dict(label="Salinity", units="PSU", cmap=_cmap("haline", "viridis")),
    "density": dict(label="Density", units="kg m⁻³", cmap=_cmap("dense", "Blues")),
    "chlorophyll": dict(label="Chlorophyll-a", units="mg m⁻³", cmap=_cmap("algae", "Greens"), log=True),
    "speed_geo": dict(label="Geostrophic speed", units="m s⁻¹", cmap=_cmap("speed", "YlGnBu")),
    "u_geo": dict(label="Eastward geostrophic velocity", units="m s⁻¹", cmap=_cmap("balance", "RdBu_r"), diverging=True),
    "v_geo": dict(label="Northward geostrophic velocity", units="m s⁻¹", cmap=_cmap("balance", "RdBu_r"), diverging=True),
    "N2": dict(label="N²", units="s⁻²", cmap=_cmap("amp", "Reds")),
}
ANOM_CMAP = _cmap("balance", "RdBu_r")
PASSING_DAY_TEXT = {"calendar_day": "UTC day of passage", "nearest": "daily field nearest to passage",
                    "next_day": "day after passage"}


def _style(var: str) -> dict:
    return VAR_STYLE.get(var) or dict(label=var, units="", cmap=plt.get_cmap("viridis"))


def color_norm(ds, var, box=0, anomaly=None):
    """Fixed colour normalisation for a variable (robust 2-98 % limits over all days and pixels)."""
    st = _style(var)
    data = (anomaly if anomaly is not None else ds[var].sel(box=box)).values
    data = data[np.isfinite(data)]
    if data.size == 0:
        return mcolors.Normalize(0, 1)
    if anomaly is not None or st.get("diverging"):
        m = np.nanpercentile(np.abs(data), 98)
        return mcolors.TwoSlopeNorm(vcenter=0, vmin=-m, vmax=m)
    if st.get("log") and (data > 0).any():
        lo, hi = np.nanpercentile(data[data > 0], [2, 99.5])
        return mcolors.LogNorm(lo, hi)
    lo, hi = np.nanpercentile(data, [2, 98])
    return mcolors.Normalize(lo, hi)


def edges(c):
    """Cell edges around cell centres, for pcolormesh."""
    c = np.asarray(c, dtype="float64")
    if c.size == 1:
        return np.r_[c[0] - 0.5, c[0] + 0.5]
    mid = (c[1:] + c[:-1]) / 2
    return np.r_[c[0] - (mid[0] - c[0]), mid, c[-1] + (c[-1] - mid[-1])]


def mdates_num(t):
    return mdates.date2num(pd.DatetimeIndex(t).to_pydatetime())


def section_panel(ax, x_edges, z_edges, data_zx, var, norm, cmap=None, cbar_label=None):
    st = _style(var)
    ax.set_facecolor(LAND)
    pm = ax.pcolormesh(x_edges, z_edges, np.ma.masked_invalid(data_zx), cmap=cmap or st["cmap"], norm=norm,
                       shading="flat", rasterized=True)
    ax.set_ylim(z_edges[-1], z_edges[0])
    ax.set_ylabel("depth (m)")
    cb = ax.figure.colorbar(pm, ax=ax, pad=0.01, fraction=0.04)
    cb.set_label(cbar_label or f"{st['label']} ({st['units']})", fontsize=8)
    cb.ax.tick_params(labelsize=7)
    return pm


def overlay_lines(ax, x, ds2d, var):
    """MLD (white) on every panel, DCM (dotted) on chlorophyll. ds2d: dataset already reduced to 1-D along x."""
    if "mld" in ds2d:
        ax.plot(x, ds2d["mld"].values, color="white", lw=1.2, label="MLD")
    if var == "chlorophyll" and "dcm_depth" in ds2d:
        ax.plot(x, ds2d["dcm_depth"].values, color="white", lw=1.0, ls=":", label="DCM")


def add_time_axis_on_top(ax, ds):
    """Secondary x-axis with passage date/time at a few along-track positions."""
    n = ds.sizes["pixel"]
    idx = np.linspace(0, n - 1, min(6, n)).astype(int)
    top = ax.secondary_xaxis("top")
    top.set_xticks(ds.distance_km.values[idx])
    top.set_xticklabels(pd.DatetimeIndex(ds.passage_time.values[idx]).strftime("%d %b\n%H:%M"), fontsize=7)


def _hovmoller_panel(fig, ax, ds, x_e, data_tp, norm, cmap, label):
    """One distance x date panel with the storm-passage curve."""
    tn = mdates_num(pd.DatetimeIndex(ds.time.values) + pd.Timedelta(hours=12))
    ax.set_facecolor(LAND)
    pm = ax.pcolormesh(x_e, edges(tn), np.ma.masked_invalid(data_tp), cmap=cmap, norm=norm, shading="flat", rasterized=True)
    ax.plot(ds.distance_km.values, mdates_num(pd.DatetimeIndex(ds.passage_time.values)), color=STORM, lw=1.4)
    cb = fig.colorbar(pm, ax=ax, pad=0.01, fraction=0.05)
    if not isinstance(norm, mcolors.LogNorm):           # plain tick values, no "+1.028e3" offset
        cb.formatter = ScalarFormatter(useOffset=False)
        cb.update_ticks()
    cb.set_label(label, fontsize=7)
    cb.ax.tick_params(labelsize=7)
    ax.yaxis.set_major_locator(mdates.DayLocator(interval=2))
    ax.yaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    ax.tick_params(labelsize=7)
    return pm


class SectionFigures:
    """The figures of one run, for one averaging box and with shared colour scales."""

    def __init__(self, along: xr.Dataset, track: pd.DataFrame, cfg: RunConfig):
        self.along, self.track, self.cfg = along, track, cfg
        self.storm = cfg.storm_name
        self.box = cfg.default_half_width if cfg.default_half_width in along.box.values else int(along.box.values[0])
        self.sel = along.sel(box=self.box)
        self.variables = [v for v in cfg.static_variables if v in along]
        self.norms = {v: color_norm(along, v, self.box) for v in self.variables}
        self.x_e = edges(along.distance_km.values)
        self.z_e = edges(along.depth.values)
        self.box_txt = f"box {int(along.box_npix.sel(box=self.box))} px"

    def _figure(self):
        n = len(self.variables)
        fig, axes = plt.subplots(n, 1, figsize=(13, 2.3 * n + 0.8), sharex=True, constrained_layout=True)
        return fig, np.atleast_1d(axes)

    # ------------------------------------------------------------------ 0 quick check
    def track_quicklook(self, water_mask=None, cell_deg: float = 1 / 24):
        """Track, snapped pixels and the footprint of the largest averaging box."""
        along, track = self.along, self.track
        box = int(along.box.values.max())
        fig, ax = plt.subplots(figsize=(8, 6), constrained_layout=True)
        if water_mask is not None:
            wm = water_mask.sel(lon=slice(float(along.lon.min()) - 2, float(along.lon.max()) + 2),
                                lat=slice(float(along.lat.min()) - 2, float(along.lat.max()) + 2))
            ax.pcolormesh(wm.lon, wm.lat, np.where(wm > 0, np.nan, 1.0), cmap=mcolors.ListedColormap(["#d9d9d9"]),
                          shading="nearest")
        days = pd.DatetimeIndex(along.passage_day.values)
        sc = ax.scatter(along.lon, along.lat, c=mdates_num(days), s=10, marker="s", cmap="viridis",
                        label="track pixels (cell centres)")
        ax.plot(track.lon, track.lat, color="k", lw=0.8, label="input track")
        i_mid = along.sizes["pixel"] // 2
        h = (2 * box + 1) * cell_deg / 2
        ax.add_patch(plt.Rectangle((float(along.lon[i_mid]) - h, float(along.lat[i_mid]) - h), 2 * h, 2 * h,
                                   fill=False, ec="#d62728", lw=1.5, label=f"averaging box k={box} ({(2 * box + 1) ** 2} px)"))
        cb = fig.colorbar(sc, ax=ax, label="passage day")
        tick_days = pd.DatetimeIndex(sorted(set(days)))
        cb.set_ticks(mdates_num(tick_days))
        cb.set_ticklabels(tick_days.strftime("%d %b"))
        ax.set(xlabel="longitude (°E)", ylabel="latitude (°N)", aspect=1 / np.cos(np.deg2rad(float(along.lat.mean()))),
               title=f"{self.storm}: {along.sizes['pixel']} track pixels on the datacube grid")
        ax.legend(loc="lower left", fontsize=8)
        return fig

    # ------------------------------------------------------------------ 1 one figure per day
    def day_section(self, day):
        ds = self.sel
        d = ds.sel(time=day)
        fig, axes = self._figure()
        on_day = np.flatnonzero(pd.DatetimeIndex(ds.passage_day.values) == pd.Timestamp(day))
        for ax, v in zip(axes, self.variables):
            section_panel(ax, self.x_e, self.z_e, d[v].transpose("depth", "pixel").values, v, self.norms[v])
            overlay_lines(ax, ds.distance_km.values, d, v)
            if on_day.size:
                x0, x1 = self.x_e[on_day.min()], self.x_e[on_day.max() + 1]
                ax.add_patch(plt.Rectangle((x0, self.z_e[0]), x1 - x0, self.z_e[-1] - self.z_e[0], fill=False,
                                           ec=STORM, lw=1.6, ls="--"))
            ax.set_title(_style(v)["label"], loc="left", fontsize=9)
        add_time_axis_on_top(axes[0], ds)
        axes[-1].set_xlabel("distance along the Medicane track (km)")
        iday = list(pd.DatetimeIndex(ds.time.values)).index(pd.Timestamp(day)) + 1
        txt = (f"storm centre crossed pixels {on_day.min()}–{on_day.max()} on this day (dashed box)" if on_day.size
               else "storm not over the track on this day")
        fig.suptitle(f"{self.storm} | DAY{iday} = {pd.Timestamp(day):%Y-%m-%d} | 4DMED-Sea profiles along the track "
                     f"({self.box_txt})\n{txt}", fontsize=10)
        return fig

    # ------------------------------------------------------------------ 2 one figure per track pixel
    def pixel_evolution(self, p: int):
        ds, variables = self.sel, self.variables
        d = ds.isel(pixel=p)
        t = pd.DatetimeIndex(ds.time.values)
        tn = mdates_num(t + pd.Timedelta(hours=12))                    # daily mean centred at noon
        te = edges(tn)
        fig = plt.figure(figsize=(13, 2.3 * len(variables) + 0.8), constrained_layout=True)
        gs = fig.add_gridspec(len(variables), 2, width_ratios=[5, 1.2])
        axes = [fig.add_subplot(gs[i, 0]) for i in range(len(variables))]
        for ax, v in zip(axes, variables):
            section_panel(ax, te, self.z_e, d[v].transpose("depth", "time").values, v, self.norms[v])
            if "mld" in d:
                ax.plot(tn, d.mld.values, color="white", lw=1.2)
            if v == "chlorophyll" and "dcm_depth" in d:
                ax.plot(tn, d.dcm_depth.values, color="white", lw=1.0, ls=":")
            ax.axvline(mdates_num([d.passage_time.values])[0], color=STORM, ls="--", lw=1.6)
            ax.set_title(_style(v)["label"], loc="left", fontsize=9)
            ax.xaxis.set_major_locator(mdates.DayLocator())
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%d\n%b"))
            ax.tick_params(axis="x", labelsize=7)
            if ax is not axes[-1]:
                ax.tick_params(labelbottom=False)
        axes[-1].set_xlabel("date (daily fields, plotted at 12:00 UTC)")
        loc = fig.add_subplot(gs[:, 1])
        loc.plot(self.track.lon, self.track.lat, color="0.3", lw=0.8)
        loc.plot(float(d.lon), float(d.lat), "o", ms=9, mfc="#17becf", mec="k")
        loc.set(aspect=1 / np.cos(np.deg2rad(float(d.lat))), xlabel="lon (°E)", ylabel="lat (°N)")
        loc.set_title("pixel location", fontsize=9)
        loc.tick_params(labelsize=7)
        fig.suptitle(f"{self.storm} | PIXEL {p} ({float(d.lat):.3f}°N, {float(d.lon):.3f}°E, "
                     f"{float(d.distance_km):.0f} km along track) | passage "
                     f"{pd.Timestamp(d.passage_time.values):%d %b %H:%M} UTC (dashed) | {self.box_txt}", fontsize=10)
        return fig

    # ------------------------------------------------------------------ 3 "at passage"
    def passage_section(self, day_offset: int = 0, anomaly: bool = False):
        ds, variables = self.sel, self.variables
        d, target = at_passage(ds, day_offset)
        if anomaly:
            absolute = d
            base = pre_storm_mean(ds)
            d = d[variables] - base[variables]
            for v in ("mld", "dcm_depth"):                            # keep absolute depths for the overlays
                if v in absolute:
                    d[v] = absolute[v]
        fig, axes = self._figure()
        change = np.flatnonzero(np.diff(target.values.astype("int64")) != 0) + 1
        for ax, v in zip(axes, variables):
            st = _style(v)
            if anomaly:
                nrm = color_norm(None, v, anomaly=d[v])
                section_panel(ax, self.x_e, self.z_e, d[v].transpose("depth", "pixel").values, v, nrm, cmap=ANOM_CMAP,
                              cbar_label=f"Δ {st['label']} ({st['units']})")
            else:
                section_panel(ax, self.x_e, self.z_e, d[v].transpose("depth", "pixel").values, v, self.norms[v])
            overlay_lines(ax, ds.distance_km.values, d, v)
            for c in change:
                ax.axvline(self.x_e[c], color="k", ls=":", lw=0.9)
            ax.set_title(st["label"] + (" anomaly vs pre-storm mean" if anomaly else ""), loc="left", fontsize=9)
        # date labels for each block of pixels sharing the same day
        top = axes[0].secondary_xaxis("top")
        blocks = np.split(np.arange(len(target)), change)
        top.set_xticks([0.5 * (self.x_e[b[0]] + self.x_e[b[-1] + 1]) for b in blocks])
        top.set_xticklabels([f"{target[b[0]]:%d %b}" for b in blocks], fontsize=8)
        axes[-1].set_xlabel("distance along the Medicane track (km)")
        off = f" {day_offset:+d} day(s)" if day_offset else ""
        fig.suptitle(f"{self.storm} | each profile on its passage day ({PASSING_DAY_TEXT[self.cfg.passing_day_rule]}{off})"
                     f"{' - ANOMALY' if anomaly else ''} | {self.box_txt}", fontsize=10)
        return fig

    # ------------------------------------------------------------------ 4 Hovmöller diagrams
    def diagnostics_hovmoller(self, diags=("sst", "mld", "strat_index", "chl_integrated", "dcm_depth")):
        """Profile diagnostics (only 'sst' refers to a single depth: the shallowest level)."""
        ds = self.sel
        diags = [v for v in diags if v in ds]
        fig, axes = plt.subplots(1, len(diags), figsize=(3.4 * len(diags) + 1, 6), sharey=True, constrained_layout=True,
                                 squeeze=False)
        seq = {"sst": _style("temperature")["cmap"], "chl_integrated": _style("chlorophyll")["cmap"],
               "strat_index": _style("density")["cmap"]}
        for ax, v in zip(axes[0], diags):
            data = ds[v].transpose("time", "pixel").values
            lo, hi = np.nanpercentile(data, [2, 98]) if np.isfinite(data).any() else (0, 1)
            cmap = seq.get(v, _cmap("deep", "viridis_r") if v in ("mld", "dcm_depth") else "viridis")
            _hovmoller_panel(fig, ax, ds, self.x_e, data, mcolors.Normalize(lo, hi), cmap,
                             f"{ds[v].attrs.get('long_name', v)} ({ds[v].attrs.get('units', '')})")
            ax.set_xlabel("distance (km)")
        fig.suptitle(f"{self.storm} | along-track Hovmöller of upper-ocean diagnostics ({self.box_txt}); "
                     "magenta = storm passage", fontsize=10)
        return fig

    def _hovmoller_variables(self):
        return [v for v in self.cfg.hovmoller_variables if v in self.sel and "depth" in self.sel[v].dims]

    def anomaly_scales(self) -> dict:
        """Symmetric anomaly colour limit per variable, shared by all depths (so figures are comparable)."""
        ds, variables = self.sel, self._hovmoller_variables()
        sub = ds[variables].sel(depth=ds.depth.sel(depth=list(self.cfg.hovmoller_depths_m), method="nearest").values)
        an = sub - pre_storm_mean(sub)
        return {v: (np.nanpercentile(np.abs(a[np.isfinite(a)]), 98) if np.isfinite(a).any() else 1.0)
                for v in variables for a in [an[v].values]}

    def depth_hovmoller(self, depth: float, anomaly: bool = False, anom_max: dict | None = None):
        """One figure per depth: one panel per variable (distance x date)."""
        ds, variables = self.sel, self._hovmoller_variables()
        z = float(ds.depth.sel(depth=depth, method="nearest"))          # snap to the cube levels
        sub = ds[variables].sel(depth=[z])
        if anomaly:
            sub = sub - pre_storm_mean(sub)
        sub = sub.isel(depth=0)
        fig, axes = plt.subplots(1, len(variables), figsize=(3.8 * len(variables) + 1, 5.5),
                                 sharey=True, constrained_layout=True, squeeze=False)
        for ax, v in zip(axes[0], variables):
            st = _style(v)
            data = sub[v].transpose("time", "pixel").values
            finite = data[np.isfinite(data)]
            if anomaly:
                m = anom_max[v] if anom_max else (np.nanpercentile(np.abs(finite), 98) if finite.size else 1.0)
                norm, cmap, lab = mcolors.TwoSlopeNorm(vcenter=0, vmin=-m, vmax=m), ANOM_CMAP, f"Δ ({st['units']})"
            elif st.get("log") and (finite > 0).any():
                lo, hi = np.nanpercentile(finite[finite > 0], [2, 99.5])
                norm, cmap, lab = mcolors.LogNorm(lo, hi), st["cmap"], st["units"]
            else:
                lo, hi = np.nanpercentile(finite, [2, 98]) if finite.size else (0, 1)
                norm, cmap, lab = mcolors.Normalize(lo, hi), st["cmap"], st["units"]
            _hovmoller_panel(fig, ax, ds, self.x_e, data, norm, cmap, lab)
            ax.set_title(st["label"], fontsize=9, loc="left")
            ax.set_xlabel("distance (km)")
        kind = "anomaly vs pre-storm mean of each pixel" if anomaly else "absolute values"
        fig.suptitle(f"{self.storm} | along-track Hovmöller at {z:g} m ({kind}, {self.box_txt}); "
                     "magenta = storm passage", fontsize=10)
        return fig


def stamp_synthetic(fig) -> None:
    """Write across a figure that it shows the analytic test cubes, not observations."""
    stamp = fig.text(0.5, 0.5, "SYNTHETIC TEST DATA - NOT OBSERVATIONS", ha="center", va="center", rotation=20,
                     fontsize=2.4 * fig.get_figwidth(), weight="bold", color="#d62728", alpha=0.35, zorder=1000)
    stamp.set_in_layout(False)


def render_all(products: Products, fig_dir, cfg: RunConfig | None = None) -> list[Path]:
    """Write every figure of a run, and the influence table, into ``fig_dir``. Returns the paths written.

    Figures drawn from the analytic test cubes are stamped as such: they look like results.
    """
    cfg = cfg or products.config
    fig_dir = Path(fig_dir)
    fig_dir.mkdir(parents=True, exist_ok=True)
    figures = SectionFigures(products.along, products.track, cfg)
    sel, dpi, written = figures.sel, cfg.fig_dpi, []

    def save(fig, name, dpi=dpi, pdf=None):
        if products.synthetic:
            stamp_synthetic(fig)
        if pdf is not None:
            pdf.savefig(fig)
        fig.savefig(fig_dir / name, dpi=dpi)
        plt.close(fig)
        written.append(fig_dir / name)

    with plt.ioff():
        maps = products.maps
        cell_deg = float(np.abs(np.diff(maps.lat.values)).mean()) if maps.sizes.get("lat", 0) > 1 else 1 / 24
        save(figures.track_quicklook(products.water_mask, cell_deg), "00_track_pixels.png")

        if not figures.variables:
            log.warning("none of the variables %s is in the products: no section figure", cfg.static_variables)
        else:
            with PdfPages(fig_dir / "01_sections_per_day.pdf") as pdf:
                for i, day in enumerate(sel.time.values, start=1):
                    save(figures.day_section(day), f"01_section_DAY{i:02d}_{pd.Timestamp(day):%Y%m%d}.png", pdf=pdf)
            written.append(fig_dir / "01_sections_per_day.pdf")

            ocean_pixels = np.flatnonzero(sel.is_ocean.values)
            n_examples = min(cfg.display_max_figures, len(ocean_pixels))
            for p in np.unique(ocean_pixels[np.linspace(0, len(ocean_pixels) - 1, n_examples).astype(int)]):
                save(figures.pixel_evolution(int(p)), f"02_pixel_{p:04d}.png")
            if cfg.save_all_pixel_figures:      # one PNG per ocean pixel: several minutes
                (fig_dir / "02_pixels").mkdir(exist_ok=True)
                log.info("writing %d per-pixel figures ...", len(ocean_pixels))
                for p in ocean_pixels:
                    save(figures.pixel_evolution(int(p)), f"02_pixels/pixel_{p:04d}.png", dpi=100)

            for name, kw in {"03_section_at_passage": {}, "03b_section_at_passage_plus2d": dict(day_offset=2),
                             "03c_section_at_passage_anomaly": dict(anomaly=True)}.items():
                save(figures.passage_section(**kw), f"{name}.png")

        if any(v in sel for v in ("sst", "mld", "strat_index", "chl_integrated", "dcm_depth")):
            save(figures.diagnostics_hovmoller(), "04_hovmoller_diagnostics.png")
        if figures._hovmoller_variables():
            anom_max = figures.anomaly_scales()
            for z in cfg.hovmoller_depths_m:
                save(figures.depth_hovmoller(z), f"04b_hovmoller_{z:03.0f}m.png")
                save(figures.depth_hovmoller(z, anomaly=True, anom_max=anom_max), f"04c_hovmoller_anomaly_{z:03.0f}m.png")

    table = fig_dir / f"{cfg.stem}_influence_by_box.csv"
    influence_table(products.along).to_csv(table)
    written.append(table)
    return written

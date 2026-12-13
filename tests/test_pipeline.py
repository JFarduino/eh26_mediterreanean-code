"""The two workflow steps, offline: extraction on the analytic cubes, figures from products."""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from helpers import APOLLO, IANOS_5MIN, NOTEBOOK_RUN
from medicane_ocean import plots
from medicane_ocean.config import RunConfig
from medicane_ocean.diagnostics import influence_table
from medicane_ocean.io import load_products
from medicane_ocean.pipeline import run_extract, run_figures
from medicane_ocean.tracks import load_track, track_digest

MEASURED = {"temperature", "salinity", "density", "chlorophyll", "u_geo", "v_geo",
            "sss", "surface_density", "ugos", "vgos", "adt"}
DERIVED = {"speed_geo", "gos_speed", "N2", "mld", "n2_max", "n2_max_depth", "strat_index", "sst",
           "chl_surface", "dcm_depth", "dcm_chl", "chl_integrated"}


def test_extraction_writes_the_product_files(synthetic_ianos):
    assert sorted(p.name for p in synthetic_ianos.iterdir()) == [
        "ianos_alongtrack_profiles.nc", "ianos_level_maps.nc", "ianos_track_clean.csv", "ianos_track_pixels.csv",
        "med_water_mask.nc", "run_config.json"]


def test_along_track_dataset(synthetic_ianos):
    along = load_products(synthetic_ianos).along
    assert along.temperature.dims == ("time", "pixel", "box", "depth")
    # 14-18 September, 3 days before and 4 after; levels 3..100 m; the 856 pixels of the Ianos track
    assert dict(along.sizes) == {"time": 12, "pixel": 856, "box": 2, "depth": 98}
    assert (pd.Timestamp(along.time.values[0]), pd.Timestamp(along.time.values[-1])) == \
        (pd.Timestamp("2020-09-11"), pd.Timestamp("2020-09-22"))
    assert MEASURED | DERIVED | {"is_ocean"} <= set(along.data_vars)
    for coordinate in ("lon", "lat", "distance_km", "passage_time", "passage_day", "box_npix", "n_valid_neighbours"):
        assert coordinate in along.coords, coordinate
    assert along.sss.dims == ("time", "pixel", "box")
    assert list(along.box_npix.values) == [1, 9]
    assert along.distance_km.values[0] == 0 and np.all(np.diff(along.distance_km.values) > 0)
    assert "SYNTHETIC" in along.attrs["source_depth_resolved"]


def test_products_can_be_read_back_with_their_configuration(synthetic_ianos):
    products = load_products(synthetic_ianos)
    assert products.config.storm_name == "Ianos" and products.config.days_before == 3
    assert products.config.track_csv == str(IANOS_5MIN)
    assert len(products.track) == 1103 and list(products.track.columns) == ["time", "lon", "lat"]
    assert products.water_mask.dims == ("lat", "lon")
    assert products.along.is_ocean.dtype == bool


def test_maps_hold_every_measured_variable(synthetic_ianos):
    maps = load_products(synthetic_ianos).maps
    assert MEASURED <= set(maps.data_vars)
    assert list(maps.depth.values) == [3.0, 30.0]
    assert maps.temperature.dims == ("time", "lat", "lon", "depth") and maps.sizes["time"] == 12
    assert maps.sss.dims == ("time", "lat", "lon")


def test_known_storm_response_is_recovered(synthetic_ianos):
    """The analytic storm cools the surface, deepens the mixed layer, weakens the stratification
    and lifts the chlorophyll maximum. Passage day + 1 against the pre-storm mean must show each
    of them with the right sign and order of magnitude (about 1 degC at 3 m and 10-20 m of
    deepening at full forcing), which checks the time alignment and the depth conventions
    of the whole chain, not only of one function."""
    table = influence_table(load_products(synthetic_ianos).along)
    for npix in (1, 9):
        assert -1.2 < table.loc[npix, "Δ sst"] < -0.4
        assert 5 < table.loc[npix, "Δ mld"] < 38
        assert table.loc[npix, "Δ strat_index"] < 0
        assert -10 < table.loc[npix, "Δ dcm_depth"] < 0


def test_figures_step_needs_only_the_products(synthetic_ianos, tmp_path, monkeypatch):
    stamped = []
    monkeypatch.setattr(plots, "stamp_synthetic", stamped.append)
    written = run_figures(synthetic_ianos, tmp_path / "figures", {"fig_dpi": 50})
    names = sorted(p.name for p in written)
    # these products come from the analytic cubes: every figure must say so
    assert len(stamped) == len([n for n in names if n.endswith(".png")])
    assert names == sorted(p.name for p in (tmp_path / "figures").iterdir())
    assert all(p.stat().st_size > 0 for p in written)
    days = pd.date_range("2020-09-11", "2020-09-22")
    expected = (["00_track_pixels.png", "01_sections_per_day.pdf", "04_hovmoller_diagnostics.png",
                 "03_section_at_passage.png", "03b_section_at_passage_plus2d.png", "03c_section_at_passage_anomaly.png",
                 "ianos_influence_by_box.csv"]
                + [f"01_section_DAY{i:02d}_{d:%Y%m%d}.png" for i, d in enumerate(days, start=1)]
                + [f"{kind}_{z:03d}m.png" for kind in ("04b_hovmoller", "04c_hovmoller_anomaly") for z in (3, 30, 50, 100)])
    assert set(expected) <= set(names)
    assert len([n for n in names if n.startswith("02_pixel_")]) == 4


def test_only_synthetic_products_are_flagged(synthetic_ianos):
    assert load_products(synthetic_ianos).synthetic
    assert not load_products(NOTEBOOK_RUN).synthetic


def test_stamp_says_the_figure_is_not_observations():
    fig = plt.figure()
    plots.stamp_synthetic(fig)
    assert [t.get_text() for t in fig.texts] == ["SYNTHETIC TEST DATA - NOT OBSERVATIONS"]
    plt.close(fig)


def test_products_identify_their_track(synthetic_ianos):
    """The path of the track is only where it was at run time; the digest and the stored copy identify it."""
    products = load_products(synthetic_ianos)
    digest = track_digest(load_track(IANOS_5MIN))
    assert products.along.attrs["track_sha256"] == products.maps.attrs["track_sha256"] == digest
    assert track_digest(load_track(synthetic_ianos / "ianos_track_clean.csv")) == digest


def test_stored_track_is_the_input_even_when_it_is_smoothed(tmp_path):
    cfg = RunConfig(storm_name="Ianos", track_csv=str(IANOS_5MIN), smooth_track_minutes=60, days_before=0, days_after=0,
                    max_depth_m=10, avg_half_widths=[0], map_depths_m=[3], dask_num_workers=4)
    run_extract(cfg, tmp_path, synthetic=True, progress=False)
    # the stored copy is the track as given, so a later run from it smooths once, not twice
    assert track_digest(load_track(tmp_path / "ianos_track_clean.csv")) == track_digest(load_track(IANOS_5MIN))
    # the pixels follow the smoothed track: without its zigzags it crosses far fewer cells than the 856 of the input
    assert load_products(tmp_path).along.sizes["pixel"] < 500


def test_hourly_track_runs_through_the_extraction(tmp_path):
    cfg = RunConfig(storm_name="Apollo", track_csv=str(APOLLO), days_before=1, days_after=1, max_depth_m=30,
                    avg_half_widths=[0], map_depths_m=[3], dask_num_workers=4)
    run_extract(cfg, tmp_path, synthetic=True, progress=False)
    along = load_products(tmp_path).along
    # 24-31 October 2021, one day on each side
    assert (pd.Timestamp(along.time.values[0]), pd.Timestamp(along.time.values[-1])) == \
        (pd.Timestamp("2021-10-23"), pd.Timestamp("2021-11-01"))
    assert "track_pressure_min" in along.coords         # the hourly files carry the pressure
    assert along.temperature.sel(box=0).isel(time=0, depth=0).notnull().sum() == along.is_ocean.sum() > 0


def test_influence_table_of_the_notebook_products_is_reproduced():
    """From the NetCDF the notebook wrote, the package computes the table the notebook wrote."""
    reference = pd.read_csv(NOTEBOOK_RUN / "ianos_influence_by_box.csv", index_col=0)
    table = influence_table(load_products(NOTEBOOK_RUN).along)
    pd.testing.assert_frame_equal(table, reference, check_names=False)

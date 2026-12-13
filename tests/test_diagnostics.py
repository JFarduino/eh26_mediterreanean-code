import numpy as np
import pandas as pd
import pytest
import xarray as xr

from medicane_ocean.config import RunConfig
from medicane_ocean.diagnostics import add_derived, at_passage, influence_table, mixed_layer_depth, pre_storm_mean

CFG = RunConfig()
DEPTH = np.arange(3.0, 151.0)       # the 1 m levels of the 4DMED-Sea cube


def profile(values, depth=DEPTH) -> xr.DataArray:
    return xr.DataArray(np.asarray(values, dtype="float64"), dims="depth", coords={"depth": depth})


# ------------------------------------------------------------------ mixed-layer depth
def test_mld_of_a_two_layer_profile():
    # homogeneous down to 30 m, then +0.01 kg m-3 per metre: the 0.03 threshold is reached at 33 m
    rho = profile(1028.0 + 0.01 * np.clip(DEPTH - 30, 0, None))
    assert float(mixed_layer_depth(rho, ref=10.0, thr=0.03)) == pytest.approx(33.0, abs=1e-3)


def test_mld_is_interpolated_between_levels():
    # linear stratification, 0.002 kg m-3 per metre, on levels 5 m apart that miss both the 10 m
    # reference and the answer: rho(z) - rho(10 m) = 0.03 at exactly 25 m
    depth = np.arange(3.0, 150.0, 5.0)
    rho = profile(1027.0 + 0.002 * depth, depth)
    assert float(mixed_layer_depth(rho, ref=10.0, thr=0.03)) == pytest.approx(25.0, abs=1e-3)


def test_mld_is_missing_when_the_threshold_is_never_reached():
    assert np.isnan(float(mixed_layer_depth(profile(np.full(DEPTH.size, 1028.0)))))


def test_mld_is_missing_over_land():
    assert np.isnan(float(mixed_layer_depth(profile(np.full(DEPTH.size, np.nan)))))


def test_mld_keeps_the_other_dimensions():
    deep, shallow = 1028.0 + 0.01 * np.clip(DEPTH - 60, 0, None), 1028.0 + 0.01 * np.clip(DEPTH - 20, 0, None)
    rho = xr.DataArray(np.stack([deep, shallow]), dims=("pixel", "depth"), coords={"pixel": [0, 1], "depth": DEPTH})
    mld = mixed_layer_depth(rho)
    assert mld.dims == ("pixel",)
    np.testing.assert_allclose(mld, [63.0, 23.0], atol=1e-3)


# ------------------------------------------------------------------ derived variables
def test_derived_variables_of_a_known_profile():
    density = 1028.0 + 0.01 * np.clip(DEPTH - 30, 0, None)
    chlorophyll = 0.05 + 0.3 * np.exp(-((DEPTH - 80) / 15) ** 2)        # deep maximum at 80 m
    ds = xr.Dataset({"density": profile(density), "temperature": profile(25 - 0.05 * DEPTH),
                     "chlorophyll": profile(chlorophyll), "u_geo": profile(np.full(DEPTH.size, 0.3)),
                     "v_geo": profile(np.full(DEPTH.size, 0.4))})
    out = add_derived(ds, CFG)

    assert float(out.sst) == pytest.approx(25 - 0.05 * 3)                # shallowest level, 3 m
    assert float(out.mld) == pytest.approx(33.0, abs=1e-3)
    assert float(out.strat_index) == pytest.approx(0.01 * (100 - 30))    # rho(100 m) - rho(3 m)
    np.testing.assert_allclose(out.speed_geo, 0.5)
    # N2 = g / rho0 * d(rho)/dz: zero in the mixed layer, constant below
    assert float(out.N2.sel(depth=20)) == pytest.approx(0.0, abs=1e-12)
    assert float(out.N2.sel(depth=100)) == pytest.approx(9.81 / 1025.0 * 0.01, rel=1e-4)
    assert float(out.n2_max) == pytest.approx(9.81 / 1025.0 * 0.01, rel=1e-4)
    assert float(out.dcm_depth) == 80.0
    assert float(out.dcm_chl) == pytest.approx(0.35)
    assert float(out.chl_surface) == pytest.approx(chlorophyll[0])
    assert float(out.chl_integrated) == pytest.approx(np.trapezoid(chlorophyll, DEPTH))


def test_derived_variables_are_missing_over_land():
    nan = profile(np.full(DEPTH.size, np.nan))
    out = add_derived(xr.Dataset({"density": nan, "chlorophyll": nan, "temperature": nan}), CFG)
    for name in ("mld", "n2_max_depth", "dcm_depth", "chl_integrated", "sst"):
        assert np.isnan(float(out[name])), name


def test_only_the_available_variables_are_derived():
    out = add_derived(xr.Dataset({"temperature": profile(25 - 0.05 * DEPTH)}), CFG)
    assert set(out.data_vars) == {"temperature", "sst"}


# ------------------------------------------------------------------ storm-relative views
def storm_dataset() -> xr.Dataset:
    """Five days, two pixels. The storm passes pixel 0 on day 3 and pixel 1 on day 1."""
    time = pd.date_range("2020-09-10", periods=5)
    sst = np.array([[20.0, 30.0], [21.0, 31.0], [22.0, 32.0], [23.0, 33.0], [24.0, 34.0]])
    return xr.Dataset({"sst": (("time", "pixel"), sst)},
                      coords={"time": time, "pixel": [0, 1], "passage_day": ("pixel", [time[2], time[0]])})


def test_at_passage_takes_each_pixel_on_its_own_day():
    ds = storm_dataset()
    on_day, target = at_passage(ds)
    np.testing.assert_array_equal(on_day.sst, [22.0, 30.0])
    assert list(target) == [pd.Timestamp("2020-09-12"), pd.Timestamp("2020-09-10")]
    np.testing.assert_array_equal(at_passage(ds, day_offset=1)[0].sst, [23.0, 31.0])


def test_at_passage_is_missing_outside_the_window():
    np.testing.assert_array_equal(at_passage(storm_dataset(), day_offset=3)[0].sst, [np.nan, 33.0])


def test_pre_storm_mean_uses_only_the_days_before_the_passage():
    mean = pre_storm_mean(storm_dataset())
    assert float(mean.sst[0]) == 20.5               # days 1 and 2
    assert np.isnan(float(mean.sst[1]))             # the storm passed on the first day: no day before


def test_influence_table_measures_the_change_one_day_after_the_passage():
    time = pd.date_range("2020-09-10", periods=6)
    # 20 degC before the passage (day 3), 18 degC from the day after it, for both averaging boxes
    sst = np.where(np.arange(6) >= 3, 18.0, 20.0)[:, None, None] * np.ones((6, 4, 2))
    along = xr.Dataset({"sst": (("time", "pixel", "box"), sst)},
                       coords={"time": time, "pixel": np.arange(4), "box": [0, 1], "box_npix": ("box", [1, 9]),
                               "passage_day": ("pixel", [time[2]] * 4)})
    table = influence_table(along)
    assert list(table.index) == [1, 9]
    assert list(table["Δ sst"]) == [-2.0, -2.0]

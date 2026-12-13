"""Extraction on a tiny cube whose every value is known."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from medicane_ocean.config import RunConfig
from medicane_ocean.cubes import Cubes
from medicane_ocean.errors import DomainError
from medicane_ocean.extract import extract_along_track, stencil_offsets
from medicane_ocean.grid import passage_day, track_to_pixels

LON = 10.0 + 0.1 * np.arange(8)
LAT = 30.0 + 0.1 * np.arange(6)
DEPTH = np.array([3.0, 10.0, 50.0, 200.0])
DAYS = pd.date_range("2020-09-10", periods=4)
# map margin: half a cell, which rounds up to one cell on every side
CFG = RunConfig(avg_half_widths=[0, 1], map_depths_m=[3, 50], map_margin_deg=0.05, max_depth_m=150)


def make_cubes(field: np.ndarray, surface_days=DAYS) -> Cubes:
    """Lazy cubes around ``field`` (time, lat, lon, depth); the surface cube repeats its top level."""
    bio = xr.Dataset({"TEMP3D": (("time", "lat", "lon", "depth"), field)},
                     coords={"time": DAYS, "lat": LAT, "lon": LON, "depth": DEPTH}).chunk({"time": 2, "lat": 3, "lon": 4})
    top = field[np.isin(DAYS, surface_days), :, :, 0]
    surface = xr.Dataset({"sos": (("time", "lat", "lon"), top)},
                         coords={"time": surface_days, "lat": LAT, "lon": LON}).chunk({"time": 1})
    return Cubes(bio, surface, None, {"TEMP3D": "temperature"}, {"sos": "sss"})


def make_pixels(*cells) -> pd.DataFrame:
    """Track pixels at the given (lon index, lat index) cells, one hour apart."""
    track = pd.DataFrame({"time": pd.date_range("2020-09-11 06:00", periods=len(cells), freq="1h"),
                          "lon": [LON[i] for i, _ in cells], "lat": [LAT[j] for _, j in cells]})
    pixels = track_to_pixels(track, LON, LAT)
    pixels["passage_day"] = passage_day(pixels.passage_time)
    return pixels


@pytest.fixture
def field():
    return np.random.default_rng(0).uniform(10, 30, size=(len(DAYS), len(LAT), len(LON), len(DEPTH))).astype("float32")


def test_stencil_offsets():
    assert len(stencil_offsets(0)) == 1
    assert len(stencil_offsets(1)) == 9 and len(stencil_offsets(2)) == 25
    assert len(stencil_offsets(1, "disk")) == 5         # the centre and its four direct neighbours
    assert stencil_offsets(1).tolist()[4] == [0, 0]


def test_profiles_are_the_cube_values_at_the_track_pixels(field):
    pixels = make_pixels((2, 2), (3, 2), (4, 3))
    along, _ = extract_along_track(make_cubes(field), pixels, DAYS, CFG, progress=False)

    assert along.temperature.dims == ("time", "pixel", "box", "depth")
    assert dict(along.sizes) == {"time": 4, "pixel": len(pixels), "box": 2, "depth": 3}     # 200 m is below max_depth
    assert list(along.box_npix.values) == [1, 9]
    for p, (i, j) in enumerate(zip(pixels.lon_idx, pixels.lat_idx)):
        np.testing.assert_array_equal(along.temperature.sel(box=0).isel(pixel=p), field[:, j, i, :3])
        expected = field[:, j - 1:j + 2, i - 1:i + 2, :3].mean(axis=(1, 2))
        np.testing.assert_allclose(along.temperature.sel(box=1).isel(pixel=p), expected, rtol=1e-6)
    np.testing.assert_array_equal(along.sss.sel(box=0).isel(pixel=0), field[:, 2, 2, 0])
    np.testing.assert_allclose(along.lon, LON[pixels.lon_idx])
    assert along.is_ocean.all()


def test_box_average_ignores_missing_neighbours(field):
    field[:, 1, 1, :] = np.nan                           # one land cell next to the pixel at (2, 2)
    along, _ = extract_along_track(make_cubes(field), make_pixels((2, 2), (3, 2)), DAYS, CFG, progress=False)
    expected = np.nanmean(field[:, 1:4, 1:4, :3], axis=(1, 2))
    np.testing.assert_allclose(along.temperature.sel(box=1).isel(pixel=0), expected, rtol=1e-6)
    assert list(along.n_valid_neighbours.sel(box=1).values) == [8, 9]
    assert along.is_ocean.all()                          # the pixels themselves have data


def test_land_pixels_are_flagged_and_can_be_dropped(field):
    field[:, 2, 3, :] = np.nan                           # the second pixel is on land
    pixels = make_pixels((2, 2), (3, 2), (4, 2))
    along, _ = extract_along_track(make_cubes(field), pixels, DAYS, CFG, progress=False)
    assert list(along.is_ocean.values) == [True, False, True]
    assert along.temperature.sel(box=0).isel(pixel=1).isnull().all()

    dropped, _ = extract_along_track(make_cubes(field), pixels, DAYS, replace(CFG, drop_land_pixels=True),
                                     progress=False)
    assert list(dropped.pixel.values) == [0, 2]


def test_a_track_with_no_ocean_data_is_rejected(field):
    field[:] = np.nan
    with pytest.raises(DomainError, match="no track pixel has ocean data"):
        extract_along_track(make_cubes(field), make_pixels((2, 2), (3, 2)), DAYS, CFG, progress=False)


def test_boxes_at_the_grid_edge_repeat_the_border_cells(field):
    along, _ = extract_along_track(make_cubes(field), make_pixels((0, 0), (1, 0)), DAYS, CFG, progress=False)
    rows, cols = np.clip([-1, 0, 1], 0, None), np.clip([-1, 0, 1], 0, None)      # -> 0, 0, 1
    expected = field[:, rows][:, :, cols][..., :3].mean(axis=(1, 2))
    np.testing.assert_allclose(along.temperature.sel(box=1).isel(pixel=0), expected, rtol=1e-6)


def test_surface_days_missing_from_the_store_are_left_empty(field):
    along, _ = extract_along_track(make_cubes(field, surface_days=DAYS[:3]), make_pixels((2, 2), (3, 2)), DAYS, CFG,
                                   progress=False)
    assert along.sss.sel(box=0).isel(pixel=0).isnull().values.tolist() == [False, False, False, True]
    assert along.temperature.notnull().all()


def test_a_run_without_any_surface_variable(field):
    """Selecting no variable of the surface store leaves a dataset without a time axis."""
    full = make_cubes(field)
    cubes = Cubes(full.bio, full.surface[[]], None, full.bio_vars, {})
    assert "time" not in cubes.surface.coords
    along, maps = extract_along_track(cubes, make_pixels((2, 2), (3, 2)), DAYS, CFG, progress=False)
    assert set(along.data_vars) == {"temperature", "is_ocean"}
    assert set(maps.data_vars) == {"temperature"}
    np.testing.assert_array_equal(along.temperature.sel(box=0).isel(pixel=0), field[:, 2, 2, :3])


def test_maps_cover_the_track_region_at_the_chosen_depths(field):
    pixels = make_pixels((3, 2), (4, 3))
    _, maps = extract_along_track(make_cubes(field), pixels, DAYS, CFG, progress=False)
    assert set(maps.data_vars) == {"temperature", "sss"}
    assert list(maps.depth.values) == [3.0, 50.0]
    # bounding box of the track plus a margin of one cell on every side
    np.testing.assert_allclose(maps.lon, LON[2:6])
    np.testing.assert_allclose(maps.lat, LAT[1:5])
    np.testing.assert_array_equal(maps.temperature.sel(depth=50.0), field[:, 1:5, 2:6, 2])
    assert maps.temperature.dtype == "float32"

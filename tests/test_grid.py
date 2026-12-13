import numpy as np
import pandas as pd
import pytest

from helpers import CUBE_DAYS, HELIOS, IANOS_5MIN, IANOS_HOURLY, NOTEBOOK_RUN
from medicane_ocean.errors import CoverageError, DomainError
from medicane_ocean.grid import analysis_window, haversine_km, passage_day, track_to_pixels
from medicane_ocean.testing.synthetic import LAT, LON      # the 1/24 deg grid of the real cubes
from medicane_ocean.tracks import load_track

T0 = pd.Timestamp("2020-09-15 00:00")


def track_through(*cells, step="1h") -> pd.DataFrame:
    """A track visiting the centres of the given (lon index, lat index) cells, one per time step."""
    return pd.DataFrame({"time": pd.date_range(T0, periods=len(cells), freq=step),
                         "lon": [float(LON[i]) for i, _ in cells],
                         "lat": [float(LAT[j]) for _, j in cells]})


def test_one_degree_of_latitude():
    assert haversine_km(10.0, 35.0, 10.0, 36.0) == pytest.approx(111.19, abs=0.01)


def test_ianos_pixels_match_the_notebook_run():
    reference = pd.read_csv(NOTEBOOK_RUN / "ianos_track_pixels.csv")
    pixels = track_to_pixels(load_track(IANOS_5MIN), LON, LAT, fraction=0.25)
    pixels["passage_day"] = passage_day(pixels.passage_time)

    assert len(pixels) == len(reference) == 856
    for column in ("lon_idx", "lat_idx", "n_track_points"):
        np.testing.assert_array_equal(pixels[column], reference[column])
    for column in ("time_in", "time_out", "passage_time", "passage_day"):
        np.testing.assert_array_equal(pixels[column].values.astype("datetime64[ns]"),
                                      pd.to_datetime(reference[column]).values.astype("datetime64[ns]"))
    np.testing.assert_allclose(pixels.lat, reference.lat, atol=1e-5)
    np.testing.assert_allclose(pixels.lon, reference.lon, atol=1e-5)
    np.testing.assert_allclose(pixels.distance_km, reference.distance_km, atol=0.01)


def test_every_crossed_cell_becomes_one_pixel_in_order():
    # two positions 12 cells apart on a parallel: the 11 cells in between must not be skipped
    pixels = track_to_pixels(track_through((200, 100), (212, 100)), LON, LAT)
    assert list(pixels.lon_idx) == list(range(200, 213))
    assert (pixels.lat_idx == 100).all()
    assert pixels.passage_time.is_monotonic_increasing
    cell_km = haversine_km(LON[200], LAT[100], LON[201], LAT[100])
    np.testing.assert_allclose(pixels.distance_km, cell_km * np.arange(13), rtol=1e-4)
    assert pixels.time_in.iloc[0] == T0 and pixels.time_out.iloc[-1] == T0 + pd.Timedelta(hours=1)


def test_a_cell_visited_twice_appears_twice():
    pixels = track_to_pixels(track_through((200, 100), (201, 100), (200, 100)), LON, LAT)
    assert list(pixels.lon_idx) == [200, 201, 200]
    assert pixels.distance_km.iloc[-1] == pytest.approx(2 * pixels.distance_km.iloc[1])


def test_minimum_pressure_in_each_cell_is_kept():
    track = track_through((200, 100), (200, 100), (201, 100)).assign(pressure=[1000.0, 990.0, 995.0])
    pixels = track_to_pixels(track, LON, LAT)
    assert pixels.pressure_min.iloc[0] == 990.0


def test_points_outside_the_grid_are_ignored(caplog):
    track = load_track(IANOS_HOURLY)            # starts at 28.5 N, south of the grid (30.27 N)
    assert track.lat.min() < LAT[0]
    pixels = track_to_pixels(track, LON, LAT)
    assert pixels.lat_idx.between(0, len(LAT) - 1).all() and pixels.lon_idx.between(0, len(LON) - 1).all()
    assert "fall outside the cube and are ignored" in caplog.text


def test_a_track_that_never_enters_the_grid_is_rejected():
    atlantic = pd.DataFrame({"time": pd.date_range(T0, periods=2, freq="1h"), "lon": [-60.0, -60.5], "lat": [10.0, 10.5]})
    with pytest.raises(DomainError, match="never enters the datacube grid"):
        track_to_pixels(atlantic, LON, LAT)


def test_passing_day_rules():
    t = pd.Series(pd.to_datetime(["2020-09-16 23:50", "2020-09-17 08:00"]))
    day = pd.Timestamp
    assert list(passage_day(t, "calendar_day")) == [day("2020-09-16"), day("2020-09-17")]
    assert list(passage_day(t, "nearest")) == [day("2020-09-17"), day("2020-09-17")]
    assert list(passage_day(t, "next_day")) == [day("2020-09-17"), day("2020-09-18")]
    with pytest.raises(ValueError):
        passage_day(t, "yesterday")


def test_analysis_window_of_ianos():
    days = analysis_window(load_track(IANOS_5MIN), CUBE_DAYS, days_before=5, days_after=7)
    assert len(days) == 17
    assert (days[0], days[-1]) == (pd.Timestamp("2020-09-09"), pd.Timestamp("2020-09-25"))


def test_window_truncated_at_the_end_of_the_cube(caplog):
    late = pd.DataFrame({"time": pd.to_datetime(["2022-07-28 06:00", "2022-07-30 18:00"]),
                         "lon": [15.0, 16.0], "lat": [35.0, 35.5]})
    days = analysis_window(late, CUBE_DAYS, days_before=5, days_after=7)
    assert (days[0], days[-1]) == (pd.Timestamp("2022-07-23"), pd.Timestamp("2022-08-01"))
    assert "truncated by the cube coverage" in caplog.text


def test_helios_is_outside_the_cube_coverage():
    with pytest.raises(CoverageError, match=r"2023-02-08 \.\. 2023-02-11 is outside .* 2016-01-01 \.\. 2022-08-01"):
        analysis_window(load_track(HELIOS), CUBE_DAYS, days_before=5, days_after=7)


def test_a_storm_just_after_the_coverage_is_rejected_even_if_its_window_overlaps():
    # the days before the storm are in the cube, the storm itself is not: nothing to analyse
    after = pd.DataFrame({"time": pd.to_datetime(["2022-08-03 00:00", "2022-08-05 00:00"]),
                          "lon": [15.0, 16.0], "lat": [35.0, 35.5]})
    with pytest.raises(CoverageError):
        analysis_window(after, CUBE_DAYS, days_before=5, days_after=7)

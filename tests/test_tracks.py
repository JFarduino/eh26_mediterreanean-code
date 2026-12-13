import pandas as pd
import pytest

from helpers import APOLLO, IANOS_5MIN
from medicane_ocean.errors import TrackError
from medicane_ocean.grid import haversine_km
from medicane_ocean.tracks import load_track, smooth_track, track_digest


def path_length_km(track) -> float:
    lon, lat = track.lon.values, track.lat.values
    return float(haversine_km(lon[:-1], lat[:-1], lon[1:], lat[1:]).sum())


def test_five_minute_format():
    track = load_track(IANOS_5MIN)
    assert list(track.columns) == ["time", "lon", "lat"]
    assert len(track) == 1103
    assert track.time.iloc[0] == pd.Timestamp("2020-09-14 23:50")
    assert track.time.iloc[-1] == pd.Timestamp("2020-09-18 19:40")
    assert track.time.dt.tz is None
    assert (track.time.diff().dropna() == pd.Timedelta(minutes=5)).all()
    assert (track.lon.iloc[0], track.lat.iloc[0]) == (16.4, 32.4)


def test_hourly_format():
    track = load_track(APOLLO)
    assert list(track.columns) == ["time", "lon", "lat", "pressure"]
    assert len(track) == 174
    first = track.iloc[0]
    assert first.time == pd.Timestamp("2021-10-24 16:00")           # written 2021102416 in the file
    assert (first.lon, first.lat) == (14.0, 34.5)                   # the file lists pres, lon, lat
    assert first.pressure == pytest.approx(1012.655, abs=1e-3)
    assert track.time.iloc[-1] == pd.Timestamp("2021-10-31 21:00")


def test_both_formats_give_the_same_track(tmp_path):
    (tmp_path / "iso.csv").write_text("datetime_utc,longitude,latitude,pressure\n"
                                      "2021-10-24T16:00:00Z,14.0,34.5,1012.5\n"
                                      "2021-10-24T17:00:00Z,14.25,36.0,1011.5\n")
    (tmp_path / "compact.csv").write_text("time,pres,lon,lat\n"
                                          "2021102416,1012.5,14.0,34.5\n"
                                          "2021102417,1011.5,14.25,36.0\n")
    pd.testing.assert_frame_equal(load_track(tmp_path / "iso.csv"), load_track(tmp_path / "compact.csv"))


def test_rows_are_sorted_and_bad_ones_dropped(tmp_path):
    f = tmp_path / "track.csv"
    f.write_text("datetime_utc,longitude,latitude\n"
                 "2020-09-15T02:00:00Z,17.0,33.0\n"
                 "2020-09-15T00:00:00Z,16.0,32.0\n"
                 "2020-09-15T01:00:00Z,,32.5\n"             # no longitude
                 "2020-09-15T02:00:00Z,17.5,33.5\n"         # same time as the first row
                 "not a date,18.0,34.0\n")
    track = load_track(f)
    assert list(track.time) == [pd.Timestamp("2020-09-15 00:00"), pd.Timestamp("2020-09-15 02:00")]
    assert list(track.lon) == [16.0, 17.0]                  # of the duplicated times, the first row wins


def test_longitudes_above_180_are_wrapped(tmp_path):
    f = tmp_path / "track.csv"
    f.write_text("time,pres,lon,lat\n2020091500,1000,355.0,36.0\n2020091501,1000,1.0,36.5\n")
    assert list(load_track(f).lon) == [-5.0, 1.0]


@pytest.mark.parametrize("content, message", [
    ("", "cannot read"),
    ("a,b,c\n1,2,3\n", "no time column"),
    ("time,lon\n2020091500,10\n2020091501,11\n", "no latitude column"),
    ("datetime_utc,longitude,latitude\n2020-09-15T00:00:00Z,16.4,32.4\n", "at least 2"),
    ("datetime_utc,longitude,latitude\n2020-09-15T00:00:00Z,16.4,95\n2020-09-15T01:00:00Z,16.4,96\n", "out of range"),
])
def test_unusable_files_are_rejected(tmp_path, content, message):
    f = tmp_path / "track.csv"
    f.write_text(content)
    with pytest.raises(TrackError, match=message):
        load_track(f)


def test_missing_file_is_rejected(tmp_path):
    with pytest.raises(TrackError, match="cannot read"):
        load_track(tmp_path / "nowhere.csv")


def test_smoothing_removes_the_detection_jitter():
    track = load_track(IANOS_5MIN)
    smooth = smooth_track(track, 60)
    assert list(smooth.time) == list(track.time)
    # The 5-minute positions zigzag at the detection resolution: 3187 km of path for a storm
    # that ends 749 km from where it started. An hourly running mean removes most of it.
    assert path_length_km(track) == pytest.approx(3187, abs=1)
    assert path_length_km(smooth) < 0.45 * path_length_km(track)
    # ... without moving the storm: no position shifts by more than a few grid cells
    shift = haversine_km(track.lon.values, track.lat.values, smooth.lon.values, smooth.lat.values)
    assert shift.max() < 15


def test_smoothing_is_off_by_default():
    track = load_track(IANOS_5MIN)
    assert smooth_track(track, 0) is track


def test_digest_identifies_the_positions_not_the_file(tmp_path):
    rows = "2021-10-24T16:00:00Z,14.0,34.5,1012.5\n2021-10-24T17:00:00Z,14.25,36.0,1011.5\n"
    (tmp_path / "iso.csv").write_text("datetime_utc,longitude,latitude,pressure\n" + rows)
    (tmp_path / "windows.csv").write_bytes(("datetime_utc,longitude,latitude,pressure\n" + rows).replace("\n", "\r\n").encode())
    (tmp_path / "compact.csv").write_text("time,pres,lon,lat\n2021102416,1012.5,14.0,34.5\n2021102417,1011.5,14.25,36.0\n")
    (tmp_path / "moved.csv").write_text("time,pres,lon,lat\n2021102416,1012.5,14.0,34.5\n2021102417,1011.5,14.5,36.0\n")
    digest = {name: track_digest(load_track(tmp_path / f"{name}.csv")) for name in ("iso", "windows", "compact", "moved")}
    assert digest["iso"] == digest["windows"] == digest["compact"]      # layout and line endings do not matter
    assert digest["moved"] != digest["iso"]                             # one position differs
    assert len(digest["iso"]) == 64

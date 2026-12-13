"""Tests against the real EarthCODE datacubes. They need network access and download a
few hundred megabytes, so they only run on request:

    python -m pytest -m network

Each extraction is restricted to temperature to keep the download small; the full
six-variable runs are the CWL jobs in ``cwl/jobs``.
"""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from helpers import APOLLO, CUBE_DAYS, HELIOS, IANOS_5MIN, NOTEBOOK_RUN
from medicane_ocean.cli import main
from medicane_ocean.config import BIO_CUBE_URL, RunConfig
from medicane_ocean.cubes import open_cube
from medicane_ocean.io import load_products
from medicane_ocean.pipeline import run_extract

pytestmark = pytest.mark.network

TEMPERATURE_ONLY = dict(bio_variables={"TEMP3D": "temperature"}, surface_variables={}, optional_surface_prefixes=())


def test_real_cube_is_read_chunk_by_chunk():
    cube = open_cube(BIO_CUBE_URL, "0")
    assert dict(cube.sizes) == {"time": 2405, "lat": 378, "lon": 1012, "depth": 148}
    assert cube.TEMP3D.data.chunksize == (7, 63, 92, 25)        # the stored chunks, not the (28, 126, 184, 50) shards
    assert list(pd.DatetimeIndex(cube.time.values)) == list(CUBE_DAYS)
    assert (float(cube.depth[0]), float(cube.depth[-1])) == (3.0, 150.0)


@pytest.fixture(scope="module")
def ianos_temperature(tmp_path_factory):
    out = tmp_path_factory.mktemp("ianos_real")
    cfg = replace(RunConfig.read(NOTEBOOK_RUN), track_csv=str(IANOS_5MIN), **TEMPERATURE_ONLY)
    run_extract(cfg, out, progress=False)
    return load_products(out)


def test_ianos_profiles_match_the_notebook_run(ianos_temperature):
    reference, new = load_products(NOTEBOOK_RUN).along, ianos_temperature.along
    assert dict(new.sizes) == dict(reference.sizes)
    np.testing.assert_array_equal(new.passage_day, reference.passage_day)
    np.testing.assert_array_equal(new.is_ocean, reference.is_ocean)
    np.testing.assert_allclose(new.temperature, reference.temperature, rtol=1e-6)
    np.testing.assert_allclose(new.sst, reference.sst, rtol=1e-6)


def test_ianos_maps_match_the_notebook_run(ianos_temperature):
    reference, new = load_products(NOTEBOOK_RUN).maps, ianos_temperature.maps
    np.testing.assert_allclose(new.lon, reference.lon)
    np.testing.assert_allclose(new.lat, reference.lat)
    np.testing.assert_allclose(new.temperature, reference.temperature, rtol=1e-6)


def test_apollo_hourly_track_on_the_real_cube(tmp_path):
    cfg = RunConfig(storm_name="Apollo", track_csv=str(APOLLO), days_before=1, days_after=1,
                    avg_half_widths=[0], map_depths_m=[3], **TEMPERATURE_ONLY)
    run_extract(cfg, tmp_path, progress=False)
    along = load_products(tmp_path).along
    assert (pd.Timestamp(along.time.values[0]), pd.Timestamp(along.time.values[-1])) == \
        (pd.Timestamp("2021-10-23"), pd.Timestamp("2021-11-01"))
    assert along.is_ocean.mean() > 0.5
    sst = along.sst.sel(box=0).where(along.is_ocean)
    assert 17 < float(sst.min()) and float(sst.max()) < 27      # central Mediterranean, late October


def test_helios_fails_cleanly_outside_the_coverage(tmp_path, caplog):
    out = tmp_path / "helios"
    assert main(["extract", "--track", str(HELIOS), "--no-progress", "--out", str(out)]) == 4
    assert "is outside the datacube time coverage 2016-01-01 .. 2022-08-01" in caplog.text
    assert not out.exists()

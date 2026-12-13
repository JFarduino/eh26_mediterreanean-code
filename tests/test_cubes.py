import aiohttp
import numpy as np
import pandas as pd
import pytest
import xarray as xr
import zarr
from zarr.storage import MemoryStore, WrapperStore

from medicane_ocean import cubes
from medicane_ocean.config import RunConfig
from medicane_ocean.errors import MedicaneError, RemoteAccessError


# ------------------------------------------------------------------ conventions
def raw_cube() -> xr.Dataset:
    """A cube with the conventions of 4dmed-bp.zarr: negative depths, noon timestamps."""
    data = np.arange(2 * 3 * 4 * 3, dtype="float32").reshape(2, 3, 4, 3)
    return xr.Dataset({"TEMP3D": (("time", "latitude", "longitude", "depth"), data)},
                      coords={"time": pd.to_datetime(["2020-09-15 12:00", "2020-09-16 12:00"]),
                              "latitude": [36.0, 35.0, 34.0], "longitude": [15.0, 16.0, 17.0, 18.0],
                              "depth": [-3.0, -4.0, -5.0]})


def test_standardise_cube_harmonises_the_conventions():
    raw = raw_cube()
    ds = cubes.standardise_cube(raw)
    assert set(ds.TEMP3D.dims) == {"time", "lat", "lon", "depth"}
    assert list(ds.lat.values) == [34.0, 35.0, 36.0]                    # ascending
    assert list(ds.depth.values) == [3.0, 4.0, 5.0]                     # positive down, ascending
    assert list(ds.time.values) == list(pd.to_datetime(["2020-09-15", "2020-09-16"]).values)
    # the values moved with their coordinates
    assert float(ds.TEMP3D.sel(lat=36.0, lon=15.0, depth=3.0).isel(time=0)) == float(raw.TEMP3D[0, 0, 0, 0])
    assert float(ds.TEMP3D.sel(lat=34.0, lon=18.0, depth=5.0).isel(time=1)) == float(raw.TEMP3D[1, 2, 3, 2])


# ------------------------------------------------------------------ variable selection
def cube_pair():
    bio = cubes.standardise_cube(raw_cube())
    top = bio.TEMP3D.isel(depth=0, drop=True)
    surface = xr.Dataset({"sos": top, "mld_model": top, "mld_profile": bio.TEMP3D, "other": top,
                          "water_mask": top.isel(time=0, drop=True).notnull()})
    return bio, surface


def test_select_variables_keeps_what_the_stores_hold(caplog):
    bio, surface = cube_pair()
    selected = cubes.select_variables(bio, surface, RunConfig())
    assert selected.bio_vars == {"TEMP3D": "temperature"}
    # 'sos' is configured; 'mld_model' matches an optional prefix; 'mld_profile' is not a surface field
    assert selected.surf_vars == {"sos": "sss", "mld_model": "mld_model"}
    assert set(selected.surface.data_vars) == {"sos", "mld_model"}
    assert selected.water_mask is not None and selected.water_mask.dims == ("lat", "lon")
    assert "SAL3D" in caplog.text and "not found" in caplog.text
    assert list(selected.days) == list(pd.to_datetime(["2020-09-15", "2020-09-16"]))


def test_cubes_on_different_grids_are_rejected():
    bio, surface = cube_pair()
    with pytest.raises(MedicaneError, match="not on the same grid"):
        cubes.select_variables(bio, surface.isel(lon=slice(0, 3)), RunConfig())
    with pytest.raises(MedicaneError, match="not on the same grid"):
        cubes.select_variables(bio, surface.assign_coords(lon=surface.lon + 0.5), RunConfig())


def test_a_cube_without_any_configured_variable_is_rejected():
    bio, surface = cube_pair()
    with pytest.raises(MedicaneError, match="none of the depth-resolved variables"):
        cubes.select_variables(bio.rename(TEMP3D="something_else"), surface, RunConfig())


# ------------------------------------------------------------------ opening stores
def test_dask_chunks_follow_the_stored_chunks_not_the_shards(tmp_path):
    """The real stores are sharded; reading shard by shard would download 32 chunks for one."""
    store = tmp_path / "cube.zarr"
    raw = xr.Dataset({"TEMP3D": (("time", "lat", "lon"), np.random.default_rng(1).random((8, 8, 8), dtype="float32"))},
                     coords={"time": pd.date_range("2020-09-10", periods=8), "lat": np.arange(8.0), "lon": np.arange(8.0)})
    raw.to_zarr(store, group="0", zarr_format=3, consolidated=True,
                encoding={"TEMP3D": {"chunks": (2, 2, 2), "shards": (8, 4, 4)}})

    ds = cubes.open_cube(str(store), "0")
    assert ds.TEMP3D.data.chunksize == (2, 2, 2)
    np.testing.assert_array_equal(ds.TEMP3D.values, raw.TEMP3D.values)


def test_missing_store_and_missing_group_are_remote_access_errors(tmp_path):
    with pytest.raises(RemoteAccessError, match="cannot open"):
        cubes.open_cube(str(tmp_path / "nothing.zarr"), "0")
    store = tmp_path / "cube.zarr"
    xr.Dataset({"v": ("x", [1.0, 2.0])}).to_zarr(store, group="0", zarr_format=3, consolidated=True)
    with pytest.raises(RemoteAccessError, match="group '9'"):
        cubes.open_cube(str(store), "9")


# ------------------------------------------------------------------ retries
def dropping_store(store, drops: int):
    """``store`` behind a server that closes the connection on the first ``drops`` chunk reads.

    Returns the store and the counter of drops still to come. (zarr rebuilds wrapper stores
    from their class alone, so the counter cannot live on the instance.)
    """
    left = {"drops": drops}

    class DroppingStore(WrapperStore):
        async def get(self, key, prototype, byte_range=None):
            if key.startswith("c/") and left["drops"] > 0:
                left["drops"] -= 1
                raise aiohttp.ServerDisconnectedError()
            return await self._store.get(key, prototype, byte_range)

    return DroppingStore(store), left


@pytest.fixture
def stored_array(monkeypatch):
    monkeypatch.setattr(cubes, "FIRST_RETRY_DELAY_S", 0.001)
    memory = MemoryStore()
    values = np.arange(16, dtype="float32").reshape(4, 4)
    zarr.create_array(memory, shape=(4, 4), chunks=(2, 2), dtype="float32")[:] = values
    return memory, values


def test_reads_cut_by_the_network_are_tried_again(stored_array, caplog):
    memory, values = stored_array
    flaky, left = dropping_store(memory, drops=3)
    np.testing.assert_array_equal(zarr.open_array(cubes.RetryingStore(flaky), mode="r")[:], values)
    assert left["drops"] == 0
    assert caplog.text.count("retrying in") == 3


def test_a_read_that_keeps_failing_is_reported(stored_array):
    memory, _ = stored_array
    flaky, _ = dropping_store(memory, drops=10_000)
    with pytest.raises(aiohttp.ServerDisconnectedError):
        zarr.open_array(cubes.RetryingStore(flaky), mode="r")[:]


def test_missing_chunks_are_not_retried(caplog):
    """A chunk that was never written is the fill value, not a network failure."""
    memory = MemoryStore()
    zarr.create_array(memory, shape=(4, 4), chunks=(2, 2), dtype="float32", fill_value=-1)
    got = zarr.open_array(cubes.RetryingStore(memory), mode="r")[:]
    np.testing.assert_array_equal(got, np.full((4, 4), -1, dtype="float32"))
    assert "retrying" not in caplog.text

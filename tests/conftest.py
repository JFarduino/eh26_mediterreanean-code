import pytest

from helpers import IANOS_5MIN
from medicane_ocean.config import RunConfig
from medicane_ocean.pipeline import run_extract


@pytest.fixture(scope="session")
def synthetic_ianos(tmp_path_factory):
    """Products of one offline extraction along the real Ianos track, shared by the tests.

    The cubes are the analytic stand-ins of ``medicane_ocean.testing.synthetic``: same grid
    and conventions as the real stores, and a storm response whose direction is known
    (surface cooling, mixed-layer deepening). The window and depth range are reduced to
    keep the run short.
    """
    out = tmp_path_factory.mktemp("synthetic_ianos")
    cfg = RunConfig(storm_name="Ianos", track_csv=str(IANOS_5MIN), days_before=3, days_after=4, max_depth_m=100,
                    avg_half_widths=[0, 1], map_depths_m=[3, 30], dask_num_workers=4)
    run_extract(cfg, out, synthetic=True, progress=False)
    return out

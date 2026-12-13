import json

import pytest

from helpers import NOTEBOOK_RUN
from medicane_ocean.config import RunConfig
from medicane_ocean.errors import ConfigError


def test_defaults_are_those_of_the_notebook():
    """The run_config.json the notebook wrote for Ianos holds the same values as a default RunConfig."""
    stored = json.loads((NOTEBOOK_RUN / "run_config.json").read_text())
    ours = RunConfig().to_dict()
    shared = set(stored) & set(ours)
    assert len(shared) >= 30
    for key in shared:
        assert json.loads(json.dumps(ours[key])) == stored[key], key


def test_reads_the_file_written_by_the_notebook():
    cfg = RunConfig.read(NOTEBOOK_RUN)                  # upper-case keys, plus keys this class does not have
    assert cfg.storm_name == "Ianos" and cfg.track_csv == "data/medicanes/high_res_track/ianos.csv"
    assert cfg.optional_surface_prefixes == ("mld", "n2", "hs")
    assert cfg.strat_depths_m == (3.0, 100.0)


def test_round_trip_through_the_file(tmp_path):
    cfg = RunConfig(storm_name="Apollo", track_csv="tracks/Apollo.csv", days_before=2, avg_half_widths=[0, 3],
                    map_depths_m=[5.0, 40.0], smooth_track_minutes=60)
    path = cfg.write(tmp_path)
    assert path.name == "run_config.json"
    assert RunConfig.read(path) == cfg
    assert RunConfig.read(tmp_path) == cfg              # the directory works too
    assert json.loads(path.read_text())["STORM_NAME"] == "Apollo"


@pytest.mark.parametrize("name, stem", [("Ianos", "ianos"), ("Medicane Apollo 2021", "medicane_apollo_2021"),
                                         ("../etc", "etc"), ("???", "storm")])
def test_file_stem_is_safe(name, stem):
    assert RunConfig(storm_name=name).stem == stem


@pytest.mark.parametrize("bad", [
    dict(passing_day_rule="tomorrow"),
    dict(avg_shape="hexagon"),
    dict(avg_half_widths=[]),
    dict(avg_half_widths=[-1, 0]),
    dict(avg_half_widths=[1, 2], default_half_width=0),
    dict(days_before=-1),
])
def test_inconsistent_parameters_are_rejected(bad):
    with pytest.raises(ConfigError):
        RunConfig(**bad)

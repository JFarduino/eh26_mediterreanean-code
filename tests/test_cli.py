import json

import pytest

from helpers import APOLLO, IANOS_5MIN, NOTEBOOK_RUN, REPO
from medicane_ocean.cli import _extract_config, build_parser, main
from medicane_ocean.config import RunConfig
from medicane_ocean.tracks import load_track


def test_help_lists_the_three_commands(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert all(command in out for command in ("extract", "figures", "run"))


@pytest.fixture
def files(tmp_path):
    (tmp_path / "columns.csv").write_text("a,b,c\n1,2,3\n")
    (tmp_path / "atlantic.csv").write_text("time,pres,lon,lat\n2020091500,1000,-60.0,10.0\n2020091501,1000,-60.5,10.5\n")
    return tmp_path


@pytest.mark.parametrize("arguments, code, message", [
    (["extract", "--track", "{tmp}/nowhere.csv"], 3, "cannot read the track file"),
    (["extract", "--track", "{tmp}/columns.csv"], 3, "no time column"),
    (["extract"], 2, "give the storm track"),
    (["extract", "--track", str(APOLLO), "--avg-half-widths", "1", "2", "--default-half-width", "0"], 2,
     "default_half_width 0 is not in avg_half_widths"),
    (["extract", "--track", "{tmp}/atlantic.csv", "--synthetic"], 5, "never enters the datacube grid"),
    (["figures", "--products", "{tmp}/nothing"], 1, "does not exist"),
])
def test_failures_have_their_own_exit_code(files, caplog, arguments, code, message):
    arguments = [a.format(tmp=files) for a in arguments] + ["--out", str(files / "out")]
    assert main(arguments) == code
    assert message in caplog.text
    assert not (files / "out").exists()                 # a failed run leaves nothing behind


def test_invalid_choice_is_a_usage_error():
    with pytest.raises(SystemExit) as stop:
        main(["extract", "--track", str(APOLLO), "--passing-day-rule", "tomorrow", "--out", "x"])
    assert stop.value.code == 2


def test_storm_name_defaults_to_the_track_file_name():
    args = build_parser().parse_args(["extract", "--track", str(APOLLO), "--out", "x"])
    cfg = _extract_config(args)
    assert cfg.storm_name == "Apollo" and cfg.track_csv == str(APOLLO)
    assert cfg.days_before == 5 and cfg.avg_half_widths == [0, 1, 2]        # everything else: notebook defaults


def test_config_of_an_earlier_run_is_the_base_and_options_override_it(monkeypatch):
    monkeypatch.chdir(REPO)                             # the stored track path is relative to the repository
    args = build_parser().parse_args(["extract", "--config", str(NOTEBOOK_RUN / "run_config.json"),
                                      "--days-after", "3", "--map-depths", "5", "40", "--out", "x"])
    cfg = _extract_config(args)
    assert cfg.storm_name == "Ianos" and cfg.track_csv == "data/medicanes/high_res_track/ianos.csv"
    assert cfg.days_before == 5 and cfg.days_after == 3 and cfg.map_depths_m == [5.0, 40.0]


def test_run_command_end_to_end(tmp_path):
    """Extraction and figures in one command, on the analytic cubes, with a small window."""
    out = tmp_path / "ianos"
    code = main(["--quiet", "run", "--track", str(IANOS_5MIN), "--storm-name", "Ianos test", "--synthetic", "--no-progress",
                 "--days-before", "1", "--days-after", "1", "--max-depth", "40", "--avg-half-widths", "0",
                 "--map-depths", "3", "--hovmoller-depths", "3", "--variables", "temperature", "chlorophyll",
                 "--pixel-figures", "1", "--dpi", "40", "--workers", "4", "--out", str(out)])
    assert code == 0
    stored = json.loads((out / "run_config.json").read_text())
    assert stored["STORM_NAME"] == "Ianos test" and stored["DAYS_BEFORE"] == 1 and stored["MAX_DEPTH_M"] == 40
    assert stored["STATIC_VARIABLES"] == ["temperature", "chlorophyll"]
    assert (out / "ianos_test_alongtrack_profiles.nc").exists()
    figures = sorted(p.name for p in (out / "figures").iterdir())
    assert "03c_section_at_passage_anomaly.png" in figures and "04c_hovmoller_anomaly_003m.png" in figures
    assert "ianos_test_influence_by_box.csv" in figures
    assert len([n for n in figures if n.startswith("01_section_DAY")]) == 7      # 14-18 September +/- 1 day


def test_config_falls_back_to_the_track_stored_with_the_run(tmp_path, caplog):
    """A run made by a workflow runner records the staging path of its track, which is gone afterwards."""
    RunConfig(storm_name="Apollo", track_csv="/tmp/staging-that-is-gone/Apollo.csv").write(tmp_path)
    load_track(APOLLO).to_csv(tmp_path / "apollo_track_clean.csv", index=False)
    for config in (tmp_path / "run_config.json", tmp_path):            # the file, or the directory that holds it
        args = build_parser().parse_args(["extract", "--config", str(config), "--out", "x"])
        assert _extract_config(args).track_csv == str(tmp_path / "apollo_track_clean.csv")
    # an explicit --track still wins
    args = build_parser().parse_args(["extract", "--config", str(tmp_path), "--track", str(IANOS_5MIN), "--out", "x"])
    assert _extract_config(args).track_csv == str(IANOS_5MIN)


@pytest.mark.parametrize("content", [None, "{ not json", "[1, 2]"])
def test_unreadable_configuration_is_a_usage_error(tmp_path, caplog, content):
    config = tmp_path / "run_config.json"
    if content is not None:
        config.write_text(content)
    assert main(["extract", "--config", str(config), "--out", str(tmp_path / "out")]) == 2
    assert "run configuration" in caplog.text

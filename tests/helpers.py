"""Paths and constants shared by the tests."""
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
TRACKS = REPO / "data" / "medicanes"
IANOS_5MIN = TRACKS / "high_res_track" / "ianos.csv"
IANOS_HOURLY = TRACKS / "low_res_track" / "Ianos.csv"
APOLLO = TRACKS / "low_res_track" / "Apollo.csv"
HELIOS = TRACKS / "low_res_track" / "Helios.csv"

# Products the hackathon notebook wrote for Ianos: the reference the package must reproduce.
NOTEBOOK_RUN = REPO / "outputs" / "ianos"

# Daily time axis of the real depth-resolved cube (4dmed-bp.zarr), as its metadata gives it.
CUBE_DAYS = pd.date_range("2016-01-01", "2022-08-01", freq="D")

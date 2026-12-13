#!/usr/bin/env cwl-runner
cwlVersion: v1.2
class: Workflow

$namespaces:
  s: https://schema.org/

label: Upper-ocean response to a Medicane along its track (ESA 4DMED-Sea)
doc: |
  Follows the track of a Mediterranean tropical-like cyclone through the ESA
  4DMED-Sea four-dimensional fields (1/24 degree, daily, 3-150 m) and shows how the
  upper ocean changed before, during and after the storm: temperature, salinity,
  density, chlorophyll-a and geostrophic currents, with mixed-layer depth,
  stratification and chlorophyll-maximum diagnostics.

  Two steps. `extract` reads the datacubes along the track and writes the products
  (NetCDF and CSV); `draw_figures` draws the static figures from those products. The
  products are also what the project dashboards read.

  To study another storm, give its track and, if needed, another time window:

      cwltool cwl/medicane-workflow.cwl cwl/jobs/apollo.yml

  The datacube covers 2016-01-01 to 2022-08-01: a storm outside this period makes
  the extraction fail with exit code 4 (see cwl/jobs/helios.yml).

s:softwareVersion: 0.1.0
s:license: https://spdx.org/licenses/MIT
s:codeRepository: https://github.com/esa-earthcode-hackathon/eh26_mediterreanean-code
s:keywords: [medicane, Mediterranean Sea, 4DMED-Sea, air-sea interaction, EarthCODE]

inputs:
  track:
    type: File
    doc: |
      Storm track, CSV. Either `datetime_utc,longitude,latitude[,pressure]` with ISO 8601
      times, or `time,pres,lon,lat` with times written YYYYMMDDHH. Times are UTC.
  storm_name:
    type: string?
    doc: Name used in titles and file names (default, the track file name).
  days_before:
    type: int?
    doc: Days of data before the first track day (default 5).
  days_after:
    type: int?
    doc: Days of data after the last track day (default 7).
  max_depth:
    type: float?
    doc: Deepest level kept, in metres (default 150).
  passing_day_rule:
    type:
      - "null"
      - type: enum
        symbols: [calendar_day, nearest, next_day]
    doc: Daily field taken as the day of passage (default calendar_day).
  smooth_track_minutes:
    type: int?
    doc: Centred running mean of the track positions over this many minutes (default 0, off).
  avg_half_widths:
    type: int[]?
    doc: Half-widths k of the averaging boxes, (2k+1)^2 pixels each (default 0 1 2).
  map_depths:
    type: float[]?
    doc: Depths of the horizontal maps, in metres (default 3 10 20 30 50 100).
  bio_cube_url:
    type: string?
    doc: GeoZarr store of the depth-resolved fields (default, 4dmed-bp.zarr).
  surface_cube_url:
    type: string?
    doc: GeoZarr store of the surface fields (default, ocean-med-daily-surface-cube.zarr).
  cube_level:
    type: string?
    doc: Multiscale group of the stores, "0" = 1/24 degree (default), "1" = 1/6, "2" = 1/3.
  workers:
    type: int?
    doc: Threads for parallel chunk download (default 16).
  variables:
    type: string[]?
    doc: Panels of the section figures (default temperature salinity density chlorophyll).
  hovmoller_depths:
    type: float[]?
    doc: Depths of the Hovmöller figures, in metres (default 3 30 50 100).
  dpi:
    type: int?
    doc: Resolution of the PNG files (default 150).
  synthetic:
    type: boolean?
    doc: Test mode, analytic stand-in cubes instead of the remote ones (offline, no real data).

outputs:
  products:
    type: Directory
    doc: Along-track profiles and maps (NetCDF), track and track pixels (CSV), run_config.json.
    outputSource: extract/products
  figures:
    type: Directory
    doc: Static figures (PNG, PDF) and the influence table (CSV).
    outputSource: draw_figures/figures

steps:
  extract:
    run: extract.cwl
    in:
      track: track
      storm_name: storm_name
      days_before: days_before
      days_after: days_after
      max_depth: max_depth
      passing_day_rule: passing_day_rule
      smooth_track_minutes: smooth_track_minutes
      avg_half_widths: avg_half_widths
      map_depths: map_depths
      bio_cube_url: bio_cube_url
      surface_cube_url: surface_cube_url
      cube_level: cube_level
      workers: workers
      synthetic: synthetic
    out: [products]

  draw_figures:
    run: figures.cwl
    in:
      products: extract/products
      variables: variables
      hovmoller_depths: hovmoller_depths
      dpi: dpi
    out: [figures]

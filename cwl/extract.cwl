#!/usr/bin/env cwl-runner
cwlVersion: v1.2
class: CommandLineTool

label: Collocate the ESA 4DMED-Sea datacubes with a storm track
doc: |
  Reads the 4DMED-Sea depth-resolved and surface datacubes along the track of a
  Mediterranean cyclone, for a window of days around the storm, and writes the
  along-track products: vertical profiles at every grid cell crossed by the storm
  centre (averaged over boxes of several sizes), derived diagnostics (mixed-layer
  depth, stratification, chlorophyll maximum ...) and maps around the track.

  Every optional input left out takes the default of `medicane extract`, which is
  the value used by the hackathon notebook.

  Exit codes: 3 unusable track file, 4 storm outside the time coverage of the
  datacube, 5 track outside its ocean grid (permanent failures); 6 datacube
  unreachable (temporary failure: try again).

requirements:
  NetworkAccess:
    networkAccess: true     # the datacubes are read from the EarthCODE object storage
hints:
  # A hint, so that a runner without Docker can still run the tool where `medicane` is
  # installed (cwltool --no-container). Runners with Docker use the image.
  DockerRequirement:
    dockerPull: medicane-ocean:0.1.0
  ResourceRequirement:
    coresMin: 2
    ramMin: 4096

baseCommand: [medicane, extract]
arguments: [--no-progress, --out, products]

inputs:
  track:
    type: File
    doc: |
      Storm track, CSV. Either `datetime_utc,longitude,latitude[,pressure]` with ISO 8601
      times, or `time,pres,lon,lat` with times written YYYYMMDDHH. Times are UTC.
    inputBinding: {prefix: --track}
  storm_name:
    type: string?
    doc: Name used in titles and file names (default, the track file name).
    inputBinding: {prefix: --storm-name}
  smooth_track_minutes:
    type: int?
    doc: Centred running mean of the track positions over this many minutes (default 0, off).
    inputBinding: {prefix: --smooth-track-minutes}

  days_before:
    type: int?
    doc: Days of data before the first track day (default 5).
    inputBinding: {prefix: --days-before}
  days_after:
    type: int?
    doc: Days of data after the last track day (default 7).
    inputBinding: {prefix: --days-after}
  max_depth:
    type: float?
    doc: Deepest level kept, in metres (default 150).
    inputBinding: {prefix: --max-depth}

  densify_fraction:
    type: float?
    doc: The track is densified to steps of this fraction of a grid cell before snapping (default 0.25).
    inputBinding: {prefix: --densify-fraction}
  passing_day_rule:
    type:
      - "null"
      - type: enum
        symbols: [calendar_day, nearest, next_day]
    doc: Daily field taken as the day of passage (default calendar_day, the UTC day of the passage).
    inputBinding: {prefix: --passing-day-rule}
  drop_land_pixels:
    type: boolean?
    doc: Remove the track pixels that have no ocean data.
    inputBinding: {prefix: --drop-land-pixels}

  avg_half_widths:
    type: int[]?
    doc: Half-widths k of the averaging boxes, (2k+1)^2 pixels each (default 0 1 2).
    inputBinding: {prefix: --avg-half-widths}
  avg_shape:
    type:
      - "null"
      - type: enum
        symbols: [square, disk]
    doc: Shape of the averaging boxes (default square).
    inputBinding: {prefix: --avg-shape}
  default_half_width:
    type: int?
    doc: Averaging box used by the static figures (default 0, the track pixel alone).
    inputBinding: {prefix: --default-half-width}
  map_depths:
    type: float[]?
    doc: Depths of the horizontal maps, in metres (default 3 10 20 30 50 100).
    inputBinding: {prefix: --map-depths}
  map_margin_deg:
    type: float?
    doc: Map extent, the track bounding box plus this margin in degrees (default 1.0).
    inputBinding: {prefix: --map-margin-deg}

  bio_cube_url:
    type: string?
    doc: GeoZarr store of the depth-resolved fields (default, 4dmed-bp.zarr on the EarthCODE object storage).
    inputBinding: {prefix: --bio-cube-url}
  surface_cube_url:
    type: string?
    doc: GeoZarr store of the surface fields (default, ocean-med-daily-surface-cube.zarr).
    inputBinding: {prefix: --surface-cube-url}
  cube_level:
    type: string?
    doc: Multiscale group of the stores, "0" = 1/24 degree (default), "1" = 1/6, "2" = 1/3.
    inputBinding: {prefix: --cube-level}
  workers:
    type: int?
    doc: Threads for parallel chunk download (default 16).
    inputBinding: {prefix: --workers}
  synthetic:
    type: boolean?
    doc: |
      Test mode. Analytic stand-in cubes replace the remote ones, so the step runs
      offline; its products hold no real data.
    inputBinding: {prefix: --synthetic}

outputs:
  products:
    type: Directory
    doc: |
      <storm>_alongtrack_profiles.nc, <storm>_level_maps.nc, <storm>_track_clean.csv,
      <storm>_track_pixels.csv, med_water_mask.nc and run_config.json.
    outputBinding: {glob: products}

successCodes: [0]
permanentFailCodes: [2, 3, 4, 5]
temporaryFailCodes: [6]

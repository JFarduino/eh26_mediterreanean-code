#!/usr/bin/env cwl-runner
cwlVersion: v1.2
class: CommandLineTool

label: Draw the static figures of an along-track extraction
doc: |
  Draws, from the products of the extraction step alone, the along-track vertical
  sections (one per day, per example pixel, and "at passage" with its lagged and
  anomaly variants), the along-track Hovmöller diagrams, and the table of the mean
  storm-induced change for each averaging box. It does not access the network.

  The parameters of the run are read from the run_config.json of the products;
  the inputs below override some of them.

hints:
  DockerRequirement:
    dockerPull: medicane-ocean:0.1.0
  ResourceRequirement:
    coresMin: 1
    ramMin: 4096

baseCommand: [medicane, figures]
arguments: [--out, figures]

inputs:
  products:
    type: Directory
    doc: Output directory of the extraction step.
    inputBinding: {prefix: --products}
  variables:
    type: string[]?
    doc: Panels of the section figures (default temperature salinity density chlorophyll).
    inputBinding: {prefix: --variables}
  hovmoller_depths:
    type: float[]?
    doc: Depths of the Hovmöller figures, in metres (default 3 30 50 100).
    inputBinding: {prefix: --hovmoller-depths}
  dpi:
    type: int?
    doc: Resolution of the PNG files (default 150).
    inputBinding: {prefix: --dpi}
  pixel_figures:
    type: int?
    doc: Number of example track pixels whose time evolution is drawn (default 4).
    inputBinding: {prefix: --pixel-figures}
  all_pixel_figures:
    type: boolean?
    doc: Also draw one figure per ocean track pixel (several minutes).
    inputBinding: {prefix: --all-pixel-figures}

outputs:
  figures:
    type: Directory
    doc: PNG figures, the daily sections as one PDF, and <storm>_influence_by_box.csv.
    outputBinding: {glob: figures}

successCodes: [0]

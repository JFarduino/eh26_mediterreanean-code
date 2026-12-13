# EarthCODE Hackathon Project eh26-Mediterranean-code

## Folder Structure

* `final_notebooks` When the team develops shared final notebooks, they can be shared here
* `figures` Figures created along the way and used for the presentation are stored here.
* `outputs` Folder where the final notebook is saving results and figures. 
* `data` Shared dataset can be shared here. Here we added low resolution (1h) and high resolution (5min) track points of Ianos as csv.  
* `medicane_ocean` Python package and `medicane` command line: the analysis of the final notebook as reusable code.
* `cwl` Common Workflow Language workflow (extraction, then figures) and one job file per storm.
* `tests` Tests of the package. `scripts` holds a quick check that the remote datacubes can be read.
* `dashboard` Static web dashboard to explore the notebook products in the browser (map, level plots, 3D cube, vertical sections). See [Interactive dashboard](#interactive-dashboard).

*DISCLAIMER*: A good part of the code was made using AI tools which provided a python code that we checked for accuracy and scientific validity.

## Air-sea interactions of extreme events in Mediterranean Sea
## One-line Description
Investigating how the Medicane Ianos affects the physical and biological structure of the Mediterranean upper ocean. 

## Collaborators

| Name                | Role                | Affiliations                |
|---------------------|---------------------|-----------------------------|
| Martin Cornille     | Lead of the project / Deep Ocean Dynamics | ESA, Earth System Science Hub
| Daniele D'armiento  | Medicanes / Atmosphere | CNR-ISAC |
| Chiara Vallortigara | Medicanes / Ocean Dynamics | University of Trieste and Italian National Institute of Oceanography and Geophysics (OGS) |
| Christian Marchese  | Phytoplankton Dynamics / Biophysical Interactions| CNR-ISMAR |
| Julius Pfingsten    | IT / Data Science| Sapienza University of Rome |


## Context
The project aims to investigate the impact of Mediterranean tropical-like cyclones (Medicanes) on the physical and biological structure of the upper ocean using Python and datacubes developed within the ESA-funded 4DMED-Sea project. Medicane Ianos, which affected the central Mediterranean Sea, is selected as a case study.  
High-resolution cyclone trajectory data, including longitude, latitude, atmospheric pressure, and timestamps at 5-minute intervals, will be mapped onto the 4DMED-Sea spatial grid to extract spatially and temporally collocated surface values and vertical profiles.
By integrating the cyclone trajectory with four-dimensional oceanographic fields (longitude, latitude, depth, and time), the analysis will characterize the evolution of temperature, salinity, density, and chlorophyll-a concentration before, during, and after the Medicane passage. Particular emphasis will be placed on changes in mixed-layer depth, water-column stratification, and the vertical distribution of chlorophyll-a along the storm trajectory.

## Scientific Background
Tropical cyclones can substantially modify the vertical structure of the upper ocean through intense wind-driven mixing and upwelling, leading to mixed-layer deepening, reduced stratification, and the redistribution of heat, nutrients, and phytoplankton. Under certain conditions, nutrient entrainment into the euphotic layer can stimulate phytoplankton growth and enhance primary production. The magnitude and timing of this response depend on storm characteristics, pre-existing oceanographic conditions, and the interplay between nutrient availability and light limitation.

## Goals
The main goal is to visualize changes in the water column, to investigate how the Medicane Ianos can affect the physical and biological structure of the Mediterranean upper ocean. By combining the storm trajectory with four-dimensional fields from 4DMED-Sea, we will follow the evolution of temperature, salinity, density and chlorophyll before, during and after the event.

## Datasets
Ianos track every 5 minutes was obtained from the DeMeTra project  
Physical and biogeochemical variables were obtained from the ESA-funded project 4DMED-Sea, with datasets accessible through the following link: https://opensciencedata.esa.int/products/4dmed-t-s-geo-a-150/collection.

## Workflow/Roadmap

1. Medicane selection and trajectory definition – Select a Medicane and define its spatiotemporal trajectory.  
2. 4DMED-Sea data subsetting and integration – Select the required variables and integrate them into a single 4D datacube (longitude, latitude, depth, time) encompassing the Medicane trajectory.  
3. Along-track data extraction – Map the Medicane trajectory onto the 4DMED-Sea grid and extract spatially and temporally collocated surface values and vertical profiles.
4. Data visualization and analysis – Reconstruct along-track vertical sections and investigate the physical and biogeochemical responses of the water column to the Medicane passage.

## Results/Findings
- Our study shows a different way of analysing Medicane Ianos impact using 4DMED-Sea datacube
- Mediterranean sea surface temperature response that is observed agrees with what is generally observed during the occurrence of a severe storm: surface cooling and subsurface warming
- Biomass increases at the surface (indexed by chlorophyll-a) as a consequence of water column mixing and increase in nutrient availability  
- The use of AI tools helped obtain faster results but still needs some fine tuning and supervision to what concerns generating outputs (both code and visualization)
- The analysis of additional variables available in the datacube would provide a more comprehensive assessment of the interplay between Medicane occurrence and upper-ocean dynamics, enhancing our understanding of the physical and biogeochemical processes involved.

## Reusable workflow (command line and CWL)

The analysis of `Earth_Hackathon_2026_FINAL.ipynb` is also available as a Python package (`medicane_ocean`), a command line (`medicane`) and a [Common Workflow Language](https://www.commonwl.org/) workflow, so that it can be repeated for another storm track and time window.

It has two steps. `extract` reads the datacubes along the track and writes the products (NetCDF, CSV and `run_config.json`). `figures` draws the static figures from those products alone, without network access. The products are the files the dashboards read.

**Build the environment.** Docker is the only prerequisite.

```bash
docker build -t medicane-ocean:0.1.0 .
```

The image is built from `environment.lock.yml`, the exact versions the results were validated with, so that it can be rebuilt later with the same ones. `environment.yml` says what the project needs, with loose bounds, and is the file to create a local conda environment from. After changing it, refresh the lock file as `scripts/export_lock.py` explains.

**Run it for a storm**, here Medicane Apollo (October 2021), in one of three ways:

```bash
# command line: products in outputs/apollo, figures in outputs/apollo/figures
docker run --rm -v "$PWD:/work" medicane-ocean:0.1.0 \
    medicane run --track data/medicanes/low_res_track/Apollo.csv --out outputs/apollo

# CWL workflow, with cwltool and Docker
cwltool --outdir outputs/apollo cwl/medicane-workflow.cwl cwl/jobs/apollo.yml

# CWL workflow where cwltool cannot run natively (Windows): cwltool is in the image
docker run --rm -v "$PWD:/work" medicane-ocean:0.1.0 \
    cwltool --no-container --outdir outputs/apollo cwl/medicane-workflow.cwl cwl/jobs/apollo.yml
```

In PowerShell write `${PWD}` instead of `$PWD`. A full run reads about 3 GB from the EarthCODE object storage: 40 minutes for Ianos on a home connection, much less on a platform next to the data. `python scripts/smoke_remote_read.py`, run the same way, checks in a few seconds that the datacube can be read from where you are.

**Inputs.** The track is a CSV in one of two layouts, recognised from its header: `datetime_utc,longitude,latitude[,pressure]` with ISO 8601 times, or `time,pres,lon,lat` with times written `YYYYMMDDHH`. The time window, depth range, averaging boxes, map depths and data sources are options, listed by `medicane extract --help` and as the inputs of `cwl/medicane-workflow.cwl`. Their defaults are the values of the notebook. `--config outputs/ianos/run_config.json` starts from the parameters of an earlier run, and from its track: if the original file is gone, the cleaned copy stored with the products is used.

**Limits.** The depth-resolved datacube covers 2016-01-01 to 2022-08-01 on the Mediterranean grid (6°W-36°E, 30.3°N-46°N). A run that cannot proceed stops with a message and one of these exit codes, which the CWL tool declares as failures:

| Exit code | Meaning |
|---|---|
| 3 | the track file cannot be used |
| 4 | the storm is outside the time coverage of the datacube (`cwl/jobs/helios.yml` is an example) |
| 5 | the track never crosses the ocean part of the grid |
| 6 | the datacube cannot be reached; reads cut by the network are retried five times first |

**Tests.**

```bash
docker run --rm -v "$PWD:/work" medicane-ocean:0.1.0 python -m pytest             # offline, about 3 minutes
docker run --rm -v "$PWD:/work" medicane-ocean:0.1.0 python -m pytest -m network  # reads the real datacubes
```

The offline tests, and the `synthetic` input of the workflow, replace the datacubes by analytic stand-ins on the same grid. Their products hold no real data, and every figure drawn from them is stamped "SYNTHETIC TEST DATA".

For Ianos, a full extraction with this package gives products identical to those of the notebook run stored in `outputs/ianos`: every variable of the two NetCDF files, value for value. The offline tests check that the package finds the same 856 track pixels and the same influence table as that run; the `network` tests repeat the comparison of the temperature fields on a new extraction.

## Interactive dashboard

The `dashboard` folder contains a static web app (plain HTML/JavaScript, no build step, no server-side code) to explore the 4DMED-Sea fields along the storm track. It reads the products that Section 1.4 of the notebook writes to `outputs/<storm>/`.

### Run it

```bash
# 1. convert the notebook products of a storm into the files read by the browser
#    (needs xarray, netcdf4, pandas; all in environment.yml)
python dashboard/export_data.py outputs/ianos

# 2. serve the folder and open http://localhost:8000
python -m http.server -d dashboard 8000
```

The exported data for Ianos are already in `dashboard/data/ianos` (28 MB), so step 1 is only needed after re-running the notebook or for another storm.

Optional: `python dashboard/export_cube.py outputs/ianos` downloads every depth level (3–150 m) from the remote datacube (a few GB of transfer) and enables a movable depth slice in the 3D view. Exporting a second storm (`python dashboard/export_data.py outputs/<storm>`) adds a storm selector to the header.

### The interface

| Area | What it shows | How to use it |
|---|---|---|
| **Layers** (left panel) | Variables (temperature, salinity, density, chlorophyll, geostrophic speed), the depth levels, value or change since the first date, the averaging box (1, 9 or 25 pixels) and the selected pixel | Tick a variable to add it to the level plots and sections; click its name to show it on the map |
| **Map** tab | The selected 4DMED field over OpenStreetMap, the storm track, the storm position (cross), the selected pixel and its averaging box | Click to select the nearest track pixel; the status bar gives the value under the cursor |
| **Level plots** tab | One small map per selected variable and depth level | Compare variables and depths side by side for the same date |
| **3D cube** tab | The exported depth levels (3–100 m) as stacked layers, with the along-track section as a vertical curtain; the mixed-layer depth, the storm position and the pixels crossed that day are drawn on the section | Drag to rotate, scroll to zoom, click the section to select a pixel; sliders set layer opacity and vertical stretch |
| **Vertical sections** (right panel) | Three sections per variable: along the track on the selected date, time evolution at the selected pixel, and along the track with each profile taken on its passage day | White solid line = mixed-layer depth; white dotted line (chlorophyll) = deep chlorophyll maximum |
| **Bottom bar** | A player for the 4DMED date and a player for the track time | Play or drag; when locked, the date follows the storm along its track |

All views are linked: changing the date, the track time, the pixel or the averaging box updates the map, the cube and the sections together.

The exported values are quantised on 4095 levels between each variable's minimum and maximum, so the dashboard is a display product and not a data archive. More details on the file formats are in [dashboard/README.md](dashboard/README.md).

## Outlooks 
- Validation against in situ observations: comparing our results with available measurements to assess the accuracy and suitability of 4DMED-Sea for investigating ocean responses to extreme events.
- A reusable workflow: transforming our notebook into a Common Workflow Language (CWL) workflow, allowing others to reproduce the analysis using a different storm track and time window.
- An interactive dashboard: a first version is available in `dashboard` (see [Interactive dashboard](#interactive-dashboard)). Next steps are to host it online and to add other storms.


## References
Cyclone track from:  
- Flaounas, E., Aragão, L., Bernini, L., Dafis, S., Doiteau, B., Flocas, H., Gray, S. L., Karwat, A., Kouroutzoglou, J., Lionello, P., Miglietta, M. M., Pantillon, F., Pasquero, C., Patlakas, P., Picornell, M. Á., Porcù, F., Priestley, M. D. K., Reale, M., Roberts, M. J., Saaroni, H., Sandler, D., Scoccimarro, E., Sprenger, M., and Ziv, B.: A composite approach to produce reference datasets for extratropical cyclone tracks: application to Mediterranean cyclones, Weather Clim. Dynam., 4, 639–661, https://doi.org/10.5194/wcd-4-639-2023, 2023  
- D’Armiento, D.; Sebastianelli, S.; D’Adderio, L.P.; Sanò, P.; Casella, D.; Panegrossi, G. Detection and Tracking of Medicanes Through DeMeTrA Self-Supervised Vision Transformer. Remote Sens. 2026, 18, 2659. https://doi.org/10.3390/rs18162659

Ocean‐atmosphere dynamics of Medicane Ianos:
- Brumer, S. E., Pantillon, F., Pianezze, J., Le Péru‐Morvan, Y., Ragu‐Fonta, M., Grand, L., et al. (2026). On the tropical nature of an intense Mediterranean cyclone in the ocean‐atmosphere system. Journal of Geophysical Research: Atmospheres, 131, e2025JD046105. https://doi.org/10.1029/2025JD046105

4DMED-Sea datacube:  
- Sammartino, M., and Buongiorno Nardelli, B., 2024: ESA 4DMED-Sea - Neural network reconstruction of 3D Mediterranean bio-physical fields from surface observations at 1/24 deg [Dataset], Istituto di Scienze Marine, Consiglio Nazionale delle Ricerche (ISMAR-CNR). https://doi.org/10.25423/cmcc/4dmedsea_biophys_rep_3d

Temperature response:  
- Zhang, H., He, H., Zhang, WZ. et al. Upper ocean response to tropical cyclones: a review. Geosci. Lett. 8, 1 (2021). https://doi.org/10.1186/s40562-020-00170-8

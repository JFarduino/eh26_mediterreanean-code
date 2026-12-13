# Image for the Medicane ocean-response workflow (notebook, tests and CWL steps).
#
#   docker build -t medicane-ocean:dev .
#   docker run --rm medicane-ocean:dev medicane --help
#   docker run --rm -v "${PWD}:/work" medicane-ocean:dev python -m pytest
#
# `medicane` is the package installed in the image. With the repository mounted on /work,
# `python -m medicane_ocean` and pytest use the sources of the working copy instead.
#
FROM mambaorg/micromamba:2.10.0-ubuntu24.04

# Scientific environment: the same file the notebook uses.
COPY --chown=$MAMBA_USER:$MAMBA_USER environment.yml /tmp/environment.yml
RUN micromamba install -y -n base -f /tmp/environment.yml \
    && micromamba clean --all --yes

# CWL runners start the container with an arbitrary user and do not activate the
# conda environment, so the interpreter must be on PATH and every cache directory
# must be writable by anyone.
ENV PATH=/opt/conda/bin:$PATH \
    MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/matplotlib \
    XDG_CACHE_HOME=/tmp/cache \
    PYTHONUNBUFFERED=1

# Workflow runner, kept in its own layer so the environment above stays cached.
# It lets the workflow be run inside this image with `cwltool --no-container`
# on machines where cwltool cannot run natively (Windows).
RUN pip install --no-cache-dir cwltool

# The workflow itself: the `medicane` command. Its dependencies are the environment above.
COPY --chown=$MAMBA_USER:$MAMBA_USER pyproject.toml README.md /opt/medicane-ocean/
COPY --chown=$MAMBA_USER:$MAMBA_USER medicane_ocean /opt/medicane-ocean/medicane_ocean
RUN pip install --no-cache-dir --no-deps /opt/medicane-ocean

WORKDIR /work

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

# Scientific environment. By default, the exact versions the results were validated with
# (environment.lock.yml, pinned for linux-64). On another architecture, or with
#     --build-arg ENVIRONMENT=environment.yml
# it is solved anew from the loose requirements of environment.yml, the file the notebook
# uses. scripts/export_lock.py explains how to refresh the lock file.
ARG TARGETARCH
ARG ENVIRONMENT=""
COPY --chown=$MAMBA_USER:$MAMBA_USER environment.yml environment.lock.yml /tmp/
RUN if [ -n "$ENVIRONMENT" ]; then spec="$ENVIRONMENT"; \
    elif [ "$TARGETARCH" = "amd64" ]; then spec=environment.lock.yml; \
    else spec=environment.yml; echo "no lock file for '$TARGETARCH': solving environment.yml"; fi \
    && echo "environment built from $spec" \
    && micromamba install -y -n base -f "/tmp/$spec" \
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
RUN pip install --no-cache-dir cwltool==3.3.20261106131234

# The workflow itself: the `medicane` command. Its dependencies are the environment above.
COPY --chown=$MAMBA_USER:$MAMBA_USER pyproject.toml README.md /opt/medicane-ocean/
COPY --chown=$MAMBA_USER:$MAMBA_USER medicane_ocean /opt/medicane-ocean/medicane_ocean
RUN pip install --no-cache-dir --no-deps /opt/medicane-ocean

WORKDIR /work

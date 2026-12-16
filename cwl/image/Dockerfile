# Image of the CWL tools.
#
# cwl/build.sh gives this file to jupyter-repo2cwl as the Dockerfile of the repository, so
# repo2docker builds it instead of its default image. That one carries compilers (buildpack-deps),
# a Jupyter server and a conda base environment in another Python that environment.yml then
# replaces: about 3 GB that a CWL tool never uses. The build context is the folder build.sh hands
# over: the notebooks, steps/, workflow.yml, LICENSE and cwl/ with the scripts of the tools in
# cwl/bin/.
#
# Only the last of the three stages is the image:
#   env      micromamba installs cwl/image/environment.yml into /opt/conda, then removes what a
#            batch run never reads: the package cache, headers, static libraries, documentation,
#            message catalogs, test suites, pip, and the Tk and jedi libraries (graphical and
#            interactive use only)
#   app      the repository, with the scripts executable by every user: a CWL runner starts the
#            container as the person who runs it, and ipython2cwl lets only the owner run them
#   (image)  Debian slim with /opt/conda and /app: no conda, no compiler, no Jupyter
#
# The bytecode (__pycache__) stays: cwltool starts the container read-only, so without it every
# run would compile all the modules again.
#
# repo2docker passes NB_USER, NB_UID and REPO_DIR (/app) as build arguments.

ARG MICROMAMBA_IMAGE=mambaorg/micromamba:2-debian13-slim
ARG BASE_IMAGE=debian:13-slim

FROM ${MICROMAMBA_IMAGE} AS env
COPY cwl/image/environment.yml /tmp/environment.yml
RUN micromamba install --yes --name base --file /tmp/environment.yml \
 && micromamba remove --yes --force --name base pip tk jedi parso \
 && micromamba clean --all --force-pkgs-dirs --yes \
 && cd /opt/conda \
 && rm -rf pkgs include share/doc share/man share/info share/gtk-doc share/locale \
           lib/python3.*/test lib/python3.*/idlelib lib/python3.*/turtledemo \
           lib/python3.*/ensurepip lib/python3.*/tkinter \
 && find . -name '*.a' -delete \
 && find lib/python3.*/site-packages -depth -type d -name tests -exec rm -rf {} +

FROM ${BASE_IMAGE} AS app
ARG REPO_DIR=/app
COPY . ${REPO_DIR}
RUN cd ${REPO_DIR} && rm -rf .git Dockerfile && chmod -R a+rX .

FROM ${BASE_IMAGE}
ARG NB_USER=jovyan
ARG NB_UID=1000
ARG REPO_DIR=/app
ENV PATH=/opt/conda/bin:${PATH} \
    LANG=C.UTF-8 \
    MPLBACKEND=Agg
RUN useradd --create-home --uid "${NB_UID}" "${NB_USER}"
COPY --from=env --chown=0:0 /opt/conda /opt/conda
COPY --from=app ${REPO_DIR} ${REPO_DIR}
USER ${NB_USER}
WORKDIR ${REPO_DIR}

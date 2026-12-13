"""Reasons a run cannot proceed. The command line returns ``exit_code`` for each."""


class MedicaneError(Exception):
    """A run that cannot proceed."""

    exit_code = 1


class ConfigError(MedicaneError):
    """A parameter value, or a combination of parameters, that makes no sense."""

    exit_code = 2


class TrackError(MedicaneError):
    """The track file cannot be read or holds no usable position."""

    exit_code = 3


class CoverageError(MedicaneError):
    """The storm period lies outside the time coverage of the datacube."""

    exit_code = 4


class DomainError(MedicaneError):
    """The track never crosses the ocean part of the datacube grid."""

    exit_code = 5


class RemoteAccessError(MedicaneError):
    """The remote datacube could not be opened or read."""

    exit_code = 6

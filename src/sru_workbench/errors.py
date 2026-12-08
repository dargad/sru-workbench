"""Error types and process exit codes."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    FAILURE = 1
    USAGE = 2  # Click's own code for bad command lines
    CONFIG = 3
    VALIDATION = 4
    DEPENDENCY = 5
    EXTERNAL = 6
    PARTIAL = 7
    BUSY = 8
    INTERRUPTED = 130


class SruError(Exception):
    """An expected failure, reported to the user without a traceback."""

    exit_code: ExitCode = ExitCode.FAILURE

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint


class ConfigError(SruError):
    """Missing, malformed or unsupported workspace configuration."""

    exit_code = ExitCode.CONFIG


class ValidationError(SruError):
    """User input or an input file failed validation."""

    exit_code = ExitCode.VALIDATION


class DependencyError(SruError):
    """A required external tool or data file is not available."""

    exit_code = ExitCode.DEPENDENCY


class ExternalError(SruError):
    """An external command or service failed."""

    exit_code = ExitCode.EXTERNAL


class BusyError(SruError):
    """Another sru command holds the workspace lock."""

    exit_code = ExitCode.BUSY

"""Load and validate the settings of the monitor."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

_ADDRESS = re.compile(
    r"[0-9A-F]{2}(:[0-9A-F]{2}){5}"  # Bluetooth address
    r"|[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}",  # Device UUID on macOS
    re.IGNORECASE,
)
_REQUIRED = {"address", "time_zone"}
_OPTIONAL = {"interval", "restore_pro", "retry_delay", "retry_limit"}


class ConfigError(ValueError):
    """The configuration file cannot be used."""


@dataclass(frozen=True)
class Config:
    """Settings of the monitor. All times are in seconds."""

    address: str
    """Bluetooth address of the light, or its device UUID on macOS."""

    time_zone: ZoneInfo
    """Time zone of the light."""

    interval: int = 3600
    """Time between a successful cycle and the next one."""

    restore_pro: bool = True
    """Set PRO mode if the light is in another mode."""

    retry_delay: int = 30
    """Time before the first retry. It doubles after each failure in a row."""

    retry_limit: int = 600
    """Longest time before a retry."""

    def __post_init__(self) -> None:
        if not isinstance(self.address, str) or not _ADDRESS.fullmatch(self.address):
            raise ConfigError(
                "address must be a Bluetooth address such as AA:BB:CC:DD:EE:FF, "
                "or the device UUID on macOS. A device name is not accepted"
            )
        if not isinstance(self.restore_pro, bool):
            raise ConfigError("restore_pro must be true or false")
        for name, minimum in (("interval", 60), ("retry_delay", 1), ("retry_limit", 1)):
            value = getattr(self, name)
            # bool is a subclass of int.
            if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
                raise ConfigError(f"{name} must be a whole number of seconds, at least {minimum}")
        if self.retry_limit < self.retry_delay:
            raise ConfigError("retry_limit must not be less than retry_delay")


def _load_time_zone(name: object) -> ZoneInfo:
    if not isinstance(name, str):
        raise ConfigError("time_zone must be a name such as America/Toronto")
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):  # A missing zone is a KeyError.
        raise ConfigError(
            f"time_zone {name!r} was not found. Use a name such as America/Toronto. "
            "If the name is correct, install the tzdata package of the operating system"
        ) from None


def load_config(path: Path) -> Config:
    """Load a TOML file. Raise ``ConfigError`` if it cannot be read or is not valid."""
    try:
        with path.open("rb") as file:
            values = tomllib.load(file)
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from None
    except ValueError as error:  # Invalid TOML or invalid UTF-8
        raise ConfigError(f"{path} is not valid TOML: {error}") from None

    if missing := _REQUIRED - values.keys():
        raise ConfigError(f"missing settings: {', '.join(sorted(missing))}")
    if unknown := values.keys() - _REQUIRED - _OPTIONAL:
        raise ConfigError(f"unknown settings: {', '.join(sorted(unknown))}")
    return Config(**{**values, "time_zone": _load_time_zone(values["time_zone"])})

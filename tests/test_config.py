from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from pyfluval import cli
from pyfluval.config import Config, ConfigError, load_config

ADDRESS = 'address = "AA:BB:CC:DD:EE:FF"\n'
TIME_ZONE = 'time_zone = "America/Toronto"\n'
EXAMPLE = Path(__file__).parent.parent / "pyfluval.example.toml"


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "pyfluval.toml"


def test_required_settings_are_enough(path: Path) -> None:
    path.write_text(ADDRESS + TIME_ZONE)
    assert load_config(path) == Config(
        address="AA:BB:CC:DD:EE:FF",
        time_zone=ZoneInfo("America/Toronto"),
        interval=3600,
        restore_pro=True,
        retry_delay=30,
        retry_limit=600,
    )


def test_all_settings(path: Path) -> None:
    path.write_text(
        'address = "00000000-0000-0000-0000-000000000000"\n'
        'time_zone = "Europe/Berlin"\n'
        "interval = 60\nrestore_pro = false\nretry_delay = 5\nretry_limit = 5\n"
    )
    assert load_config(path) == Config(
        address="00000000-0000-0000-0000-000000000000",
        time_zone=ZoneInfo("Europe/Berlin"),
        interval=60,
        restore_pro=False,
        retry_delay=5,
        retry_limit=5,
    )


def test_example_shows_the_defaults(path: Path) -> None:
    path.write_text(ADDRESS + TIME_ZONE)
    assert load_config(EXAMPLE) == load_config(path)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "missing settings: address, time_zone"),
        (ADDRESS, "missing settings: time_zone"),
        (ADDRESS + TIME_ZONE + "restore = true", "unknown settings: restore"),
        (ADDRESS + TIME_ZONE + "[light]", "unknown settings: light"),
        ("address = ", "is not valid TOML"),
        ('address = "Plant4.0_XXXXXX"\n' + TIME_ZONE, "A device name is not accepted"),
        ("address = 1\n" + TIME_ZONE, "address must be"),
        (ADDRESS + 'time_zone = "America/Nowhere"', "'America/Nowhere' was not found"),
        (ADDRESS + 'time_zone = "America"', "'America' was not found"),
        (ADDRESS + 'time_zone = "../America/Toronto"', "was not found"),
        (ADDRESS + 'time_zone = ""', "was not found"),
        (ADDRESS + "time_zone = -4", "time_zone must be a name"),
        (ADDRESS + TIME_ZONE + "interval = 59", "interval must be .* at least 60"),
        (ADDRESS + TIME_ZONE + "interval = inf", "interval must be a whole number"),
        (ADDRESS + TIME_ZONE + 'interval = "1h"', "interval must be a whole number"),
        (ADDRESS + TIME_ZONE + "retry_delay = true", "retry_delay must be a whole number"),
        (ADDRESS + TIME_ZONE + "retry_delay = 0", "retry_delay must be .* at least 1"),
        (ADDRESS + TIME_ZONE + "retry_limit = 29", "must not be less than retry_delay"),
        (ADDRESS + TIME_ZONE + "restore_pro = 1", "restore_pro must be true or false"),
    ],
)
def test_invalid_config(path: Path, text: str, message: str) -> None:
    path.write_text(text)
    with pytest.raises(ConfigError, match=message):
        load_config(path)


def test_file_with_invalid_text(path: Path) -> None:
    path.write_bytes(b"\xff")
    with pytest.raises(ConfigError, match="is not valid TOML"):
        load_config(path)


def test_command_reports_a_missing_file(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["monitor", "--config", str(path)]) == 2
    assert "Error: cannot read" in capsys.readouterr().err

"""Per-OS folders for the config file and the saved state. Both are created on demand."""
import os
import sys
from pathlib import Path

HOME_ENV = "MAIL_THAT_MATTERS_HOME"
APP_DIR = "mail-that-matters"


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


def _home() -> Path:
    return Path(os.path.expanduser("~"))


def _make(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_dir() -> Path:
    override = _env_path(HOME_ENV)
    if override:
        return _make(override / "config")
    if sys.platform == "win32":
        base = _env_path("APPDATA") or _home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        base = _home() / "Library" / "Application Support"
    else:
        base = _env_path("XDG_CONFIG_HOME") or _home() / ".config"
    return _make(base / APP_DIR)


def state_dir() -> Path:
    override = _env_path(HOME_ENV)
    if override:
        return _make(override / "state")
    if sys.platform == "win32":
        base = _env_path("LOCALAPPDATA") or _home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = _home() / "Library" / "Application Support"
    else:
        base = _env_path("XDG_STATE_HOME") or _home() / ".local" / "state"
    return _make(base / APP_DIR)

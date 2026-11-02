from dataclasses import dataclass
from enum import StrEnum
from typing import Any, TypedDict

# --- Config ---

DEFAULT_RETENTION = 20
DEFAULT_INTERVAL = 3600
DEFAULT_WATCH_INTERVAL = 30
DEFAULT_DEBOUNCE = 5
DEFAULT_MIN_INTERVAL = 0


def _as_str(value: Any, default: str = "") -> str:
    """Coerce value to str, falling back to default when missing."""
    return str(value) if value is not None else default


def _as_int(value: Any, default: int = 0) -> int:
    """Coerce value to int, falling back to default when missing or invalid."""
    if value is not None:
        try:
            return int(value)
        except (ValueError, TypeError):
            pass
    return default


def _as_bool(value: Any, default: bool = False) -> bool:
    """Coerce value to bool, falling back to default when missing."""
    if value is not None:
        if isinstance(value, bool):
            return value
        return str(value).lower() in ("true", "1", "yes", "on")
    return default


@dataclass(frozen=True)
class FileConfig:
    """Shape of config.toml — global system and fallback defaults."""

    seven_zip_path: str = r"C:\Program Files\7-Zip\7z.exe"
    default_mode: str = "copy"
    default_archive: bool = False
    default_archive_versions: bool = False
    default_archive_encrypt: bool = False
    default_retention: int = DEFAULT_RETENTION
    default_watch: bool = False
    default_interval: int = DEFAULT_INTERVAL
    default_watch_interval: int = DEFAULT_WATCH_INTERVAL
    default_debounce: int = DEFAULT_DEBOUNCE
    default_min_interval: int = DEFAULT_MIN_INTERVAL
    default_ignore_list: tuple[str, ...] = ("*.tmp", "desktop.ini", "Thumbs.db", "~*")

    @classmethod
    def from_dict(cls, data: dict) -> "FileConfig":
        """Build a FileConfig from raw TOML data, coercing values tolerantly."""
        ignore_raw = data.get("default_ignore_list")
        if isinstance(ignore_raw, list):
            ignore_list = tuple(str(x) for x in ignore_raw)
        else:
            ignore_list = ("*.tmp", "desktop.ini", "Thumbs.db", "~*")

        return cls(
            seven_zip_path=_as_str(data.get("seven_zip_path"), r"C:\Program Files\7-Zip\7z.exe"),
            default_mode=_as_str(data.get("default_mode"), "copy"),
            default_archive=_as_bool(data.get("default_archive"), False),
            default_archive_versions=_as_bool(data.get("default_archive_versions"), False),
            default_archive_encrypt=_as_bool(data.get("default_archive_encrypt"), False),
            default_retention=_as_int(data.get("default_retention"), DEFAULT_RETENTION),
            default_watch=_as_bool(data.get("default_watch"), False),
            default_interval=_as_int(data.get("default_interval"), DEFAULT_INTERVAL),
            default_watch_interval=_as_int(data.get("default_watch_interval"), DEFAULT_WATCH_INTERVAL),
            default_debounce=_as_int(data.get("default_debounce"), DEFAULT_DEBOUNCE),
            default_min_interval=_as_int(data.get("default_min_interval"), DEFAULT_MIN_INTERVAL),
            default_ignore_list=ignore_list,
        )


# --- Modes ---


class BackupMode(StrEnum):
    """Fixed backup synchronization strategies."""

    COPY = "copy"
    MIRROR = "mirror"
    VERSIONING = "versioning"


# --- Profile Files ---


class ConfigEntry(TypedDict, total=False):
    """A single backup configuration inside a profile's [configs] table."""

    source: str
    destination: str
    mode: BackupMode
    archive: bool
    archive_versions: bool
    archive_encrypt: bool
    retention: int
    ignore_list: list[str]
    watch: bool
    interval: int
    debounce: int
    min_interval: int


class ProfileFile(TypedDict, total=False):
    """Shape of a profile TOML file — root fields are fallbacks for [configs]."""

    profile: str
    description: str
    mode: BackupMode
    archive: bool
    archive_versions: bool
    archive_encrypt: bool
    retention: int
    ignore_list: list[str]
    watch: bool
    interval: int
    debounce: int
    min_interval: int
    configs: dict[str, ConfigEntry]


@dataclass(frozen=True)
class ResolvedConfig:
    """Fully resolved configuration with profile-level and global-level fallbacks applied."""

    source: str
    destination: str
    mode: BackupMode
    archive: bool
    archive_versions: bool
    archive_encrypt: bool
    retention: int
    ignore_patterns: list[str]
    watch: bool
    interval: int
    debounce: int
    min_interval: int

    @classmethod
    def resolve(
        cls,
        c_data: ConfigEntry,
        profile_data: ProfileFile | None = None,
        global_config: FileConfig | None = None,
        default_retention: int | None = None,
    ) -> "ResolvedConfig":
        """Resolve config-level settings with profile-level and global fallbacks."""
        p_data = profile_data or {}
        if global_config is not None:
            g_cfg = global_config
        else:
            try:
                from backup_handler.core.config import settings

                g_cfg = settings.file
            except Exception:
                g_cfg = FileConfig()

        raw_mode = c_data.get("mode", p_data.get("mode", g_cfg.default_mode))
        mode = BackupMode(str(raw_mode).lower()) if str(raw_mode).lower() in BackupMode else BackupMode.COPY

        archive = _as_bool(c_data.get("archive", p_data.get("archive", g_cfg.default_archive)))
        default_arch_ver = (
            g_cfg.default_archive_versions
            if "archive_versions" not in c_data and "archive_versions" not in p_data
            else archive
        )
        archive_versions = _as_bool(c_data.get("archive_versions", p_data.get("archive_versions", default_arch_ver)))
        archive_encrypt = _as_bool(
            c_data.get("archive_encrypt", p_data.get("archive_encrypt", g_cfg.default_archive_encrypt))
        )

        fallback_retention = default_retention if default_retention is not None else g_cfg.default_retention
        retention = _as_int(c_data.get("retention", p_data.get("retention", fallback_retention)), fallback_retention)
        if retention <= 0:
            retention = 1

        ignore_pats = (
            list(g_cfg.default_ignore_list) + list(p_data.get("ignore_list", [])) + list(c_data.get("ignore_list", []))
        )
        watch = _as_bool(c_data.get("watch", p_data.get("watch", g_cfg.default_watch)))

        default_interval = g_cfg.default_watch_interval if watch else g_cfg.default_interval
        interval = _as_int(c_data.get("interval", p_data.get("interval", default_interval)), default_interval)
        debounce = _as_int(
            c_data.get("debounce", p_data.get("debounce", g_cfg.default_debounce)),
            g_cfg.default_debounce,
        )
        min_interval = _as_int(
            c_data.get("min_interval", p_data.get("min_interval", g_cfg.default_min_interval)),
            g_cfg.default_min_interval,
        )

        return cls(
            source=_as_str(c_data.get("source")),
            destination=_as_str(c_data.get("destination")),
            mode=mode,
            archive=archive,
            archive_versions=archive_versions,
            archive_encrypt=archive_encrypt,
            retention=retention,
            ignore_patterns=ignore_pats,
            watch=watch,
            interval=max(1, interval),
            debounce=max(0, debounce),
            min_interval=max(0, min_interval),
        )

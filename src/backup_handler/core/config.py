import logging
import os
from dataclasses import dataclass, fields
from pathlib import Path

from dotenv import load_dotenv

from backup_handler.core.utils import read_toml
from backup_handler.models import FileConfig

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]

env_file = PROJECT_ROOT / ".env"
if env_file.exists():
    load_dotenv(env_file)


def _load_file_config() -> FileConfig:
    """Read config.toml and coerce its contents into a FileConfig model."""
    data = read_toml(PROJECT_ROOT / "config.toml") or {}
    if not isinstance(data, dict):
        logger.warning("config.toml did not contain a table; using defaults.")
        data = {}

    # config.toml wraps its keys in a [global] table.
    if "global" in data:
        data = data["global"]

    known = {f.name for f in fields(FileConfig)}
    for key in data:
        if key not in known:
            logger.warning(f"Ignoring unknown config.toml key '{key}'.")

    return FileConfig.from_dict(data)


@dataclass(frozen=True)
class Settings:
    """All runtime configuration settings, loaded from environment and config.toml."""

    # Credentials
    backup_password: str
    # Paths
    seven_zip_path: Path
    profiles_dir: Path
    # Runtime FileConfig
    file: FileConfig

    @property
    def default_retention(self) -> int:
        return self.file.default_retention

    @property
    def default_mode(self) -> str:
        return self.file.default_mode

    @classmethod
    def load(cls, file: FileConfig) -> "Settings":
        """Build runtime settings: environment wins, then config.toml, then defaults."""
        return cls(
            backup_password=os.getenv("BACKUP_PASSWORD", ""),
            seven_zip_path=Path(os.getenv("SEVEN_ZIP_PATH") or file.seven_zip_path),
            profiles_dir=PROJECT_ROOT / "profiles",
            file=file,
        )


settings = Settings.load(_load_file_config())

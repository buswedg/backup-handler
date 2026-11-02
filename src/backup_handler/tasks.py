import json
import logging

from backup_handler.models import ConfigEntry
from backup_handler.services.backup_manager import BackupManager
from backup_handler.services.backup_watcher import BackupWatcher

logger = logging.getLogger(__name__)


# --- Backup Operations ---


def run_manual_backup(manager: BackupManager, c_data: ConfigEntry) -> bool:
    """Run a one-off backup from raw configuration data."""
    return manager.run_raw_config("manual", "direct_run", c_data, global_ignore_list=[])


def run_manual_restore(
    manager: BackupManager,
    c_data: ConfigEntry,
    version: str | None = None,
    remove_orphans: bool = False,
) -> bool:
    """Run a one-off restore from raw configuration data."""
    return manager.restore_raw_config(
        "manual",
        "direct_run",
        c_data,
        version=version,
        remove_orphans=remove_orphans,
    )


def run_direct(
    manager: BackupManager,
    raw_data: str,
    mode: str,
    version: str | None = None,
    remove_orphans: bool = False,
) -> bool:
    """
    Parse a stdin JSON payload and run it as a backup or restore.
    Args:
        manager: The active BackupManager.
        raw_data: Raw JSON payload read from stdin.
        mode: The execution mode ("backup" or "restore").
        version: Specific version timestamp to restore.
        remove_orphans: Whether to delete files in target not present in backup.
    Returns:
        True if the operation succeeded, False otherwise.
    """
    c_data: ConfigEntry = json.loads(raw_data)
    if mode == "restore":
        return manager.restore_raw_config(
            "stdin",
            "direct_run",
            c_data,
            version=version,
            remove_orphans=remove_orphans,
        )
    return manager.run_raw_config("stdin", "direct_run", c_data, global_ignore_list=[])


def run_profile_backup(manager: BackupManager, profile_name: str, config_name: str | None = None) -> bool:
    """Run a profile (all configs) or a single config within it."""
    if config_name:
        return manager.run_config(profile_name, config_name)
    return manager.run_profile(profile_name)


def run_profile_restore(
    manager: BackupManager,
    profile_name: str,
    config_name: str | None = None,
    version: str | None = None,
    remove_orphans: bool = False,
) -> bool:
    """Restore a profile (all configs) or a single config within it."""
    if config_name:
        return manager.restore_config(
            profile_name,
            config_name,
            version=version,
            remove_orphans=remove_orphans,
        )
    return manager.restore_profile(profile_name, remove_orphans=remove_orphans)


def run_config_backup_search(manager: BackupManager, config_name: str) -> bool:
    """Run the first config matching a key across all profiles."""
    for p_name, p_data in manager.profiles.items():
        if config_name in p_data.get("configs", {}):
            return manager.run_config(p_name, config_name)
    logger.error(f"Config '{config_name}' not found in any profile.")
    return False


def run_config_restore_search(
    manager: BackupManager,
    config_name: str,
    version: str | None = None,
    remove_orphans: bool = False,
) -> bool:
    """Restore the first config matching a key across all profiles."""
    for p_name, p_data in manager.profiles.items():
        if config_name in p_data.get("configs", {}):
            return manager.restore_config(
                p_name,
                config_name,
                version=version,
                remove_orphans=remove_orphans,
            )
    logger.error(f"Config '{config_name}' not found in any profile.")
    return False


def run_watch(
    manager: BackupManager,
    profile_name: str | None = None,
    config_name: str | None = None,
    interval_override: int | None = None,
    once: bool = False,
) -> bool:
    """Run a continuous watch loop over selected configs."""
    return BackupWatcher(manager).watch(
        profile_name=profile_name,
        config_name=config_name,
        interval_override=interval_override,
        once=once,
    )

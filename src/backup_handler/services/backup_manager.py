import logging
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from backup_handler.core import config
from backup_handler.core.utils import read_toml, run_command, should_ignore
from backup_handler.models import BackupMode, ConfigEntry, ProfileFile, ResolvedConfig

logger = logging.getLogger(__name__)

VERSION_PATTERN = re.compile(r"^backup_\d{8}_\d{6}$")


class BackupManager:
    """Orchestrate backup and restore operations across configured profiles."""

    def __init__(self, dry_run: bool = False) -> None:
        """Load backup profile definitions and resolve the 7-Zip executable."""
        self.dry_run = dry_run
        self.profiles: dict[str, ProfileFile] = {}

        profiles_dir = config.settings.profiles_dir

        if not profiles_dir.exists() or not profiles_dir.is_dir():
            logger.warning(f"Profiles directory does not exist: {profiles_dir}")
        else:
            try:
                for file in sorted(profiles_dir.iterdir()):
                    if file.suffix == ".toml" and not file.name.endswith(".dist.toml"):
                        p_name = file.stem
                        p_data = read_toml(file)
                        if not p_data:
                            raise ValueError(f"Profile '{p_name}' data is empty or invalid.")
                        self.profiles[p_name] = p_data
            except Exception as e:
                logger.critical(f"Failed to load configurations from {profiles_dir}: {e}")
                raise SystemExit(1)

        seven_zip = config.settings.seven_zip_path
        self.seven_zip: str | None = str(seven_zip) if seven_zip.exists() else None

    def list_profiles(self) -> str:
        """Render a summary of loaded profiles and configurations."""
        lines = ["Backup Profiles"]
        if not self.profiles:
            lines.append("No profiles configured.")
            return "\n".join(lines)

        for p_name, p_data in self.profiles.items():
            desc = p_data.get("description", "No description")
            lines.append(f"\nProfile: {p_name} ({desc})")
            ignores = p_data.get("ignore_list", [])
            if ignores:
                lines.append(f"  Global Ignores: {', '.join(ignores)}")
            configs = p_data.get("configs", {})
            for c_name, c_data in configs.items():
                mode = c_data.get("mode", p_data.get("mode", "copy"))
                archive = c_data.get("archive", p_data.get("archive", False))
                retention = c_data.get("retention", p_data.get("retention", config.settings.default_retention))
                lines.append(f"  - Config: {c_name}")
                lines.append(f"    Source:      {c_data.get('source')}")
                lines.append(f"    Destination: {c_data.get('destination')}")
                lines.append(f"    Mode:        {mode} (Archive: {archive})")
                if mode == BackupMode.VERSIONING:
                    lines.append(f"    Retention:   {retention}")

        return "\n".join(lines)

    def run_all(self) -> bool:
        """Execute all configured backup profiles, returning True when every profile succeeded."""
        logger.info("Executing all configured backup profiles...")
        success = True
        for p_name in self.profiles:
            if not self.run_profile(p_name):
                success = False
        return success

    def run_profile(self, profile_name: str) -> bool:
        """
        Execute all configs inside a specific profile.
        Args:
            profile_name: The name of the profile to execute.
        Returns:
            True if all configs succeeded, False otherwise.
        """
        if profile_name not in self.profiles:
            logger.error(f"Profile '{profile_name}' not found.")
            return False

        logger.info(f"Running profile: {profile_name}")
        profile_data = self.profiles[profile_name]
        configs = profile_data.get("configs", {})

        success = True
        for c_name in configs:
            if not self.run_config(profile_name, c_name):
                success = False

        return success

    def run_raw_config(
        self,
        profile_name: str,
        config_name: str,
        c_data: ConfigEntry,
        global_ignore_list: list[str] | None = None,
        profile_data: ProfileFile | None = None,
    ) -> bool:
        """Run a backup configuration from a raw config dictionary."""
        resolved = ResolvedConfig.resolve(
            c_data,
            profile_data=profile_data,
            default_retention=config.settings.default_retention,
        )

        ignore_patterns = list(global_ignore_list or []) + list(resolved.ignore_patterns)

        logger.info(f"Starting Backup Config: [{profile_name} -> {config_name}]")
        logger.info(f"  Source:      {resolved.source}")
        logger.info(f"  Destination: {resolved.destination}")
        logger.info(f"  Mode:        {resolved.mode} (Archive: {resolved.archive})")

        if not resolved.source or not Path(resolved.source).exists():
            logger.error(f"  Source path does not exist: {resolved.source}")
            return False

        if resolved.destination:
            abs_src = Path(resolved.source).resolve()
            abs_dst = Path(resolved.destination).resolve()
            if abs_src == abs_dst:
                logger.error(f"  Backup failed: Source and destination paths cannot be the same ({abs_src}).")
                return False
            if abs_dst.is_relative_to(abs_src):
                logger.error("  Backup failed: Destination path cannot be nested inside the source path.")
                logger.error(f"    Source:      {abs_src}")
                logger.error(f"    Destination: {abs_dst}")
                return False

        try:
            if resolved.archive:
                return self._run_archive_backup(
                    resolved.source,
                    resolved.destination,
                    resolved.mode,
                    resolved.retention,
                    ignore_patterns,
                    resolved.archive_encrypt,
                )
            else:
                return self._run_folder_backup(
                    resolved.source,
                    resolved.destination,
                    resolved.mode,
                    resolved.retention,
                    ignore_patterns,
                    resolved.archive_versions,
                    resolved.archive_encrypt,
                )
        except Exception as e:
            logger.error(f"  Backup failed due to unexpected error: {e}", exc_info=True)
            return False

    def run_config(self, profile_name: str, config_name: str) -> bool:
        """
        Run a specific configuration within a profile.
        Args:
            profile_name: The name of the profile containing the configuration.
            config_name: The name of the configuration to execute.
        Returns:
            True if the backup completed successfully, False otherwise.
        """
        if profile_name not in self.profiles:
            logger.error(f"Profile '{profile_name}' not found.")
            return False

        profile_data = self.profiles[profile_name]
        configs = profile_data.get("configs", {})
        if config_name not in configs:
            logger.error(f"Config '{config_name}' not found in profile '{profile_name}'.")
            return False

        return self.run_raw_config(
            profile_name,
            config_name,
            configs[config_name],
            profile_data=profile_data,
        )

    def _run_archive_backup(
        self,
        source: str,
        destination: str,
        mode: str,
        retention: int,
        ignore_patterns: list[str],
        archive_encrypt: bool = False,
    ) -> bool:
        """
        Backup directly into a 7z archive file.
        Args:
            source: Source directory path to backup.
            destination: Destination directory path where the archive will be saved.
            mode: The backup mode (e.g. "copy", "mirror", "versioning").
            retention: The number of backup versions to retain.
            ignore_patterns: Glob patterns of files/directories to ignore.
            archive_encrypt: Whether to encrypt the archive file.
        Returns:
            True if the archive was successfully created, False otherwise.
        """
        if not self.seven_zip:
            logger.error("  7-Zip executable not found. Cannot perform archived backup.")
            return False

        Path(destination).mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        archive_name = f"backup_{timestamp}.7z" if mode == BackupMode.VERSIONING else "backup.7z"
        archive_path = Path(destination) / archive_name

        logger.info(f"  Archiving source directly into: {archive_path}")

        # Build 7z command
        cmd = [self.seven_zip, "a", "-t7z", "-mx=5", "-ssw", str(archive_path), "."]
        cmd.extend(f"-xr!{pat}" for pat in ignore_patterns)

        if archive_encrypt:
            if not config.settings.backup_password:
                logger.error("  Backup failed: archive_encrypt is enabled but BACKUP_PASSWORD is not set in .env")
                return False
            cmd.append(f"-p{config.settings.backup_password}")
            cmd.append("-mhe=on")

        if self.dry_run:
            logger.info(f"  [DRY-RUN] Would execute 7z: {' '.join(cmd)}")
        else:
            success, output = run_command(cmd, cwd=source)
            if not success:
                logger.error(f"  7z compression failed:\n{output}")
                return False
            logger.info("  Archive created successfully.")

        if mode == BackupMode.VERSIONING:
            self._prune_versions(destination, retention, is_archive=True)

        return True

    def _run_folder_backup(
        self,
        source: str,
        destination: str,
        mode: str,
        retention: int,
        ignore_patterns: list[str],
        archive_versions: bool,
        archive_encrypt: bool = False,
    ) -> bool:
        """
        Backup files recursively as folders.
        Args:
            source: Source directory path to backup.
            destination: Destination directory path.
            mode: The backup mode (e.g. "copy", "mirror", "versioning").
            retention: The number of backup versions to retain.
            ignore_patterns: Glob patterns of files/directories to ignore.
            archive_versions: Whether to archive folder versions using 7-Zip.
            archive_encrypt: Whether to encrypt the archive if archive_versions is enabled.
        Returns:
            True if the backup completed successfully, False otherwise.
        """
        if mode == BackupMode.VERSIONING:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target_dir = Path(destination) / f"backup_{timestamp}"
            logger.info(f"  Creating versioned folder: {target_dir}")

            if archive_versions:
                # If archive versions is requested, directly compress source to backup_timestamp.7z
                if not self.seven_zip:
                    logger.error("  7-Zip not found; version archiving aborted.")
                    return False

                archive_path = Path(str(target_dir) + ".7z")
                cmd = [self.seven_zip, "a", "-t7z", "-mx=5", "-ssw", str(archive_path), "."]
                cmd.extend(f"-xr!{pat}" for pat in ignore_patterns)

                if archive_encrypt:
                    if not config.settings.backup_password:
                        logger.error(
                            "  Backup failed: archive_encrypt is enabled but BACKUP_PASSWORD is not set in .env"
                        )
                        return False

                    cmd.append(f"-p{config.settings.backup_password}")
                    cmd.append("-mhe=on")

                if self.dry_run:
                    logger.info(f"  [DRY-RUN] Would compress version directly to: {archive_path}")
                else:
                    Path(destination).mkdir(parents=True, exist_ok=True)
                    success, output = run_command(cmd, cwd=source)
                    if not success:
                        logger.error(f"  Failed version archiving:\n{output}")
                        return False
                    logger.info("  Archived version created.")
            else:
                self._copy_files(source, target_dir, ignore_patterns)

            self._prune_versions(destination, retention, is_archive=archive_versions)
            return True

        elif mode == BackupMode.MIRROR:
            self._copy_files(source, destination, ignore_patterns)
            self._clean_mirror_orphans(source, destination, ignore_patterns)
            return True

        else:  # "copy" mode
            self._copy_files(source, destination, ignore_patterns)
            return True

    def _copy_files(self, source: str, target: str | Path, ignore_patterns: list[str]) -> None:
        """
        Perform an optimized differential copy.
        Args:
            source: Source directory path to copy files from.
            target: Target directory path to copy files to.
            ignore_patterns: Glob patterns of files/directories to ignore.
        """
        logger.info(f"  Synchronizing files to: {target}")

        target_path = Path(target)
        if not self.dry_run:
            target_path.mkdir(parents=True, exist_ok=True)

        tasks: list[tuple[str, str, str]] = []
        skipped = 0

        for root, dirs, files in os.walk(source):
            rel_root = Path(root).relative_to(Path(source))
            if rel_root == Path("."):
                rel_root = Path()

            # In-place directories pruning
            dirs[:] = [d for d in dirs if not should_ignore(str(rel_root / d), d, ignore_patterns)]

            # Replicate directory structure (including empty folders)
            for d in dirs:
                dst_dir = target_path / rel_root / d
                if not self.dry_run:
                    dst_dir.mkdir(parents=True, exist_ok=True)

            for file in files:
                rel_file_path = rel_root / file
                if should_ignore(str(rel_file_path), file, ignore_patterns):
                    continue

                src_file = Path(root) / file
                dst_file = target_path / rel_file_path

                try:
                    if dst_file.exists():
                        src_stat = src_file.stat()
                        dst_stat = dst_file.stat()
                        # Check size and modification time
                        if src_stat.st_size == dst_stat.st_size and abs(src_stat.st_mtime - dst_stat.st_mtime) < 1.0:
                            skipped += 1
                            continue
                except Exception as e:
                    logger.warning(f"  Could not stat destination file {rel_file_path}: {e}")

                tasks.append((str(src_file), str(dst_file), str(rel_file_path)))

        copied = 0
        failed = 0

        if tasks:

            def copy_single_file(src: str, dst: str, rel_path: str) -> tuple[str, str, Exception | None]:
                """Copy a single file, returning its status, path, and any error."""
                try:
                    if self.dry_run:
                        return "copied", rel_path, None
                    else:
                        Path(dst).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
                        return "copied", rel_path, None
                except Exception as ex:
                    return "failed", rel_path, ex

            max_workers = min(8, len(tasks))
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(copy_single_file, src, dst, rel_path): rel_path for src, dst, rel_path in tasks
                }
                for future in as_completed(futures):
                    status, rel_path, err = future.result()
                    if status == "copied":
                        copied += 1
                        if self.dry_run:
                            logger.info(f"  [DRY-RUN] Would copy: {rel_path}")
                        else:
                            logger.debug(f"  Copied: {rel_path}")
                    else:
                        failed += 1
                        logger.error(f"  Failed to copy {rel_path}: {err}")

        logger.info(f"  Synchronization complete: {copied} copied, {skipped} skipped, {failed} failed.")

    def _clean_mirror_orphans(self, source: str, target: str, ignore_patterns: list[str]) -> None:
        """
        Delete destination items not present in source.
        Args:
            source: Source directory path.
            target: Target directory path to clean up.
            ignore_patterns: Glob patterns of files/directories to ignore.
        """
        deleted_files = 0
        deleted_dirs = 0
        target_path = Path(target)

        logger.info("  Performing mirror cleanup (removing orphans)...")
        if self.dry_run and not target_path.exists():
            logger.info("  [DRY-RUN] Target directory does not exist yet. Mirror cleanup skipped.")
            return

        for root, dirs, files in os.walk(target, topdown=False):
            rel_root = Path(root).relative_to(Path(target))
            if rel_root == Path("."):
                rel_root = Path()

            # Explicit protection for versioning folders
            if str(rel_root).startswith(("backup_", "_backup_")):
                continue

            for file in files:
                if file.startswith(("backup_", "_backup_")):
                    continue
                rel_file_path = rel_root / file
                if should_ignore(str(rel_file_path), file, ignore_patterns):
                    continue

                src_file = Path(source) / rel_file_path
                if not src_file.exists():
                    dst_file = Path(root) / file
                    try:
                        if self.dry_run:
                            logger.info(f"  [DRY-RUN] Would delete file: {rel_file_path}")
                        else:
                            dst_file.unlink()
                            logger.info(f"  Deleted orphaned file: {rel_file_path}")
                        deleted_files += 1
                    except Exception as e:
                        logger.error(f"  Failed to delete file {rel_file_path}: {e}")

            for d in dirs:
                rel_dir_path = rel_root / d
                if str(rel_dir_path).startswith(("backup_", "_backup_")):
                    continue
                if should_ignore(str(rel_dir_path), d, ignore_patterns):
                    continue

                src_dir = Path(source) / rel_dir_path
                if not src_dir.exists():
                    dst_dir = Path(root) / d
                    try:
                        if self.dry_run:
                            logger.info(f"  [DRY-RUN] Would delete folder: {rel_dir_path}")
                        else:
                            shutil.rmtree(dst_dir)
                            logger.info(f"  Deleted orphaned folder: {rel_dir_path}")
                        deleted_dirs += 1
                    except Exception as e:
                        logger.error(f"  Failed to delete folder {rel_dir_path}: {e}")

        logger.info(f"  Mirror cleanup finished: {deleted_files} files, {deleted_dirs} folders removed.")

    def _prune_versions(self, destination: str, retention: int, is_archive: bool) -> None:
        """
        Keep only the most recent versions up to the retention limit.
        Args:
            destination: Destination directory containing versions.
            retention: The maximum number of backup versions to keep.
            is_archive: Whether the versions are archived files (.7z).
        """
        destination_path = Path(destination)
        if not destination_path.exists():
            return

        versions = self._get_available_versions(destination, is_archive)

        if len(versions) > retention:
            to_delete = versions[: len(versions) - retention]
            logger.info(f"  Pruning {len(to_delete)} old backup versions (Limit: {retention})...")
            for item in to_delete:
                path = destination_path / item
                try:
                    if self.dry_run:
                        logger.info(f"    [DRY-RUN] Would delete old version: {item}")
                    else:
                        if path.is_dir():
                            shutil.rmtree(path)
                        else:
                            path.unlink()
                        logger.info(f"    Successfully pruned version: {item}")
                except Exception as e:
                    logger.error(f"    Failed to prune version {item}: {e}")

    def _get_available_versions(self, destination: str, is_archive: bool | None = None) -> list[str]:
        """
        Return the sorted list of available version directories/archives.
        Args:
            destination: Destination directory containing versions.
            is_archive: Optional filter. If None, returns all valid version folders and .7z archives.
        Returns:
            Sorted list of available version filenames or directory names.
        """
        destination_path = Path(destination)
        if not destination_path.exists():
            return []

        versions: list[str] = []
        for item in destination_path.iterdir():
            if is_archive is True and item.suffix != ".7z":
                continue
            if is_archive is False and item.is_file():
                continue

            if VERSION_PATTERN.match(item.stem) and (item.is_dir() or item.suffix == ".7z"):
                versions.append(item.name)

        versions.sort()
        return versions

    def get_available_versions(self, destination: str, is_archive: bool | None = None) -> list[str]:
        """Return the sorted list of restore-ready versions for a destination."""
        return self._get_available_versions(destination, is_archive)

    def restore_raw_config(
        self,
        profile_name: str,
        config_name: str,
        c_data: ConfigEntry,
        version: str | None = None,
        remove_orphans: bool = False,
        profile_data: ProfileFile | None = None,
    ) -> bool:
        """Restore files from backup (destination) back to source from a raw config dictionary."""
        resolved = ResolvedConfig.resolve(
            c_data,
            profile_data=profile_data,
            default_retention=config.settings.default_retention,
        )

        source = resolved.source
        destination = resolved.destination
        mode = resolved.mode
        archive = resolved.archive
        archive_versions = resolved.archive_versions
        archive_encrypt = resolved.archive_encrypt

        logger.info(f"Starting Restore Config: [{profile_name} -> {config_name}]")
        logger.info(f"  Backup Folder (From): {destination}")
        logger.info(f"  Target Source (To):   {source}")

        if not destination or not Path(destination).exists():
            logger.error(f"  Backup destination folder does not exist: {destination}")
            return False

        # Identify target files to restore
        restore_src: Path | None = None
        is_zip = False

        if mode == BackupMode.VERSIONING:
            versions = self._get_available_versions(destination)
            if not versions:
                logger.error(f"  No versions found in {destination} to restore.")
                return False

            if version:
                matching = [v for v in versions if version in v]
                if not matching:
                    logger.error(f"  Specified version '{version}' not found. Available: {', '.join(versions)}")
                    return False
                selected_version = matching[-1]
            else:
                selected_version = versions[-1]
                logger.info(f"  No specific version requested. Defaulting to latest version: {selected_version}")

            restore_src = Path(destination) / selected_version
            is_zip = restore_src.suffix == ".7z" or archive_versions or archive
        else:
            if archive:
                restore_src = Path(destination) / "backup.7z"
                is_zip = True
            else:
                restore_src = Path(destination)
                is_zip = False

        if not restore_src.exists():
            logger.error(f"  Restore source item does not exist: {restore_src}")
            return False

        # Execute restore
        if is_zip:
            if not self.seven_zip:
                logger.error("  7-Zip executable not found. Cannot extract backup archive.")
                return False

            if remove_orphans:
                temp_restore = config.PROJECT_ROOT / f"temp_restore_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                cmd = [self.seven_zip, "x", str(restore_src), f"-o{temp_restore}", "-y"]

                if archive_encrypt:
                    if not config.settings.backup_password:
                        logger.error(
                            "  Restore failed: archive_encrypt is enabled but BACKUP_PASSWORD is not set in .env"
                        )
                        return False
                    cmd.append(f"-p{config.settings.backup_password}")

                if self.dry_run:
                    logger.info(
                        f"  [DRY-RUN] Would extract archive to temp folder and mirror to source: "
                        f"{restore_src} -> {source}"
                    )
                    logger.info(f"  [DRY-RUN] Would execute 7z extraction: {' '.join(cmd)}")
                    logger.info(f"  [DRY-RUN] Would perform mirror synchronization from {temp_restore} to {source}")
                    return True
                else:
                    try:
                        temp_restore.mkdir(parents=True, exist_ok=True)
                        logger.info(f"  Extracting archive to temporary folder: {restore_src} -> {temp_restore}")
                        success, output = run_command(cmd)
                        if not success:
                            logger.error(f"  7-Zip extraction failed:\n{output}")
                            return False

                        logger.info("  Restore archive extracted successfully. Performing mirror restoration...")
                        self._copy_files(str(temp_restore), source, ignore_patterns=[])
                        self._clean_mirror_orphans(str(temp_restore), source, ignore_patterns=[])
                        logger.info("  Mirror restore complete.")
                        return True
                    finally:
                        if temp_restore.exists():
                            shutil.rmtree(temp_restore, ignore_errors=True)
            else:
                logger.info(f"  Extracting archive: {restore_src} -> {source}")
                cmd = [self.seven_zip, "x", str(restore_src), f"-o{source}", "-y"]

                if archive_encrypt:
                    if not config.settings.backup_password:
                        logger.error(
                            "  Restore failed: archive_encrypt is enabled but BACKUP_PASSWORD is not set in .env"
                        )
                        return False
                    cmd.append(f"-p{config.settings.backup_password}")

                if self.dry_run:
                    logger.info(f"  [DRY-RUN] Would execute 7z extraction: {' '.join(cmd)}")
                    return True
                else:
                    Path(source).mkdir(parents=True, exist_ok=True)
                    success, output = run_command(cmd)
                    if not success:
                        logger.error(f"  7-Zip extraction failed:\n{output}")
                        return False
                    logger.info("  Restore archive extracted successfully.")
                    return True
        else:
            logger.info(f"  Restoring folder contents: {restore_src} -> {source}")
            # Run recursive copy (using empty ignore list to ensure all backed up files restore)
            self._copy_files(str(restore_src), source, ignore_patterns=[])
            if remove_orphans:
                self._clean_mirror_orphans(str(restore_src), source, ignore_patterns=[])
            return True

    def restore_config(
        self,
        profile_name: str,
        config_name: str,
        version: str | None = None,
        remove_orphans: bool = False,
    ) -> bool:
        """
        Restore files from backup (destination) back to source.
        Args:
            profile_name: The name of the profile containing the configuration.
            config_name: The name of the configuration to restore.
            version: Specific version identifier to restore.
            remove_orphans: Whether to delete files in target not present in backup.
        Returns:
            True if the restore completed successfully, False otherwise.
        """
        if profile_name not in self.profiles:
            logger.error(f"Profile '{profile_name}' not found.")
            return False

        profile_data = self.profiles[profile_name]
        configs = profile_data.get("configs", {})
        if config_name not in configs:
            logger.error(f"Config '{config_name}' not found in profile '{profile_name}'.")
            return False

        return self.restore_raw_config(
            profile_name,
            config_name,
            configs[config_name],
            version=version,
            remove_orphans=remove_orphans,
            profile_data=profile_data,
        )

    def restore_profile(self, profile_name: str, remove_orphans: bool = False) -> bool:
        """
        Restore all configurations within a profile.
        Args:
            profile_name: The name of the profile to restore.
            remove_orphans: Whether to delete files in targets not present in backups.
        Returns:
            True if all configs restored successfully, False otherwise.
        """
        if profile_name not in self.profiles:
            logger.error(f"Profile '{profile_name}' not found.")
            return False

        logger.info(f"Restoring profile: {profile_name} (Remove Orphans: {remove_orphans})")
        profile_data = self.profiles[profile_name]
        configs = profile_data.get("configs", {})

        success = True
        for c_name in configs:
            if not self.restore_config(profile_name, c_name, remove_orphans=remove_orphans):
                success = False

        if success:
            logger.info(f"Profile '{profile_name}' restored successfully.")
        else:
            logger.error(f"Profile '{profile_name}' restore encountered errors.")
        return success

    def restore_all(self, remove_orphans: bool = False) -> bool:
        """Restore all configured backup profiles, returning True when every profile restored successfully."""
        logger.info("Restoring all configured backup profiles...")
        success = True
        for p_name in self.profiles:
            if not self.restore_profile(p_name, remove_orphans=remove_orphans):
                success = False
        return success

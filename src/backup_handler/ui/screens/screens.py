import logging
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from textual.binding import Binding
from textual.widget import Widget
from textual.widgets import DataTable, OptionList, Static
from textual.widgets.option_list import Option

from backup_handler.models import ResolvedConfig
from backup_handler.services.backup_watcher import BackupWatcher
from backup_handler.ui.screens.base import BaseOptionListScreen, BaseSearchTableScreen
from backup_handler.ui.screens.common import (
    ConfirmScreen,
    ProgressLogScreen,
    TextPromptScreen,
    WatchProgressScreen,
)

logger = logging.getLogger(__name__)


def _opt(label: str, opt_id: str, desc: str, available: bool = True, reason: str = "") -> Option:
    """Helper to build an Option with disabled state and reason tag."""
    header = label if available else f"{label} [dim]({reason})[/]"
    prompt = f"[bold $text]{header}[/]\n   [dim]{desc}[/dim]"
    return Option(prompt, id=opt_id, disabled=not available)


def _confirm_and_run(screen: Widget, prompt: str, title: str, task: Callable[[], Any]) -> None:
    """Helper to wrap a bulk task behind a Yes/No ConfirmScreen."""
    screen.app.push_screen(ConfirmScreen(prompt, lambda: screen.app.push_screen(ProgressLogScreen(title, task))))


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def _get_dir_size(path: Path) -> int:
    try:
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    except Exception:
        return 0


# --- Main Menu ---


class MainMenuScreen(BaseOptionListScreen):
    """Top-level launcher giving direct access to all core actions."""

    nav_label: str = "HOME"

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("q", "quit", "Exit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.sub_title = "Backup Handler"

    def compose_body(self) -> Iterable[Widget]:
        yield Static(id="summary")
        yield OptionList(id="options_list")

    def on_mount(self) -> None:
        super().on_mount()
        self.update_summary()

    def on_screen_resume(self) -> None:
        super().on_screen_resume()
        self.update_summary()

    def update_summary(self) -> None:
        self.app.update_manager()
        profiles = self.app.manager.profiles
        num_profiles = len(profiles)
        total_configs = sum(len(p.get("configs", {})) for p in profiles.values())
        mode_str = "[bold $error]DRY-RUN (Simulated)[/]" if self.app.dry_run else "[bold $success]LIVE (Active)[/]"
        summary_text = (
            f"[$text]Backup Handler[/] - [$warning]Select a backup operation or profile manager:[/]\n"
            f"[$text]Profiles:[/] [dim]{num_profiles}[/dim] · "
            f"[$text]Configurations:[/] [dim]{total_configs}[/dim] · "
            f"[$text]Mode:[/] {mode_str}"
        )
        self.query_one("#summary", Static).update(summary_text)
        self.refresh_options()

    def get_options(self) -> list[Option | None]:
        return [
            Option(
                "[bold $text]>  MANAGE PROFILES[/]\n"
                "   [dim]Browse and manage backup profile definitions and source/destination mappings[/dim]",
                id="opt_manage_profiles",
            ),
            None,
            Option(
                "[bold $text]▶  RUN BACKUP (ALL PROFILES)[/]\n"
                "   [dim]Execute full backup across all configured profiles and targets[/dim]",
                id="opt_backup_all",
            ),
            None,
            Option(
                "[bold $text]>  RUN RESTORE (ALL PROFILES)[/]\n"
                "   [dim]Execute full restore across all configured profiles and targets[/dim]",
                id="opt_restore_all",
            ),
            None,
            Option(
                "[bold $text]⇄  TOGGLE SIMULATION MODE[/]\n"
                "   [dim]Switch between live backup execution and dry-run simulation mode[/dim]",
                id="opt_simulation_mode",
            ),
            None,
            Option(
                "[$error]✕  EXIT[/]\n   [dim]Exit Backup Handler[/dim]",
                id="opt_exit",
            ),
        ]

    def on_option_selected(self, option_id: str | None, option_prompt: str) -> None:
        if option_id == "opt_exit":
            self.app.exit()
        elif option_id == "opt_manage_profiles":
            self.app.push_screen(ProfileListScreen())
        elif option_id == "opt_backup_all":
            _confirm_and_run(
                self,
                "Run backup for ALL configured profiles?",
                "Backup All Profiles",
                self.app.manager.run_all,
            )
        elif option_id == "opt_restore_all":
            _confirm_and_run(
                self,
                "Run restore for ALL configured profiles?",
                "Restore All Profiles",
                self.app.manager.restore_all,
            )
        elif option_id == "opt_simulation_mode":
            self.app.toggle_dry_run()
            self.update_summary()

    def action_quit(self) -> None:
        self.app.exit()


# --- Profile Operations ---


class ProfileListScreen(BaseOptionListScreen):
    """Select a profile to view or manage."""

    nav_label: str = "PROFILES"

    def __init__(self) -> None:
        super().__init__()
        self.sub_title = "Profiles"

    def compose_body(self) -> Iterable[Widget]:
        summary_text = "[$text]Profiles[/] - [$warning]Select a backup profile to inspect or run:[/]"
        yield Static(summary_text, id="summary")
        yield OptionList(id="options_list")

    def get_options(self) -> list[Option | None]:
        self.app.update_manager()
        opts: list[Option | None] = []
        for idx, p_name in enumerate(sorted(self.app.manager.profiles.keys())):
            if idx > 0:
                opts.append(None)
            p_title = self.app.manager.profiles[p_name].get("profile", p_name)
            opts.append(
                Option(
                    f"[bold $text]>  {p_title.upper()} ({p_name})[/]\n"
                    f"   [dim]Manage configurations and triggers for {p_title}[/dim]",
                    id=p_name,
                )
            )
        return opts

    def on_option_selected(self, option_id: str | None, option_prompt: str) -> None:
        if option_id:
            self.app.push_screen(ProfileDetailScreen(option_id))


class ProfileDetailScreen(BaseOptionListScreen):
    """Operations for a selected profile."""

    nav_label: str = "PROFILE"

    def __init__(self, profile_name: str) -> None:
        super().__init__()
        self.profile_name = profile_name
        self.sub_title = f"Profile ({profile_name})"
        self.has_src: bool = False
        self.has_dst: bool = False

    def compose_body(self) -> Iterable[Widget]:
        yield Static(id="profile_title")
        yield OptionList(id="options_list")

    def on_mount(self) -> None:
        super().on_mount()
        self.update_view()

    def on_screen_resume(self) -> None:
        super().on_screen_resume()
        self.update_view()

    def update_view(self) -> None:
        self.app.update_manager()
        profile_data = self.app.manager.profiles.get(self.profile_name)
        if not profile_data:
            self.app.pop_screen()
            return
        profile_title = profile_data.get("profile", self.profile_name)
        configs = profile_data.get("configs", {})

        resolved_configs = [ResolvedConfig.resolve(c, profile_data=profile_data) for c in configs.values()]
        self.has_src = any(r.source and Path(r.source).exists() for r in resolved_configs)
        self.has_dst = any(r.destination and Path(r.destination).exists() for r in resolved_configs)

        summary_text = (
            f"[$text]{profile_title.upper()}[/] - [$warning]Select a profile operation:[/]\n"
            f"[$text]Profile Name:[/] [dim]{self.profile_name}[/dim] · "
            f"[$text]Configurations:[/] [dim]{len(configs)} defined[/dim]"
        )
        self.query_one("#profile_title", Static).update(summary_text)
        self.refresh_options()

    def get_options(self) -> list[Option | None]:
        return [
            Option(
                "[bold $text]>  MANAGE CONFIGURATIONS[/]\n"
                "   [dim]Browse and configure individual target directories and sync strategies[/dim]",
                id="opt_manage_configs",
            ),
            None,
            _opt(
                "▶  RUN BACKUP (ALL CONFIGS)",
                "opt_run_backup",
                f"Execute backup for all configurations in {self.profile_name}",
                self.has_src,
                "Source Missing",
            ),
            None,
            _opt(
                ">  RUN RESTORE (ALL CONFIGS)",
                "opt_run_restore",
                f"Execute restore for all configurations in {self.profile_name}",
                self.has_dst,
                "Destination Missing",
            ),
        ]

    def on_option_selected(self, option_id: str | None, option_prompt: str) -> None:
        if option_id == "opt_manage_configs":
            self.app.push_screen(ConfigBrowseScreen(filter_profile=self.profile_name))
        elif option_id == "opt_run_backup" and self.has_src:
            _confirm_and_run(
                self,
                f"Run backup for all configs in '{self.profile_name}'?",
                f"Profile Backup: {self.profile_name}",
                lambda: self.app.manager.run_profile(self.profile_name),
            )
        elif option_id == "opt_run_restore" and self.has_dst:
            _confirm_and_run(
                self,
                f"Run restore for all configs in '{self.profile_name}'?",
                f"Profile Restore: {self.profile_name}",
                lambda: self.app.manager.restore_profile(self.profile_name),
            )


# --- Configuration Browser ---


class ConfigBrowseScreen(BaseSearchTableScreen):
    """Search table across configurations for a selected profile."""

    nav_label: str = "CONFIGS"

    def __init__(self, filter_profile: str | None = None) -> None:
        super().__init__()
        self.filter_profile = filter_profile
        self.sub_title = f"{filter_profile.upper()} CONFIGURATIONS" if filter_profile else "Configurations"

    def setup_columns(self, table: DataTable) -> None:
        table.add_columns("Profile", "Configuration", "Mode", "Source", "Destination")

    def get_records(self) -> list[tuple[str, str, str, str, str]]:
        self.app.update_manager()
        records: list[tuple[str, str, str, str, str]] = []
        for p_name, p_data in sorted(self.app.manager.profiles.items()):
            if self.filter_profile and p_name != self.filter_profile:
                continue
            for c_name, c_data in sorted(p_data.get("configs", {}).items()):
                resolved = ResolvedConfig.resolve(c_data, profile_data=p_data)
                records.append((p_name, c_name, str(resolved.mode), resolved.source, resolved.destination))
        return records

    def match_record(self, record: tuple[str, str, str, str, str], filter_text: str) -> bool:
        ft = filter_text.lower()
        return any(ft in field.lower() for field in record)

    def add_record_row(self, table: DataTable, record: tuple[str, str, str, str, str]) -> None:
        table.add_row(*record, key=f"{record[0]}::{record[1]}")

    def on_row_selected(self, row_key: str | None) -> None:
        if row_key and "::" in row_key:
            p_name, c_name = row_key.split("::", 1)
            self.app.push_screen(ConfigDetailScreen(p_name, c_name))


# --- Configuration Detail ---


class ConfigDetailScreen(BaseOptionListScreen):
    """Action and management hub for a single selected configuration."""

    nav_label: str = "CONFIG"

    def __init__(self, profile_name: str, config_name: str) -> None:
        super().__init__()
        self.profile_name = profile_name
        self.config_name = config_name
        self.sub_title = f"Config ({config_name})"
        self.c_data: dict = {}
        self.versions: list[str] = []
        self.src_exists: bool = False
        self.dst_exists: bool = False

    def compose_body(self) -> Iterable[Widget]:
        yield Static(id="config_details")
        yield OptionList(id="options_list")

    def on_mount(self) -> None:
        super().on_mount()
        self.update_view()

    def on_screen_resume(self) -> None:
        super().on_screen_resume()
        self.update_view()

    def update_view(self) -> None:
        self.app.update_manager()
        profile_data = self.app.manager.profiles.get(self.profile_name, {})
        configs = profile_data.get("configs", {})
        self.c_data = configs.get(self.config_name)
        if not self.c_data:
            self.app.pop_screen()
            return

        resolved = ResolvedConfig.resolve(self.c_data, profile_data=profile_data)
        self.dst_exists = bool(resolved.destination and Path(resolved.destination).exists())
        self.src_exists = bool(resolved.source and Path(resolved.source).exists())
        self.versions = self.app.manager.get_available_versions(resolved.destination) if self.dst_exists else []

        src_badge = "[green]✓[/]" if self.src_exists else "[red]✗ (missing)[/]"
        dst_badge = "[green]✓[/]" if self.dst_exists else "[yellow](will create)[/]"
        archive_badge = "7z Archive" if resolved.archive else "Folder"

        details = (
            f"[$text]{self.config_name.upper()}[/] - [$warning]Strategy: {resolved.mode.upper()} ({archive_badge})[/]\n"
            f"[$text]Source:[/] [dim]{resolved.source}[/dim] {src_badge} · "
            f"[$text]Destination:[/] [dim]{resolved.destination}[/dim] {dst_badge} · "
            f"[$text]Snapshots:[/] [dim]{len(self.versions)} available[/dim]"
        )
        self.query_one("#config_details", Static).update(details)
        self.refresh_options()

    def get_options(self) -> list[Option | None]:
        return [
            _opt(
                "▶  RUN BACKUP",
                "opt_run_backup",
                f"Execute immediate backup sync for {self.config_name}",
                self.src_exists,
                "Source Missing",
            ),
            None,
            _opt(
                ">  START BACKUP WATCHER",
                "opt_start_watcher",
                f"Start background file change monitoring and continuous backup for {self.config_name}",
                self.src_exists,
                "Source Missing",
            ),
            None,
            _opt(
                ">  RUN RESTORE (LATEST VERSION)",
                "opt_restore_latest",
                f"Restore latest available snapshot to original source path for {self.config_name}",
                self.dst_exists,
                "Destination Missing",
            ),
            None,
            _opt(
                ">  RUN RESTORE (SPECIFIC VERSION)",
                "opt_restore_version",
                f"Browse available historical snapshot versions to restore for {self.config_name}",
                self.dst_exists,
                "Destination Missing",
            ),
        ]

    def on_option_selected(self, option_id: str | None, option_prompt: str) -> None:
        if option_id == "opt_run_backup" and self.src_exists:
            self.app.push_screen(
                ProgressLogScreen(
                    f"Backup: {self.config_name}",
                    lambda: self.app.manager.run_config(self.profile_name, self.config_name),
                )
            )
        elif option_id == "opt_start_watcher" and self.src_exists:
            self.app.push_screen(WatchSetupScreen(profile_name=self.profile_name, config_name=self.config_name))
        elif option_id == "opt_restore_latest" and self.dst_exists:
            self.app.push_screen(
                ProgressLogScreen(
                    f"Restore: {self.config_name}",
                    lambda: self.app.manager.restore_config(self.profile_name, self.config_name),
                )
            )
        elif option_id == "opt_restore_version" and self.dst_exists:
            self.app.push_screen(SelectVersionScreen(self.profile_name, self.config_name, self.c_data))


# --- Watcher Setup ---


class WatchSetupScreen(BaseOptionListScreen):
    """Configure and launch the continuous background watcher."""

    nav_label: str = "WATCHER"

    def __init__(self, profile_name: str | None = None, config_name: str | None = None) -> None:
        super().__init__()
        self.profile_name = profile_name
        self.config_name = config_name
        target_name = config_name or profile_name or "All Configs"
        self.sub_title = f"Watch Setup ({target_name})"

    def compose_body(self) -> Iterable[Widget]:
        summary_text = "[$text]Watch Setup[/] - [$warning]Select a continuous backup trigger mode:[/]"
        yield Static(summary_text, id="summary")
        yield OptionList(id="options_list")

    def get_options(self) -> list[Option | None]:
        return [
            Option(
                "[bold $text]>  WATCH ON CHANGE (REAL-TIME DETECTION)[/]\n"
                "   [dim]Trigger immediate backup when file modification events are detected[/dim]",
                id="opt_watch_change",
            ),
            None,
            Option(
                "[bold $text]>  WATCH ON SCHEDULE (PERIODIC INTERVAL)[/]\n"
                "   [dim]Trigger recurring backup on a configured polling time interval[/dim]",
                id="opt_watch_schedule",
            ),
            None,
            Option(
                "[bold $text]>  DEFAULT MODE (USE CONFIGURATION)[/]\n"
                "   [dim]Use the profile and config file predefined watch behavior[/dim]",
                id="opt_watch_default",
            ),
        ]

    def on_option_selected(self, option_id: str | None, option_prompt: str) -> None:
        if not option_id:
            return

        watch_override = (
            True if option_id == "opt_watch_change" else (False if option_id == "opt_watch_schedule" else None)
        )
        watcher = BackupWatcher(self.app.manager)
        target_label = self.config_name or self.profile_name or "All Configs"

        def start_watch(interval_value: str) -> None:
            interval = int(interval_value) if interval_value.isdigit() and int(interval_value) > 0 else None
            self.app.pop_screen()
            self.app.push_screen(
                WatchProgressScreen(
                    f"Watcher: {target_label}",
                    task_func=lambda: watcher.watch(
                        profile_name=self.profile_name,
                        config_name=self.config_name,
                        interval_override=interval,
                        watch_override=watch_override,
                    ),
                    stop_func=watcher.stop,
                )
            )

        self.app.push_screen(TextPromptScreen("Interval (seconds)", "Leave blank for config default", start_watch))


# --- Version Selection ---


class SelectVersionScreen(BaseSearchTableScreen):
    """Search and select a historical backup version to restore."""

    nav_label: str = "VERSIONS"

    def __init__(self, profile_name: str, config_name: str, c_data: dict) -> None:
        super().__init__()
        self.profile_name = profile_name
        self.config_name = config_name
        self.c_data = c_data
        self.sub_title = f"Versions ({config_name})"

    def setup_columns(self, table: DataTable) -> None:
        table.add_columns("Version / File", "Modified Date", "Size", "Type")

    def get_records(self) -> list[dict]:
        self.app.update_manager()
        profile_data = self.app.manager.profiles.get(self.profile_name, {})
        configs = profile_data.get("configs", {})
        self.c_data = configs.get(self.config_name, self.c_data)
        resolved = ResolvedConfig.resolve(self.c_data, profile_data=profile_data)
        destination = resolved.destination

        if not destination or not Path(destination).exists():
            return []

        dest_path = Path(destination)
        version_names = sorted(self.app.manager.get_available_versions(destination), reverse=True)

        records: list[dict] = []
        for v_name in version_names:
            v_path = dest_path / v_name
            mtime_str, size_str, v_type = "-", "-", "Folder"
            if v_path.exists():
                try:
                    stat = v_path.stat()
                    mtime_str = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                    if v_path.is_file():
                        size_str = _format_size(stat.st_size)
                        v_type = "7Z Archive" if v_path.suffix == ".7z" else "File"
                    elif v_path.is_dir():
                        size_str = _format_size(_get_dir_size(v_path))
                        v_type = "Folder"
                except Exception:
                    pass

            records.append({"version": v_name, "mtime": mtime_str, "size": size_str, "type": v_type})
        return records

    def match_record(self, record: dict, filter_text: str) -> bool:
        term = filter_text.lower()
        return any(term in record[k].lower() for k in ("version", "mtime", "type"))

    def add_record_row(self, table: DataTable, record: dict) -> None:
        table.add_row(record["version"], record["mtime"], record["size"], record["type"], key=record["version"])

    def on_row_selected(self, row_key: str | None) -> None:
        if row_key:
            self.app.push_screen(
                ProgressLogScreen(
                    f"Restore Version: {row_key}",
                    lambda: self.app.manager.restore_config(self.profile_name, self.config_name, version=row_key),
                )
            )

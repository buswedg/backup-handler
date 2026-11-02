import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from backup_handler.core.utils import should_ignore
from backup_handler.models import DEFAULT_INTERVAL, DEFAULT_WATCH_INTERVAL, ResolvedConfig
from backup_handler.services.backup_manager import BackupManager

logger = logging.getLogger(__name__)

TICK_SECONDS = 1.0


class BackupWatcher:
    """Continuously runs backup configs on a schedule and/or when their sources change."""

    def __init__(self, manager: BackupManager, stop_event: threading.Event | None = None) -> None:
        self.manager = manager
        self.stop_event = stop_event or threading.Event()

    def stop(self) -> None:
        """Request the watch loop to stop after the current tick."""
        self.stop_event.set()

    def watch(
        self,
        profile_name: str | None = None,
        config_name: str | None = None,
        interval_override: int | None = None,
        once: bool = False,
        watch_override: bool | None = None,
    ) -> bool:
        """
        Run the watch loop over selected configs until interrupted, or a single pass when once=True.
        Args:
            profile_name: Restrict watching to this profile.
            config_name: Watch a specific config key (included regardless of its watch flag).
            interval_override: Override the poll/run interval for all watched configs.
            once: Perform a single check-and-backup pass, then exit.
            watch_override: Force change-driven (True) or interval (False) mode, ignoring the config flag.
        Returns:
            True if the loop ran, False if no configs were selected.
        """
        states = self._build_states(profile_name, config_name, interval_override, watch_override)
        if not states:
            logger.warning("No watch-enabled configs found to monitor.")
            return False

        logger.info(f"Watching {len(states)} backup config(s) for changes/schedule...")
        for state in states:
            mode = "change" if state["watch"] else "interval"
            logger.info(
                f"  Watching [{state['profile']} -> {state['config']}] "
                f"({mode}, interval={state['interval']}s, debounce={state['debounce']}s)"
            )

        try:
            while not self.stop_event.is_set():
                self._tick(states, once=once)
                if once:
                    break
                time.sleep(TICK_SECONDS)
        except KeyboardInterrupt:
            logger.info("Watch stopped by user.")
        return True

    def _build_states(
        self,
        profile_name: str | None,
        config_name: str | None,
        interval_override: int | None,
        watch_override: bool | None = None,
    ) -> list[dict[str, Any]]:
        """Select and resolve the configs to monitor."""
        states: list[dict[str, Any]] = []
        for p_name, p_data in self.manager.profiles.items():
            if profile_name and p_name != profile_name:
                continue
            for c_name, c_data in p_data.get("configs", {}).items():
                if config_name and c_name != config_name:
                    continue

                resolved = ResolvedConfig.resolve(c_data, profile_data=p_data)
                watch_flag = watch_override if watch_override is not None else resolved.watch
                if not watch_flag and not config_name:
                    continue

                interval = interval_override or (
                    DEFAULT_WATCH_INTERVAL
                    if watch_flag and resolved.interval == DEFAULT_INTERVAL
                    else resolved.interval
                )

                states.append(
                    {
                        "profile": p_name,
                        "config": c_name,
                        "source": resolved.source,
                        "ignore_patterns": resolved.ignore_patterns,
                        "watch": bool(watch_flag),
                        "interval": interval,
                        "debounce": resolved.debounce,
                        "min_interval": resolved.min_interval,
                        "fingerprint": None,
                        "last_backup_at": 0.0,
                        "next_scan_at": time.time(),
                        "pending_since": None,
                    }
                )
        return states

    def _tick(self, states: list[dict[str, Any]], once: bool = False) -> None:
        """Advance each config's state machine by one tick."""
        now = time.time()
        for state in states:
            self._tick_state(state, now, once=once)

    def _tick_state(self, state: dict[str, Any], now: float, once: bool = False) -> None:
        """Drive a single config: change detection or interval schedule."""
        if state["watch"]:
            self._tick_watch(state, now, once=once)
            return

        if once or now - state["last_backup_at"] >= state["interval"]:
            self._run_backup(state)
            state["last_backup_at"] = now

    def _tick_watch(self, state: dict[str, Any], now: float, once: bool = False) -> None:
        """Watch-mode state machine: scan on cadence, debounce changes, then back up."""
        source = state["source"]
        if not source or not Path(source).is_dir():
            return

        if state["pending_since"] is not None:
            # A change is awaiting a backup; skip rescans while cooling down after a recent backup.
            if state["last_backup_at"] and now - state["last_backup_at"] < state["min_interval"]:
                return

            fingerprint = self._fingerprint(source, state["ignore_patterns"])
            if fingerprint != state["fingerprint"]:
                state["fingerprint"] = fingerprint
                state["pending_since"] = now
                return

            if once or now - state["pending_since"] >= state["debounce"]:
                self._run_backup(state)
                state["last_backup_at"] = now
                state["pending_since"] = None
            return

        if not once and now < state["next_scan_at"]:
            return
        if not once:
            state["next_scan_at"] = now + state["interval"]

        fingerprint = self._fingerprint(source, state["ignore_patterns"])
        if fingerprint != state["fingerprint"]:
            state["fingerprint"] = fingerprint
            if once:
                if not state["last_backup_at"] or now - state["last_backup_at"] >= state["min_interval"]:
                    self._run_backup(state)
                    state["last_backup_at"] = now
            else:
                state["pending_since"] = now

    def _fingerprint(self, source: str, ignore_patterns: list[str]) -> dict[str, tuple[int, int]]:
        """Map relative file paths to (size, mtime_ns), honoring the config's ignore patterns."""
        fingerprint: dict[str, tuple[int, int]] = {}
        source_path = Path(source)

        for root, dirs, files in os.walk(source_path):
            rel_root = Path(root).relative_to(source_path)
            dirs[:] = [d for d in dirs if not should_ignore(str(rel_root / d), d, ignore_patterns)]
            for file in files:
                rel_file = rel_root / file
                if should_ignore(str(rel_file), file, ignore_patterns):
                    continue
                try:
                    stat = (source_path / rel_file).stat()
                    fingerprint[str(rel_file)] = (stat.st_size, stat.st_mtime_ns)
                except OSError:
                    continue

        return fingerprint

    def _run_backup(self, state: dict[str, Any]) -> None:
        """Execute the backup for a config through the existing manager."""
        profile_name = state["profile"]
        config_name = state["config"]
        logger.info(f"Watch: triggering backup [{profile_name} -> {config_name}]...")
        if not self.manager.run_config(profile_name, config_name):
            logger.error(f"Watch: backup failed for [{profile_name} -> {config_name}]")

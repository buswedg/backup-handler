import logging
from pathlib import Path

from textual.app import App

from backup_handler.services.backup_manager import BackupManager
from backup_handler.ui.screens.screens import MainMenuScreen

logger = logging.getLogger(__name__)


class BackupInteractive(App):
    TITLE = "BACKUP HANDLER"
    ENABLE_COMMAND_PALETTE = True
    CSS_PATH = str(Path(__file__).parent / "style.tcss")

    def __init__(self) -> None:
        super().__init__()
        self.dry_run = False
        self.manager = BackupManager(dry_run=self.dry_run)

    def update_manager(self) -> None:
        """Reload the manager to pick up profile or config changes."""
        self.manager = BackupManager(dry_run=self.dry_run)

    def toggle_dry_run(self) -> None:
        """Flip simulation mode and rebuild the manager with the new setting."""
        self.dry_run = not self.dry_run
        self.update_manager()

    def on_mount(self) -> None:
        self.theme = "textual-dark"
        self.push_screen(MainMenuScreen())

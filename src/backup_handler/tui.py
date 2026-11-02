import sys

from backup_handler.core.logger import setup_logger
from backup_handler.core.utils import enable_ansi_utf8
from backup_handler.ui.app import BackupInteractive

enable_ansi_utf8()


def main() -> None:
    """Launch the interactive TUI."""
    setup_logger(verbose=False, console=False)

    try:
        app = BackupInteractive()
        app.run()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()

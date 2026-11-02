import argparse
import sys

from backup_handler import tasks
from backup_handler.core.logger import setup_logger
from backup_handler.core.utils import enable_ansi_utf8
from backup_handler.models import BackupMode
from backup_handler.services.backup_manager import BackupManager

enable_ansi_utf8()


def build_parser() -> tuple[argparse.ArgumentParser, argparse.ArgumentParser]:
    """Construct the CLI argument parser, returning it with the profile subparser."""
    parser = argparse.ArgumentParser(description="Backup Manager CLI tool")
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Enable verbose (DEBUG) logging",
    )
    subparsers = parser.add_subparsers(dest="command", help="Execution mode")

    # --- Subcommand: manual ---
    m_parser = subparsers.add_parser("manual", help="Run a manual one-off backup or restore operation")
    m_parser.add_argument("-m", "--mode", choices=["backup", "restore"], default="backup", help="Execution mode")
    m_parser.add_argument("-s", "--src", required=True, help="Source directory path")
    m_parser.add_argument("-d", "--dst", required=True, help="Destination directory path")
    m_parser.add_argument("--type", choices=[m.value for m in BackupMode], default="copy", help="Sync style strategy")
    m_parser.add_argument("-a", "--archive", action="store_true", help="Enable 7-zip compression")
    m_parser.add_argument("--encrypt", action="store_true", help="Encrypt the archive")
    m_parser.add_argument("--retention", type=int, default=20, help="Prune limit (versioning mode only)")
    m_parser.add_argument("-i", "--ignore", action="append", default=[], help="Ignore patterns (e.g. *.tmp)")
    m_parser.add_argument("--dry-run", action="store_true", help="Simulate execution")
    m_parser.add_argument("--version", help="Specific version timestamp to restore")
    m_parser.add_argument("--remove-orphans", action="store_true", help="Clean up orphans during restore")

    # --- Subcommand: profile ---
    p_parser = subparsers.add_parser("profile", help="Run backups or restores using configured profiles")
    p_parser.add_argument("-m", "--mode", choices=["backup", "restore"], default="backup", help="Execution mode")
    p_parser.add_argument("-p", "--profile", help="Name of the profile to run")
    p_parser.add_argument("-c", "--config", help="Specific configuration key to run")
    p_parser.add_argument("-a", "--all", action="store_true", help="Execute all profiles (backup mode only)")
    p_parser.add_argument("-l", "--list", action="store_true", help="List all backup profiles and configurations")
    p_parser.add_argument("-d", "--dry-run", action="store_true", help="Simulate execution")
    p_parser.add_argument("--version", help="Specific version timestamp to restore")
    p_parser.add_argument("--remove-orphans", action="store_true", help="Clean up orphans during restore")

    # --- Subcommand: direct ---
    d_parser = subparsers.add_parser("direct", help="Run a backup or restore using JSON/TOML configuration from stdin")
    d_parser.add_argument("-m", "--mode", choices=["backup", "restore"], default="backup", help="Execution mode")
    d_parser.add_argument("-d", "--dry-run", action="store_true", help="Simulate execution")
    d_parser.add_argument("--version", help="Specific version timestamp to restore")
    d_parser.add_argument("--remove-orphans", action="store_true", help="Clean up orphans during restore")

    # --- Subcommand: watch ---
    w_parser = subparsers.add_parser("watch", help="Continuously run backups on a schedule and/or when sources change")
    w_parser.add_argument("-p", "--profile", help="Watch configs in this profile only")
    w_parser.add_argument("-c", "--config", help="Watch a specific config key")
    w_parser.add_argument("--interval", type=int, help="Override poll/run interval in seconds for all watched configs")
    w_parser.add_argument("--once", action="store_true", help="Run a single check-and-backup pass, then exit")
    w_parser.add_argument("-d", "--dry-run", action="store_true", help="Simulate execution")

    return parser, p_parser


def main() -> None:
    """Run the CLI entry point."""
    parser, p_parser = build_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    logger = setup_logger(verbose=args.verbose)

    manager = BackupManager(dry_run=args.dry_run)

    if args.dry_run:
        logger.info("Dry run mode: simulating operations...")

    # 1. Dispatch MANUAL command
    if args.command == "manual":
        # Build configuration structure from parameters
        c_data = {
            "source": args.src,
            "destination": args.dst,
            "mode": args.type,
            "archive": args.archive,
            "archive_encrypt": args.encrypt,
            "archive_versions": args.archive,
            "retention": args.retention,
            "ignore_list": args.ignore,
        }
        if args.mode == "restore":
            success = tasks.run_manual_restore(manager, c_data, args.version, args.remove_orphans)
        else:
            success = tasks.run_manual_backup(manager, c_data)
        sys.exit(0 if success else 1)

    # 2. Dispatch PROFILE command
    elif args.command == "profile":
        if args.list:
            print(manager.list_profiles())
            return

        if args.mode == "restore":
            if args.all:
                logger.error(
                    "Restore '--all' is disabled for bulk safety. Please restore specific profiles or configurations."
                )
                sys.exit(1)
            if args.profile:
                success = tasks.run_profile_restore(
                    manager,
                    args.profile,
                    args.config,
                    args.version,
                    args.remove_orphans,
                )
                sys.exit(0 if success else 1)
            if args.config:
                success = tasks.run_config_restore_search(
                    manager,
                    args.config,
                    args.version,
                    args.remove_orphans,
                )
                sys.exit(0 if success else 1)
            logger.error("Please specify a profile (-p) or configuration (-c) to restore.")
            sys.exit(1)
        else:  # backup mode
            if args.all:
                manager.run_all()
            elif args.profile:
                success = tasks.run_profile_backup(manager, args.profile, args.config)
                sys.exit(0 if success else 1)
            elif args.config:
                success = tasks.run_config_backup_search(manager, args.config)
                sys.exit(0 if success else 1)
            else:
                p_parser.print_help()

    # 3. Dispatch DIRECT (stdin) command
    elif args.command == "direct":
        raw_data = sys.stdin.read()
        if not raw_data.strip():
            logger.error("No stdin data provided.")
            sys.exit(1)

        try:
            success = tasks.run_direct(manager, raw_data, args.mode, args.version, args.remove_orphans)
        except Exception as e:
            logger.error(f"Failed to parse stdin payload as JSON: {e}")
            sys.exit(1)
        sys.exit(0 if success else 1)

    # 4. Dispatch WATCH (continuous) command
    elif args.command == "watch":
        success = tasks.run_watch(manager, args.profile, args.config, args.interval, args.once)
        sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()

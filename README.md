# Backup Handler

A backup tool for creating mirrors, incremental copies, or versioned snapshots of your important folders. It supports encrypted 7-Zip compression, can watch folders for changes in real time, and includes a dry-run mode so you can see exactly what files will be copied or removed before touching anything.

## Features

- **Multi-Strategy Backups** — Executes `copy` (incremental), `mirror` (exact synchronization), and `versioning` (timestamped historical retention) operations.
- **Encrypted 7-Zip Archives** — Compresses snapshots into `.7z` archives with optional AES-256 header and payload encryption.
- **Historical Snapshot Restoration** — Restores the latest or historical timestamped backups with optional orphan purging.
- **Continuous Change Watcher** — Monitors source folders for filesystem events with quiet-period debouncing and interval rate-limiting.
- **Simulation & Dry-Run** — Simulates all copy, prune, compress, and delete operations without altering local files.

---

## Requirements

**Supported platform: Windows only.** Relies on Windows filesystem paths, UAC privilege elevation, and Windows 7-Zip binaries.

- [Python](https://www.python.org/) 3.11–3.13 (in PATH)
- [Poetry](https://python-poetry.org/) (installed globally)
- [7-Zip](https://www.7-zip.org/) (optional; required for archive compression and encrypted containers)

## Installation

Run `setup.bat` from the repository root to create the local virtual environment (`.venv/`), install runtime dependencies, and scaffold live config files from `.dist` templates.

```powershell
setup.bat
```
*(For development tooling including pytest and ruff, use `setup.bat --dev`)*

### Configuration Templates

| Template | Live File | Purpose |
| :--- | :--- | :--- |
| `.env.dist` | `.env` | Environment variables: 7-Zip path override and global archive password. |
| `config.dist.toml` | `config.toml` | Global strategy defaults, watcher parameters, and ignore patterns. |
| `profiles/default.dist.toml` | `profiles/default.toml` | Default fallback settings for backup profiles. |

## Configuration

### 1. System Environment (`.env`)

Edit `.env` at the project root to set 7-Zip paths and archive passwords:

```dotenv
SEVEN_ZIP_PATH=C:\Program Files\7-Zip\7z.exe
BACKUP_PASSWORD=your_secure_password_here
```

### 2. Global Defaults (`config.toml`)

Edit `config.toml` at the project root to configure global strategy defaults:

```toml
[global]
seven_zip_path = "C:\\Program Files\\7-Zip\\7z.exe"
default_mode = "copy"
default_archive = false
default_archive_versions = false
default_archive_encrypt = false
default_retention = 20
default_watch = false
default_interval = 3600
default_watch_interval = 30
default_debounce = 5
default_min_interval = 0
default_ignore_list = ["*.tmp", "desktop.ini", "Thumbs.db", "~*"]
```

### 3. Backup Profiles (`profiles/*.toml`)

Define backup profiles inside `profiles/` (e.g. `profiles/personal.toml`):

```toml
profile = "Personal Backup"
mode = "versioning"
archive = true
retention = 20
ignore_list = ["*.log", "crashdumps"]

[configs.documents]
source = "C:\\Users\\<username>\\Documents"
destination = "D:\\Backups\\Personal\\Documents"
mode = "mirror"
archive = false
ignore_list = ["Downloads", "My Games"]

[configs.photos]
source = "C:\\Users\\<username>\\Pictures"
destination = "D:\\Backups\\Personal\\Photos"
```

---

## Usage

All operations run through the launcher (`run.bat <command>` or `tui.bat`):

### Direct Execution

#### Interactive TUI

```powershell
.\tui.bat
```

#### CLI Quick Commands

```powershell
# Enumerate all configured profiles and target configurations
.\run.bat list

# Execute backups across all configured profiles
.\run.bat all

# Execute all backup configurations inside a specific profile
.\run.bat profile -p personal

# Restore latest backup snapshot for a configuration
.\run.bat profile -m restore -p personal -c documents

# Restore a specific timestamped version and purge orphaned files
.\run.bat profile -m restore -p personal -c documents --version 20260517_214924 --remove-orphans

# Simulate backup execution without modifying files (dry-run)
.\run.bat profile -p personal --dry-run

# Start continuous filesystem change watcher
.\run.bat watch -p personal
```

## CLI Reference

### Top-Level Commands

| Command | Description |
| :--- | :--- |
| `profile` | Execute backups or restorations using configured profile definitions. |
| `manual` | Execute a one-off backup or restore with ad-hoc path and strategy flags. |
| `direct` | Execute a backup or restore from a JSON payload piped via standard input. |
| `watch` | Continuously execute backups on interval schedules or filesystem change triggers. |

### Global Flags

| Flag | Command | Description |
| :--- | :--- | :--- |
| `-m, --mode <mode>` | `profile`, `manual`, `direct` | Operation mode (`backup` or `restore`). |
| `-p, --profile <name>` | `profile`, `watch` | Identifier name of the profile to target. |
| `-c, --config <name>` | `profile`, `watch` | Identifier name of the specific task configuration to target. |
| `-a, --all` | `profile` | Target all registered profiles and configurations. |
| `-l, --list` | `profile` | List all discovered profiles and configurations. |
| `--version <stamp>` | `profile`, `manual`, `direct` | Target a specific historical timestamp snapshot for restoration. |
| `--remove-orphans` | `profile`, `manual`, `direct` | Force active source directory to match backup exactly by deleting untracked files. |
| `--dry-run` | all | Simulate operation execution without altering or deleting files. |
| `-v, --verbose` | all | Enable verbose debug logging output. |

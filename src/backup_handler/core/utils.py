import contextlib
import fnmatch
import logging
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# --- Platform Setup ---


def enable_ansi_utf8() -> None:
    """Enable ANSI escape sequences and UTF-8 output on Windows consoles."""
    if sys.platform != "win32":
        return
    os.system("")
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]


# --- File I/O ---


def read_toml(path: str | Path | None, default: Any = None) -> Any:
    """Load data from a TOML file with specified fallback."""
    fallback = {} if default is None else default
    if not path:
        return fallback

    p = Path(path)
    if not p.exists():
        return fallback

    try:
        with p.open("rb") as f:
            return tomllib.load(f)
    except Exception as e:
        logger.error(f"Failed to read TOML from {path}: {e}")

    return fallback


# --- Process ---


def run_command(command: list[str], cwd: str | Path | None = None) -> tuple[bool, str]:
    """
    Run an external command using subprocess.run safely without a shell.
    Args:
        command: The command and its arguments.
        cwd: The working directory in which to run the command.
    Returns:
        A tuple containing (success, output) where output is stdout or the error text.
    """
    try:
        result = subprocess.run(
            command,
            shell=False,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=cwd,
        )
        return True, result.stdout
    except subprocess.CalledProcessError as e:
        return False, e.stderr or e.stdout
    except Exception as e:
        return False, str(e)


# --- Filters ---


def should_ignore(rel_path: str, name: str, ignore_patterns: list[str]) -> bool:
    """
    Check whether an item matches any ignore pattern.
    Args:
        rel_path: Relative path to the item.
        name: Basename of the item.
        ignore_patterns: Glob patterns of files/directories to ignore.
    Returns:
        True if the item matches any ignore pattern, False otherwise.
    """
    if not ignore_patterns:
        return False

    # Normalize path separators
    rel_path_norm = rel_path.replace("\\", "/")

    for pat in ignore_patterns:
        pat_norm = pat.replace("\\", "/").rstrip("/")

        # 1. Match basename
        if fnmatch.fnmatch(name.lower(), pat_norm.lower()):
            return True
        # 2. Match relative path
        if fnmatch.fnmatch(rel_path_norm.lower(), pat_norm.lower()):
            return True
        # 3. Match relative path folders (e.g. if parent directory is ignored)
        for part in rel_path_norm.split("/"):
            if fnmatch.fnmatch(part.lower(), pat_norm.lower()):
                return True

    return False

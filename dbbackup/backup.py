import gzip
import os
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from dbbackup.config import BACKUP_EXTENSIONS, ConnectionConfig, DbType
from dbbackup.manifest import write_manifest

COMPRESS_LEVEL = 6
SQLITE_PAGES_PER_STEP = 1024


class BackupError(Exception):
    """A backup failed. The message is safe to show to the user."""


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def reserve_backup_path(cfg: ConnectionConfig, output_dir: Path):
    """Claim a unique backup file name. Returns (final_path, partial_path).

    The .partial file is created in exclusive mode ("x"), which fails if it already exists.
    That makes the claim atomic, so two runs starting at the same moment get different names.
    """
    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    base = f"{cfg.label}_full_{timestamp}"
    counter = 1
    while True:
        suffix = "" if counter == 1 else f"_{counter}"
        final_path = output_dir / f"{base}{suffix}{BACKUP_EXTENSIONS[cfg.db_type]}"
        partial_path = final_path.with_name(final_path.name + ".partial")
        if not final_path.exists():
            try:
                with open(partial_path, "x"):
                    pass
                return final_path, partial_path
            except FileExistsError:
                pass  # another run claimed this name a moment ago: try the next one
        counter += 1


def _discard(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def backup_postgres(cfg: ConnectionConfig, output_dir) -> Path:
    output_dir = Path(output_dir)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        final_path, partial_path = reserve_backup_path(cfg, output_dir)
    except OSError as error:
        raise BackupError(f"Cannot use the output folder '{output_dir}': {error}") from None

    cmd = ["pg_dump", "-h", cfg.host, "-p", str(cfg.port), "-d", cfg.database,
           "-w", "-Fc", "-Z", "6", "-f", str(partial_path)]
    if cfg.user:
        cmd += ["-U", cfg.user]
    env = {**os.environ, "PGPASSWORD": cfg.password}

    try:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, env=env)
        except FileNotFoundError:
            raise BackupError(
                "'pg_dump' was not found. Install the PostgreSQL client tools "
                "and add their 'bin' folder to your PATH."
            ) from None
        if result.returncode != 0:
            raise BackupError(f"pg_dump failed: {result.stderr.strip()}")
        partial_path.replace(final_path)
    except BaseException:
        _discard(partial_path)  # never leave a half-written file behind, even on Ctrl+C
        raise
    return final_path


def _sqlite_snapshot(source_path: Path, snapshot: Path) -> None:
    try:
        with closing(sqlite3.connect(f"{source_path.resolve().as_uri()}?mode=ro", uri=True)) as source, \
                closing(sqlite3.connect(snapshot)) as target:
            source.backup(target, pages=SQLITE_PAGES_PER_STEP)
    except sqlite3.Error as error:
        raise BackupError(f"SQLite backup failed: {error}") from None


def backup_sqlite(cfg: ConnectionConfig, output_dir) -> Path:
    source_path = Path(cfg.database)
    if not source_path.is_file():
        raise BackupError(f"SQLite database file not found: {source_path}")
    output_dir = Path(output_dir)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        final_path, partial_path = reserve_backup_path(cfg, output_dir)
    except OSError as error:
        raise BackupError(f"Cannot use the output folder '{output_dir}': {error}") from None

    try:
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "snapshot.sqlite"
            _sqlite_snapshot(source_path, snapshot)
            with open(snapshot, "rb") as src, gzip.open(partial_path, "wb", compresslevel=COMPRESS_LEVEL) as out:
                shutil.copyfileobj(src, out)
        partial_path.replace(final_path)
    except OSError as error:
        _discard(partial_path)
        raise BackupError(f"Cannot write the backup file: {error}") from None
    except BaseException:
        _discard(partial_path)
        raise
    return final_path


def run_backup(cfg: ConnectionConfig, output_dir) -> Path:
    if cfg.db_type == DbType.postgres:
        path = backup_postgres(cfg, output_dir)
    elif cfg.db_type == DbType.sqlite:
        path = backup_sqlite(cfg, output_dir)
    else:
        raise BackupError(f"Backups for {cfg.db_type.value} are not implemented yet.")
    try:
        write_manifest(path, db_type=cfg.db_type, database=cfg.label)
    except OSError as error:
        raise BackupError(
            f"The backup was saved at {path}, but its manifest could not be written: {error}"
        ) from None
    return path

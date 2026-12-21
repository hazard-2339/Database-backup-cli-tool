import gzip
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import zlib
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from dbbackup.config import ConnectionConfig, DbType
from dbbackup.manifest import ManifestError, verify_backup


class RestoreError(Exception):
    """A restore failed. The message is safe to show to the user."""


# Entries that only set up the session (encoding, search_path). Always kept.
PREAMBLE_KINDS = ("ENCODING", "STDSTRINGS", "SEARCHPATH")

# Kinds of objects that belong to a table and may be restored along with it.
# Longer names come first so "SEQUENCE OWNED BY" is not mistaken for "SEQUENCE".
RELATED_KINDS = (
    "TABLE DATA", "SEQUENCE OWNED BY", "SEQUENCE SET", "SEQUENCE", "DEFAULT",
    "CHECK CONSTRAINT", "FK CONSTRAINT", "CONSTRAINT", "INDEX", "COMMENT", "ACL",
)

HEADER_RE = re.compile(r"^(\d+); \d+ \d+ (.*)$")
TABLE_RE = re.compile(r"^TABLE (?!DATA )(\S+) (.+) \S+$")


@dataclass
class TocEntry:
    id: int
    line: str
    rest: str
    deps: set = field(default_factory=set)

    @property
    def kind(self) -> str:
        for kind in PREAMBLE_KINDS + RELATED_KINDS + ("DATABASE",):
            if self.rest.startswith(kind + " "):
                return kind
        return "OTHER"

    @property
    def table(self):
        match = TABLE_RE.match(self.rest)
        return (match.group(1), match.group(2)) if match else None


def parse_toc(text: str) -> list:
    entries = []
    for line in text.splitlines():
        match = HEADER_RE.match(line)
        if match:
            entries.append(TocEntry(int(match.group(1)), line, match.group(2)))
        elif line.startswith(";") and "depends on:" in line and entries:
            entries[-1].deps = {int(n) for n in line.split(":", 1)[1].split()}
    return entries


def split_table(spec: str):
    if "." in spec:
        schema, name = spec.split(".", 1)
        return schema, name
    return "public", spec


def select_entries(entries: list, tables: list) -> list:
    all_tables = {e.id: e.table for e in entries if e.table}
    wanted = set()
    for spec in tables:
        key = split_table(spec)
        found = {i for i, t in all_tables.items() if t == key}
        if not found:
            available = ", ".join(sorted(f"{s}.{n}" for s, n in all_tables.values()))
            raise RestoreError(
                f"Table '{spec}' was not found in the backup. "
                f"Tables in this backup: {available or 'none'}."
            )
        wanted |= found

    included = set(wanted)
    changed = True
    while changed:
        changed = False
        for entry in entries:
            if entry.id in included or entry.kind not in RELATED_KINDS or not entry.deps:
                continue
            if entry.deps <= included:
                included.add(entry.id)
                changed = True
    return [e for e in entries if e.id in included or e.kind in PREAMBLE_KINDS]


def _run(cmd, env=None):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=env)
    except FileNotFoundError:
        raise RestoreError(
            f"'{cmd[0]}' was not found. Install the PostgreSQL client tools "
            "and add their 'bin' folder to your PATH."
        ) from None


def read_toc(path: Path) -> list:
    result = _run(["pg_restore", "--list", "--verbose", str(path)])
    if result.returncode != 0:
        raise RestoreError(f"Cannot read the backup file: {result.stderr.strip()}")
    return parse_toc(result.stdout)


def restore_postgres(cfg: ConnectionConfig, backup_file, tables: list, dry_run: bool) -> list:
    path = Path(backup_file)
    if not path.is_file():
        raise RestoreError(f"Backup file not found: {path}")

    entries = read_toc(path)
    selected = select_entries(entries, tables) if tables else entries
    visible = [e.line for e in selected if e.kind not in PREAMBLE_KINDS and e.kind != "DATABASE"]
    if dry_run:
        return visible

    cmd = ["pg_restore", "-h", cfg.host, "-p", str(cfg.port), "-d", cfg.database,
           "-w", "--single-transaction"]
    if cfg.user:
        cmd += ["-U", cfg.user]
    env = {**os.environ, "PGPASSWORD": cfg.password}

    with tempfile.TemporaryDirectory() as tmp:
        if tables:
            list_file = Path(tmp) / "selected.list"
            with open(list_file, "w", newline="\n") as f:
                f.write("\n".join(e.line for e in selected) + "\n")
            cmd += ["-L", str(list_file)]
        cmd.append(str(path))
        result = _run(cmd, env)

    if result.returncode != 0:
        message = f"pg_restore failed: {result.stderr.strip()}"
        if "already exists" in result.stderr:
            message += ("\nHint: the target database already contains these objects. "
                        "Restore into an empty database, or drop the existing table first.")
        message += "\nNo changes were made (the restore runs as a single transaction)."
        raise RestoreError(message)
    return visible


def _sqlite_read_only(path: Path):
    return closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True))


def _sqlite_summary(path: Path) -> list:
    with _sqlite_read_only(path) as conn:
        names = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        lines = []
        for name in names:
            quoted = '"' + name.replace('"', '""') + '"'
            count = conn.execute(f"SELECT count(*) FROM {quoted}").fetchone()[0]
            lines.append(f"TABLE {name} ({count} rows)")
    return lines


def _decompress(backup_path: Path, snapshot: Path) -> None:
    try:
        with gzip.open(backup_path, "rb") as src, open(snapshot, "wb") as out:
            shutil.copyfileobj(src, out)
    except (OSError, EOFError, zlib.error) as error:
        raise RestoreError(f"Cannot decompress the backup file: {error}") from None


def _has_data(path: Path) -> bool:
    with _sqlite_read_only(path) as conn:
        count = conn.execute("SELECT count(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()[0]
    return count > 0


def _write_sqlite(snapshot: Path, target: Path) -> None:
    existed = target.exists()
    try:
        if existed and _has_data(target):
            raise RestoreError(
                f"'{target}' already contains data. Restore into a new file name or an empty database."
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(snapshot)) as source, closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
    except (sqlite3.Error, OSError) as error:
        if not existed:
            target.unlink(missing_ok=True)
        raise RestoreError(f"SQLite restore failed: {error}") from None


def restore_sqlite(cfg: ConnectionConfig, backup_file, tables: list, dry_run: bool) -> list:
    path = Path(backup_file)
    if not path.is_file():
        raise RestoreError(f"Backup file not found: {path}")
    if tables:
        raise RestoreError("Restoring only chosen tables from SQLite is not implemented yet.")

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "snapshot.sqlite"
        _decompress(path, snapshot)
        try:
            with closing(sqlite3.connect(snapshot)) as conn:
                if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RestoreError("The backup is damaged (SQLite integrity check failed).")
            summary = _sqlite_summary(snapshot)
        except sqlite3.Error as error:
            raise RestoreError(f"The backup does not contain a valid SQLite database: {error}") from None
        if not dry_run:
            _write_sqlite(snapshot, Path(cfg.database))
    return summary


def check_backup(backup_file) -> None:
    path = Path(backup_file)
    if not path.is_file():
        return
    try:
        verify_backup(path)
    except ManifestError as error:
        raise RestoreError(f"{error}\nRefusing to restore from a damaged backup.") from None


def run_restore(cfg: ConnectionConfig, backup_file, tables: list, dry_run: bool) -> list:
    check_backup(backup_file)
    if cfg.db_type == DbType.postgres:
        return restore_postgres(cfg, backup_file, tables, dry_run)
    if cfg.db_type == DbType.sqlite:
        return restore_sqlite(cfg, backup_file, tables, dry_run)
    raise RestoreError(f"Restores for {cfg.db_type.value} are not implemented yet.")

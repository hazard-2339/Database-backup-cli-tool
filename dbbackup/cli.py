import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional

import typer

from dbbackup.backup import BackupError, format_size, run_backup
from dbbackup.config import ConnectionConfig, DbType, password_from_env
from dbbackup.connection import ConnectionTestError, check_connection
from dbbackup.logger import setup_logging
from dbbackup.manifest import ManifestError, list_manifests, verify_backup
from dbbackup.restore import RestoreError, run_restore
from dbbackup.retention import RetentionError, prune
from dbbackup.storage import StorageError, StorageType, fetch_backup, get_storage
from dbbackup.tracking import tracked

app = typer.Typer(help="Database backup utility: back up, restore and test connections.")


@app.callback()
def main():
    problem = setup_logging()
    if problem:
        typer.echo(f"Warning: cannot write the log file ({problem}).", err=True)


def build_config(db_type, host, port, user, database) -> ConnectionConfig:
    return ConnectionConfig(
        db_type=db_type,
        host=host,
        port=port,
        user=user,
        password=password_from_env(),
        database=database,
    )


def server_text(cfg: ConnectionConfig, word: str) -> str:
    """ " on localhost:5432" for a server database, nothing for a file."""
    if cfg.is_file_based:
        return ""
    return f" {word} {cfg.host}:{cfg.port}"


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


@app.command()
def backup(
    db_type: DbType = typer.Option(..., help="Type of database to back up."),
    host: str = typer.Option("localhost", help="Database server host."),
    port: int = typer.Option(0, min=0, max=65535, help="Database port (0 = default for the db type)."),
    user: str = typer.Option("", help="Database username."),
    database: str = typer.Option(..., help="Database name. For SQLite: the path to the database file."),
    output_dir: str = typer.Option("backups", help="Local folder where the backup file is saved."),
    storage: StorageType = typer.Option(StorageType.local, help="Also keep a copy in: local (default) or s3."),
    bucket: str = typer.Option("", help="S3 bucket name (required with --storage s3)."),
    prefix: str = typer.Option("", help="Folder inside the bucket, for example backups/shop."),
):
    """Create a full, compressed backup of a database."""
    if storage == StorageType.s3 and not bucket:
        raise typer.BadParameter("--bucket is required when --storage is s3.")
    cfg = build_config(db_type, host, port, user, database)
    typer.echo(f"Backing up '{cfg.database}' ({cfg.db_type.value}){server_text(cfg, 'on')}")
    backend = get_storage(storage, bucket, prefix)
    try:
        with tracked(
            "backup", database=cfg.database, db_type=cfg.db_type.value,
            host=cfg.host, port=cfg.port, storage=storage.value,
        ) as op:
            check_connection(cfg)
            if backend:
                backend.check()
            path = run_backup(cfg, output_dir)
            size = format_size(path.stat().st_size)
            op.details.update(file=str(path), size=size)
            typer.echo(f"Backup complete: {path} ({size})")
            if backend:
                try:
                    location = backend.upload(path)
                except StorageError as error:
                    raise StorageError(
                        f"Upload failed: {error}\nThe backup is still saved locally at {path}"
                    ) from None
                op.details["stored"] = location
                typer.echo(f"Uploaded to {location}")
    except (ConnectionTestError, BackupError, StorageError) as error:
        typer.echo(f"Backup failed: {error}", err=True)
        raise typer.Exit(code=1)


@app.command()
def restore(
    db_type: DbType = typer.Option(..., help="Type of database to restore into."),
    host: str = typer.Option("localhost", help="Database server host."),
    port: int = typer.Option(0, min=0, max=65535, help="Database port (0 = default for the db type)."),
    user: str = typer.Option("", help="Database username."),
    database: str = typer.Option(..., help="PostgreSQL: an existing database. SQLite: a file path, created if missing."),
    file: str = typer.Option(..., help="Backup file: a local path or an s3://bucket/path address."),
    table: Optional[list[str]] = typer.Option(
        None, "--table", "-t",
        help="Restore only this table. Repeat for several: --table customers --table orders.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be restored; change nothing."),
):
    """Restore a database (or only some tables) from a backup file."""
    cfg = build_config(db_type, host, port, user, database)
    tables = table or []

    def do_restore():
        if not dry_run and not cfg.is_file_based:
            check_connection(cfg)
        with tempfile.TemporaryDirectory() as tmp:
            local_file = fetch_backup(file, tmp)
            return run_restore(cfg, local_file, tables, dry_run)

    try:
        if dry_run:
            items = do_restore()
        else:
            with tracked(
                "restore", database=cfg.database, db_type=cfg.db_type.value,
                host=cfg.host, port=cfg.port, source=file, tables=",".join(tables) or "all",
            ) as op:
                items = do_restore()
                op.details["items"] = len(items)
    except (ConnectionTestError, RestoreError, StorageError) as error:
        typer.echo(f"Restore failed: {error}", err=True)
        raise typer.Exit(code=1)
    if dry_run:
        typer.echo(f"Dry run: {plural(len(items), 'item')} would be restored into '{cfg.database}':")
        for line in items:
            typer.echo(f"  {line}")
    else:
        typer.echo(f"Restore complete: {plural(len(items), 'item')} restored into '{cfg.database}'")


@app.command("test-connection")
def test_connection(
    db_type: DbType = typer.Option(..., help="Type of database to test."),
    host: str = typer.Option("localhost", help="Database server host."),
    port: int = typer.Option(0, min=0, max=65535, help="Database port (0 = default for the db type)."),
    user: str = typer.Option("", help="Database username."),
    database: str = typer.Option(..., help="Database name. For SQLite: the path to the database file."),
):
    """Check that the database can be reached with the given credentials."""
    cfg = build_config(db_type, host, port, user, database)
    try:
        check_connection(cfg)
    except ConnectionTestError as error:
        typer.echo(f"Connection failed: {error}", err=True)
        raise typer.Exit(code=1)
    typer.echo(
        f"Connection OK: {cfg.db_type.value}{server_text(cfg, 'at')}, database '{cfg.database}'"
    )


@app.command("prune")
def prune_command(
    keep_full: int = typer.Option(..., min=1, help="How many of the newest full backups to keep for each database."),
    folder: str = typer.Option("backups", help="Local folder that holds the backups."),
    db_type: Optional[DbType] = typer.Option(None, help="Only prune backups of this database type."),
    database: Optional[str] = typer.Option(None, help="Only prune backups of this database."),
    yes: bool = typer.Option(False, "--yes", help="Really delete. Without it, only show what would be deleted."),
):
    """Delete old backups, keeping the newest full backups and everything built on them."""
    try:
        if yes:
            with tracked("prune", folder=folder, keep_full=keep_full) as op:
                plan = prune(folder, keep_full, db_type, database, dry_run=False)
                op.details.update(deleted=len(plan.files_to_delete),
                                  freed=format_size(plan.bytes_to_free))
        else:
            plan = prune(folder, keep_full, db_type, database, dry_run=True)
    except RetentionError as error:
        typer.echo(f"Prune failed: {error}", err=True)
        raise typer.Exit(code=1)

    for chain in plan.keep:
        typer.echo(f"Keep    {chain.full.file} (+{len(chain.deltas)} dependent)")
    for chain in plan.delete:
        for name in chain.files:
            typer.echo(f"Delete  {name}")
    for orphan in plan.orphans:
        typer.echo(f"Warning: {orphan.file} has no full backup in this folder; left alone.", err=True)

    count = len(plan.files_to_delete)
    size = format_size(plan.bytes_to_free)
    if count == 0:
        typer.echo("Nothing to delete.")
    elif yes:
        typer.echo(f"Deleted {plural(count, 'backup')}, freed {size}.")
    else:
        typer.echo(f"Dry run: {plural(count, 'backup')} ({size}) would be deleted. Add --yes to delete them.")


@app.command("list")
def list_command(
    folder: str = typer.Option("backups", help="Local folder that holds the backups."),
    db_type: Optional[DbType] = typer.Option(None, help="Only show backups of this database type."),
    database: Optional[str] = typer.Option(None, help="Only show backups of this database."),
):
    """Show the backups in a folder, oldest first."""
    if not Path(folder).is_dir():
        typer.echo(f"List failed: Folder not found: {folder}", err=True)
        raise typer.Exit(code=1)
    manifests = list_manifests(folder, db_type, database)
    if not manifests:
        typer.echo("No backups with a manifest found.")
        return
    for m in manifests:
        when = datetime.fromisoformat(m.created).astimezone().strftime("%Y-%m-%d %H:%M")
        typer.echo(
            f"{when}  {m.backup_type.value:<12}  {m.database:<15}  {format_size(m.size):>9}  {m.file}"
        )
    total = format_size(sum(m.size for m in manifests))
    typer.echo(f"{plural(len(manifests), 'backup')}, {total} in total.")


@app.command("verify")
def verify_command(
    folder: str = typer.Option("backups", help="Local folder that holds the backups."),
    db_type: Optional[DbType] = typer.Option(None, help="Only check backups of this database type."),
    database: Optional[str] = typer.Option(None, help="Only check backups of this database."),
):
    """Check every backup in a folder against its manifest (size and checksum)."""
    if not Path(folder).is_dir():
        typer.echo(f"Verify failed: Folder not found: {folder}", err=True)
        raise typer.Exit(code=1)
    manifests = list_manifests(folder, db_type, database)
    if not manifests:
        typer.echo("No backups with a manifest found.")
        return
    problems = 0
    for m in manifests:
        path = Path(folder) / m.file
        if not path.is_file():
            problems += 1
            typer.echo(f"MISSING  {m.file}")
            continue
        try:
            verify_backup(path, m)
        except ManifestError as error:
            problems += 1
            typer.echo(f"DAMAGED  {error}")
        else:
            typer.echo(f"OK       {m.file}")
    typer.echo(f"{len(manifests)} checked, {problems} with problems.")
    if problems:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()

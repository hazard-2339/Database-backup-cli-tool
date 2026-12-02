import typer

from dbbackup.backup import BackupError, format_size, run_backup
from dbbackup.config import ConnectionConfig, DbType, password_from_env
from dbbackup.connection import ConnectionTestError, check_connection

app = typer.Typer(help="Database backup utility: back up, restore and test connections.")


def build_config(db_type, host, port, user, database) -> ConnectionConfig:
    return ConnectionConfig(
        db_type=db_type,
        host=host,
        port=port,
        user=user,
        password=password_from_env(),
        database=database,
    )


@app.command()
def backup(
    db_type: DbType = typer.Option(..., help="Type of database to back up."),
    host: str = typer.Option("localhost", help="Database server host."),
    port: int = typer.Option(0, min=0, max=65535, help="Database port (0 = default for the db type)."),
    user: str = typer.Option("", help="Database username."),
    database: str = typer.Option(..., help="Name of the database to back up."),
    output_dir: str = typer.Option("backups", help="Folder where the backup file is saved."),
):
    """Create a full, compressed backup of a database."""
    cfg = build_config(db_type, host, port, user, database)
    typer.echo(f"Backing up '{cfg.database}' ({cfg.db_type.value}) on {cfg.host}:{cfg.port}")
    try:
        check_connection(cfg)
        path = run_backup(cfg, output_dir)
    except (ConnectionTestError, BackupError) as error:
        typer.echo(f"Backup failed: {error}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Backup complete: {path} ({format_size(path.stat().st_size)})")


@app.command()
def restore(
    db_type: DbType = typer.Option(..., help="Type of database to restore into."),
    file: str = typer.Option(..., help="Path to the backup file."),
):
    """Restore a database from a backup file."""
    typer.echo(f"Restoring {db_type.value} from {file}")


@app.command("test-connection")
def test_connection(
    db_type: DbType = typer.Option(..., help="Type of database to test."),
    host: str = typer.Option("localhost", help="Database server host."),
    port: int = typer.Option(0, min=0, max=65535, help="Database port (0 = default for the db type)."),
    user: str = typer.Option("", help="Database username."),
    database: str = typer.Option(..., help="Name of the database to test."),
):
    """Check that the database can be reached with the given credentials."""
    cfg = build_config(db_type, host, port, user, database)
    try:
        check_connection(cfg)
    except ConnectionTestError as error:
        typer.echo(f"Connection failed: {error}", err=True)
        raise typer.Exit(code=1)
    typer.echo(
        f"Connection OK: {cfg.db_type.value} at {cfg.host}:{cfg.port}, database '{cfg.database}'"
    )


if __name__ == "__main__":
    app()
from enum import Enum

import typer

app = typer.Typer(help="Database backup utility: back up, restore and test connections.")


class DbType(str, Enum):
    postgres = "postgres"
    mysql = "mysql"
    mongodb = "mongodb"


@app.command()
def backup(
    db_type: DbType = typer.Option(..., help="Type of database to back up."),
    host: str = typer.Option("localhost", help="Database server host."),
    port: int = typer.Option(0, help="Database port (0 = use the default for the db type)."),
    user: str = typer.Option("", help="Database username."),
    database: str = typer.Option(..., help="Name of the database to back up."),
):
    """Create a backup of a database."""
    typer.echo(f"Backing up '{database}' ({db_type.value}) on {host}")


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
):
    """Check that the database can be reached."""
    typer.echo(f"Testing connection to {db_type.value} on {host}")


if __name__ == "__main__":
    app()
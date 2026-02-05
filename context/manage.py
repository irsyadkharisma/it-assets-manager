import click

from app import create_app, db, seed_notification_config

app = create_app()


@click.group()
def cli():
    """Utility commands for the DLI IT Asset Manager."""


@cli.command("init-db")
def init_db():
    """Create database tables and seed default config."""
    with app.app_context():
        db.create_all()
        seed_notification_config()
        click.echo("Database schema ensured.")


if __name__ == "__main__":
    cli()

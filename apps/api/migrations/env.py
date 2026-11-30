from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.models import Base
from app.config import database_url
from app.postgres import UnsupportedPostgres, require_supported_postgres

config = context.config

if context.is_offline_mode():
    raise SystemExit("Atlas migrations require a live PostgreSQL 17 or later connection. "
                     "Set DATABASE_URL to the target database and rerun Alembic without --sql.")

if config.config_file_name is not None and config.attributes.get("connection") is None:
    fileConfig(config.config_file_name)

config.set_main_option(
    "sqlalchemy.url",
    database_url().replace("%", "%%"),
)
target_metadata = Base.metadata


def migrate(connection) -> None:
    try:
        require_supported_postgres(connection)
    except UnsupportedPostgres as exc:
        raise SystemExit(str(exc)) from None
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    supplied = config.attributes.get("connection")
    if supplied is not None:
        migrate(supplied)
        return
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        migrate(connection)


run_migrations_online()
